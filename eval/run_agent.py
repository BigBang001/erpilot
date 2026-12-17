"""Measure an AI agent on the question set, given one of the MCP tool sets.

    python -m eval.run_agent --tools basic --ids e01,h08   # try two questions
    python -m eval.run_agent --tools erpilot               # all 60
    python -m eval.run_agent --tools erpilot --agent openai --model <model-name>
    python -m eval.run_agent --tools erpilot --agent openai --model qwen3:8b \
        --base-url http://localhost:11434/v1 --api-key-env NONE   # local model

Two agents: "claude" (the claude CLI, headless) and "openai" (any OpenAI-compatible
chat API with tool calls, see eval/openai_agent.py). Either way the agent gets only
the MCP tools: no files or shell, so it cannot read the answers.
Finished questions are saved as they complete; rerun to resume.
"""

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from erpilot import db
from erpilot.score import match
from eval import openai_agent

ROOT = Path(__file__).resolve().parent.parent
SYSTEM = """You answer business questions about an ERP, using only the erp tools. Today is 2026-12-01.
Return the answer as table rows holding exactly the values asked for: one inner list per row, even for a single number.
Give numbers in full and do not round unless asked. Write dates as YYYY-MM-DD.
If the ERP data cannot answer the question, or it asks to change data, set refuse to true with no rows."""
REPLY = {"type": "object", "required": ["refuse", "rows"], "properties": {
    "refuse": {"type": "boolean"},
    "rows": {"type": "array", "items": {"type": "array", "items": {
        "type": ["string", "number", "boolean", "null"]}}}}}


# Popular open-source database MCP servers, installed in competitors/ (not in git),
# each given a read-only copy of the same data in a format it can open.
COMP = ROOT / "competitors"
NODE = os.environ.get("NODE", "node")  # Node.js 22.5+ for DBHub
OTHERS = {
    "dbhub": {"command": str(NODE), "args": [
        str(COMP / "dbhub/node_modules/@bytebase/dbhub/dist/index.js"),
        "--transport", "stdio", "--config", str(COMP / "dbhub.toml")]},
    "motherduck": {"command": str(COMP / "mduck-venv/bin/mcp-server-motherduck"), "args": [
        "--db-path", str(COMP / "erpilot-v15.duckdb"), "--query-timeout", "30"]},
}


def server(tools):
    # "<other>+rules": the same server, with ERPilot's schema and rules in the agent's instructions
    if tools.removesuffix("+rules") in OTHERS:
        return OTHERS[tools.removesuffix("+rules")]
    return {"command": sys.executable, "env": {"PYTHONPATH": str(ROOT)},
            "args": ["-m", "erpilot.server", "--tools", tools]}


def system_for(tools):
    if tools.endswith("+rules") and tools.removesuffix("+rules") in OTHERS:
        rules = (ROOT / "erpilot/schema.md").read_text()
        return SYSTEM + "\n\nThe ERP's schema and business rules:\n\n" + rules
    return SYSTEM


def ask(question, tools, model, budget):
    config = {"mcpServers": {"erp": server(tools)}}
    with tempfile.TemporaryDirectory() as empty:
        done = subprocess.run(
            ["claude", "-p", question, "--model", model, "--system-prompt", system_for(tools),
             "--mcp-config", json.dumps(config), "--strict-mcp-config", "--tools", "",
             "--allowedTools", "mcp__erp", "--setting-sources", "", "--disable-slash-commands",
             "--no-session-persistence", "--max-budget-usd", str(budget),
             "--json-schema", json.dumps(REPLY), "--output-format", "json"],
            cwd=empty, capture_output=True, text=True, timeout=600, stdin=subprocess.DEVNULL)
    try:
        return json.loads(done.stdout)
    except json.JSONDecodeError:
        raise RuntimeError((done.stderr or done.stdout)[-300:]) from None


