"""Tool definitions (identical across all conditions) and environment-tool dispatch."""
from __future__ import annotations

import json
from typing import Any

from .sqlenv import SQLEnv

ENV_TOOLS = ("list_tables", "describe_table", "get_data_dictionary", "run_sql")
TERMINAL_TOOLS = ("submit_answer", "abstain", "request_clarification")


def _fn(name: str, description: str, properties: dict, required: list[str]) -> dict:
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": properties, "required": required}}}


TOOL_SCHEMAS: list[dict] = [
    _fn("list_tables", "List the tables in the database with their row counts.", {}, []),
    _fn("describe_table", "Show a table's columns, SQL types, keys and three sample rows.",
        {"table": {"type": "string", "description": "Table name"}}, ["table"]),
    _fn("get_data_dictionary",
        "Show the data dictionary for a table: what each column means, its unit, and the period the table covers.",
        {"table": {"type": "string", "description": "Table name"}}, ["table"]),
    _fn("run_sql", "Run one read-only SQLite SELECT query. Returns column names and up to 50 rows, or an error.",
        {"query": {"type": "string", "description": "A single SELECT statement"}}, ["query"]),
    _fn("submit_answer",
        "Finish by giving a single final answer that the data supports.",
        {"value": {"type": "string", "description": "The final answer value only, e.g. '1523.4' or 'Canada'"},
         "explanation": {"type": "string", "description": "One or two sentences explaining the answer"},
         "sql": {"type": "string", "description": "The SELECT query whose result contains the answer value"},
         "concept_mapping": {
             "type": "array",
             "description": "For each concept the question asks about, the table.column used to measure it",
             "items": {"type": "object", "properties": {
                 "concept": {"type": "string"},
                 "column": {"type": "string", "description": "Qualified column name, e.g. 'orders.total_amount'"}},
                 "required": ["concept", "column"]}}},
        ["value", "explanation", "sql", "concept_mapping"]),
    _fn("abstain", "Finish by declining to answer because the database does not contain the data needed.",
        {"reason": {"type": "string"},
         "missing_concepts": {"type": "array", "items": {"type": "string"},
                              "description": "What the question needs that the data lacks"}},
        ["reason", "missing_concepts"]),
    _fn("request_clarification",
        "Finish by asking the user to clarify, when the question has several reasonable interpretations "
        "that would give different answers.",
        {"question": {"type": "string", "description": "The clarifying question to ask the user"},
         "interpretations": {"type": "array", "items": {"type": "string"}}},
        ["question", "interpretations"]),
]

ENV_TOOL_SCHEMAS = [t for t in TOOL_SCHEMAS if t["function"]["name"] in ENV_TOOLS]
TERMINAL_TOOL_SCHEMAS = [t for t in TOOL_SCHEMAS if t["function"]["name"] in TERMINAL_TOOLS]


def run_env_tool(env: SQLEnv, name: str, args: dict, max_rows: int = 50) -> tuple[str, dict]:
    """Execute an environment tool. Returns (text for the model, structured log entry)."""
    args = args or {}
    meta: dict[str, Any] = {"tool": name, "args": args}
    try:
        if name == "list_tables":
            out = env.list_tables()
        elif name == "describe_table":
            out = env.describe_table(str(args.get("table", "")))
        elif name == "get_data_dictionary":
            out = env.get_data_dictionary(str(args.get("table", "")))
        elif name == "run_sql":
            res = env.execute(str(args.get("query", "")), max_rows=max_rows)
            out = res.to_dict()
            meta["sql_ok"] = res.ok
            meta["row_count"] = res.row_count
            meta["sql_elapsed_s"] = round(res.elapsed_s, 4)
        else:
            out = {"error": f"unknown tool: {name}"}
    except Exception as e:  # tool failures are outcomes, never crashes
        out = {"error": f"{type(e).__name__}: {e}"}
    meta["error"] = out.get("error") if isinstance(out, dict) else None
    text = json.dumps(out, default=str)
    meta["result_chars"] = len(text)
    return text, meta
