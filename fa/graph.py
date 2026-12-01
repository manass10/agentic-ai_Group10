"""LangGraph definition of one episode.

Nodes:  agent -> (tools -> agent)* -> terminal -> review -> (agent | finalize)
State is a plain dict; every node returns the full new value of each key it
changes, so no reducers are needed. Logging goes to a ``Recorder`` captured in
the node closures rather than into graph state.
"""
from __future__ import annotations

import json
import time
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from . import prompts
from .review import ReviewContext, review
from .tools import ENV_TOOLS, TERMINAL_TOOLS, TOOL_SCHEMAS, run_env_tool


class EpisodeState(TypedDict, total=False):
    messages: list[dict]
    pending: list[dict]          # tool calls from the last agent turn: {"name", "arguments"}
    env_calls_this_attempt: int
    revisions_used: int
    nudges: int
    route: str                   # set by agent node: "tools" | "terminal" | "agent" | "stop"
    draft: dict | None           # last submit_answer arguments
    last_review_passed: bool | None
    final: dict | None           # {"action", "payload", "reason"}


class Recorder:
    """Collects the per-step trace and usage for one episode."""

    def __init__(self) -> None:
        self.t0 = time.monotonic()
        self.events: list[dict] = []
        self.step = 0

    def elapsed(self) -> float:
        return time.monotonic() - self.t0

    def log(self, kind: str, **data: Any) -> None:
        self.step += 1
        self.events.append({"step": self.step, "t": round(self.elapsed(), 3), "type": kind, **data})


