"""Compute FP2 metrics from saved episode records.

Usage:
  python scripts/compute_metrics.py results/pilot            # a run directory
  python scripts/compute_metrics.py results/a results/b      # several directories / episodes.jsonl files

Writes <first dir>/metrics_summary.json, metrics_summary.md and scored_episodes.csv, and prints the table.
"""
import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fa.config import DATA_DIR  # noqa: E402
from fa.scoring import score_runs, to_markdown  # noqa: E402

if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    paths = []
    for arg in sys.argv[1:]:
        p = Path(arg)
        paths.append(p / "episodes.jsonl" if p.is_dir() else p)
    scored, summary = score_runs(paths, DATA_DIR)
    out = paths[0].parent
    (out / "metrics_summary.json").write_text(json.dumps(summary, indent=2))
    md = to_markdown(summary)
    (out / "metrics_summary.md").write_text(md)
    cols = [k for k in scored[0] if not isinstance(scored[0][k], list)]
    with open(out / "scored_episodes.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(scored)
    print(md)
    print(f"\nwrote {out}/metrics_summary.json, metrics_summary.md, scored_episodes.csv")
