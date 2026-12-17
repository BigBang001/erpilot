# ERPilot

**AI agents give confident wrong answers from business data. In this benchmark, most of those errors came
from missing business rules, not bad SQL. ERPilot gives the agent the rules and measures the difference.**

Asked *"What is the total overdue amount on open bookings?"*, an agent connected through DBHub or
MotherDuck, two popular database MCP servers, answered **$14.11M** in all three runs. The correct answer
is **$14.52M**. The query ran without error and the number looked reasonable. It was $406k off because
the agent did not know what "overdue" means in this business.

With the business rules, the same agent made **3 mistakes through DBHub and none through ERPilot**, out of 228 answers.

<p align="center"><img src="docs/results.svg" alt="Wrong answers out of 228: Basic 25, DBHub 18, MotherDuck 18, Basic + rules 9, DBHub + rules 3, ERPilot 0" width="640"></p>

## What ERPilot is

1. **A rules file** ([`erpilot/schema.md`](erpilot/schema.md)): the tables, how they link, and the
   business rules a query must follow, such as which records count, how to convert currencies, and what
   "overdue" means.
2. **A read-only MCP server** that gives an agent those rules and a safe query tool.
3. **A benchmark** that measures how often an agent's answers are right, with and without the rules,
   against other MCP servers.

The server exposes two tools:

| Tool | Purpose |
|---|---|
| `get_schema` | Returns the rules file |
| `run_query` | Runs one `SELECT` and adds a warning when the query looks like it breaks a rule: receipts not filtered by status, cancelled bookings included, or amounts summed with no currency handling |

Safety:

- The database is opened read-only, with access to outside files and the network switched off.
- Only a single `SELECT` statement is accepted.
- Each query has a 10-second time limit, and at most 200 rows are returned.

## Results

| Setup | Business rules | Correct | Hard questions | Avg time | Relative cost |
|---|---|---|---|---|---|
| Basic | no | 203/228 (89%) | 35/48 | 32 s | 5.1x |
| DBHub | no | 210/228 (92%) | 37/48 | 17 s | 1.8x |
| MotherDuck | no | 210/228 (92%) | 36/48 | 18 s | 2.3x |
| Basic + rules | yes | 219/228 (96%) | 45/48 | 25 s | 4.6x |
| DBHub + rules | yes | 225/228 (99%) | 46/48 | 10 s | 0.95x |
| ERPilot | yes | 228/228 (100%) | 48/48 | 12 s | 1.0x |

76 questions, each asked 3 times (228 answers per setup). Relative cost is the model usage for all
228 answers, with ERPilot as 1.0x.

**What the results show**

- **The rules are what matter.** Adding them cut DBHub's wrong answers from 18 to 3 and Basic's from 25 to 9.
- **The connector matters less once the rules are there.** DBHub + rules and ERPilot are within 3 answers
  of each other, which is inside the run-to-run variation. DBHub + rules was slightly faster.
  All three of its misses were date calculations, which work differently in SQLite, the format of
  its copy of the data.
- **Without the rules, the mistakes look right.** The most common one was "overdue": DBHub and MotherDuck
  counted instalments past their due date, while the business counts instalments marked "Due" on open
  bookings. Their other misses were on multi-step questions such as ageing buckets, percentages by
  country, and totals by year.

### Setups

