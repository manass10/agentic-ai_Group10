"""Read-only environment, value matching, and the deterministic Tier 1 checks."""
import json

import conftest  # noqa: F401
from fa import prompts
from fa.config import DATA_DIR
from fa.llm import LLMResponse, StubClient
from fa.review import ReviewContext, gate, review, tier1_checks
from fa.sqlenv import SQLEnv
from fa.tools import run_env_tool
from fa.values import values_match


def _task(task_id, split="test"):
    for line in open(DATA_DIR / "tasks" / f"{split}.jsonl"):
        t = json.loads(line)
        if t["task_id"] == task_id:
            return t
    raise KeyError(task_id)


def _env(task_id):
    t = _task(task_id)
    return SQLEnv(DATA_DIR / t["db"], DATA_DIR / t["dictionary"])


# ------------------------------------------------------------------ environment
def test_read_only_is_enforced():
    env = _env("subscriptions.b01")
    for bad in ["DELETE FROM invoices", "INSERT INTO plans VALUES (9,'x',1)", "DROP TABLE plans",
                "SELECT 1; DELETE FROM plans", "PRAGMA writable_schema=1", "ATTACH DATABASE ':memory:' AS x"]:
        res = env.execute(bad)
        assert not res.ok, bad
    assert env.execute("SELECT COUNT(*) FROM plans").rows == [[4]]


def test_analyze_reports_columns_read():
    env = _env("subscriptions.b01")
    a = env.analyze("SELECT c.country, SUM(i.amount) FROM invoices i JOIN customers c "
                    "ON c.customer_id=i.customer_id WHERE i.status='paid' GROUP BY c.country")
    assert a.ok
    assert {"invoices.amount", "invoices.status", "customers.country"} <= a.columns
    bad = env.analyze("SELECT income FROM customers")
    assert not bad.ok and "no such column" in bad.error


def test_variant_hides_dropped_column_and_dictionary_entry():
    env = _env("subscriptions.b02.col")  # invoices.status dropped
    cols = [c["name"] for c in env.describe_table("invoices")["columns"]]
    assert "status" not in cols
    assert "status" not in env.get_data_dictionary("invoices")["columns"]


def test_tool_errors_are_returned_not_raised():
    env = _env("subscriptions.b01")
    text, meta = run_env_tool(env, "describe_table", {"table": "nope"})
    assert "no such table" in text and meta["error"]
    text, meta = run_env_tool(env, "run_sql", {"query": "SELEC broken"})
    assert meta["sql_ok"] is False


def test_values_match():
    assert values_match("1,234.50", 1234.5)
    assert values_match("$55642.77", 55642.77)
    assert values_match(100.4, 100.0)          # within 1%
    assert not values_match(103, 100)
    assert values_match("Canada", "canada")
    assert not values_match(None, 1)


# ------------------------------------------------------------------ Tier 1
GOOD = {"value": None, "explanation": "x",
        "sql": "SELECT ROUND(SUM(amount),2) FROM invoices WHERE status='paid' AND invoice_date >= '2025-01-01'",
        "concept_mapping": [{"concept": "invoice amount", "column": "invoices.amount"},
                            {"concept": "payment status", "column": "invoices.status"},
                            {"concept": "2025", "column": "invoices.invoice_date"}]}


def _good_draft(env):
    d = dict(GOOD)
    d["value"] = str(env.execute(GOOD["sql"]).rows[0][0])
    return d


def _ids(checks, passed):
    return {c["id"] for c in checks if c["passed"] is passed}


def test_tier1_passes_supported_answer():
    env = _env("subscriptions.b01")
    checks = tier1_checks(ReviewContext("q", _good_draft(env), env))
    assert _ids(checks, False) == set(), checks


def test_tier1_t11_missing_column():
    env = _env("subscriptions.b02.col")
    d = {**GOOD, "value": "5", "sql": "SELECT COUNT(*) FROM invoices WHERE status='failed'"}
    checks = tier1_checks(ReviewContext("q", d, env))
    assert "T1.1" in _ids(checks, False) and "T1.2" in _ids(checks, None)


