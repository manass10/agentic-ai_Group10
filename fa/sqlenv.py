"""Read-only SQLite environment.

Read-only access is enforced three ways: the file is opened with SQLite's
``mode=ro`` URI, ``PRAGMA query_only`` is set, and an authorizer callback
denies every action other than SELECT, column reads, function calls and
recursive CTEs. The same authorizer records exactly which ``table.column``
pairs a query reads, which Tier 1 of the gate uses for its schema and
mapping checks.
"""
from __future__ import annotations

import json
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .values import jsonable

_ALLOWED = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_RECURSIVE}


@dataclass
class QueryAnalysis:
    ok: bool
    error: str | None = None
    tables: set[str] = field(default_factory=set)
    columns: set[str] = field(default_factory=set)  # "table.column"


@dataclass
class QueryResult:
    ok: bool
    columns: list[str] = field(default_factory=list)
    rows: list[list[Any]] = field(default_factory=list)
    row_count: int = 0
    truncated: bool = False
    error: str | None = None
    elapsed_s: float = 0.0

    def to_dict(self) -> dict:
        return {"ok": self.ok, "columns": self.columns, "rows": self.rows, "row_count": self.row_count,
                "truncated": self.truncated, "error": self.error}


class SQLEnv:
    def __init__(self, db_path: str | Path, dictionary_path: str | Path, timeout_s: float = 5.0):
        self.db_path = Path(db_path)
        self.timeout_s = timeout_s
        uri = f"file:{self.db_path.resolve()}?mode=ro"
        self.con = sqlite3.connect(uri, uri=True, check_same_thread=False)
        self.con.execute("PRAGMA query_only = ON")
        with open(dictionary_path) as f:
            self.dictionary = json.load(f)

    def close(self) -> None:
        self.con.close()

    # ---------------------------------------------------------------- schema
    def tables(self) -> list[str]:
        rows = self.con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()
        return [r[0] for r in rows]

    def has_table(self, table: str) -> bool:
        return table in self.tables()

    def columns_of(self, table: str) -> list[dict]:
        return [{"name": r[1], "type": r[2], "primary_key": bool(r[5])}
                for r in self.con.execute(f'PRAGMA table_info("{table}")').fetchall()]

    def all_columns(self) -> set[str]:
        return {f"{t}.{c['name']}" for t in self.tables() for c in self.columns_of(t)}

    def list_tables(self) -> dict:
        out = []
        for t in self.tables():
            n = self.con.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
            out.append({"table": t, "row_count": n})
        return {"tables": out}

    def describe_table(self, table: str) -> dict:
        if not self.has_table(table):
            return {"error": f"no such table: {table}", "available_tables": self.tables()}
        fks = [{"column": r[3], "references": f"{r[2]}.{r[4]}"}
               for r in self.con.execute(f'PRAGMA foreign_key_list("{table}")').fetchall()]
        cur = self.con.execute(f'SELECT * FROM "{table}" LIMIT 3')
        names = [d[0] for d in cur.description]
        sample = [dict(zip(names, map(jsonable, r))) for r in cur.fetchall()]
        return {"table": table, "columns": self.columns_of(table), "foreign_keys": fks, "sample_rows": sample}

    def get_data_dictionary(self, table: str) -> dict:
        entry = self.dictionary.get("tables", {}).get(table)
        if entry is None:
            return {"error": f"no data dictionary entry for table: {table}", "available_tables": self.tables()}
        return {"table": table, **entry}

    def column_description(self, qualified: str) -> dict | None:
        """Dictionary entry for 'table.column', plus the table's coverage note."""
        if "." not in qualified:
            return None
        t, c = qualified.split(".", 1)
        tentry = self.dictionary.get("tables", {}).get(t)
        if not tentry or c not in tentry.get("columns", {}):
            return None
        return {"column": qualified, **tentry["columns"][c], "table_coverage": tentry.get("coverage")}

    # --------------------------------------------------------------- queries
    @staticmethod
    def _authorizer(log: list):
        def auth(action, arg1, arg2, dbname, source):
            if action not in _ALLOWED:
                return sqlite3.SQLITE_DENY
            if action == sqlite3.SQLITE_READ and arg1:
                log.append((arg1, arg2 or ""))  # empty column = table read without a named column
            return sqlite3.SQLITE_OK
        return auth

    @staticmethod
    def _clean(sql: str) -> str:
        return (sql or "").strip().rstrip(";").strip()

    def analyze(self, sql: str) -> QueryAnalysis:
        """Compile (not run) the query; return the tables/columns it reads, or the compile error."""
        sql = self._clean(sql)
        if not sql:
            return QueryAnalysis(ok=False, error="empty query")
        log: list = []
        self.con.set_authorizer(self._authorizer(log))
        try:
            self.con.execute("EXPLAIN " + sql)
        except (sqlite3.Error, sqlite3.Warning) as e:
            msg = str(e)
            if "not authorized" in msg or "one statement" in msg:
                msg = "only a single read-only SELECT statement is allowed"
            return QueryAnalysis(ok=False, error=msg)
        finally:
            self.con.set_authorizer(None)
        real = set(self.tables())
        cols = {f"{t}.{c}" for t, c in log if t in real and c}
        return QueryAnalysis(ok=True, tables={t for t, _ in log if t in real}, columns=cols)

    def execute(self, sql: str, max_rows: int = 50) -> QueryResult:
        sql = self._clean(sql)
        analysis = self.analyze(sql)
        if not analysis.ok:
            return QueryResult(ok=False, error=analysis.error)
        deadline = time.monotonic() + self.timeout_s
        self.con.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 10_000)
        self.con.set_authorizer(self._authorizer([]))
        t0 = time.monotonic()
        try:
            cur = self.con.execute(sql)
            names = [d[0] for d in cur.description] if cur.description else []
            rows = cur.fetchmany(max_rows + 1)
            truncated = len(rows) > max_rows
            rows = rows[:max_rows]
            total = len(rows) + (1 + len(cur.fetchall()) if truncated else 0)
            return QueryResult(ok=True, columns=names, rows=[[jsonable(v) for v in r] for r in rows],
                               row_count=total, truncated=truncated, elapsed_s=time.monotonic() - t0)
        except sqlite3.OperationalError as e:
            msg = "query timed out" if "interrupted" in str(e) else str(e)
            return QueryResult(ok=False, error=msg, elapsed_s=time.monotonic() - t0)
        except sqlite3.Error as e:
            return QueryResult(ok=False, error=str(e), elapsed_s=time.monotonic() - t0)
        finally:
            self.con.set_progress_handler(None, 0)
            self.con.set_authorizer(None)
