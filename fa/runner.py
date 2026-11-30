"""Experiment runner: tasks x conditions x trials -> one JSONL record per episode.

Records are appended and fsync'd after every episode, so an interrupted run
(e.g. a Colab session timeout) resumes from the first unfinished episode.
"""
from __future__ import annotations

import json
import os
import platform
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from . import __version__
from .config import DATA_DIR, config_hash, git_commit, load_all, make_client
from .episode import run_episode


def load_public_tasks(split: str, data_dir: Path = DATA_DIR) -> list[dict]:
    path = data_dir / "tasks" / f"{split}.jsonl"
    with open(path) as f:
        return [json.loads(line) for line in f if line.strip()]


def select_tasks(tasks: list[dict], ids_file: str | None, limit: int | None) -> list[dict]:
    if ids_file:
        wanted = [l.strip() for l in Path(ids_file).read_text().splitlines() if l.strip() and not l.startswith("#")]
        by_id = {t["task_id"]: t for t in tasks}
        missing = [i for i in wanted if i not in by_id]
        if missing:
            raise SystemExit(f"task ids not found in split: {missing[:5]}")
        tasks = [by_id[i] for i in wanted]
    return tasks[:limit] if limit else tasks


def _done_keys(path: Path) -> set[tuple]:
    keys = set()
    if path.exists():
        with open(path) as f:
            for line in f:
                try:
                    r = json.loads(line)
                    keys.add((r["model_name"], r["condition"], r["task_id"], r["trial"]))
                except (json.JSONDecodeError, KeyError):
                    continue  # a half-written last line from a crash is ignored and redone
    return keys


def run(*, model_name: str, conditions: list[str], split: str, out_dir: Path, ids_file: str | None = None,
        limit: int | None = None, trials: int = 1, data_dir: Path = DATA_DIR, quiet: bool = False) -> Path:
    cfg = load_all()
    for c in conditions:
        if c not in cfg["conditions"]:
            raise SystemExit(f"unknown condition {c}; choose from {list(cfg['conditions'])}")
    tasks = select_tasks(load_public_tasks(split, data_dir), ids_file, limit)
    llm = make_client(model_name, cfg)
    model_spec = cfg["models"][model_name]
    limits = cfg["experiment"]["limits"]
    model_cfg = {"name": model_name, **model_spec, "decoding": cfg["experiment"]["decoding"]}
    if hasattr(llm, "model_info"):
        model_cfg["server_model_info"] = llm.model_info()

    out_dir.mkdir(parents=True, exist_ok=True)
    episodes_path = out_dir / "episodes.jsonl"
    run_meta = {"run_name": out_dir.name, "model_name": model_name, "split": split,
                "config_hash": config_hash(cfg), "git_commit": git_commit(), "harness_version": __version__}
    manifest = {**run_meta, "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "conditions": conditions, "trials": trials, "n_tasks": len(tasks),
                "task_ids": [t["task_id"] for t in tasks], "model": model_cfg, "limits": limits,
                "server_version": llm.server_version(), "python": sys.version.split()[0],
                "platform": platform.platform()}
    (out_dir / f"manifest_{model_name}.json").write_text(json.dumps(manifest, indent=2, default=str))

    done = _done_keys(episodes_path)
    todo = [(c, t, k) for c in conditions for t in tasks for k in range(1, trials + 1)
            if (model_name, c, t["task_id"], k) not in done]
    if not quiet:
        print(f"{len(todo)} episodes to run ({len(done)} already done) -> {episodes_path}")
    with open(episodes_path, "a") as f:
        for i, (cond, task, trial) in enumerate(todo, 1):
            t0 = time.monotonic()
            rec = run_episode(task=task, condition=cond, trial=trial, llm=llm, model_cfg=model_cfg, limits=limits,
                              data_dir=data_dir, run_meta=run_meta)
            f.write(json.dumps(rec, default=str) + "\n")
            f.flush()
            os.fsync(f.fileno())
            if not quiet:
                print(f"[{i}/{len(todo)}] {cond:>2} {task['task_id']:<14} -> {rec['final_action']:<9} "
                      f"status={rec['status']:<9} {time.monotonic() - t0:6.1f}s tokens={rec['tokens']['total']}")
    return episodes_path
