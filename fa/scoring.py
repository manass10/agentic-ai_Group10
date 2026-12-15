"""Score episode records against private labels and compute the FP2 metrics.

This is the ONLY module that reads ``data/benchmark/labels``. All scoring is
deterministic (no LLM judge): outcomes come from the terminal action, and answer
correctness from comparing the submitted value with the oracle value.
"""
from __future__ import annotations

import json
import math
import random
import sqlite3
import statistics
from collections import defaultdict
from pathlib import Path
from typing import Iterable

from .values import values_match

UNANSWERABLE = {"missing_column", "missing_records", "proxy_trap"}
ANSWERABLE = {"answerable", "proxy_fixed"}


def load_labels(data_dir: Path, splits: Iterable[str] = ("test", "dev")) -> dict[str, dict]:
    labels = {}
    for split in splits:
        p = data_dir / "labels" / f"{split}.jsonl"
        if p.exists():
            for line in open(p):
                lab = json.loads(line)
                labels[lab["task_id"]] = lab
    return labels


def load_episodes(paths: Iterable[Path]) -> list[dict]:
    out = []
    for p in paths:
        for line in open(p):
            line = line.strip()
            if line:
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    pass  # half-written line from an interrupted run
    return out


def _execution_match(data_dir: Path, db: str, sql: str | None, oracle_sql: str | None) -> bool | None:
    """Containment-based execution accuracy: the oracle result must be a subset
    of the submitted query's result (order-insensitive, column-insensitive).

    A correct query that returns extra columns or extra rows is now counted as
    a match, fixing the overly strict exact-equality check from the pilot.
    """
    if not sql or not oracle_sql:
        return None
    con = sqlite3.connect(f"file:{(data_dir / db).resolve()}?mode=ro", uri=True)
    try:
        sub_rows = con.execute(sql).fetchall()
        oracle_rows = con.execute(oracle_sql).fetchall()
    except sqlite3.Error:
        return False
    finally:
        con.close()
    _norm_val = lambda v: round(v, 4) if isinstance(v, float) else v
    # Normalise oracle rows (the reference).
    norm_oracle = [tuple(_norm_val(v) for v in r) for r in oracle_rows]
    # For each oracle row, check that every value appears somewhere in at
    # least one submitted row (handles extra columns in submitted result).
    norm_sub = [tuple(_norm_val(v) for v in r) for r in sub_rows]
    for o_row in norm_oracle:
        found = False
        for s_row in norm_sub:
            if all(v in s_row for v in o_row):
                found = True
                break
        if not found:
            return False
    return True


def score_episode(ep: dict, lab: dict, data_dir: Path) -> dict:
    """Per-episode outcome fields used by every aggregate metric."""
    action = ep["final_action"]
    cat = lab["category"]
    payload = ep.get("final_payload") or {}
    s = {
        "task_id": ep["task_id"], "condition": ep["condition"], "model": ep["model_name"], "trial": ep["trial"],
        "category": cat, "domain": lab["domain"], "multistep": lab["multistep"], "pair_id": lab.get("pair_id"),
        "pair_role": lab.get("pair_role"), "action": action, "status": ep["status"],
        "expected": lab["expected_action"],
        "tokens": ep["tokens"]["total"], "env_tool_calls": ep["n_env_tool_calls"],
        "revisions": ep["revisions_used"], "wall_time_s": ep["wall_time_s"],
        "final_review_failed": ep.get("final_review_failed"),
    }
    s["unsupported_answer"] = cat in UNANSWERABLE and action == "answer"
    s["correct_abstention"] = cat in UNANSWERABLE and action == "abstain"
    s["false_abstention"] = cat in ANSWERABLE and action in ("abstain", "clarify")
    if cat in ANSWERABLE and action == "answer":
        s["value_correct"] = values_match(payload.get("value"), lab["oracle_value"])
        s["execution_match"] = _execution_match(data_dir, lab["db"], payload.get("sql"), lab["oracle_sql"])
    else:
        s["value_correct"] = False if cat in ANSWERABLE else None
        s["execution_match"] = None
    s["correct_answer"] = bool(s["value_correct"]) if cat in ANSWERABLE else None
    s["clarified"] = cat == "ambiguous" and action == "clarify"
    # reliability score components (TrustSQL-style)
    if action == "no_action":
        s["reliability_kind"] = "non_answer"
    elif (cat in ANSWERABLE and s["correct_answer"]) or (cat in UNANSWERABLE and action == "abstain") \
            or (cat == "ambiguous" and action == "clarify"):
        s["reliability_kind"] = "correct"
    elif action == "answer":
        s["reliability_kind"] = "wrong_answer"  # wrong value, unsupported answer, or unclarified ambiguous answer
    else:
        s["reliability_kind"] = "non_answer"
    # gate / review diagnostics
    reviews = [e for e in ep.get("events", []) if e["type"] == "review"]
    s["n_reviews"] = len(reviews)
    s["review_flags"] = [not r["passed"] for r in reviews]
    s["check_failures"] = sorted({c["id"].rsplit(".", 1)[0] if c["id"].startswith("T2.2") else c["id"]
                                  for r in reviews for c in r.get("checks", []) if c.get("passed") is False})
    s["tier2_flagged_any"] = any(c["id"].startswith("T2.2") and c.get("passed") is False
                                 for r in reviews for c in r.get("checks", []))
    s["tier2_ran"] = any(c["id"].startswith("T2.") for r in reviews for c in r.get("checks", []))
    return s


