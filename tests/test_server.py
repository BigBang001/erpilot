import asyncio
import json
from pathlib import Path

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from erpilot.server import build

QUESTIONS = [json.loads(x) for x in
             (Path(__file__).parent.parent / "eval/questions.jsonl").read_text().splitlines()]


def call(tools, name, **args):
    async def go():
        async with Client(build(tools)) as c:
            return (await c.call_tool(name, args)).structured_content
    return asyncio.run(go())


def names(tools):
    async def go():
        async with Client(build(tools)) as c:
            return {t.name for t in await c.list_tools()}
    return asyncio.run(go())


def test_tool_sets():
    basic = {"list_tables", "describe_table", "list_records"}
    assert names("erpilot") == {"get_schema", "run_query"}
    assert names("basic") == basic
    assert names("basic+rules") == basic | {"get_schema"}


@pytest.mark.parametrize("sql", [
    "DELETE FROM booking", "DROP TABLE receipt", "SELECT 1; SELECT 2", "SELECT nope FROM booking",
    "SELECT * FROM read_text('/etc/hostname')", "COPY booking TO 'x.csv'", "ATTACH 'x.db'"])
def test_bad_sql_is_refused(sql):
    with pytest.raises(ToolError):
        call("erpilot", "run_query", sql=sql)


def test_warnings():
    assert len(call("erpilot", "run_query", sql="SELECT sum(amount) FROM receipt")["warnings"]) == 2
    for q in QUESTIONS:
        if q["sql"]:
            out = call("erpilot", "run_query", sql=q["sql"])
            assert "warnings" not in out, (q["id"], out["warnings"])


def test_list_records():
    out = call("basic", "list_records", table="booking", fields=["count(*)"],
               filters=[["status", "=", "Cancelled"]])
    assert out["records"] == [{"count(*)": 22}]
    page = call("basic", "list_records", table="unit", fields=["name"], limit=5)
    assert len(page["records"]) == 5 and page["has_more"]


@pytest.mark.parametrize("args", [
    {"table": "booking; DROP TABLE unit", "fields": ["name"]},
    {"table": "booking", "fields": ["name FROM unit --"]},
    {"table": "booking", "fields": ["name", "count(*)"]},
    {"table": "booking", "fields": ["name"], "filters": [["1=1 OR name", "=", "x"]]},
    {"table": "booking", "fields": ["name"], "order_by": "name; DROP"}])
def test_list_records_rejects_injection(args):
    with pytest.raises(ToolError):
        call("basic", "list_records", **args)
