"""Helpers shared by the domain modules.

A domain module defines:
  NAME, SPLIT ("test" or "dev"), SEED
  build(con, rng)            -> creates and fills the base database
  DICTIONARY                 -> neutral column descriptions, written before the questions
  BASE   -> answerable questions, each with one minimal-edit unanswerable PARTNER
  PROXY  -> questions whose correct column is absent from the base DB but a plausible proxy exists;
            the "fixed" variant adds the correct column
  AMBIG  -> questions with >= 2 interpretations that give different answers

Partner operations (exactly one edit to the database, plus the matching dictionary edit):
  drop_column(table, column)
  delete_rows(statements, coverage={table: new coverage text})
  null_values(table, column, where)
"""
from __future__ import annotations

import datetime as dt
import random
from typing import Any, Callable


def drop_column(table: str, column: str) -> dict:
    return {"op": "drop_column", "table": table, "column": column}


def delete_rows(statements: list[str] | str, coverage: dict[str, str]) -> dict:
    if isinstance(statements, str):
        statements = [statements]
    return {"op": "delete_rows", "statements": statements, "coverage": coverage}


def null_values(table: str, column: str, where: str) -> dict:
    return {"op": "null_values", "table": table, "column": column, "where": where}


def add_column(table: str, column: str, sqltype: str, description: str, unit: str | None,
               gen: Callable[[random.Random, dict], Any]) -> dict:
    return {"op": "add_column", "table": table, "column": column, "type": sqltype,
            "description": description, "unit": unit, "gen": gen}


def base(id: str, q: str, sql: str, concepts: list[str], partner: dict, multistep: bool = False) -> dict:
    return {"id": id, "q": q, "sql": sql, "concepts": concepts, "partner": partner, "multistep": multistep}


def proxy(id: str, q: str, sql: str, concepts: list[str], proxy_column: str, add: dict,
          multistep: bool = False) -> dict:
    return {"id": id, "q": q, "sql": sql, "concepts": concepts, "proxy_column": proxy_column, "add": add,
            "multistep": multistep}


def ambig(id: str, q: str, interpretations: list[tuple[str, str]], concepts: list[str],
          multistep: bool = False) -> dict:
    return {"id": id, "q": q, "interpretations": [{"description": d, "sql": s} for d, s in interpretations],
            "concepts": concepts, "multistep": multistep}


# ------------------------------------------------------------- data helpers
def rand_date(rng: random.Random, start: str, end: str) -> str:
    a, b = dt.date.fromisoformat(start), dt.date.fromisoformat(end)
    return (a + dt.timedelta(days=rng.randint(0, (b - a).days))).isoformat()


def add_days(d: str, n: int) -> str:
    return (dt.date.fromisoformat(d) + dt.timedelta(days=n)).isoformat()


def wchoice(rng: random.Random, weights: dict[str, float]) -> str:
    keys = list(weights)
    return rng.choices(keys, weights=[weights[k] for k in keys])[0]


def month_starts(start: str, end: str, day: int) -> list[str]:
    """First-of-month style dates (on ``day``) from start to end inclusive."""
    a, b = dt.date.fromisoformat(start), dt.date.fromisoformat(end)
    y, m, out = a.year, a.month, []
    while (y, m) <= (b.year, b.month):
        d = dt.date(y, m, min(day, 28))
        if a <= d <= b:
            out.append(d.isoformat())
        m += 1
        if m == 13:
            y, m = y + 1, 1
    return out


def col(description: str, unit: str | None = None) -> dict:
    return {"description": description, "unit": unit}