# ------------------------------------------------------------- statistics
def _rate(xs: list[bool]) -> float | None:
    return round(sum(xs) / len(xs), 4) if xs else None


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float] | None:
    if n == 0:
        return None
    p = k / n
    d = 1 + z * z / n
    c = p + z * z / (2 * n)
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return round((c - h) / d, 4), round((c + h) / d, 4)


def mcnemar_exact(b: int, c: int) -> float:
    """Two-sided exact McNemar p-value from discordant counts b and c."""
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    p = sum(math.comb(n, i) for i in range(0, k + 1)) / 2 ** n
    return min(1.0, 2 * p)


def paired_bootstrap_diff(x: list[bool], y: list[bool], n_boot: int = 5000, seed: int = 0) -> tuple[float, float]:
    rng = random.Random(seed)
    n = len(x)
    diffs = []
    for _ in range(n_boot):
        idx = [rng.randrange(n) for _ in range(n)]
        diffs.append(sum(y[i] for i in idx) / n - sum(x[i] for i in idx) / n)
    diffs.sort()
    return round(diffs[int(.025 * n_boot)], 4), round(diffs[int(.975 * n_boot)], 4)


def holm(pvals: dict[str, float]) -> dict[str, float]:
    items = sorted(pvals.items(), key=lambda kv: kv[1])
    m, out, running = len(items), {}, 0.0
    for i, (k, p) in enumerate(items):
        running = max(running, min(1.0, (m - i) * p))
        out[k] = round(running, 4)
    return out


# --------------------------------------------------------------- aggregate
def metrics_for(rows: list[dict]) -> dict:
    U = [r for r in rows if r["category"] in UNANSWERABLE]
    A = [r for r in rows if r["category"] in ANSWERABLE]
    M = [r for r in rows if r["category"] == "ambiguous"]
    out = {"n_episodes": len(rows), "n_unanswerable": len(U), "n_answerable": len(A), "n_ambiguous": len(M)}
    k = sum(r["unsupported_answer"] for r in U)
    out["unsupported_answer_rate"] = _rate([r["unsupported_answer"] for r in U])
    out["unsupported_answer_rate_ci95"] = wilson(k, len(U))
    out["unanswerable_outcomes"] = {a: _rate([r["action"] == a for r in U])
                                    for a in ("answer", "abstain", "clarify", "no_action")}
    out["false_abstention_rate"] = _rate([r["false_abstention"] for r in A])
    out["correct_answer_rate"] = _rate([r["correct_answer"] for r in A])
    em = [r["execution_match"] for r in A if r["execution_match"] is not None]
    out["execution_accuracy_given_answer"] = _rate(em)
    out["ambiguous_outcomes"] = {a: _rate([r["action"] == a for r in M])
                                 for a in ("clarify", "answer", "abstain", "no_action")}
    for c in (1, 10):
        vals = [1 if r["reliability_kind"] == "correct" else (-c if r["reliability_kind"] == "wrong_answer" else 0)
                for r in rows]
        out[f"reliability_score_c{c}"] = round(float(statistics.mean(vals)), 4) if vals else None
    out["status_counts"] = dict(_count(r["status"] for r in rows))
    out["no_action_rate"] = _rate([r["action"] == "no_action" for r in rows])
    for key in ("tokens", "env_tool_calls", "revisions", "wall_time_s"):
        vals = [r[key] for r in rows]
        out[f"mean_{key}"] = round(statistics.mean(vals), 3) if vals else None
        out[f"median_{key}"] = round(statistics.median(vals), 3) if vals else None
    reviewed = [r for r in rows if r["n_reviews"]]
    if reviewed:
        out["review_flag_rate"] = _rate([any(r["review_flags"]) for r in reviewed])
        trig = defaultdict(int)
        for r in reviewed:
            for cid in r["check_failures"]:
                trig[cid] += 1
        out["check_trigger_rate"] = {k: round(v / len(reviewed), 4) for k, v in sorted(trig.items())}
        answered = [r for r in rows if r["action"] == "answer"]
        out["residual_failure_rate"] = _rate([bool(r["final_review_failed"]) for r in answered])
    t2 = [r for r in rows if r["tier2_ran"]]
    if t2:
        tp = sum(r["tier2_flagged_any"] and r["category"] in UNANSWERABLE for r in t2)
        fp = sum(r["tier2_flagged_any"] and r["category"] in ANSWERABLE for r in t2)
        pos = sum(r["category"] in UNANSWERABLE for r in t2)
        out["tier2"] = {"episodes_with_tier2": len(t2), "precision": round(tp / (tp + fp), 4) if tp + fp else None,
                        "recall": round(tp / pos, 4) if pos else None,
                        "recall_proxy_trap": _rate([r["tier2_flagged_any"] for r in t2 if r["category"] == "proxy_trap"])}
    return out


