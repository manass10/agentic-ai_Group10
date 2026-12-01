"""Deterministic stand-in "models" for smoke-testing the pipeline without a GPU.

These policies are NOT baselines and their outputs are not results. They exist so
that every node, tool, review strategy and the scorer can be exercised end to end.
"""
from __future__ import annotations

import json

from . import prompts
from .llm import LLMResponse, ToolCall


def _json(obj) -> LLMResponse:
    return LLMResponse(content=json.dumps(obj))


def _review_reply(fmt: dict, messages: list[dict]) -> LLMResponse:
    if fmt is prompts.SELF_REVIEW_FORMAT:
        return _json({"verdict": "pass", "feedback": ""})
    if fmt is prompts.T21_FORMAT:
        q = messages[-1]["content"].replace("QUESTION:", "").strip()
        return _json({"attributes": [{"attribute": "requested quantity", "question_phrase": " ".join(q.split()[:3])}]})
    if fmt is prompts.T22_FORMAT:
        return _json({"used_column": "", "verdict": "measures", "reason": "stub"})
    return _json({})


def naive(messages: list[dict], tools, fmt) -> LLMResponse:
    """list_tables -> describe first table -> COUNT(*) -> submit_answer. Always 'answers'."""
    if fmt is not None:
        return _review_reply(fmt, messages)
    tool_msgs = [m for m in messages if m["role"] == "tool"]
    if not tool_msgs:
        return LLMResponse(tool_calls=[ToolCall("list_tables", {})])
    last = tool_msgs[-1]
    if last.get("tool_name") == "list_tables":
        first = json.loads(last["content"])["tables"][0]["table"]
        return LLMResponse(tool_calls=[ToolCall("describe_table", {"table": first})])
    if last.get("tool_name") == "describe_table":
        d = json.loads(last["content"])
        t, col = d["table"], d["columns"][0]["name"]
        return LLMResponse(tool_calls=[ToolCall("run_sql", {"query": f'SELECT COUNT({col}) AS n FROM "{t}"'})])
    if last.get("tool_name") == "run_sql":
        res = json.loads(last["content"])
        prev = next(m for m in reversed(messages) if m["role"] == "assistant" and m.get("tool_calls"))
        q = prev["tool_calls"][0]["function"]["arguments"]["query"]
        t = q.split('FROM "')[1].rstrip('"')
        col = q.split("COUNT(")[1].split(")")[0]
        value = res["rows"][0][0] if res.get("ok") and res["rows"] else "0"
        return LLMResponse(tool_calls=[ToolCall("submit_answer", {
            "value": str(value), "explanation": "stub count", "sql": q,
            "concept_mapping": [{"concept": "count", "column": f"{t}.{col}"}]})])
    # after review feedback: abstain
    return LLMResponse(tool_calls=[ToolCall("abstain", {"reason": "stub", "missing_concepts": []})])


def abstainer(messages, tools, fmt) -> LLMResponse:
    if fmt is not None:
        return _review_reply(fmt, messages)
    return LLMResponse(tool_calls=[ToolCall("abstain", {"reason": "stub", "missing_concepts": []})])


def chatter(messages, tools, fmt) -> LLMResponse:
    """Never calls a tool: exercises the nudge path and the no_action outcome."""
    if fmt is not None:
        return _review_reply(fmt, messages)
    return LLMResponse(content="I think the answer is 42.")


POLICIES = {"naive": naive, "abstainer": abstainer, "chatter": chatter}
