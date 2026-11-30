import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

try:
    import langgraph.graph  # noqa: F401
    USING_SHIM = False
except ImportError:  # only for environments without the real package
    import _langgraph_shim
    _langgraph_shim.install()
    USING_SHIM = True

from fa.config import DATA_DIR  # noqa: E402

if not (DATA_DIR / "tasks" / "test.jsonl").exists():
    from fa.benchmark.build import build_all
    build_all(DATA_DIR)
