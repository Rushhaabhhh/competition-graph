"""Measure candidate capture and ordering against sourced, limited review judgments."""

import csv
import json
import math

from ..alternatives import identity
from ..store import ROOT

_OWNERSHIP = json.loads((ROOT / "catalog/research.json").read_text())["companies"]


def reference(path):
    """Load explicit sourced review judgments, with product and company aliases."""
    with path.open(encoding="utf-8", newline="") as handle:
        pairs = list(csv.DictReader(handle))
    for row in pairs:
        row["grade"] = int(row["grade"])
        if row["grade"] not in (0, 1, 2) or not row["source_url"].startswith(
            "https://"
        ):
            raise ValueError("Review pairs require a grade and source URL")
    return pairs


def matched(row, ref):
    """Match a reviewed vendor to a result or one of its documented products."""
    options = {
        identity(ref["candidate"]),
        *(identity(name) for name in ref["aliases"].split("|") if name),
    }
    names = {
        identity(row["name"]),
        *(identity(match["candidate_product"]) for match in row.get("matches", [])),
        *(
            identity(match["candidate_product"])
            for match in row.get("product_matches", [])
        ),
        *(identity(brand) for brand in row.get("brands", [])),
    }
    for company in _OWNERSHIP:
        if company.get("ownership") and identity(company["name"]) == identity(
            row["name"]
        ):
            names.update(identity(alias) for alias in company.get("aliases", []))
    return bool(options & names)


def supplied_reference(report, groups):
    """Measure submitted name-group coverage independently from the ranking policy."""
    results = report["results"]
    leads = report.get("candidate_pool", [])
    matched_groups, withheld, absent = [], [], []
    for name, *aliases in groups:
        ref = {"candidate": name, "aliases": "|".join(aliases)}
        hits = [row for row in results if matched(row, ref)]
        if hits:
            row = hits[0]
            matched_groups.append(
                {
                    "reference": name,
                    "returned": row["name"],
                    "position": row.get("position", row["rank"]),
                }
            )
        elif any(matched(row, ref) for row in leads):
            withheld.append(name)
        else:
            absent.append(name)
    return {
        "reference_groups": len(groups),
        "returned_groups": len(matched_groups),
        "matched": matched_groups,
        "retrieved_but_outside_results": withheld,
        "absent_from_pool": absent,
    }


def assess(report, refs):
    """Keep unjudged output separate from positive and explicitly negative judgments."""
    results = report["results"]
    details = []
    credited = set()
    for position, row in enumerate(results, 1):
        judged = [ref for ref in refs if matched(row, ref)]
        grade = max((ref["grade"] for ref in judged), default=None)
        credit = any(ref["candidate"] not in credited for ref in judged)
        credited.update(ref["candidate"] for ref in judged)
        details.append(
            {
                "rank": row["rank"],
                "position": position,
                "name": row["name"],
                "status": row["status"],
                "grade": grade,
                "score": row.get("score"),
                "competitive_strength": row.get("competitive_strength"),
                "evidence_confidence": row.get("evidence_confidence"),
                "evidence_coverage": row.get("evidence_coverage"),
                "relationship": row.get("relationship"),
                "gain": 2**grade - 1 if grade is not None and credit else 0,
                "workflows": row.get("workflows", []),
                "sources": row.get("sources", []),
                "matches": row.get("matches", []),
            }
        )
    positives = [ref for ref in refs if ref["grade"] > 0]
    pool = report.get("candidate_pool")
    recall = {}
    for cutoff in (5, 10, 25):
        recall[str(cutoff)] = sum(
            any(matched(row, ref) for row in results[:cutoff]) for ref in positives
        ) / max(1, len(positives))
    ideal = sorted((ref["grade"] for ref in refs if ref["grade"]), reverse=True)[:25]
    denominator = sum(
        (2**grade - 1) / math.log2(i + 2) for i, grade in enumerate(ideal)
    )
    gain = sum(row["gain"] / math.log2(row["position"] + 1) for row in details)
    judged = [row for row in details[:10] if row["grade"] is not None]
    return {
        "returned": len(results),
        "verified": report["verified_count"],
        "reference_positives": len(positives),
        "reference_recall": recall,
        "pool_reference_recall": (
            sum(any(matched(row, ref) for row in pool) for ref in positives)
            / max(1, len(positives))
            if pool is not None
            else None
        ),
        "pooled_ndcg_25": gain / denominator if denominator else None,
        "judged_precision_10": sum(row["grade"] > 0 for row in judged) / len(judged)
        if judged
        else None,
        "judged_fraction_10": len(judged) / min(10, max(1, len(results))),
        "known_negatives_returned": sum(row["grade"] == 0 for row in details),
        "unjudged_results": sum(row["grade"] is None for row in details),
        "discovery_leads_withheld": len(report.get("unverified_candidates", [])),
        "details": details,
    }


def benchmark(db, engine_type, *, online, output, before=None, fresh=False):
    """Run every review target and save source-linked results for manual auditing."""
    refs = reference(ROOT / "benchmarks/relevance.csv")
    submitted = json.loads((ROOT / "benchmarks/supplied-peers.json").read_text())
    baseline = json.loads(before.read_text()) if before else {}
    results = {}
    reports = {}
    for target in dict.fromkeys(row["target"] for row in refs):
        choices = db.execute(
            "SELECT id FROM company WHERE name=? AND source IN ('directory','raw')",
            (target,),
        ).fetchall()
        if len(choices) != 1:
            raise ValueError(f"Ambiguous benchmark target {target}")
        engine = engine_type(db, online=online)
        try:
            report = engine.search(choices[0][0], fresh=fresh)
        finally:
            engine.close()
        reports[target] = report
        target_refs = [ref for ref in refs if ref["target"] == target]
        result = assess(report, target_refs)
        if target in baseline:
            result["before"] = assess(baseline[target], target_refs)
        if target in submitted:
            result["supplied_reference"] = supplied_reference(report, submitted[target])
            if target in baseline:
                result["supplied_reference_before"] = supplied_reference(
                    baseline[target], submitted[target]
                )
        results[target] = result
        print(target, result["returned"], result["reference_recall"], flush=True)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(
            json.dumps(
                {
                    "scope": "Five-target sourced development review",
                    "independent_human_review": False,
                    "results": results,
                    "reports": reports,
                },
                ensure_ascii=False,
                indent=2,
                default=str,
            )
            + "\n"
        )
    return results