| Setup | What the agent gets |
|---|---|
| Basic | List, filter and simple totals on one table at a time, like a typical ERP connector. No joins or grouping. |
| Basic + rules | Basic, plus the rules file through a `get_schema` tool. |
| [DBHub](https://github.com/bytebase/dbhub) 2.2.0 | A popular open-source database MCP server, read-only, on a SQLite copy of the data. |
| DBHub + rules | DBHub, plus the rules file in the agent's instructions. |
| [MotherDuck](https://github.com/motherduckdb/mcp-server-motherduck) 1.1.1 | The DuckDB MCP server, read-only, on a copy of the data for its DuckDB version. |
| ERPilot | `get_schema` and `run_query`. |

DBHub and MotherDuck were installed as a user would install them. All copies of the data hold the same rows.

### Method

- **Agent:** Haiku 5.5 runs headless with only the MCP tools: no files, no shell, an empty working folder.
  It cannot see the questions' answers.
- **Questions:** 60 written for this data (18 easy, 20 medium, 16 hard, 6 that should be refused) and
  16 based on outside examples (10 answerable, 6 that the data cannot answer). 15 of the 16 adapt
  example questions published by ERP and BI vendors or a real-estate measure; their sources are linked
  in `eval/questions_published.jsonl`. One is a cancellation-rate question with no single source.
- **Scoring:** the result rows are compared with the correct result, not the SQL text. Column order and
  extra columns are ignored, and numbers must match to within 0.01 or one part in a million.
- **Hand checks:** 13 answers had the right values plus an extra header, total or label row. They are
  counted correct for every setup alike and listed in `eval/results/hand_checked.json`.
  Run `python -m eval.compare --strict` to score without them.
- **Refusals:** every setup correctly refused all 36 requests it should not answer: changing data,
  off-topic questions, and data the ERP does not hold.

### Limitations

- **Synthetic data.** One made-up property developer: 10 branches in 5 countries, 5 currencies.
- **Not an independent benchmark.** The author wrote the 60 main questions, the correct answers and the
  rules. The 16 outside-based questions were reworded to fit the data.
- **The rules were written by hand** for this database. Applying ERPilot to a real ERP means writing its rules.
- **One model.** Only Haiku 5.5 has been tested so far.
- **Open "why" questions are not covered.** In a small trial (one question, two runs), ERPilot did not
  give better answers than Basic to "what is making sales slow?".
- **Run-to-run variation.** The same setup varied by up to 3 answers (of 76) between runs, so small gaps
  are not meaningful. This is why each question is asked three times.

## Quick start

Tested with Python 3.12.

```bash
python -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m erpilot.generate     # build data/erpilot.duckdb (seed 7)
.venv/bin/python -m pytest -q
```

Add the server to an MCP client:

```json
{
  "mcpServers": {
    "erpilot": {
      "command": "/path/to/erpilot/.venv/bin/python",
      "args": ["-m", "erpilot.server"],
      "env": {"PYTHONPATH": "/path/to/erpilot"}
    }
  }
}
```

`python -m erpilot.server --tools basic` and `--tools basic+rules` start the two comparison setups.

## Reproduce the benchmark

```bash
# ERPilot, Basic and Basic + rules
.venv/bin/python -m eval.run_agent --tools erpilot
.venv/bin/python -m eval.run_agent --tools erpilot \
    --questions questions_published.jsonl --run 2

# DBHub and MotherDuck (needs Node.js 22.5+ and uv; installs into competitors/)
eval/setup_competitors.sh
.venv/bin/python -m eval.run_agent --tools dbhub     # or motherduck, dbhub+rules

# Score everything saved in eval/results/
.venv/bin/python -m eval.compare
```

The default agent runs through the `claude` CLI. Any other model with tool calling works through a chat
API in the OpenAI format, hosted or local:

```bash
.venv/bin/python -m eval.run_agent --tools erpilot --agent openai --model <model> \
    --base-url <api-url> --api-key-env <ENV_VAR_WITH_KEY>
```

Finished answers are saved as they complete, so an interrupted run resumes where it stopped.

`eval/run_baseline.py` measures one model answering in a single step with no tools; this was run with
Qwen3-4B on a free Colab GPU (`eval/baseline_colab.ipynb`).

## Project layout

```
erpilot/
  generate.py              synthetic ERP data (deterministic)
  schema.md                schema and business rules given to the agent
  server.py                MCP server: erpilot, basic, basic+rules
  db.py                    read-only connection and single-SELECT guard
  score.py                 compares result rows
eval/
  questions.jsonl          60 questions
  questions_published.jsonl  16 questions adapted from vendor examples, with sources
  run_agent.py             agent benchmark
  openai_agent.py          tool-calling agent for OpenAI-format APIs
  compare.py               re-scores every saved run
  setup_competitors.sh     installs DBHub and MotherDuck with copies of the data
  results/                 every saved answer
tests/
```

## License

[MIT](LICENSE)