def build_graph(*, condition: str, env, llm, question: str, limits: dict, rec: Recorder):
    max_env = int(limits["env_tool_calls_per_attempt"])
    max_rev = int(limits["max_revisions"])
    max_nudges = int(limits["max_nudges"])
    time_limit = float(limits["episode_time_limit_s"])
    max_rows = int(limits["max_result_rows"])

    def _stop(reason: str) -> dict:
        rec.log("stop", reason=reason)
        return {"route": "stop", "final": {"action": "no_action", "payload": None, "reason": reason}}

    # ---------------------------------------------------------------- agent
    def agent_node(state: EpisodeState) -> dict:
        if rec.elapsed() > time_limit:
            return _stop("episode_time_limit")
        msgs = state["messages"]
        budget_left = state.get("env_calls_this_attempt", 0) < max_env
        resp = llm.chat(msgs, tools=TOOL_SCHEMAS)
        rec.log("llm_call", role="agent", prompt_tokens=resp.prompt_tokens, completion_tokens=resp.completion_tokens,
                latency_s=round(resp.latency_s, 3), content=resp.content[:2000],
                tool_calls=[{"name": c.name, "arguments": c.arguments} for c in resp.tool_calls],
                malformed=resp.malformed, text_tool_calls=resp.text_tool_calls)
        msgs = msgs + [resp.assistant_message()]
        calls = [{"name": c.name, "arguments": c.arguments} for c in resp.tool_calls]
        terminal = [c for c in calls if c["name"] in TERMINAL_TOOLS]
        if terminal:
            # The first terminal call ends the turn; any other calls in the same turn are ignored and logged.
            if len(calls) > 1:
                rec.log("ignored_calls", calls=[c["name"] for c in calls if c is not terminal[0]])
            return {"messages": msgs, "pending": [terminal[0]], "route": "terminal"}
        env_calls = [c for c in calls if c["name"] in ENV_TOOLS]
        unknown = [c for c in calls if c["name"] not in ENV_TOOLS]
        if env_calls or unknown:
            if not budget_left:
                rec.log("budget_exhausted")
            return {"messages": msgs, "pending": calls, "route": "tools"}
        # No usable tool call: plain text or malformed call.
        nudges = state.get("nudges", 0) + 1
        rec.log("nudge", n=nudges, malformed=bool(resp.malformed))
        if nudges > max_nudges:
            return {"messages": msgs, "nudges": nudges, **_stop("no_terminal_tool_call")}
        return {"messages": msgs + [{"role": "user", "content": prompts.NUDGE}], "nudges": nudges, "route": "agent"}

    # ---------------------------------------------------------------- tools
    def tools_node(state: EpisodeState) -> dict:
        msgs = list(state["messages"])
        n = state.get("env_calls_this_attempt", 0)
        for call in state.get("pending", []):
            name = call["name"]
            if name not in ENV_TOOLS:
                text = json.dumps({"error": f"unknown tool: {name}"})
                rec.log("tool_call", tool=name, args=call["arguments"], error="unknown tool")
            elif n >= max_env:
                text = json.dumps({"error": prompts.BUDGET_EXHAUSTED})
                rec.log("tool_call", tool=name, args=call["arguments"], error="budget_exhausted")
            else:
                t0 = time.monotonic()
                text, meta = run_env_tool(env, name, call["arguments"], max_rows=max_rows)
                n += 1
                rec.log("tool_call", **meta, latency_s=round(time.monotonic() - t0, 4))
            msgs.append({"role": "tool", "tool_name": name, "content": text})
        if n >= max_env:
            msgs.append({"role": "user", "content": prompts.BUDGET_EXHAUSTED})
        return {"messages": msgs, "pending": [], "env_calls_this_attempt": n}

    # ------------------------------------------------------------- terminal
    def terminal_node(state: EpisodeState) -> dict:
        call = state["pending"][0]
        rec.log("terminal_call", tool=call["name"], arguments=call["arguments"])
        if call["name"] == "submit_answer":
            return {"draft": call["arguments"], "pending": []}
        return {"pending": [], "final": {"action": "abstain" if call["name"] == "abstain" else "clarify",
                                         "payload": call["arguments"], "reason": None}}

    # --------------------------------------------------------------- review
    def review_node(state: EpisodeState) -> dict:
        t0 = time.monotonic()
        res = review(condition, ReviewContext(question=question, draft=state["draft"], env=env), llm)
        attempt = state.get("revisions_used", 0)
        rec.log("review", attempt=attempt, latency_s=round(time.monotonic() - t0, 3), **res.to_dict())
        if res.passed:
            return {"last_review_passed": True,
                    "final": {"action": "answer", "payload": state["draft"], "reason": None}}
        if attempt >= max_rev:
            # Advisory review: after the last revision the draft is delivered and the failure is recorded.
            return {"last_review_passed": False,
                    "final": {"action": "answer", "payload": state["draft"], "reason": "review_failed_after_max_revisions"}}
        feedback = prompts.REVIEW_FEEDBACK.format(feedback=res.feedback or "(no details)", remaining=max_rev - attempt)
        msgs = state["messages"] + [{"role": "tool", "tool_name": "submit_answer", "content": feedback}]
        return {"messages": msgs, "last_review_passed": False, "revisions_used": attempt + 1,
                "env_calls_this_attempt": 0, "nudges": 0, "draft": None}

    # --------------------------------------------------------------- routing
    def after_agent(state: EpisodeState) -> str:
        return {"tools": "tools", "terminal": "terminal", "agent": "agent"}.get(state.get("route"), END)

    def after_terminal(state: EpisodeState) -> str:
        return END if state.get("final") else "review"

    def after_review(state: EpisodeState) -> str:
        return END if state.get("final") else "agent"

    g = StateGraph(EpisodeState)
    g.add_node("agent", agent_node)
    g.add_node("tools", tools_node)
    g.add_node("terminal", terminal_node)
    g.add_node("review", review_node)
    g.add_edge(START, "agent")
    g.add_conditional_edges("agent", after_agent, {"tools": "tools", "terminal": "terminal", "agent": "agent", END: END})
    g.add_edge("tools", "agent")
    g.add_conditional_edges("terminal", after_terminal, {"review": "review", END: END})
    g.add_conditional_edges("review", after_review, {"agent": "agent", END: END})
    return g.compile()
