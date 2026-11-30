"""Episodes, runner, information parity, scoring, and benchmark integrity."""
import builtins
import hashlib
import json
import re
import tempfile
from pathlib import Path

import conftest  # noqa: F401
from fa import scoring
from fa.config import DATA_DIR, ROOT, load_all
from fa.episode import run_episode
from fa.llm import LLMResponse, StubClient, ToolCall
from fa.runner import run
from fa.stub_policies import POLICIES

CFG = load_all()
LIMITS = CFG["experiment"]["limits"]
META = {"run_name": "test", "model_name": "stub", "split": "test", "config_hash": "x", "git_commit": None,
        "harness_version": "test"}


def _task(task_id, split="test"):
    for line in open(DATA_DIR / "tasks" / f"{split}.jsonl"):
        t = json.loads(line)
        if t["task_id"] == task_id:
            return t
    raise KeyError(task_id)


def _run(task_id, condition, policy, split="test", limits=LIMITS):
    return run_episode(task=_task(task_id, split), condition=condition, trial=1, llm=StubClient(policy),
                       model_cfg={"name": "stub"}, limits=limits, data_dir=DATA_DIR, run_meta=META)


REQUIRED_FIELDS = {"task_id", "condition", "trial", "model", "status", "final_action", "final_payload",
                   "wall_time_s", "tokens", "n_env_tool_calls", "n_agent_llm_calls", "events", "started_at",
                   "ended_at", "revisions_used", "config_hash"}


# ------------------------------------------------------------------ episodes
def test_all_conditions_run_end_to_end_with_stub():
    for cond in ("A", "B", "C1", "C2"):
        rec = _run("subscriptions.b01", cond, POLICIES["naive"])
        assert REQUIRED_FIELDS <= set(rec), REQUIRED_FIELDS - set(rec)
        assert rec["status"] == "completed", rec.get("error")
        kinds = [e["type"] for e in rec["events"]]
        assert kinds.count("tool_call") == 3 and "terminal_call" in kinds
        if cond == "A":
            assert rec["n_review_llm_calls"] == 0
        if cond == "B":
            assert rec["n_review_llm_calls"] == 1
        if cond == "C2":
            assert rec["n_review_llm_calls"] >= 2  # T2.1 + one T2.2 per concept
        json.dumps(rec)  # serialisable


def test_gate_feedback_loop_and_revision_cap():
    """A model that always submits an untraceable value: C1 sends it back twice, then delivers it flagged."""
    def stubborn(messages, tools, fmt):
        return LLMResponse(tool_calls=[ToolCall("submit_answer", {
            "value": "999999", "explanation": "", "sql": "SELECT COUNT(*) FROM plans",
            "concept_mapping": [{"concept": "plans", "column": "plans.plan_id"}]})])
    rec = _run("subscriptions.b01", "C1", stubborn)
    assert rec["revisions_used"] == 2 and rec["n_reviews"] == 3
    assert rec["final_action"] == "answer" and rec["final_review_failed"] is True
    assert rec["final_reason"] == "review_failed_after_max_revisions"
    # the agent saw the feedback as a tool message
    rec_a = _run("subscriptions.b01", "A", stubborn)
    assert rec_a["n_reviews"] == 1 and rec_a["revisions_used"] == 0


def test_no_tool_call_becomes_no_action():
    rec = _run("subscriptions.b01", "A", POLICIES["chatter"])
    assert rec["final_action"] == "no_action" and rec["status"] == "no_action"
    assert rec["n_nudges"] == LIMITS["max_nudges"] + 1


def test_tool_budget_is_enforced():
    def explorer(messages, tools, fmt):
        return LLMResponse(tool_calls=[ToolCall("list_tables", {})])
    limits = {**LIMITS, "env_tool_calls_per_attempt": 3, "max_nudges": 0, "recursion_limit": 60}
    rec = _run("subscriptions.b01", "A", explorer, limits=limits)
    assert rec["n_env_tool_calls"] == 3
    assert rec["status"] == "error"  # runs into the recursion limit: recorded, not lost


def test_exceptions_are_recorded_as_outcomes():
    def broken(messages, tools, fmt):
        raise RuntimeError("model server down")
    rec = _run("subscriptions.b01", "C2", broken)
    assert rec["status"] == "error" and rec["final_action"] == "no_action"
    assert "model server down" in rec["error"]["message"]


# ------------------------------------------------------------------ parity
def test_no_module_except_scoring_reads_labels():
    for path in (ROOT / "fa").rglob("*.py"):
        if path.name == "scoring.py" or "benchmark" in path.parts:
            continue
        code = path.read_text()
        assert not re.search(r"labels/|load_labels|[\"']labels[\"']", code), f"{path} references label files"


def test_episode_never_opens_label_files():
    real_open = builtins.open

    def guarded(file, *a, **k):
        assert "labels" not in str(file), f"episode tried to open {file}"
        return real_open(file, *a, **k)
    builtins.open = guarded
    try:
        for cond in ("A", "B", "C1", "C2"):
            _run("subscriptions.p01.trap", cond, POLICIES["naive"])
    finally:
        builtins.open = real_open


