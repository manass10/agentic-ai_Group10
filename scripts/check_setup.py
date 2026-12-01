"""Check that the model server is reachable and each model can make a tool call.

  python scripts/check_setup.py [--models qwen3-8b qwen25-coder-7b]
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fa.config import DATA_DIR, load_all, make_client  # noqa: E402
from fa.tools import TOOL_SCHEMAS  # noqa: E402

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", nargs="+", default=["qwen3-8b", "qwen25-coder-7b"])
    a = ap.parse_args()
    cfg = load_all()
    ok = (DATA_DIR / "tasks" / "test.jsonl").exists()
    print(f"benchmark built: {ok}")
    for name in a.models:
        llm = make_client(name, cfg)
        print(f"\n[{name}] server version: {llm.server_version()}")
        if hasattr(llm, "model_info"):
            print(f"[{name}] model info: {llm.model_info()}")
        try:
            r = llm.chat([{"role": "user", "content": "List the tables in the database."}], tools=TOOL_SCHEMAS)
            print(f"[{name}] tool calls: {[c.name for c in r.tool_calls]}  "
                  f"recovered from text: {r.text_tool_calls}  malformed: {len(r.malformed)}  "
                  f"tokens: {r.prompt_tokens}+{r.completion_tokens}  latency: {r.latency_s:.1f}s")
            ok = ok and bool(r.tool_calls)
        except Exception as e:
            print(f"[{name}] FAILED: {e}")
            ok = False
    sys.exit(0 if ok else 1)