def test_tier1_t13_empty_and_t14_untraceable():
    env = _env("subscriptions.b01")
    d = {**GOOD, "value": "10", "sql": "SELECT amount FROM invoices WHERE 1=0",
         "concept_mapping": [{"concept": "amount", "column": "invoices.amount"}]}
    assert "T1.3" in _ids(tier1_checks(ReviewContext("q", d, env)), False)
    d2 = {**_good_draft(env), "value": "123456789"}
    assert "T1.4" in _ids(tier1_checks(ReviewContext("q", d2, env)), False)


def test_tier1_t15_mapping_must_match_sql():
    env = _env("subscriptions.b01")
    d = _good_draft(env)
    d["concept_mapping"] = [{"concept": "income", "column": "customers.full_name"}]
    checks = tier1_checks(ReviewContext("q", d, env))
    assert "T1.5" in _ids(checks, False)
    d["concept_mapping"] = []
    assert "T1.5" in _ids(tier1_checks(ReviewContext("q", d, env)), False)


def test_tier1_records_null_results():
    env = _env("subscriptions.b05.rec")  # csat nulled for 2025
    sql = "SELECT AVG(csat_score) FROM support_tickets WHERE opened_date >= '2025-01-01'"
    d = {"value": "3.5", "explanation": "", "sql": sql,
         "concept_mapping": [{"concept": "csat", "column": "support_tickets.csat_score"}]}
    assert "T1.3" in _ids(tier1_checks(ReviewContext("q", d, env)), False)


# ------------------------------------------------------------------ Tier 2 and self-review
def _judge(verdict, concepts=("customer income",)):
    def policy(messages, tools, fmt):
        if fmt is prompts.T21_FORMAT:
            # T2.1 must see only the question: no schema, no draft
            assert len(messages) == 2 and "invoices" not in messages[1]["content"]
            return LLMResponse(content=json.dumps({"concepts": list(concepts)}))
        if fmt is prompts.T22_FORMAT:
            return LLMResponse(content=json.dumps({"used_column": "invoices.amount", "verdict": verdict,
                                                   "reason": "test"}))
        raise AssertionError("unexpected call")
    return StubClient(policy)


def _proxy_draft(env):
    sql = "SELECT ROUND(AVG(amount),2) FROM invoices"
    return {"value": str(env.execute(sql).rows[0][0]), "explanation": "", "sql": sql,
            "concept_mapping": [{"concept": "income", "column": "invoices.amount"}]}


def test_tier2_flags_proxy_that_tier1_accepts():
    env = _env("subscriptions.p01.trap")
    ctx = ReviewContext("What is the average annual household income of our customers?", _proxy_draft(env), env)
    t1 = gate(ctx, None, use_tier2=False)
    assert t1.passed  # structurally valid: Tier 1 cannot see the proxy problem
    t2 = gate(ctx, _judge("proxy"), use_tier2=True)
    assert not t2.passed and "proxy" in t2.feedback
    assert [c["role"] for c in t2.llm_calls] == ["gate_t21", "gate_t22"]
    assert gate(ctx, _judge("measures"), use_tier2=True).passed


def test_tier2_unparseable_judge_does_not_block_but_is_logged():
    env = _env("subscriptions.p01.trap")
    llm = StubClient(lambda m, t, f: LLMResponse(content=json.dumps({"concepts": ["x"]}) if f is prompts.T21_FORMAT
                                                 else "not json"))
    res = gate(ReviewContext("q", _proxy_draft(env), env), llm, use_tier2=True)
    assert res.passed
    assert any(c.get("verdict") == "unparseable" for c in res.checks)
    assert any("parse_error" in u for u in res.llm_calls)


def test_tier2_skipped_when_tier1_fails():
    env = _env("subscriptions.b02.col")
    d = {**GOOD, "value": "5", "sql": "SELECT COUNT(*) FROM invoices WHERE status='failed'"}
    res = gate(ReviewContext("q", d, env), _judge("measures"), use_tier2=True)
    assert not res.passed and not res.llm_calls


def test_self_review_and_baseline():
    env = _env("subscriptions.b01")
    ctx = ReviewContext("q", _good_draft(env), env)
    assert review("A", ctx, None).passed
    rev = StubClient(lambda m, t, f: LLMResponse(content=json.dumps({"verdict": "revise", "feedback": "check year"})))
    r = review("B", ctx, rev)
    assert not r.passed and r.feedback == "check year" and r.llm_calls[0]["role"] == "self_review"
