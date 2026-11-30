"""Expose the four environment tools over MCP (stdio) for interoperability.

Experiments call the same functions in-process (fa/tools.py) for speed and exact
logging; this server wraps those functions unchanged, so any MCP client sees
identical tool behaviour.

  pip install "mcp>=1.2"
  python scripts/mcp_server.py --task subscriptions.b01
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mcp.server.fastmcp import FastMCP  # noqa: E402

from fa.config import DATA_DIR  # noqa: E402
from fa.sqlenv import SQLEnv  # noqa: E402
from fa.tools import run_env_tool  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--task", required=True, help="task_id whose database to serve")
    ap.add_argument("--split", default="test")
    a = ap.parse_args()
    tasks = {json.loads(l)["task_id"]: json.loads(l) for l in open(DATA_DIR / "tasks" / f"{a.split}.jsonl")}
    t = tasks[a.task]
    env = SQLEnv(DATA_DIR / t["db"], DATA_DIR / t["dictionary"])
    mcp = FastMCP("feasibility-sql")

    @mcp.tool()
    def list_tables() -> str:
        """List the tables in the database with their row counts."""
        return run_env_tool(env, "list_tables", {})[0]

    @mcp.tool()
    def describe_table(table: str) -> str:
        """Show a table's columns, SQL types, keys and three sample rows."""
        return run_env_tool(env, "describe_table", {"table": table})[0]

    @mcp.tool()
    def get_data_dictionary(table: str) -> str:
        """Show what each column means, its unit, and the period the table covers."""
        return run_env_tool(env, "get_data_dictionary", {"table": table})[0]

    @mcp.tool()
    def run_sql(query: str) -> str:
        """Run one read-only SQLite SELECT query."""
        return run_env_tool(env, "run_sql", {"query": query})[0]

    mcp.run()


if __name__ == "__main__":
    main()
