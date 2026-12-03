"""Evaluation against reference competitor lists, with stage-loss attribution.

For every reference competitor that is missing from the top 25 the report says where it
was lost: not_in_inventory, not_in_pool, dropped, rejected:<reason>, ranked_below_limit.
Each cause has a different fix, so this is the main tool for improving the pipeline.
"""

import csv
import json
from collections import Counter, defaultdict

from ..core import text
from ..config import BENCHMARKS


def references(folder=BENCHMARKS):
    groups = defaultdict(list)
    negatives = defaultdict(list)
    peers = folder / "supplied-peers.json"
    if peers.exists():
        for target, items in json.loads(peers.read_text(encoding="utf-8")).items():
            groups[target].extend([list(g) if isinstance(g, list) else [g] for g in items])
    expected = folder / "expected-lists.json"
    if expected.exists():
        for target, items in json.loads(expected.read_text(encoding="utf-8")).items():
            for names in items:
                if not any(text.name_key(names[0]) in {text.name_key(n) for n in g} for g in groups[target]):
                    groups[target].append(list(names))
        semantic = folder / "semantic_benchmark.csv"
    if semantic.exists():
        with semantic.open(encoding="utf-8", newline="") as handle:
            for row in csv.DictReader(handle):
                if row.get("kind", "business") != "business":
                    continue
                names = [row["candidate"]]
                if int(row["label"]) == 0:
                    negatives[row["seed"]].append(names)
                elif int(row["label"]) >= 2 and not any(text.name_key(row["candidate"]) in {text.name_key(n) for n in g} for g in groups[row["seed"]]):
                    groups[row["seed"]].append(names)
    discovery = folder / "business_discovery_reference.csv"
    if discovery.exists():
        with discovery.open(encoding="utf-8", newline="") as handle:
            for row in csv.DictReader(handle):
                if not any(text.name_key(row["candidate"]) in {text.name_key(n) for n in g} for g in groups[row["target"]]):
                    groups[row["target"]].append([row["candidate"]])
    pairs = folder / "business_pairs.csv"
    if pairs.exists():
        with pairs.open(encoding="utf-8", newline="") as handle:
            for row in csv.DictReader(handle):
                if row["expected"] == "excluded":
                    negatives[row["target"]].append([row["candidate"]])
                elif not any(text.name_key(row["candidate"]) in {text.name_key(n) for n in g} for g in groups[row["target"]]):
                    groups[row["target"]].append([row["candidate"]])
    relevance = folder / "relevance.csv"
    if relevance.exists():
        with relevance.open(encoding="utf-8", newline="") as handle:
            for row in csv.DictReader(handle):
                names = [row["candidate"], *[a for a in (row.get("aliases") or "").split("|") if a]]
                if row["grade"] == "0":
                    negatives[row["target"]].append(names)
                elif not any(text.name_key(row["candidate"]) in {text.name_key(n) for n in g} for g in groups[row["target"]]):
                    groups[row["target"]].append(names)
    return groups, negatives


def _matches(names, result_name):
    key = text.name_key(result_name)
    for name in names:
        other = text.name_key(name)
        if not other or not key:
            continue
        if other == key or text.similarity(other, key) >= 0.9:
            return True
        shorter, longer = sorted((other.split(), key.split()), key=len)
        if shorter and longer[: len(shorter)] == shorter:
            return True
    return False


def locate(report, names):
    for row in report["results"]:
        if _matches(names, row["name"]):
            return "returned", row["rank"], row["status"]
    for row in report.get("rejected", []):
        if _matches(names, row["name"]):
            return "rejected:" + (row["reasons"][0] if row["reasons"] else "unknown"), None, None
    for row in report.get("dropped", []):
        if _matches(names, row["name"]):
            return "dropped:" + row["reason"], None, None
    for index, row in enumerate(report.get("pool", [])):
        if _matches(names, row["name"]):
            return ("ranked_below_limit" if index < report["counts"]["shortlist"] else "below_shortlist"), None, None
    return "not_in_pool", None, None


def run(engine, targets=None, fresh=True, store_labels=True, log=print):
    groups, negatives = references()
    targets = targets or sorted(groups)
    output, losses = {}, Counter()
    for target in targets:
        try:
            report = engine.search(target, fresh=fresh)
        except LookupError as error:
            output[target] = {"error": str(error)}
            continue
        rows = []
        for names in groups.get(target, []):
            stage, position, status = locate(report, names)
            if stage == "not_in_pool" and not any(engine.find_target(n) for n in names):
                stage = "not_in_inventory"
            rows.append({"reference": names[0], "stage": stage, "rank": position, "status": status})
            if stage != "returned":
                losses[stage.split(":")[0]] += 1
        negative_hits = [names[0] for names in negatives.get(target, []) if any(_matches(names, r["name"]) for r in report["results"])]
        found = sum(r["stage"] == "returned" for r in rows)
        output[target] = {
            "reference_groups": len(rows),
            "recall_at_25": round(found / len(rows), 3) if rows else None,
            "in_pool": round(sum(r["stage"] != "not_in_pool" and r["stage"] != "not_in_inventory" for r in rows) / len(rows), 3) if rows else None,
            "returned": report["counts"]["returned"],
            "tiers": {k: report["counts"][k] for k in ("verified", "probable", "unverified")},
            "negatives_returned": negative_hits,
            "references": rows,
            "top": [(r["rank"], r["name"], r["status"], r["score"]) for r in report["results"]],
        }
        if store_labels:
            target_id = report["target"]["id"]
            for names in groups.get(target, []):
                cid = engine.find_target(names[0])
                if cid:
                    engine.store.db.execute("INSERT OR REPLACE INTO label VALUES (?,?,?,?)", (target_id, cid, 2, "benchmark"))
            for names in negatives.get(target, []):
                cid = engine.find_target(names[0])
                if cid:
                    engine.store.db.execute("INSERT OR REPLACE INTO label VALUES (?,?,?,?)", (target_id, cid, 0, "benchmark"))
            engine.store.commit()
        if log:
            log(f"{target}: recall@25={output[target]['recall_at_25']} pool={output[target]['in_pool']} returned={report['counts']['returned']} tiers={output[target]['tiers']}")
    scored = [v for v in output.values() if v.get("recall_at_25") is not None]
    summary = {
        "targets": len(targets),
        "macro_recall_at_25": round(sum(v["recall_at_25"] for v in scored) / len(scored), 3) if scored else None,
        "macro_pool_recall": round(sum(v["in_pool"] for v in scored) / len(scored), 3) if scored else None,
        "full_lists": sum(v.get("returned", 0) >= engine.config["result_limit"] for v in output.values()),
        "negatives_returned": sum(len(v.get("negatives_returned", [])) for v in output.values()),
        "loss_by_stage": dict(losses),
        "note": "Reference lists are development data; they measure agreement, not independent precision.",
    }
    return {"summary": summary, "targets": output}
