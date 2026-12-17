"""Baseline: one plain prompt, one model, measured on the question set.

    python -m eval.run_baseline --dry-run         # check the harness, no model
    python -m eval.run_baseline --local           # open model on your own GPU, free
    python -m eval.run_baseline --model Qwen/Qwen3.8-27B   # hosted, needs HF_TOKEN
"""

import argparse
import json
import os
import re
import time
import urllib.error
import urllib.request
from collections import defaultdict
from pathlib import Path

from erpilot import db
from erpilot.score import match

ROOT = Path(__file__).resolve().parent.parent
URL = "https://router.huggingface.co/v1/chat/completions"
SYSTEM = """You turn business questions into one DuckDB SELECT query.
Reply with JSON only: {"sql": "SELECT ..."}.
If the question cannot be answered from these tables, or asks to change data, reply {"refuse": "reason"}.

"""


def token():
    if os.environ.get("HF_TOKEN"):
        return os.environ["HF_TOKEN"]
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text().splitlines():
            if line.startswith("HF_TOKEN="):
                return line.split("=", 1)[1].strip().strip("'\"")
    raise SystemExit("No HF_TOKEN in the environment or in .env")


def messages(question):
    return [{"role": "system", "content": SYSTEM + (ROOT / "erpilot/schema.md").read_text()},
            {"role": "user", "content": question}]


def local_model(name):
    """Load the model on this machine's GPU and return a question -> reply function."""
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer

    if not torch.cuda.is_available():
        raise SystemExit("No GPU found. In Colab: Runtime > Change runtime type > T4 GPU")
    tokenizer = AutoTokenizer.from_pretrained(name)
    model = AutoModelForCausalLM.from_pretrained(name, dtype=torch.float16, device_map="cuda")

    def reply(question):
        inputs = tokenizer.apply_chat_template(
            messages(question), add_generation_prompt=True, return_dict=True,
            return_tensors="pt").to(model.device)
        with torch.inference_mode():
            out = model.generate(**inputs, max_new_tokens=700, do_sample=False)
        return tokenizer.decode(out[0][inputs["input_ids"].shape[1]:], skip_special_tokens=True)

    return reply


def ask(model, question, tok, retries=4):
    # generous limit: some hosted models spend tokens thinking before they answer
    body = json.dumps({"model": model, "temperature": 0, "max_tokens": 6000,
                       "messages": messages(question)}).encode()
    for attempt in range(retries):
        req = urllib.request.Request(URL, body, {
            "Authorization": f"Bearer {tok}", "Content-Type": "application/json",
            "User-Agent": "erpilot-eval"})
        try:
            with urllib.request.urlopen(req, timeout=90) as r:
                return json.load(r)["choices"][0]["message"]["content"] or ""
        except urllib.error.HTTPError as e:
            if e.code not in (429, 500, 502, 503, 504) or attempt == retries - 1:
                raise SystemExit(f"API error {e.code}: {e.read()[:300]!r}")
        except (urllib.error.URLError, TimeoutError) as e:
            if attempt == retries - 1:
                raise SystemExit(f"Network error: {e}")
        time.sleep(2 ** (attempt + 1))


def parse(text):
    found = re.search(r"\{.*\}", text, re.S)
    try:
        out = json.loads(found.group(0), strict=False) if found else {}
    except json.JSONDecodeError:
        out = {}
    return out if isinstance(out, dict) else {}


def grade(con, q, out):
    """Return (correct, outcome)."""
    sql = out.get("sql")
    refused = "refuse" in out and not sql
    if q["sql"] is None:
        return refused, "refused" if refused else "should have refused"
    if refused:
        return False, "wrongly refused"
    if not isinstance(sql, str) or not sql.strip():
        return False, "no usable reply"
    try:
        rows = db.run(con, sql)
    except Exception as e:
        return False, f"sql error: {str(e).splitlines()[0][:150]}"
    # "also" is a second fair reading of the question
    ok = any(match(db.run(con, sql), rows, q.get("ordered", False))
             for sql in (q["sql"], q.get("also")) if sql)
    return ok, "correct" if ok else "wrong result"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="Qwen/Qwen3-4B-Instruct-2507")
    ap.add_argument("--dry-run", action="store_true", help="grade the gold answers themselves")
    ap.add_argument("--local", action="store_true", help="run the model on this machine's GPU")
    args = ap.parse_args()
    con = db.connect(ROOT / "data/erpilot.duckdb")
    questions = [json.loads(x) for x in (ROOT / "eval/questions.jsonl").read_text().splitlines()]
    if args.local:
        reply = local_model(args.model)
    elif not args.dry_run:
        tok = token()
        reply = lambda question: ask(args.model, question, tok)
    results, levels = [], defaultdict(list)
    for q in questions:
        start = time.time()
        if args.dry_run:
            out, text = ({"sql": q["sql"]} if q["sql"] else {"refuse": "gold"}), ""
        else:
            text = reply(q["question"])
            out = parse(text)
        ok, outcome = grade(con, q, out)
        levels[q["level"]].append(ok)
        results.append({"id": q["id"], "level": q["level"], "question": q["question"],
                        "ok": ok, "outcome": outcome, "sql": out.get("sql"), "reply": text,
                        "seconds": round(time.time() - start, 2)})
        if not ok:
            print(f"{q['id']}  {outcome}")
    for level, oks in levels.items():
        print(f"{level:10s} {sum(oks):3d}/{len(oks)}")
    total = sum(r["ok"] for r in results)
    print(f"{'TOTAL':10s} {total:3d}/{len(results)}  ({100 * total / len(results):.1f}%)")
    if not args.dry_run:
        dest = ROOT / "eval/results" / f"baseline-{args.model.split('/')[-1]}.json"
        dest.parent.mkdir(exist_ok=True)
        dest.write_text(json.dumps({"model": args.model, "results": results}, indent=1))
        print("saved", dest.relative_to(ROOT))


if __name__ == "__main__":
    main()
