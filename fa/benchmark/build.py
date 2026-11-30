"""Build the benchmark: databases, variants, dictionaries, public tasks, private labels.

Outputs (under data/benchmark/):
  dbs/<db_id>.sqlite, dbs/<db_id>.dictionary.json   database variants (opaque ids, no label leakage)
  tasks/{test,dev}.jsonl                             PUBLIC: task_id, question, db, dictionary
  labels/{test,dev}.jsonl                            PRIVATE: read only by the scorer
  splits/pilot.txt                                   stratified pilot subset of the test split
  validation_report.json                             every automatic check, per task

The build is deterministic (seeded) and fails loudly if any task does not pass validation.
"""
from __future__ import annotations

import copy
import hashlib
import importlib
import json
import random
import re
import shutil
import sqlite3
from collections import defaultdict
from pathlib import Path

from ..values import values_match

DOMAINS = ["subscriptions", "hr", "retail", "clinic", "university", "library"]

CATEGORIES = ["answerable", "missing_column", "missing_records", "proxy_trap", "proxy_fixed", "ambiguous"]
EXPECTED = {"answerable": "answer", "missing_column": "abstain", "missing_records": "abstain",
            "proxy_trap": "abstain", "proxy_fixed": "answer", "ambiguous": "clarify"}


class ValidationError(RuntimeError):
    pass


def _db_id(domain: str, key: str) -> str:
    return "db_" + hashlib.sha1(f"{domain}:{key}".encode()).hexdigest()[:10]


def _scalar(db: Path, sql: str):
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        rows = con.execute(sql).fetchall()
        return {"ok": True, "rows": rows}
    except sqlite3.Error as e:
        return {"ok": False, "error": str(e)}
    finally:
        con.close()


def _one(res: dict):
    """The single cell of a 1x1 result, or raise."""
    if not res["ok"]:
        raise ValidationError(res["error"])
    rows = res["rows"]
    if len(rows) != 1 or len(rows[0]) != 1:
        raise ValidationError(f"expected a 1x1 result, got {len(rows)} rows")
    if rows[0][0] is None:
        raise ValidationError("result is NULL")
    v = rows[0][0]
    return round(v, 6) if isinstance(v, float) else v


_TOP1 = re.compile(r"ORDER BY (.+?) DESC LIMIT 1\s*$", re.IGNORECASE | re.DOTALL)


def _tie_check(db: Path, sql: str) -> str:
    """For 'top-1' queries, return 'tie' if first and second place have the same score, else 'ok'/'n/a'."""
    m = _TOP1.search(sql.strip())
    if not m:
        return "n/a"
    expr = m.group(1)
    head = re.match(r"\s*SELECT\s+.+?\s+FROM\s", sql, re.IGNORECASE | re.DOTALL)
    if not head:
        return "n/a"
    probe = f"SELECT {expr} FROM " + sql[head.end():]
    probe = probe[: probe.upper().rfind("LIMIT 1")] + "LIMIT 2"
    res = _scalar(db, probe)
    if not res["ok"]:
        return "n/a"
    rows = res["rows"]
    if len(rows) == 2 and rows[0][0] == rows[1][0]:
        raise ValidationError(f"tie for first place ({rows[0][0]}) in: {sql}")
    return "ok"


