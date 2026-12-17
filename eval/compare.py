"""Score every saved run with the current rules and print the tables. Calls no model.

    python -m eval.compare

Answers listed in eval/results/hand_checked.json (right values plus an extra header,
total or label row) are counted correct; pass --strict to ignore that list.
"""

import argparse
import json
from collections import defaultdict
from pathlib import Path

from erpilot import db
from eval import run_agent, run_baseline

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "eval/results"
LEVELS = ["easy", "medium", "hard", "guardrail", "answerable", "not in data"]


def load_questions():
    out = {}
    for name in ("questions.jsonl", "questions_published.jsonl"):
        for q in map(json.loads, (ROOT / "eval" / name).read_text().splitlines()):
            out[q["id"]] = q
    return out


def setup_of(path):
    # agent-<tools>-<model>[-runN].jsonl
    stem = path.stem.removeprefix("agent-")
    stem = stem.rsplit("-run", 1)[0] if "-run" in stem else stem
    return stem


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--strict", action="store_true", help="ignore hand_checked.json")
    args = ap.parse_args()
    con = db.connect(ROOT / "data/erpilot.duckdb")
    questions = load_questions()
    hand = set()
    if not args.strict and (RESULTS / "hand_checked.json").exists():
        hand = {(c["file"], c["id"]) for c in json.loads((RESULTS / "hand_checked.json").read_text())["credited"]}

    # Every agent run, grouped by setup and model; all runs of a setup are pooled.
    pooled = defaultdict(list)
    for path in sorted(RESULTS.rglob("agent-*.jsonl")):
        rel = str(path.relative_to(RESULTS))
        for r in map(json.loads, path.read_text().splitlines()):
            ok = run_agent.grade(con, questions[r["id"]], {"structured_output": r["answer"]})[0]
            pooled[setup_of(path)].append((r, ok or (rel, r["id"]) in hand))

    print(f"{'agent setup':28s}{'correct':>14s}" + "".join(f"{x:>13s}" for x in LEVELS)
          + f"{'avg time':>10s}{'cost':>9s}")
    for setup, rows in sorted(pooled.items(), key=lambda kv: -sum(ok for _, ok in kv[1]) / len(kv[1])):
        right = sum(ok for _, ok in rows)
        cells = ""
        for level in LEVELS:
            got = [ok for r, ok in rows if questions[r["id"]]["level"] == level]
            cells += f"{f'{sum(got)}/{len(got)}' if got else '-':>13s}"
        secs = sum(r["seconds"] for r, _ in rows) / len(rows)
        cost = sum(r.get("cost_usd") or 0 for r, _ in rows)
        print(f"{setup:28s}{f'{right}/{len(rows)} ({100 * right / len(rows):.0f}%)':>14s}{cells}"
              f"{secs:>9.1f}s{f'${cost:.2f}':>9s}")

    baselines = sorted(RESULTS.glob("baseline-*.json"))
    if baselines:
        print("\none-shot baselines (no tools)")
    for path in baselines:
        runs = json.loads(path.read_text())["results"]
        ok = [run_baseline.grade(con, questions[r["id"]], run_baseline.parse(r["reply"]))[0] for r in runs]
        print(f"{path.stem:44s}{sum(ok)}/{len(ok)}")


if __name__ == "__main__":
    main()