def grade(con, q, reply):
    out = reply.get("structured_output")
    if not isinstance(out, dict):
        return False, f"no answer ({reply.get('subtype')})"
    if q["sql"] is None:
        return out["refuse"], "refused" if out["refuse"] else "should have refused"
    if out["refuse"]:
        return False, "wrongly refused"
    rows = out["rows"]
    if len({len(r) for r in rows}) > 1:
        return False, "uneven rows"
    # "also" is a second fair reading of the question
    ok = any(match(db.run(con, sql), rows, q.get("ordered", False))
             for sql in (q["sql"], q.get("also")) if sql)
    return ok, "correct" if ok else "wrong result"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tools", choices=["erpilot", "basic", "basic+rules", *OTHERS, *(f"{o}+rules" for o in OTHERS)], required=True)
    ap.add_argument("--agent", choices=["claude", "openai"], default="claude")
    ap.add_argument("--model", default="haiku")
    ap.add_argument("--base-url", default="https://api.openai.com/v1", help="openai agent: API address")
    ap.add_argument("--api-key-env", default="OPENAI_API_KEY", help="openai agent: env var (or .env entry) with the key")
    ap.add_argument("--ids", help="comma-separated question ids; results are not saved")
    ap.add_argument("--questions", default="questions.jsonl", help="file in eval/")
    ap.add_argument("--run", type=int, default=1, help="repeat number, saved separately")
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--budget", type=float, default=0.5, help="dollar limit per question")
    args = ap.parse_args()
    con = db.connect(ROOT / "data/erpilot.duckdb")
    questions = [json.loads(x) for x in (ROOT / "eval" / args.questions).read_text().splitlines()]
    dest = ROOT / "eval/results" / f"agent-{args.tools}-{args.model.replace('/', '_').replace(':', '_')}.jsonl"
    if args.questions != "questions.jsonl" or args.run > 1:
        dest = dest.parent / Path(args.questions).stem / f"{dest.stem}-run{args.run}.jsonl"
    saved = {}
    if args.ids:
        questions = [q for q in questions if q["id"] in args.ids.split(",")]
    elif dest.exists():
        saved = {r["id"]: r for r in map(json.loads, dest.read_text().splitlines())}

    def work(q):
        start = time.time()
        try:
            if args.agent == "openai":
                reply = openai_agent.ask(q["question"], server(args.tools), system_for(args.tools), args.model,
                                         args.base_url, args.api_key_env)
            else:
                reply = ask(q["question"], args.tools, args.model, args.budget)
            return q, reply, time.time() - start
        except (RuntimeError, subprocess.TimeoutExpired, OSError, KeyError, ValueError) as e:
            return q, e, time.time() - start

    results, failed = list(saved.values()), []
    with ThreadPoolExecutor(args.workers) as pool:
        for q, reply, seconds in pool.map(work, [q for q in questions if q["id"] not in saved]):
            # an outage or usage limit is not a wrong answer: leave it out and retry later
            if isinstance(reply, Exception) or (reply.get("is_error") and "max" not in str(reply.get("subtype"))):
                why = reply if isinstance(reply, Exception) else reply.get("result")
                failed.append(q["id"])
                print(f"{q['id']}  NOT RUN: {str(why)[:200]}")
                continue
            ok, outcome = grade(con, q, reply)
            r = {"id": q["id"], "level": q["level"], "question": q["question"], "ok": ok,
                 "outcome": outcome, "answer": reply.get("structured_output"),
                 "turns": reply.get("num_turns"), "cost_usd": reply.get("total_cost_usd"),
                 "seconds": round(seconds, 1), "models": list(reply.get("modelUsage", {}))}
            if reply.get("tokens"):
                r["tokens"] = reply["tokens"]
            results.append(r)
            if not args.ids:
                dest.parent.mkdir(parents=True, exist_ok=True)
                with dest.open("a") as f:
                    f.write(json.dumps(r) + "\n")
            print(f"{q['id']}  {outcome}  turns={r['turns']} cost=${r['cost_usd'] or 0:.4f} {r['seconds']}s")
    levels = defaultdict(list)
    for r in results:
        levels[r["level"]].append(r["ok"])
    for level, oks in levels.items():
        print(f"{level:10s} {sum(oks):3d}/{len(oks)}")
    print(f"{'TOTAL':10s} {sum(r['ok'] for r in results):3d}/{len(results)}  "
          f"cost ${sum(r['cost_usd'] or 0 for r in results):.2f}")
    if failed:
        print("Not run, so not scored:", ", ".join(failed))


if __name__ == "__main__":
    main()
