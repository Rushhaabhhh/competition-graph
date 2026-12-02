"""Measure offline search coverage and check the upstream business-pair fixture."""

import csv
from collections import Counter, defaultdict
from contextlib import closing
from sqlite3 import Connection
from typing import Any

from ..engine import Engine
from ..store import SPINE, companies


def coverage(db: Connection) -> dict[str, Counter[str]]:
    """Count actual top-25 outputs over every eligible input with providers offline."""
    totals = defaultdict(Counter)
    inputs = db.execute(
        "SELECT id,source FROM company WHERE source IN ('directory','raw') ORDER BY id"
    ).fetchall()
    with closing(Engine(db)) as engine:
        for key, source in inputs:
            report = engine.search(key)
            count = len(report["results"])
            cohort = totals[source]
            cohort["inputs"] += 1
            cohort["at_least_one"] += count > 0
            cohort["at_least_three"] += count >= 3
            cohort["full_25"] += count == 25
            cohort["with_evidence_ranked_results"] += (
                report.get("evidence_ranked_count", count) > 0
            )
            cohort["slots"] += count
            cohort["verified_slots"] += report["verified_count"]
            cohort["fallback_slots"] += report.get("fallback_count", 0)
            cohort["provisional_slots"] += report["provisional_count"]
    return dict(totals)


def evaluate(db: Connection) -> dict[str, Any]:
    """Check whether direct product matches satisfy the Data-Spine fixture."""
    with closing(Engine(db)) as engine:
        directory = companies(db)
        by_name = {row["name"]: row["id"] for row in directory}
        details = []
        with (SPINE / "examples/business_pairs.csv").open() as f:
            for ref in csv.DictReader(f):
                report = engine.search(by_name[ref["target"]])
                rank = next(
                    (
                        row["rank"]
                        for row in report["results"]
                        if row["status"] == "verified"
                        and row["name"] == ref["candidate"]
                        and any(
                            m["workflow"] == ref["workflow"] or not ref["workflow"]
                            for m in row["product_matches"]
                            if m["relationship"] == "direct"
                        )
                    ),
                    None,
                )
                details.append({**ref, "rank_with_matching_workflow": rank})
        positives = [r for r in details if r["expected"] == "direct"]
        return {
            "inputs": len(directory),
            "reference_recall_at_25": sum(
                bool(r["rank_with_matching_workflow"]) for r in positives
            )
            / len(positives),
            "excluded_returned_in_scope": sum(
                bool(r["rank_with_matching_workflow"])
                for r in details
                if r["expected"] == "excluded"
            ),
            "pairs": details,
        }
