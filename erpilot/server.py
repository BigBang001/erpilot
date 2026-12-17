"""ERPilot MCP server: read-only questions over an ERP database.

    python -m erpilot.server                      # ERPilot: schema, rules, safe SQL
    python -m erpilot.server --tools basic        # typical ERP connector: list and filter
    python -m erpilot.server --tools basic+rules  # the same, plus the schema and rules

The last two exist for the benchmark. The third shows how much of any gain
comes from the written rules and how much from the query tool.
"""

import argparse
import re
import threading
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from pydantic import Field

from erpilot import db

ROOT = Path(__file__).resolve().parent.parent
READ_ONLY = {"readOnlyHint": True, "openWorldHint": False}
MAX_RETURNED = 200
OPS = {"=", "!=", ">", "<", ">=", "<=", "in", "not in", "like", "is null", "is not null"}


def plain(v):
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    return v


def warnings_for(sql):
    """Remind the agent of rules that wrong-but-plausible queries usually break."""
    s = sql.lower()
    uses = lambda word: re.search(rf"\b{word}\b", s) is not None
    out = []
    if uses("receipt") and not uses("docstatus"):
        out.append("receipt is not filtered by docstatus: drafts and cancelled receipts are included.")
    if uses("booking") and not uses("status") and not uses("docstatus"):
        out.append("booking is not filtered by status: cancelled bookings are included.")
    if re.search(r"\b(sum|avg)\s*\(", s) and re.search(
            r"\b(amount|grand_total|advance_paid|outstanding|payment_amount|paid_amount)\b", s) \
            and not re.search(r"\b(rate_to_usd|currency|(?:from_|to_)?branch|country)\b", s):
        out.append("amounts are aggregated with no currency conversion, currency or branch: "
                   "different currencies may be added together.")
    return out


