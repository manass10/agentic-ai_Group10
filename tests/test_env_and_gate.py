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


def test_tool_calls_recovered_from_text():
    from fa.llm import calls_from_text
    names = {"list_tables", "run_sql"}
    assert [c.name for c in calls_from_text('{"name": "list_tables", "arguments": {}}', names)] == ["list_tables"]
    tagged = '<tool_call>\n{"name": "run_sql", "arguments": {"query": "SELECT 1"}}\n</tool_call>'
    assert calls_from_text(tagged, names)[0].arguments == {"query": "SELECT 1"}
    fenced = '```json\n{"name": "run_sql", "arguments": "{\\"query\\": \\"SELECT 2\\"}"}\n```'
    assert calls_from_text(fenced, names)[0].arguments == {"query": "SELECT 2"}
    # Qwen3-8B form: tool name followed by its JSON arguments
    named = '.submit_answer\n{"value": "70", "sql": "SELECT 1", "concept_mapping": []}'
    got = calls_from_text(named, names | {"submit_answer"})
    assert got[0].name == "submit_answer" and got[0].arguments["value"] == "70"
    # a call at the start of the message is recovered even if text follows it
    assert calls_from_text('{"name": "list_tables", "arguments": {}}\nDone.', names)[0].name == "list_tables"
    assert calls_from_text('run_sql {"query": "SELECT 3"}', names)[0].arguments == {"query": "SELECT 3"}
    # rejected: prose before the call, unknown tool, non-tool JSON, tool name without arguments
    assert calls_from_text('Sure: {"name": "list_tables", "arguments": {}}', names) == []
    assert calls_from_text('{"name": "drop_db", "arguments": {}}', names) == []
    assert calls_from_text('{"verdict": "pass"}', names) == []
    assert calls_from_text('submit_answer please', names | {'submit_answer'}) == []
    assert calls_from_text('.drop_db\n{"x": 1}', names) == []


def test_text_tool_calls_drive_an_episode_and_are_counted():
    import json as _json
    from fa.episode import run_episode
    from fa.config import load_all
    from fa.llm import LLMResponse, StubClient
    script = iter(['{"name": "list_tables", "arguments": {}}',
                   '{"name": "abstain", "arguments": {"reason": "x", "missing_concepts": []}}'])
    llm = StubClient(lambda m, t, f: LLMResponse(content=next(script)))
    t = _task("subscriptions.b01")
    rec = run_episode(task=t, condition="A", trial=1, llm=llm, model_cfg={"name": "stub"},
                      limits=load_all()["experiment"]["limits"], data_dir=DATA_DIR,
                      run_meta={"run_name": "t", "model_name": "stub", "split": "test", "config_hash": "x",
                                "git_commit": None, "harness_version": "t"})
    assert rec["final_action"] == "abstain" and rec["n_text_tool_calls"] == 2 and rec["n_env_tool_calls"] == 1
    _json.dumps(rec)


def test_tier2_drops_attributes_not_grounded_in_the_question():
    from fa.review import ground_attributes
    q = "How many books are in the mystery genre?"
    parsed = {"attributes": [{"attribute": "book genre", "question_phrase": "mystery genre"},
                             {"attribute": "invoice date in 2025", "question_phrase": "in 2025"},
                             {"attribute": "price range", "question_phrase": ""}]}
    kept, dropped = ground_attributes(parsed, q)
    assert kept == ["book genre"] and [d["attribute"] for d in dropped] == ["invoice date in 2025", "price range"]
    q2 = "What is the average age of members, in years, as of 2025? How many loans were made in 2024?"
    parsed2 = {"attributes": [{"attribute": "member age", "question_phrase": "average age"},
                              {"attribute": "date as of 2025", "question_phrase": "as of 2025"},
                              {"attribute": "loan count", "question_phrase": "How many loans"},
                              {"attribute": "loan date in 2024", "question_phrase": "made in 2024"}]}
    kept2, dropped2 = ground_attributes(parsed2, q2)
    assert kept2 == ["member age", "loan date in 2024"] and len(dropped2) == 2
    assert ground_attributes(None, q) == ([], [])


def test_tier2_with_nothing_to_check_passes():
    env = _env("subscriptions.b01")
    llm = StubClient(lambda m, t, f: LLMResponse(content=json.dumps({"attributes": []})))
    res = gate(ReviewContext("How many customers do we have?", _good_draft(env), env), llm, use_tier2=True)
    assert res.passed and len(res.llm_calls) == 1


def test_mapping_forms_are_normalised():
    from fa.review import _mapping
    want = [{"concept": "genre", "column": "books.genre"}]
    assert _mapping({"concept_mapping": [{"concept": "genre", "column": "books.genre"}]}) == want
    assert _mapping({"concept_mapping": {"genre": "books.genre"}}) == want
    assert _mapping({"concept_mapping": '{"genre": "books.genre"}'}) == want
    assert _mapping({"concept_mapping": ["books.genre"]}) == [{"concept": "books.genre", "column": "books.genre"}]
    assert _mapping({"concept_mapping": {}}) == []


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


def test_tier1_t15_accepts_the_counted_tables_id_column():
    env = _env("subscriptions.b01")
    sql = "SELECT COUNT(*) FROM invoices WHERE invoice_date >= '2025-01-01'"
    d = {"value": str(env.execute(sql).rows[0][0]), "explanation": "", "sql": sql,
         "concept_mapping": [{"concept": "invoice count", "column": "invoices.invoice_id"}]}
    assert "T1.5" in _ids(tier1_checks(ReviewContext("q", d, env)), True)
    assert env.analyze("SELECT COUNT(*) FROM plans").tables == {"plans"}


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
def _judge(verdict, concepts=(("customer income", "household income"),)):
    def policy(messages, tools, fmt):
        if fmt is prompts.T21_FORMAT:
            # T2.1 must see only the question: no schema, no draft
            assert len(messages) == 2 and "invoices" not in messages[1]["content"]
            q = messages[1]["content"]
            return LLMResponse(content=json.dumps({"attributes": [
                {"attribute": c, "question_phrase": p} for c, p in concepts]}))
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
    llm = StubClient(lambda m, t, f: LLMResponse(
        content=json.dumps({"attributes": [{"attribute": "x", "question_phrase": "q"}]})
        if f is prompts.T21_FORMAT else "not json"))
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