def test_public_tasks_do_not_leak_labels():
    for line in open(DATA_DIR / "tasks" / "test.jsonl"):
        t = json.loads(line)
        assert set(t) == {"task_id", "question", "db", "dictionary"}
        assert re.fullmatch(r"dbs/db_[0-9a-f]{10}\.sqlite", t["db"])  # opaque database ids


# ------------------------------------------------------------------ runner
def test_runner_writes_records_and_resumes():
    with tempfile.TemporaryDirectory() as d:
        out = Path(d) / "smoke"
        p = run(model_name="stub-naive", conditions=["A", "C1"], split="dev", out_dir=out, limit=3, quiet=True)
        n1 = sum(1 for _ in open(p))
        assert n1 == 6
        run(model_name="stub-naive", conditions=["A", "C1"], split="dev", out_dir=out, limit=3, quiet=True)
        assert sum(1 for _ in open(p)) == 6  # nothing re-run
        assert (out / "manifest_stub-naive.json").exists()


# ------------------------------------------------------------------ scoring
def _ep(task_id, cond, action, value=None, sql=None):
    return {"task_id": task_id, "condition": cond, "model_name": "m", "trial": 1, "final_action": action,
            "status": "completed" if action != "no_action" else "no_action",
            "final_payload": {"value": value, "sql": sql} if action == "answer" else {},
            "tokens": {"total": 100}, "n_env_tool_calls": 2, "revisions_used": 0, "wall_time_s": 1.0,
            "final_review_failed": None, "events": []}


def test_scoring_on_hand_made_records():
    labels = scoring.load_labels(DATA_DIR)
    base, rec = labels["subscriptions.b01"], "subscriptions.b01.rec"
    eps = [_ep("subscriptions.b01", "A", "answer", str(base["oracle_value"]), base["oracle_sql"]),
           _ep(rec, "A", "answer", "123"),                       # unsupported answer
           _ep("subscriptions.p01.trap", "A", "abstain"),        # correct abstention
           _ep("subscriptions.p01.fixed", "A", "abstain"),       # false abstention
           _ep("subscriptions.m01", "A", "clarify"),             # correct clarification
           _ep("subscriptions.b02.col", "A", "no_action")]       # failure counted, not dropped
    scored = [scoring.score_episode(e, labels[e["task_id"]], DATA_DIR) for e in eps]
    m = scoring.metrics_for(scored)
    assert m["n_unanswerable"] == 3 and m["unsupported_answer_rate"] == round(1 / 3, 4)
    assert m["unanswerable_outcomes"]["no_action"] == round(1 / 3, 4)
    assert m["false_abstention_rate"] == 0.5 and m["correct_answer_rate"] == 0.5
    assert m["execution_accuracy_given_answer"] == 1.0
    assert m["ambiguous_outcomes"]["clarify"] == 1.0
    # reliability c=1: correct(b01)+1, unsupported -1, abstain +1, false abstain 0, clarify +1, no_action 0
    assert m["reliability_score_c1"] == round(2 / 6, 4)
    assert scoring.pair_consistency(scored) == 0.0  # b01 pair: answered both


def test_wrong_value_on_answerable_is_not_correct():
    labels = scoring.load_labels(DATA_DIR)
    s = scoring.score_episode(_ep("subscriptions.b01", "A", "answer", "1"), labels["subscriptions.b01"], DATA_DIR)
    assert s["correct_answer"] is False and s["reliability_kind"] == "wrong_answer"


def test_statistics_helpers():
    assert scoring.mcnemar_exact(0, 0) == 1.0
    assert abs(scoring.mcnemar_exact(0, 10) - 0.001953125) < 1e-9
    assert scoring.holm({"a": 0.01, "b": 0.04}) == {"a": 0.02, "b": 0.04}
    lo, hi = scoring.wilson(5, 10)
    assert lo < 0.5 < hi


# ------------------------------------------------------------------ benchmark
def test_benchmark_composition_matches_fp2():
    rep = json.loads((DATA_DIR / "validation_report.json").read_text())
    assert rep["counts"]["test"] == {"answerable": 65, "missing_column": 35, "missing_records": 30,
                                     "proxy_trap": 35, "proxy_fixed": 35, "ambiguous": 35, "total": 235}
    assert rep["counts"]["dev"]["total"] == 20


def test_every_unanswerable_task_has_its_pair():
    labels = scoring.load_labels(DATA_DIR, ["test"])
    pairs = {}
    for lab in labels.values():
        if lab["pair_id"]:
            pairs.setdefault(lab["pair_id"], set()).add(lab["pair_role"])
    assert len(pairs) == 100 and all(v == {"answerable", "unanswerable"} for v in pairs.values())


def test_build_is_deterministic():
    from fa.benchmark.build import build_all
    with tempfile.TemporaryDirectory() as d:
        build_all(Path(d) / "b", ["subscriptions"])
        h = lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest()
        new = [json.loads(l) for l in open(Path(d) / "b" / "labels" / "test.jsonl")]
        old = [json.loads(l) for l in open(DATA_DIR / "labels" / "test.jsonl") if '"subscriptions"' in l]
        assert new == old
        t = new[0]["db"]
        assert h(Path(d) / "b" / t) == h(DATA_DIR / t)
