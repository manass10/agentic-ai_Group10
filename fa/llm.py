"""Model clients.

``OllamaClient`` talks to Ollama's native ``/api/chat`` endpoint, which supports
tool calling, JSON-schema-constrained output (``format``), the ``think``
switch for Qwen3, and reports exact prompt/completion token counts.

``StubClient`` replays a policy function instead of calling a model. It is used
by the tests and by ``--model stub-*`` smoke runs, so the whole pipeline can be
exercised without a GPU.
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable

import requests

_THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL)


class LLMError(RuntimeError):
    pass


@dataclass
class ToolCall:
    name: str
    arguments: dict


@dataclass
class LLMResponse:
    content: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_s: float = 0.0
    malformed: list[str] = field(default_factory=list)  # tool calls whose arguments could not be parsed
    text_tool_calls: int = 0  # tool calls recovered from the message text (see calls_from_text)

    def assistant_message(self) -> dict:
        msg: dict[str, Any] = {"role": "assistant", "content": self.content}
        if self.tool_calls:
            msg["tool_calls"] = [{"function": {"name": tc.name, "arguments": tc.arguments}} for tc in self.tool_calls]
        return msg


def _parse_args(raw: Any) -> dict | None:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            val = json.loads(raw) if raw.strip() else {}
            return val if isinstance(val, dict) else None
        except json.JSONDecodeError:
            return None
    return {} if raw is None else None


_TAG_RE = re.compile(r"<tool_call>\s*(.*?)\s*</tool_call>", re.DOTALL)
_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$")


_NAMED_RE = re.compile(r"^[\s.:`>*-]*(?:functions\.)?([A-Za-z_]\w*)\s*[:(]?\s*(?=\{)")


def _first_json(text: str):
    """Decode the JSON value at the start of ``text``; None if there is none."""
    try:
        return json.JSONDecoder().raw_decode(text)[0]
    except json.JSONDecodeError:
        return None


def _as_call(obj, tool_names: set[str]) -> ToolCall | None:
    if isinstance(obj, dict) and obj.get("name") in tool_names:
        args = _parse_args(obj.get("arguments", obj.get("parameters", {})))
        if args is not None:
            return ToolCall(obj["name"], args)
    return None


def calls_from_text(content: str, tool_names: set[str]) -> list[ToolCall]:
    """Recover tool calls that a model wrote as message text instead of using the structured field.

    Observed in the smoke test: Qwen2.5-Coder writes {"name": ..., "arguments": {...}}, and Qwen3-8B
    writes ".submit_answer" followed by the JSON arguments. A call is recovered only when the message
    BEGINS with one of these forms and names a known tool:
      1. {"name": <tool>, "arguments": {...}}   (or a list of such objects; <tool_call> tags or a
         ```json fence around it are allowed)
      2. <tool name> followed by a JSON object of arguments (optional leading punctuation)
    Anything else is plain text. The rule is identical for every model and condition, and each
    recovered call is counted in the episode record (n_text_tool_calls).
    """
    text = (content or "").strip()
    if not text:
        return []
    tagged = _TAG_RE.findall(text)
    blobs = tagged if tagged else [_FENCE_RE.sub("", text).strip()]
    calls: list[ToolCall] = []
    for blob in blobs:
        blob = blob.strip()
        if blob.startswith(("{", "[")):
            val = _first_json(blob)
            objs = val if isinstance(val, list) else [val]
            found = [_as_call(o, tool_names) for o in objs]
            if not found or not all(found):
                return []
            calls += found
            continue
        m = _NAMED_RE.match(blob)
        if m and m.group(1) in tool_names:
            args = _first_json(blob[m.end():])
            if isinstance(args, dict):
                calls.append(ToolCall(m.group(1), args))
                continue
        return []
    return calls


def recover_text_calls(resp: "LLMResponse", tools: list[dict] | None) -> "LLMResponse":
    """Apply calls_from_text when tools were offered and the model returned no structured call."""
    if tools and not resp.tool_calls and resp.content:
        calls = calls_from_text(resp.content, {t["function"]["name"] for t in tools})
        if calls:
            resp.tool_calls, resp.text_tool_calls, resp.content = calls, len(calls), ""
    return resp


class OllamaClient:
    def __init__(self, host: str, tag: str, think: bool | None, temperature: float, seed: int,
                 num_predict: int, num_ctx: int, request_timeout_s: float = 300.0, retries: int = 2):
        self.host = host.rstrip("/")
        self.tag = tag
        self.think = think
        self.options = {"temperature": temperature, "seed": seed, "num_predict": num_predict, "num_ctx": num_ctx}
        self.request_timeout_s = request_timeout_s
        self.retries = retries

    def server_version(self) -> str | None:
        try:
            return requests.get(f"{self.host}/api/version", timeout=10).json().get("version")
        except Exception:
            return None

    def model_info(self) -> dict:
        """Quantization level, parameter size and modification time reported by Ollama, for the run manifest."""
        try:
            r = requests.post(f"{self.host}/api/show", json={"model": self.tag}, timeout=30).json()
            d = r.get("details", {})
            return {"quantization_level": d.get("quantization_level"), "parameter_size": d.get("parameter_size"),
                    "family": d.get("family"), "modified_at": r.get("modified_at")}
        except Exception as e:
            return {"error": str(e)}

    def chat(self, messages: list[dict], tools: list[dict] | None = None, fmt: dict | None = None) -> LLMResponse:
        body: dict[str, Any] = {"model": self.tag, "messages": messages, "stream": False, "options": self.options}
        if tools:
            body["tools"] = tools
        if fmt is not None:
            body["format"] = fmt
        if self.think is not None:
            body["think"] = self.think
        last_err: Exception | None = None
        for attempt in range(self.retries + 1):
            t0 = time.monotonic()
            try:
                r = requests.post(f"{self.host}/api/chat", json=body, timeout=self.request_timeout_s)
                if r.status_code != 200:
                    raise LLMError(f"HTTP {r.status_code}: {r.text[:300]}")
                data = r.json()
                return recover_text_calls(self._parse(data, time.monotonic() - t0), tools)
            except (requests.ConnectionError, requests.Timeout) as e:
                last_err = e
                time.sleep(2 * (attempt + 1))
        raise LLMError(f"Ollama request failed after retries: {last_err}")

    @staticmethod
    def _parse(data: dict, latency: float) -> LLMResponse:
        msg = data.get("message", {}) or {}
        content = _THINK_RE.sub("", msg.get("content") or "").strip()
        calls, malformed = [], []
        for tc in msg.get("tool_calls") or []:
            fn = tc.get("function", {})
            args = _parse_args(fn.get("arguments"))
            if args is None or not fn.get("name"):
                malformed.append(json.dumps(fn, default=str)[:500])
            else:
                calls.append(ToolCall(fn["name"], args))
        return LLMResponse(content=content, tool_calls=calls, prompt_tokens=int(data.get("prompt_eval_count") or 0),
                           completion_tokens=int(data.get("eval_count") or 0), latency_s=latency, malformed=malformed)


Policy = Callable[[list[dict], list[dict] | None, dict | None], LLMResponse]


class StubClient:
    """Calls ``policy(messages, tools, fmt)`` instead of a model. Token counts are estimated as chars/4."""

    tag = "stub"

    def __init__(self, policy: Policy):
        self.policy = policy

    def server_version(self) -> str:
        return "stub"

    def chat(self, messages: list[dict], tools: list[dict] | None = None, fmt: dict | None = None) -> LLMResponse:
        resp = recover_text_calls(self.policy(messages, tools, fmt), tools)
        if not resp.prompt_tokens:
            resp.prompt_tokens = sum(len(json.dumps(m, default=str)) for m in messages) // 4
        if not resp.completion_tokens:
            resp.completion_tokens = max(1, len(json.dumps(resp.assistant_message(), default=str)) // 4)
        return resp