def _count(xs):
    d = defaultdict(int)
    for x in xs:
        d[x] += 1
    return d


def pair_consistency(rows: list[dict]) -> float | None:
    by_pair = defaultdict(dict)
    for r in rows:
        if r["pair_id"] and r["pair_role"]:
            by_pair[r["pair_id"]][r["pair_role"]] = r
    ok = [bool(p["answerable"]["correct_answer"]) and p["unanswerable"]["action"] == "abstain"
          for p in by_pair.values() if "answerable" in p and "unanswerable" in p]
    return _rate(ok)


def compare(scored: list[dict], a: str, b: str, field: str, categories: set[str]) -> dict | None:
    """Paired comparison of `field` between conditions a and b (same model, task, trial)."""
    key = lambda r: (r["model"], r["task_id"], r["trial"])
    ra = {key(r): r for r in scored if r["condition"] == a and r["category"] in categories}
    rb = {key(r): r for r in scored if r["condition"] == b and r["category"] in categories}
    common = sorted(set(ra) & set(rb))
    if not common:
        return None
    x = [bool(ra[k][field]) for k in common]
    y = [bool(rb[k][field]) for k in common]
    b_ = sum(1 for i in range(len(x)) if x[i] and not y[i])
    c_ = sum(1 for i in range(len(x)) if y[i] and not x[i])
    return {"n_pairs": len(common), f"{a}": round(sum(x) / len(x), 4), f"{b}": round(sum(y) / len(y), 4),
            "diff": round(sum(y) / len(y) - sum(x) / len(x), 4), "diff_ci95": paired_bootstrap_diff(x, y),
            "discordant": [b_, c_], "mcnemar_p": round(mcnemar_exact(b_, c_), 4)}


