"""Build the benchmark (databases, variants, dictionaries, tasks, labels, pilot split) deterministically.

Usage:  python scripts/build_benchmark.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fa.benchmark.build import build_all  # noqa: E402
from fa.config import DATA_DIR  # noqa: E402

if __name__ == "__main__":
    counts = build_all(DATA_DIR)
    for split, c in counts.items():
        print(f"{split}: {c}")
    print(f"written to {DATA_DIR}")
