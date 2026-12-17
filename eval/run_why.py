"""Ask open "why" questions, which have no single right answer, and save the replies for review.

    python -m eval.run_why --repeats 2
"""

import argparse
import json
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
QUESTIONS = {"w01": "what is breakin things making the sales slow?"}
SYSTEM = """You answer a manager's questions about their company, using only the erp tools. Today is 2026-12-01.
Look into the data, then reply in under 250 words: what is happening, the likely reasons, and the figures behind each."""


def ask(job):
    qid, tools, n, model = job
    config = {"mcpServers": {"erp": {"command": sys.executable, "env": {"PYTHONPATH": str(ROOT)},
                                     "args": ["-m", "erpilot.server", "--tools", tools]}}}
    start = time.time()
    with tempfile.TemporaryDirectory() as empty:
        done = subprocess.run(
            ["claude", "-p", QUESTIONS[qid], "--model", model, "--system-prompt", SYSTEM,
             "--mcp-config", json.dumps(config), "--strict-mcp-config", "--tools", "",
             "--allowedTools", "mcp__erp", "--setting-sources", "", "--disable-slash-commands",
             "--no-session-persistence", "--max-budget-usd", "0.5", "--output-format", "json"],
            cwd=empty, capture_output=True, text=True, timeout=540, stdin=subprocess.DEVNULL)
    out = json.loads(done.stdout)
    return {"id": qid, "tools": tools, "run": n, "model": model, "error": out.get("is_error"),
            "reply": out.get("result"), "turns": out.get("num_turns"),
            "cost_usd": out.get("total_cost_usd"), "seconds": round(time.time() - start, 1)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repeats", type=int, default=2)
    ap.add_argument("--model", default="haiku")
    args = ap.parse_args()
    jobs = [(q, t, n, args.model) for q in QUESTIONS for t in ("basic", "erpilot")
            for n in range(1, args.repeats + 1)]
    dest = ROOT / "eval/results/why"
    dest.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(4) as pool:
        for r in pool.map(ask, jobs):
            (dest / f"{r['id']}-{r['tools']}-{r['model']}-{r['run']}.json").write_text(json.dumps(r, indent=1))
            print(f"\n##### {r['tools']} run {r['run']} | turns {r['turns']} | ${r['cost_usd']:.3f} | {r['seconds']}s | error={r['error']}\n{r['reply']}")


if __name__ == "__main__":
    main()
