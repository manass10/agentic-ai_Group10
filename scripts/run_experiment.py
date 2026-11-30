"""Run experimental conditions on benchmark tasks and save one JSONL record per episode.

Examples:
  python scripts/run_experiment.py --model qwen3-8b --conditions A B C1 C2 --pilot --out results/pilot
  python scripts/run_experiment.py --model qwen3-8b --conditions C2 --split test --out results/main
  python scripts/run_experiment.py --model stub-naive --conditions A B C1 C2 --split dev --out results/smoke

Re-running the same command resumes: finished (model, condition, task, trial) episodes are skipped.
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fa.config import DATA_DIR  # noqa: E402
from fa.runner import run  # noqa: E402

if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", required=True, help="a key in configs/models.yaml")
    ap.add_argument("--conditions", nargs="+", default=["A", "B", "C1", "C2"], help="any of A B C1 C2")
    ap.add_argument("--split", default="test", choices=["test", "dev"])
    ap.add_argument("--pilot", action="store_true", help="use data/benchmark/splits/pilot.txt (test split)")
    ap.add_argument("--tasks", help="file with one task_id per line")
    ap.add_argument("--limit", type=int, help="only the first N selected tasks")
    ap.add_argument("--trials", type=int, default=1, help="repetitions per task and condition")
    ap.add_argument("--out", required=True, help="output directory (episodes.jsonl + manifest)")
    a = ap.parse_args()
    ids = str(DATA_DIR / "splits" / "pilot.txt") if a.pilot else a.tasks
    split = "test" if a.pilot else a.split
    run(model_name=a.model, conditions=a.conditions, split=split, out_dir=Path(a.out), ids_file=ids,
        limit=a.limit, trials=a.trials)