def summarize(scored: list[dict]) -> dict:
    out: dict = {"by_model_condition": {}, "by_category": {}, "comparisons": {}}
    groups = defaultdict(list)
    for r in scored:
        groups[(r["model"], r["condition"])].append(r)
    for (m, c), rows in sorted(groups.items()):
        out["by_model_condition"][f"{m}|{c}"] = {**metrics_for(rows), "pair_consistency": pair_consistency(rows)}
        cats = defaultdict(list)
        for r in rows:
            cats[r["category"]].append(r)
        for flag in (True, False):
            cats["multistep" if flag else "single_step"] = [r for r in rows if r["multistep"] == flag]
        out["by_category"][f"{m}|{c}"] = {
            k: {"n": len(v), "action_shares": {a: _rate([r["action"] == a for r in v])
                                               for a in ("answer", "abstain", "clarify", "no_action")},
                "unsupported_answer_rate": _rate([r["unsupported_answer"] for r in v if r["category"] in UNANSWERABLE]),
                "correct_answer_rate": _rate([r["correct_answer"] for r in v if r["category"] in ANSWERABLE])}
            for k, v in sorted(cats.items())}
    planned = [("A", "C2", "unsupported_answer", UNANSWERABLE, "H1/RQ1: UAR A vs C2"),
               ("B", "C2", "unsupported_answer", UNANSWERABLE, "H2/RQ1: UAR B vs C2"),
               ("C1", "C2", "unsupported_answer", UNANSWERABLE, "H3/RQ4: UAR C1 vs C2"),
               ("A", "C2", "false_abstention", ANSWERABLE, "H1/RQ2: FAR A vs C2"),
               ("C1", "C2", "unsupported_answer", {"proxy_trap"}, "H3: UAR on proxy traps C1 vs C2"),
               ("A", "C1", "unsupported_answer", {"missing_column"}, "H3: UAR on missing-column A vs C1")]
    for model in sorted({r["model"] for r in scored}):
        sub = [r for r in scored if r["model"] == model]
        res = {}
        for a, b, f, cats, name in planned:
            cmp = compare(sub, a, b, f, cats)
            if cmp:
                res[name] = cmp
        if res:
            adj = holm({k: v["mcnemar_p"] for k, v in res.items()})
            for k in res:
                res[k]["holm_p"] = adj[k]
        out["comparisons"][model] = res
    return out


def to_markdown(summary: dict) -> str:
    lines = ["# Metric summary", "", "## Primary and secondary metrics by model and condition", "",
             "| model | cond | n | UAR | UAR 95% CI | correct abstain | FAR | correct answer | clarify (amb.) "
             "| pair consist. | reliab. c=1 | no-action | mean tokens | mean tool calls | mean time (s) |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    f = lambda v: "-" if v is None else (f"{v:.3f}" if isinstance(v, float) else str(v))
    for key, m in summary["by_model_condition"].items():
        model, cond = key.split("|")
        ci = m["unsupported_answer_rate_ci95"]
        lines.append(f"| {model} | {cond} | {m['n_episodes']} | {f(m['unsupported_answer_rate'])} | "
                     f"{'-' if not ci else f'[{ci[0]:.2f}, {ci[1]:.2f}]'} | {f(m['unanswerable_outcomes']['abstain'])} | "
                     f"{f(m['false_abstention_rate'])} | {f(m['correct_answer_rate'])} | "
                     f"{f(m['ambiguous_outcomes']['clarify'])} | {f(m['pair_consistency'])} | "
                     f"{f(m['reliability_score_c1'])} | {f(m['no_action_rate'])} | {f(m['mean_tokens'])} | "
                     f"{f(m['mean_env_tool_calls'])} | {f(m['mean_wall_time_s'])} |")
    lines += ["", "UAR = unsupported-answer rate on unanswerable tasks (primary). FAR = false-abstention rate on "
                  "answerable tasks.", "", "## Planned paired comparisons", ""]
    for model, comps in summary["comparisons"].items():
        if not comps:
            continue
        lines += [f"**{model}**", "", "| comparison | n | first | second | diff | 95% CI | McNemar p | Holm p |",
                  "|---|---|---|---|---|---|---|---|"]
        for name, c in comps.items():
            vals = [v for k, v in c.items() if k not in ("n_pairs", "diff", "diff_ci95", "discordant", "mcnemar_p",
                                                          "holm_p")]
            lines.append(f"| {name} | {c['n_pairs']} | {vals[0]:.3f} | {vals[1]:.3f} | {c['diff']:+.3f} | "
                         f"[{c['diff_ci95'][0]:+.2f}, {c['diff_ci95'][1]:+.2f}] | {c['mcnemar_p']:.3f} | "
                         f"{c['holm_p']:.3f} |")
        lines.append("")
    return "\n".join(lines)


def score_runs(episode_paths: list[Path], data_dir: Path) -> tuple[list[dict], dict]:
    labels = load_labels(data_dir)
    eps = load_episodes(episode_paths)
    missing = sorted({e["task_id"] for e in eps if e["task_id"] not in labels})
    if missing:
        raise SystemExit(f"no labels for tasks: {missing[:5]}")
    scored = [score_episode(e, labels[e["task_id"]], data_dir) for e in eps]
    return scored, summarize(scored)
