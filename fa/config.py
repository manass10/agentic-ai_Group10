"""Configuration loading and model-client construction."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
from pathlib import Path

import yaml

from .llm import OllamaClient, StubClient
from .review import CONDITIONS
from .stub_policies import POLICIES

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT / "configs"
DATA_DIR = ROOT / "data" / "benchmark"


def load_yaml(name: str) -> dict:
    with open(CONFIG_DIR / name) as f:
        return yaml.safe_load(f)


def load_all() -> dict:
    exp = load_yaml("experiment.yaml")
    models = load_yaml("models.yaml")
    conds = load_yaml("conditions.yaml")
    for c, spec in conds.items():  # configs/conditions.yaml must agree with the code
        assert CONDITIONS[c] == spec["review"], f"condition {c} mismatch"
    return {"experiment": exp, "models": models, "conditions": conds}


def config_hash(cfg: dict) -> str:
    return hashlib.sha256(json.dumps(cfg, sort_keys=True).encode()).hexdigest()[:12]


def git_commit() -> str | None:
    try:
        return subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT,
                                       stderr=subprocess.DEVNULL).decode().strip()
    except Exception:
        return None


def make_client(model_name: str, cfg: dict):
    spec = cfg["models"][model_name]
    if spec["backend"] == "stub":
        return StubClient(POLICIES[spec["policy"]])
    if spec["backend"] == "ollama":
        exp = cfg["experiment"]
        host = os.environ.get(exp["ollama"]["host_env"], exp["ollama"]["default_host"])
        d = exp["decoding"]
        return OllamaClient(host=host, tag=spec["tag"], think=spec.get("think"), temperature=d["temperature"],
                            seed=d["seed"], num_predict=d["num_predict"], num_ctx=d["num_ctx"],
                            request_timeout_s=exp["ollama"]["request_timeout_s"])
    raise ValueError(f"unknown backend {spec['backend']}")
