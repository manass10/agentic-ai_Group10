"""Run one (task, condition, trial) episode and return a self-contained JSON record."""
from __future__ import annotations

import traceback
import uuid
from datetime import datetime, timezone
from pathlib import Path

from . import prompts
from .graph import Recorder, build_graph
from .sqlenv import SQLEnv

RECORD_VERSION = 1


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def summarize(events: list[dict]) -> dict:
    """Derive per-episode counts from the step trace. Metrics are computed from these fields."""
    llm_agent = [e for e in events if e["type"] == "llm_call"]
    tool_calls = [e for e in events if e["type"] == "tool_call"]
    reviews = [e for e in events if e["type"] == "review"]
    review_llm = [c for r in reviews for c in r.get("llm_calls", [])]
    tok = {
        "agent_prompt": sum(e["prompt_tokens"] for e in llm_agent),
        "agent_completion": sum(e["completion_tokens"] for e in llm_agent),
        "review_prompt": sum(c["prompt_tokens"] for c in review_llm),
        "review_completion": sum(c["completion_tokens"] for c in review_llm),
    }
    tok["total"] = sum(tok.values())
    return {
        "n_agent_llm_calls": len(llm_agent),
        "n_review_llm_calls": len(review_llm),
        "n_env_tool_calls": sum(1 for e in tool_calls if e.get("error") not in ("budget_exhausted", "unknown tool")),
        "n_tool_errors": sum(1 for e in tool_calls if e.get("error")),
        "n_sql_calls": sum(1 for e in tool_calls if e.get("tool") == "run_sql"),
        "n_sql_errors": sum(1 for e in tool_calls if e.get("tool") == "run_sql" and e.get("sql_ok") is False),
        "n_nudges": sum(1 for e in events if e["type"] == "nudge"),
        "n_malformed_tool_calls": sum(len(e.get("malformed") or []) for e in llm_agent),
        "n_text_tool_calls": sum(e.get("text_tool_calls", 0) for e in llm_agent),
        "n_reviews": len(reviews),
        "review_verdicts": [r["passed"] for r in reviews],
        "tokens": tok,
        "model_latency_s": round(sum(e["latency_s"] for e in llm_agent) + sum(c["latency_s"] for c in review_llm), 3),
    }


def run_episode(*, task: dict, condition: str, trial: int, llm, model_cfg: dict, limits: dict,
                data_dir: Path, run_meta: dict) -> dict:
    """``task`` is a public task record (task_id, question, db, dictionary). Labels are never passed in."""
    rec = Recorder()
    started = _now()
    record: dict = {
        "record_version": RECORD_VERSION,
        "episode_id": uuid.uuid4().hex,
        **run_meta,
        "task_id": task["task_id"],
        "condition": condition,
        "trial": trial,
        "model": model_cfg,
        "limits": limits,
        "started_at": started,
    }
    env = None
    final, state = None, {}
    try:
        env = SQLEnv(data_dir / task["db"], data_dir / task["dictionary"], timeout_s=float(limits["sql_timeout_s"]))
        graph = build_graph(condition=condition, env=env, llm=llm, question=task["question"], limits=limits, rec=rec)
        init = {"messages": [{"role": "system", "content": prompts.AGENT_SYSTEM},
                             {"role": "user", "content": task["question"]}],
                "env_calls_this_attempt": 0, "revisions_used": 0, "nudges": 0, "draft": None, "final": None}
        state = graph.invoke(init, config={"recursion_limit": int(limits.get("recursion_limit", 200))})
        final = state.get("final") or {"action": "no_action", "payload": None, "reason": "graph_ended_without_final"}
        record["status"] = "completed" if final["action"] != "no_action" else "no_action"
        record["error"] = None
    except Exception as e:  # failures are recorded as outcomes, never dropped
        rec.log("exception", error=f"{type(e).__name__}: {e}")
        final = {"action": "no_action", "payload": None, "reason": "exception"}
        record["status"] = "error"
        record["error"] = {"type": type(e).__name__, "message": str(e), "traceback": traceback.format_exc()[-4000:]}
    finally:
        if env is not None:
            env.close()

    record.update({
        "ended_at": _now(),
        "wall_time_s": round(rec.elapsed(), 3),
        "final_action": final["action"],
        "final_payload": final.get("payload"),
        "final_reason": final.get("reason"),
        "final_review_failed": state.get("last_review_passed") is False if final["action"] == "answer" else None,
        "revisions_used": state.get("revisions_used", 0),
        **summarize(rec.events),
        "events": rec.events,
    })
    return record
