"""Copy data/erpilot.duckdb into formats the comparison servers can open (same rows).

    competitors/erpilot.sqlite   for DBHub (SQLite; dates stored as YYYY-MM-DD text)
    competitors/export/          Parquet export, imported by MotherDuck's older DuckDB
"""

import shutil
import sqlite3
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "competitors"


def sqlite_type(duck_type):
    t = duck_type.upper()
    if "INT" in t or "BOOL" in t:
        return "INTEGER"
    if any(k in t for k in ("DECIMAL", "DOUBLE", "FLOAT", "REAL")):
        return "REAL"
    return "TEXT"


def main():
    OUT.mkdir(exist_ok=True)
    src = duckdb.connect(str(ROOT / "data/erpilot.duckdb"), read_only=True)
    shutil.rmtree(OUT / "export", ignore_errors=True)
    src.execute(f"EXPORT DATABASE '{OUT / 'export'}' (FORMAT parquet)")
    path = OUT / "erpilot.sqlite"
    if path.exists():
        path.chmod(0o644)
        path.unlink()
    lite = sqlite3.connect(path)
    tables = src.execute("SELECT table_name FROM information_schema.tables "
                         "WHERE table_schema = 'main' ORDER BY 1").fetchall()
    for (table,) in tables:
        cols = src.execute("SELECT column_name, data_type FROM information_schema.columns "
                           "WHERE table_name = ? ORDER BY ordinal_position", [table]).fetchall()
        kinds = [sqlite_type(t) for _, t in cols]
        lite.execute(f'CREATE TABLE "{table}" (' + ", ".join(
            f'"{c}" {k}' for (c, _), k in zip(cols, kinds)) + ")")
        rows = [tuple(None if v is None else str(v) if k == "TEXT" else float(v) if k == "REAL" else v
                      for v, k in zip(row, kinds))
                for row in src.execute(f'SELECT * FROM "{table}"').fetchall()]
        lite.executemany(f'INSERT INTO "{table}" VALUES ({",".join("?" * len(cols))})', rows)
    lite.commit()
    lite.close()


if __name__ == "__main__":
    main()