def build(tools="erpilot", path=ROOT / "data/erpilot.duckdb"):
    con, lock = db.connect(path), threading.Lock()
    with lock:
        catalog = {}
        for table, column, kind in con.execute(
                "SELECT table_name, column_name, data_type FROM duckdb_columns() "
                "WHERE NOT internal ORDER BY table_name, column_index").fetchall():
            catalog.setdefault(table, {})[column] = kind
    mcp = FastMCP("erpilot")

    if tools in ("erpilot", "basic+rules"):
        @mcp.tool(annotations=READ_ONLY)
        def get_schema() -> str:
            """Get every table, column, link and business rule of the ERP database.

            Call this first. It defines terms such as overdue and money received,
            and says which records do not count."""
            return (ROOT / "erpilot/schema.md").read_text()

    if tools == "erpilot":
        @mcp.tool(annotations=READ_ONLY)
        def run_query(sql: Annotated[str, Field(description="One DuckDB SELECT statement")]) -> dict:
            """Run one read-only SELECT. Joins, grouping, subqueries and CTEs all work.

            Returns columns, rows and row_count. Read `warnings` when present: they
            flag a business rule the query may have missed. At most 200 rows are
            returned, so aggregate in SQL and never add up rows yourself."""
            with lock:
                try:
                    rows = db.run(con, sql)
                    columns = [d[0] for d in con.description]
                except Exception as e:
                    raise ToolError(f"Query failed: {str(e)[:500]}") from None
            out = {"columns": columns, "row_count": len(rows),
                   "rows": [[plain(v) for v in r] for r in rows[:MAX_RETURNED]]}
            if len(rows) > MAX_RETURNED:
                out["truncated"] = f"Only the first {MAX_RETURNED} rows are shown."
            if notes := warnings_for(sql):
                out["warnings"] = notes
            return out
        return mcp

    def known(table):
        if table not in catalog:
            raise ToolError(f"Unknown table {table!r}. Tables: {', '.join(catalog)}")
        return catalog[table]

    def column(table, name):
        if name not in known(table):
            raise ToolError(f"Unknown field {name!r} on {table}. Fields: {', '.join(catalog[table])}")
        return f'"{name}"'

    def field(table, text):
        agg = re.fullmatch(r"(count|sum|avg|min|max)\((\*|\w+)\)", text.strip().lower())
        if not agg:
            return column(table, text.strip())
        if agg[2] == "*" and agg[1] != "count":
            raise ToolError("Only count accepts *")
        return f"{agg[1]}({'*' if agg[2] == '*' else column(table, agg[2])})"

    @mcp.tool(annotations=READ_ONLY)
    def list_tables() -> list[str]:
        """List the record types in the ERP."""
        return list(catalog)

    @mcp.tool(annotations=READ_ONLY)
    def describe_table(table: str) -> dict:
        """Get the fields of one record type, with the allowed values of short text fields."""
        out = {}
        for name, kind in known(table).items():
            out[name] = {"type": kind}
            if kind == "VARCHAR":
                with lock:
                    values = con.execute(
                        f'SELECT DISTINCT "{name}" FROM "{table}" WHERE "{name}" IS NOT NULL LIMIT 11').fetchall()
                if len(values) <= 10:
                    out[name]["values"] = sorted(v[0] for v in values)
        return out

    @mcp.tool(annotations=READ_ONLY)
    def list_records(
        table: str,
        fields: Annotated[list[str], Field(description="Field names, or one-row totals such as count(*) or sum(amount)")],
        filters: Annotated[list[list] | None, Field(
            description='All must hold. Each is [field, operator, value], e.g. ["status", "=", "Open"]. '
                        "Operators: " + ", ".join(sorted(OPS)))] = None,
        order_by: Annotated[str | None, Field(description="Field to sort by")] = None,
        direction: Literal["asc", "desc"] = "asc",
        limit: Annotated[int, Field(ge=1, le=500)] = 20,
        start: Annotated[int, Field(ge=0)] = 0,
    ) -> dict:
        """List records of one type with filters, sorting and paging. No joins and no grouping."""
        if not fields:
            raise ToolError("Give at least one field")
        picked = [field(table, f) for f in fields]
        totals = ["(" in p for p in picked]
        if any(totals) and not all(totals):
            raise ToolError("Totals cannot be mixed with plain fields; grouping is not supported")
        where, values = [], []
        for item in filters or []:
            if len(item) < 2 or str(item[1]).lower() not in OPS:
                raise ToolError(f"Bad filter {item!r}. Use [field, operator, value]")
            name, op = column(table, str(item[0])), str(item[1]).lower()
            if op.startswith("is "):
                where.append(f"{name} {op}")
                continue
            if len(item) != 3:
                raise ToolError(f"Filter {item!r} needs a value")
            if op in ("in", "not in"):
                if not isinstance(item[2], list) or not item[2]:
                    raise ToolError(f"Filter {item!r} needs a list of values")
                where.append(f"{name} {op} ({','.join('?' * len(item[2]))})")
                values += item[2]
            else:
                where.append(f"{name} {op} ?")
                values.append(item[2])
        tail = f' FROM "{table}"' + (f" WHERE {' AND '.join(where)}" if where else "")
        order = f" ORDER BY {column(table, order_by)} {direction}" if order_by and not any(totals) else ""
        with lock:
            try:
                total = con.execute("SELECT count(*)" + tail, values).fetchone()[0]
                rows = con.execute(f"SELECT {', '.join(picked)}{tail}{order} LIMIT {limit} OFFSET {start}",
                                   values).fetchall()
            except Exception as e:
                raise ToolError(f"Could not list {table}: {str(e)[:300]}") from None
        return {"matching_records": total, "has_more": not any(totals) and start + len(rows) < total,
                "records": [dict(zip(fields, map(plain, r))) for r in rows]}

    return mcp


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--tools", choices=["erpilot", "basic", "basic+rules"], default="erpilot")
    build(ap.parse_args().tools).run(show_banner=False)
