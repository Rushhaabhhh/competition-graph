"""Evaluation and calibration using explicitly reviewed pair labels."""
import csv
import json
import math
from collections import defaultdict


def load_labels(path):
    groups = defaultdict(dict)
    with open(path, newline="", encoding="utf-8") as source:
        for row in csv.DictReader(source):
            source_id = row.get("source_company_id", "").strip()
            target_id = row.get("candidate_company_id", "").strip()
            relation = row.get("relation", "").strip()
            label = row.get("relevance", "").strip()
            if not all((source_id, target_id, relation, label)):
                continue
            if relation not in ("direct_competitors", "talent_peers") or label not in ("0", "1", "2"):
                raise ValueError("Labels require a known relation and relevance 0, 1, or 2.")
            pair = (source_id, relation)
            if target_id in groups[pair]:
                raise ValueError(f"Duplicate label: {pair}, {target_id}")
            groups[pair][target_id] = int(label)
    if not groups:
        raise ValueError("No reviewed labels. Add relevance values before evaluation.")
    return groups


def evaluate(results, groups):
    metrics = defaultdict(list)
    for (company_id, relation), labels in groups.items():
        if company_id not in results:
            raise ValueError(f"Unknown company ID {company_id}")
        ranking = results[company_id]["explanations"][relation]
        graded = [labels.get(x["company_id"]) for x in ranking[:10]]
        for k in (5, 10):
            # Unreviewed items are omitted, so report judgment coverage as well.
            judged = [x for x in graded[:k] if x is not None]
            if judged:
                metrics[f"precision@{k}_judged"].append(sum(x > 0 for x in judged) / len(judged))
            metrics[f"judgment_coverage@{k}"].append(len(judged) / k)
        positives = sum(x > 0 for x in labels.values())
        if positives:
            metrics["recall@10_reviewed"].append(sum(x is not None and x > 0 for x in graded) / positives)
        if all(x is not None for x in graded) and graded:
            dcg = sum((2**x - 1) / math.log2(i + 2) for i, x in enumerate(graded))
            ideal = sorted(labels.values(), reverse=True)[:10]
            idcg = sum((2**x - 1) / math.log2(i + 2) for i, x in enumerate(ideal))
            if idcg:
                metrics["ndcg@10_reviewed"].append(dcg / idcg)
    return {"queries": len(groups), "metrics": {
        key: {"value": round(sum(values) / len(values), 4), "queries": len(values)}
        for key, values in metrics.items() if values
    }, "note": "Metrics apply only to reviewed pairs. Recall requires a comprehensive judged pool."}


def reliability_bins(results, groups, min_count=10):
    bins = defaultdict(lambda: [0, 0])
    for (company_id, relation), labels in groups.items():
        for item in results[company_id]["explanations"][relation]:
            if item["company_id"] not in labels:
                continue
            bucket = min(9, int(item["score"] // 10))
            bins[(relation, bucket)][0] += 1
            bins[(relation, bucket)][1] += int(labels[item["company_id"]] > 0)
    return {
        f"{relation}:{bucket * 10}-{bucket * 10 + 10}": {
            "count": count, "relevant": positive,
            "observed_relevance_rate": round(positive / count, 4) if count >= min_count else None,
        }
        for (relation, bucket), (count, positive) in sorted(bins.items())
    }


def read_snapshot(path):
    import sqlite3
    with sqlite3.connect(path) as db:
        return {r["company_id"]: r for (p,) in db.execute("select payload from results") if (r := json.loads(p))}