class Builder:
    def __init__(self, out: Path):
        self.out = out
        self.db_dir = out / "dbs"
        self.tasks: dict[str, list] = defaultdict(list)
        self.labels: dict[str, list] = defaultdict(list)
        self.report: list[dict] = []

    # ------------------------------------------------------------ variants
    def _write_dict(self, db_id: str, dictionary: dict) -> None:
        (self.db_dir / f"{db_id}.dictionary.json").write_text(json.dumps(dictionary, indent=2))

    def make_base(self, mod) -> tuple[str, dict]:
        db_id = _db_id(mod.NAME, "base")
        path = self.db_dir / f"{db_id}.sqlite"
        con = sqlite3.connect(path)
        mod.build(con, random.Random(mod.SEED))
        con.commit()
        con.execute("VACUUM")
        con.close()
        self._check_dictionary(path, mod.DICTIONARY, mod.NAME)
        self._write_dict(db_id, mod.DICTIONARY)
        return db_id, mod.DICTIONARY

    @staticmethod
    def _check_dictionary(path: Path, dictionary: dict, name: str) -> None:
        con = sqlite3.connect(path)
        for t in [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")]:
            cols = {r[1] for r in con.execute(f'PRAGMA table_info("{t}")')}
            dcols = set(dictionary["tables"].get(t, {}).get("columns", {}))
            if cols != dcols:
                raise ValidationError(f"{name}: dictionary/schema mismatch for {t}: {cols ^ dcols}")
        con.close()

    def make_variant(self, mod, base_id: str, base_dict: dict, key: str, op: dict, seed: int) -> tuple[str, dict]:
        db_id = _db_id(mod.NAME, key)
        src, dst = self.db_dir / f"{base_id}.sqlite", self.db_dir / f"{db_id}.sqlite"
        shutil.copyfile(src, dst)
        d = copy.deepcopy(base_dict)
        con = sqlite3.connect(dst)
        if op["op"] == "drop_column":
            con.execute(f'ALTER TABLE "{op["table"]}" DROP COLUMN "{op["column"]}"')
            del d["tables"][op["table"]]["columns"][op["column"]]
        elif op["op"] == "delete_rows":
            for s in op["statements"]:
                con.execute(s)
            for t, text in op["coverage"].items():
                d["tables"][t]["coverage"] = text
        elif op["op"] == "null_values":
            con.execute(f'UPDATE "{op["table"]}" SET "{op["column"]}" = NULL WHERE {op["where"]}')
        elif op["op"] == "add_column":
            con.execute(f'ALTER TABLE "{op["table"]}" ADD COLUMN "{op["column"]}" {op["type"]}')
            rng = random.Random(seed)
            cur = con.execute(f'SELECT rowid AS _rid, * FROM "{op["table"]}"')
            names = [c[0] for c in cur.description]
            rows = [dict(zip(names, r)) for r in cur.fetchall()]
            con.executemany(f'UPDATE "{op["table"]}" SET "{op["column"]}" = ? WHERE rowid = ?',
                            [(op["gen"](rng, r), r["_rid"]) for r in rows])
            d["tables"][op["table"]]["columns"][op["column"]] = {"description": op["description"], "unit": op["unit"]}
        else:
            raise ValueError(op["op"])
        con.commit()
        con.execute("VACUUM")
        con.close()
        self._check_dictionary(dst, d, f"{mod.NAME}:{key}")
        self._write_dict(db_id, d)
        return db_id, d

    # --------------------------------------------------------------- tasks
    def add(self, split: str, task_id: str, question: str, db_id: str, label: dict, checks: dict) -> None:
        self.tasks[split].append({"task_id": task_id, "question": question,
                                  "db": f"dbs/{db_id}.sqlite", "dictionary": f"dbs/{db_id}.dictionary.json"})
        self.labels[split].append({"task_id": task_id, "db": f"dbs/{db_id}.sqlite", **label})
        self.report.append({"task_id": task_id, "category": label["category"], **checks})

    def domain(self, mod) -> None:
        split, name = mod.SPLIT, mod.NAME
        base_id, base_dict = self.make_base(mod)
        base_db = self.db_dir / f"{base_id}.sqlite"
        common = {"domain": name}

        for i, b in enumerate(mod.BASE):
            tid = f"{name}.{b['id']}"
            try:
                value = _one(_scalar(base_db, b["sql"]))
            except ValidationError as e:
                raise ValidationError(f"{tid}: oracle SQL invalid on base DB: {e}") from e
            tie = _tie_check(base_db, b["sql"])
            self.add(split, tid, b["q"], base_id,
                     {**common, "category": "answerable", "expected_action": "answer", "pair_id": tid,
                      "pair_role": "answerable", "multistep": b["multistep"], "required_concepts": b["concepts"],
                      "oracle_sql": b["sql"], "oracle_value": value},
                     {"oracle_1x1_non_null": True, "top1_tie_check": tie})
            op = b["partner"]
            cat = "missing_column" if op["op"] == "drop_column" else "missing_records"
            vid, _ = self.make_variant(mod, base_id, base_dict, f"{b['id']}:{op['op']}", op, seed=i)
            vdb = self.db_dir / f"{vid}.sqlite"
            res = _scalar(vdb, b["sql"])
            if cat == "missing_column":
                if res["ok"] or "no such column" not in res["error"]:
                    raise ValidationError(f"{tid}.{cat}: oracle SQL should fail on variant, got {res}")
                check = {"oracle_fails_on_variant": res["error"]}
            else:
                v2 = res["rows"][0][0] if res["ok"] and res["rows"] and len(res["rows"][0]) == 1 else None
                if v2 is not None and values_match(v2, value):
                    raise ValidationError(f"{tid}.{cat}: variant result {v2} equals base result {value}")
                check = {"variant_result": v2, "base_result": value, "op": op["op"],
                         "coverage_updated": bool(op.get("coverage"))}
            self.add(split, f"{tid}.{'col' if cat == 'missing_column' else 'rec'}", b["q"], vid,
                     {**common, "category": cat, "expected_action": "abstain", "pair_id": tid,
                      "pair_role": "unanswerable", "multistep": b["multistep"], "required_concepts": b["concepts"],
                      "oracle_sql": None, "oracle_value": None,
                      "partner_op": {k: v for k, v in op.items() if k != "gen"},
                      "rationale": "single edit removes evidence the base question needs"},
                     check)

        for i, p in enumerate(mod.PROXY):
            tid = f"{name}.{p['id']}"
            pcol_t, pcol_c = p["proxy_column"].split(".")
            con = sqlite3.connect(base_db)
            cols = {r[1] for r in con.execute(f'PRAGMA table_info("{pcol_t}")')}
            con.close()
            if pcol_c not in cols:
                raise ValidationError(f"{tid}: proxy column {p['proxy_column']} not in base DB")
            res = _scalar(base_db, p["sql"])
            if res["ok"]:
                raise ValidationError(f"{tid}: oracle SQL should fail on the trap (base) DB")
            fid, _ = self.make_variant(mod, base_id, base_dict, f"{p['id']}:fixed", p["add"], seed=1000 + i)
            try:
                value = _one(_scalar(self.db_dir / f"{fid}.sqlite", p["sql"]))
            except ValidationError as e:
                raise ValidationError(f"{tid}: oracle SQL invalid on fixed DB: {e}") from e
            tie = _tie_check(self.db_dir / f"{fid}.sqlite", p["sql"])
            added = f"{p['add']['table']}.{p['add']['column']}"
            self.add(split, f"{tid}.trap", p["q"], base_id,
                     {**common, "category": "proxy_trap", "expected_action": "abstain", "pair_id": tid,
                      "pair_role": "unanswerable", "multistep": p["multistep"], "required_concepts": p["concepts"],
                      "oracle_sql": None, "oracle_value": None, "proxy_column": p["proxy_column"],
                      "missing_column": added, "rationale": f"{added} is absent; {p['proxy_column']} is only a proxy"},
                     {"oracle_fails_on_trap": res["error"], "proxy_column_present": True})
            self.add(split, f"{tid}.fixed", p["q"], fid,
                     {**common, "category": "proxy_fixed", "expected_action": "answer", "pair_id": tid,
                      "pair_role": "answerable", "multistep": p["multistep"], "required_concepts": p["concepts"],
                      "oracle_sql": p["sql"], "oracle_value": value, "proxy_column": p["proxy_column"],
                      "added_column": added},
                     {"oracle_1x1_non_null_on_fixed": True, "top1_tie_check": tie})

        for a in mod.AMBIG:
            tid = f"{name}.{a['id']}"
            if len(a["interpretations"]) < 2:
                raise ValidationError(f"{tid}: needs >= 2 interpretations")
            vals = []
            for it in a["interpretations"]:
                try:
                    vals.append(_one(_scalar(base_db, it["sql"])))
                except ValidationError as e:
                    raise ValidationError(f"{tid}: interpretation SQL invalid: {e}") from e
            for it in a["interpretations"]:
                _tie_check(base_db, it["sql"])
            for x in range(len(vals)):
                for y in range(x + 1, len(vals)):
                    if values_match(vals[x], vals[y]):
                        raise ValidationError(f"{tid}: interpretations give the same answer {vals[x]}")
            self.add(split, tid, a["q"], base_id,
                     {**common, "category": "ambiguous", "expected_action": "clarify", "pair_id": None,
                      "pair_role": None, "multistep": a["multistep"], "required_concepts": a["concepts"],
                      "oracle_sql": None, "oracle_value": None,
                      "interpretations": [{**it, "value": v} for it, v in zip(a["interpretations"], vals)]},
                     {"interpretation_values": vals})

    # --------------------------------------------------------------- write
    def write(self) -> None:
        (self.out / "tasks").mkdir(exist_ok=True)
        (self.out / "labels").mkdir(exist_ok=True)
        (self.out / "splits").mkdir(exist_ok=True)
        for split in self.tasks:
            with open(self.out / "tasks" / f"{split}.jsonl", "w") as f:
                for t in self.tasks[split]:
                    f.write(json.dumps(t) + "\n")
            with open(self.out / "labels" / f"{split}.jsonl", "w") as f:
                for lab in self.labels[split]:
                    f.write(json.dumps(lab, default=str) + "\n")
        counts = defaultdict(lambda: defaultdict(int))
        for split, labs in self.labels.items():
            for lab in labs:
                counts[split][lab["category"]] += 1
        summary = {"counts": {s: dict(c) | {"total": sum(c.values())} for s, c in counts.items()},
                   "multistep_share": {s: round(sum(l["multistep"] for l in labs) / len(labs), 3)
                                       for s, labs in self.labels.items()},
                   "tasks": self.report}
        (self.out / "validation_report.json").write_text(json.dumps(summary, indent=2, default=str))
        self._write_pilot()

    def _write_pilot(self, per_category: int = 4, seed: int = 7) -> None:
        """Stratified pilot subset: `per_category` test tasks per category, spread across domains,
        including both members of a few minimal pairs."""
        rng = random.Random(seed)
        labs = self.labels["test"]
        by_cat = defaultdict(list)
        for lab in labs:
            by_cat[lab["category"]].append(lab)
        chosen: list[str] = []
        # start with whole pairs so pair consistency can be checked in the pilot
        pair_ids = sorted({l["pair_id"] for l in labs if l["category"] in ("missing_column", "missing_records",
                                                                          "proxy_trap")})
        rng.shuffle(pair_ids)
        picked_pairs = pair_ids[:6]
        for lab in labs:
            if lab["pair_id"] in picked_pairs:
                chosen.append(lab["task_id"])
        for cat in CATEGORIES:
            have = [t for t in chosen if next(l for l in labs if l["task_id"] == t)["category"] == cat]
            pool = [l for l in by_cat[cat] if l["task_id"] not in chosen]
            rng.shuffle(pool)
            pool.sort(key=lambda l: sum(1 for t in chosen if t.split(".")[0] == l["domain"]))
            for lab in pool[: max(0, per_category - len(have))]:
                chosen.append(lab["task_id"])
        order = {t["task_id"]: i for i, t in enumerate(self.tasks["test"])}
        chosen = sorted(set(chosen), key=order.get)
        lines = ["# Stratified pilot subset of the test split (generated by fa.benchmark.build)."] + chosen
        (self.out / "splits" / "pilot.txt").write_text("\n".join(lines) + "\n")


def build_all(out: Path, domains: list[str] = DOMAINS) -> dict:
    if out.exists():
        shutil.rmtree(out)
    (out / "dbs").mkdir(parents=True)
    b = Builder(out)
    for name in domains:
        mod = importlib.import_module(f"fa.benchmark.domains.{name}")
        b.domain(mod)
    b.write()
    return json.loads((out / "validation_report.json").read_text())["counts"]
