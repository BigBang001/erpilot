"""Run untrusted, model-written SQL safely against the ERP database."""

import re
import threading

import duckdb

MAX_ROWS = 5000


class UnsafeSQL(ValueError):
    pass


def connect(path="data/erpilot.duckdb"):
    # read_only stops writes; external access off stops SQL reading local files
    return duckdb.connect(str(path), read_only=True, config={
        "enable_external_access": "false", "lock_configuration": "true"})


def check(con, sql):
    statements = con.extract_statements(sql)
    if len(statements) != 1:
        raise UnsafeSQL("exactly one statement is allowed")
    if statements[0].type != duckdb.StatementType.SELECT:
        raise UnsafeSQL("only SELECT is allowed")


def run(con, sql, timeout=10):
    sql = re.sub(r"^```(?:sql)?\s*|\s*```$", "", sql.strip())
    check(con, sql)
    timer = threading.Timer(timeout, con.interrupt)
    timer.start()
    try:
        return con.execute(sql).fetchmany(MAX_ROWS)
    finally:
        timer.cancel()
