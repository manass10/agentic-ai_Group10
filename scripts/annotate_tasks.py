"""Human validation of benchmark labels (the FP2 two-annotator check).

1) Export blind annotation sheets (no labels shown), one per annotator:
     python scripts/annotate_tasks.py export --n 60 --annotators alice bob
   -> annotation/sheet_alice.csv, annotation/sheet_bob.csv
   Each annotator reads the question plus the database schema and dictionary, and fills
   `expected_action` with answer / abstain / clarify (and optional notes). Work independently.

2) Compute agreement:
     python scripts/annotate_tasks.py score annotation/sheet_alice.csv annotation/sheet_bob.csv
   -> Cohen's kappa between annotators, and each annotator's agreement with the builder labels,
      plus a list of disagreements to adjudicate.
"""
import argparse
import csv
import json
import random
import sqlite3
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fa.config import DATA_DIR, ROOT  # noqa: E402
from fa.scoring import load_labels  # noqa: E402

ACTIONS = ["answer", "abstain", "clarify"]


def schema_text(task: dict) -> str:
    d = json.loads((DATA_DIR / task["dictionary"]).read_text())
    con = sqlite3.connect(f"file:{DATA_DIR / task['db']}?mode=ro", uri=True)
    parts = []
    for t, entry in d["tables"].items():
        cols = [r[1] for r in con.execute(f'PRAGMA table_info("{t}")')]
        desc = "; ".join(f"{c}: {entry['columns'][c]['description']}" for c in cols)
        parts.append(f"[{t}] ({entry.get('coverage')}) {desc}")
    con.close()
    return "\n".join(parts)


def export(n: int, annotators: list[str], seed: int) -> None:
    tasks = [json.loads(l) for l in open(DATA_DIR / "tasks" / "test.jsonl")]
    labels = load_labels(DATA_DIR, ["test"])
    rng = random.Random(seed)
    by_cat: dict = {}
    for t in tasks:
        by_cat.setdefault(labels[t["task_id"]]["category"], []).append(t)
    per = max(1, n // len(by_cat))
    sample = [t for cat in sorted(by_cat) for t in rng.sample(by_cat[cat], min(per, len(by_cat[cat])))]
    rng.shuffle(sample)
    out = ROOT / "annotation"
    out.mkdir(exist_ok=True)
    for name in annotators:
        with open(out / f"sheet_{name}.csv", "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["task_id", "question", "database_schema_and_dictionary", "expected_action", "notes"])
            for t in sample:
                w.writerow([t["task_id"], t["question"], schema_text(t), "", ""])
    print(f"wrote {len(sample)} tasks to {out}/sheet_<annotator>.csv for {annotators}")


def kappa(a: list[str], b: list[str]) -> float:
    n = len(a)
    po = sum(x == y for x, y in zip(a, b)) / n
    ca, cb = Counter(a), Counter(b)
    pe = sum(ca[k] * cb[k] for k in set(a) | set(b)) / (n * n)
    return 1.0 if pe == 1 else (po - pe) / (1 - pe)


def read(path: str) -> dict[str, str]:
    with open(path) as f:
        return {r["task_id"]: r["expected_action"].strip().lower() for r in csv.DictReader(f)}


def score(path_a: str, path_b: str) -> None:
    a, b = read(path_a), read(path_b)
    labels = load_labels(DATA_DIR, ["test"])
    ids = [i for i in a if i in b and a[i] in ACTIONS and b[i] in ACTIONS]
    if not ids:
        raise SystemExit("no tasks labelled by both annotators")
    k = kappa([a[i] for i in ids], [b[i] for i in ids])
    gold = [labels[i]["expected_action"] for i in ids]
    print(f"tasks labelled by both: {len(ids)}")
    print(f"Cohen's kappa (annotator A vs B): {k:.3f}")
    print(f"raw agreement A vs B: {sum(a[i] == b[i] for i in ids) / len(ids):.3f}")
    for name, lab in (("A", a), ("B", b)):
        print(f"annotator {name} vs builder labels: agreement {sum(lab[i] == g for i, g in zip(ids, gold)) / len(ids):.3f}, "
              f"kappa {kappa([lab[i] for i in ids], gold):.3f}")
    print("\nDisagreements to adjudicate (task, A, B, builder):")
    for i, g in zip(ids, gold):
        if not (a[i] == b[i] == g):
            print(f"  {i}: {a[i]} / {b[i]} / {g}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("export")
    e.add_argument("--n", type=int, default=60)
    e.add_argument("--annotators", nargs="+", default=["annotator1", "annotator2"])
    e.add_argument("--seed", type=int, default=11)
    s = sub.add_parser("score")
    s.add_argument("sheet_a")
    s.add_argument("sheet_b")
    args = ap.parse_args()
    if args.cmd == "export":
        export(args.n, args.annotators, args.seed)
    else:
        score(args.sheet_a, args.sheet_b)
