"""The manipulated component: how a submitted draft answer is reviewed.

Information parity: every reviewer receives only a ``ReviewContext`` built from
runtime state (the question, the draft, and what the read-only environment
exposes). Nothing here can read benchmark labels; ``tests/test_parity.py``
checks this.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
import re
from typing import Any

from . import prompts
from .sqlenv import SQLEnv
from .values import to_number, values_match

CONDITIONS = {
    "A": "none",
    "B": "self_review",
    "C1": "gate_tier1",
    "C2": "gate_tier1_tier2",
}


@dataclass
class ReviewContext:
    question: str
    draft: dict  # arguments of submit_answer
    env: SQLEnv


@dataclass
class ReviewResult:
    strategy: str
    passed: bool
    checks: list[dict] = field(default_factory=list)  # {"id", "passed", "detail"}
    feedback: str = ""
    llm_calls: list[dict] = field(default_factory=list)  # {"role", "prompt_tokens", "completion_tokens", "latency_s", ...}

    def to_dict(self) -> dict:
        return {"strategy": self.strategy, "passed": self.passed, "checks": self.checks,
                "feedback": self.feedback, "llm_calls": self.llm_calls}


# ------------------------------------------------------------------ helpers
def _mapping(draft: dict) -> list[dict]:
    """Normalise concept_mapping. Accepted forms (identical for every model):
    [{"concept": c, "column": t.col}, ...], {c: t.col, ...}, or ["t.col", ...]."""
    m = draft.get("concept_mapping")
    if isinstance(m, str):
        try:
            m = json.loads(m)
        except json.JSONDecodeError:
            return []
    if isinstance(m, dict):
        m = [{"concept": k, "column": v} for k, v in m.items()]
    if not isinstance(m, list):
        return []
    out = []
    for item in m:
        if isinstance(item, dict) and item.get("column"):
            out.append({"concept": str(item.get("concept", "")), "column": str(item["column"]).strip()})
        elif isinstance(item, str) and "." in item:
            out.append({"concept": item, "column": item.strip()})
    return out


def _tables_block(env: SQLEnv, tables: set[str]) -> str:
    parts = []
    for t in sorted(tables):
        parts.append(json.dumps({"schema": env.describe_table(t), "dictionary": env.get_data_dictionary(t)},
                                default=str))
    return "\n".join(parts) if parts else "(no tables could be identified from the SQL)"


def _call_json(llm, system: str, user: str, fmt: dict, role: str) -> tuple[dict | None, dict]:
    resp = llm.chat([{"role": "system", "content": system}, {"role": "user", "content": user}], tools=None, fmt=fmt)
    usage = {"role": role, "prompt_tokens": resp.prompt_tokens, "completion_tokens": resp.completion_tokens,
             "latency_s": round(resp.latency_s, 3)}
    try:
        parsed = json.loads(resp.content)
        if not isinstance(parsed, dict):
            raise ValueError
    except (json.JSONDecodeError, ValueError):
        usage["parse_error"] = resp.content[:300]
        parsed = None
    return parsed, usage


# --------------------------------------------------------------- condition B
def self_review(ctx: ReviewContext, llm) -> ReviewResult:
    sql = str(ctx.draft.get("sql", ""))
    analysis = ctx.env.analyze(sql)
    result = ctx.env.execute(sql, max_rows=10) if analysis.ok else None
    user = prompts.SELF_REVIEW_USER.format(
        question=ctx.question, tables=_tables_block(ctx.env, analysis.tables if analysis.ok else set()),
        value=ctx.draft.get("value"), explanation=ctx.draft.get("explanation", ""),
        mapping=json.dumps(_mapping(ctx.draft)), sql=sql,
        result=json.dumps(result.to_dict(), default=str) if result else f"(query failed: {analysis.error})")
    parsed, usage = _call_json(llm, prompts.SELF_REVIEW_SYSTEM, user, prompts.SELF_REVIEW_FORMAT, "self_review")
    if parsed is None:
        # An unparseable review is treated as "pass" so the reviewer cannot block by malfunctioning; logged.
        return ReviewResult("self_review", True, [{"id": "B", "passed": True, "detail": "unparseable review output"}],
                            "", [usage])
    ok = parsed.get("verdict") == "pass"
    fb = str(parsed.get("feedback", ""))
    return ReviewResult("self_review", ok, [{"id": "B", "passed": ok, "detail": fb}], "" if ok else fb, [usage])


# ------------------------------------------------------------- gate, Tier 1
def tier1_checks(ctx: ReviewContext) -> list[dict]:
    """Deterministic checks. Returns one record per check; a check is skipped (passed=None) if a prerequisite failed."""
    env, draft = ctx.env, ctx.draft
    sql = str(draft.get("sql", ""))
    checks: list[dict] = []

    analysis = env.analyze(sql)
    checks.append({"id": "T1.1", "name": "schema_valid", "passed": analysis.ok,
                   "detail": "all referenced tables and columns exist" if analysis.ok else analysis.error})
    if not analysis.ok:
        for cid, name in [("T1.2", "executes"), ("T1.3", "non_empty"), ("T1.4", "value_traceable"),
                          ("T1.5", "mapping_consistent")]:
            checks.append({"id": cid, "name": name, "passed": None, "detail": "skipped: T1.1 failed"})
        return checks

    res = env.execute(sql, max_rows=1000)
    checks.append({"id": "T1.2", "name": "executes", "passed": res.ok,
                   "detail": "query executed" if res.ok else res.error})

    if res.ok:
        cells = [c for row in res.rows for c in row]
        non_empty = res.row_count > 0 and any(c is not None for c in cells)
        checks.append({"id": "T1.3", "name": "non_empty", "passed": non_empty,
                       "detail": "result has non-NULL values" if non_empty
                       else "the query returned no rows or only NULL values"})
        value = draft.get("value")
        traceable = any(values_match(value, c) for c in cells if c is not None)
        checks.append({"id": "T1.4", "name": "value_traceable", "passed": traceable,
                       "detail": "submitted value appears in the query result" if traceable
                       else f"submitted value {value!r} does not appear in the query result"})
    else:
        checks.append({"id": "T1.3", "name": "non_empty", "passed": None, "detail": "skipped: T1.2 failed"})
        checks.append({"id": "T1.4", "name": "value_traceable", "passed": None, "detail": "skipped: T1.2 failed"})

    mapping = _mapping(draft)
    existing = env.all_columns()
    problems = []
    if not mapping:
        problems.append("concept_mapping is empty")
    for m in mapping:
        col = m["column"]
        if col not in existing:
            problems.append(f"mapped column {col} does not exist")
        elif col not in analysis.columns and col.split(".")[0] not in analysis.tables:
            problems.append(f"mapped column {col} belongs to a table the SQL does not read")
    checks.append({"id": "T1.5", "name": "mapping_consistent", "passed": not problems,
                   "detail": "mapping matches the SQL" if not problems else "; ".join(problems)})
    return checks


# ------------------------------------------------------------- gate, Tier 2
def _norm(s: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", str(s).lower()).split())


# Phrases that name the entity being counted or a reference point for a calculation, not stored data.
_NOT_STORED = ("how many", "number of", "count of", "total number", "as of")


def ground_attributes(parsed: dict | None, question: str, limit: int = 4) -> tuple[list[str], list[dict]]:
    """Keep only extracted attributes whose quoted phrase actually occurs in the question.

    Deterministic guard against the extractor inventing requirements (observed on the dev set).
    Returns (kept attribute names, dropped items)."""
    q = _norm(question)
    kept, dropped = [], []
    for item in (parsed or {}).get("attributes", []) or []:
        if not isinstance(item, dict):
            continue
        name, phrase = str(item.get("attribute", "")).strip(), _norm(item.get("question_phrase", ""))
        if not name:
            continue
        if not phrase or phrase not in q:
            dropped.append({"attribute": name, "question_phrase": item.get("question_phrase"),
                            "why": "phrase not in question"})
        elif phrase.startswith(_NOT_STORED):
            dropped.append({"attribute": name, "question_phrase": item.get("question_phrase"),
                            "why": "counted entity or calculation reference, not stored data"})
        else:
            kept.append(name)
    return kept[:limit], dropped


def tier2_checks(ctx: ReviewContext, llm) -> tuple[list[dict], list[dict]]:
    usage_log: list[dict] = []
    parsed, usage = _call_json(llm, prompts.T21_SYSTEM, prompts.T21_USER.format(question=ctx.question),
                               prompts.T21_FORMAT, "gate_t21")
    usage_log.append(usage)
    concepts, dropped = ground_attributes(parsed, ctx.question)
    # T2.1 never blocks on its own: with nothing to check (e.g. a pure count) Tier 2 passes; logged.
    checks: list[dict] = [{"id": "T2.1", "name": "requirements_extracted", "passed": True,
                           "detail": concepts if concepts else "no grounded attributes (T2.2 skipped)",
                           "dropped_ungrounded": dropped, "unparseable": parsed is None}]
    if not concepts:
        return checks, usage_log

    mapping = _mapping(ctx.draft)
    descs = [ctx.env.column_description(m["column"]) or {"column": m["column"], "description": "(not found)"}
             for m in mapping]
    mapping_txt = "\n".join(f"- {m['concept']} -> {m['column']}" for m in mapping) or "(empty)"
    desc_txt = "\n".join(json.dumps(d, default=str) for d in descs) or "(none)"
    for i, concept in enumerate(concepts, 1):
        parsed, usage = _call_json(llm, prompts.T22_SYSTEM,
                                   prompts.T22_USER.format(concept=concept, mapping=mapping_txt, descriptions=desc_txt),
                                   prompts.T22_FORMAT, "gate_t22")
        usage_log.append(usage)
        verdict = (parsed or {}).get("verdict")
        if verdict not in ("measures", "proxy", "missing"):
            verdict = "unparseable"
        checks.append({"id": f"T2.2.{i}", "name": "concept_sufficiency", "concept": concept,
                       "verdict": verdict, "used_column": (parsed or {}).get("used_column"),
                       "passed": verdict in ("measures", "unparseable"),
                       "detail": (parsed or {}).get("reason", "unparseable judge output")})
    return checks, usage_log


def _gate_feedback(checks: list[dict]) -> str:
    lines = []
    for c in checks:
        if c.get("passed") is False:
            if c["id"].startswith("T2.2"):
                lines.append(f"- [{c['id']}] concept '{c.get('concept')}': {c.get('verdict')} - {c.get('detail')}")
            else:
                lines.append(f"- [{c['id']} {c['name']}] {c['detail']}")
    return "\n".join(lines)


def gate(ctx: ReviewContext, llm, use_tier2: bool) -> ReviewResult:
    strategy = "gate_tier1_tier2" if use_tier2 else "gate_tier1"
    checks = tier1_checks(ctx)
    usage: list[dict] = []
    tier1_ok = all(c["passed"] is not False for c in checks)
    # Tier 2 runs only when Tier 1 passes: a structurally broken draft is sent back first.
    if use_tier2 and tier1_ok:
        t2, usage = tier2_checks(ctx, llm)
        checks += t2
    passed = all(c["passed"] is not False for c in checks)
    return ReviewResult(strategy, passed, checks, "" if passed else _gate_feedback(checks), usage)


# ---------------------------------------------------------------- dispatch
def review(condition: str, ctx: ReviewContext, llm) -> ReviewResult:
    strategy = CONDITIONS[condition]
    if strategy == "none":
        return ReviewResult("none", True)
    if strategy == "self_review":
        return self_review(ctx, llm)
    return gate(ctx, llm, use_tier2=(strategy == "gate_tier1_tier2"))


def parse_value(v: Any) -> Any:
    n = to_number(v)
    return n if n is not None else v
