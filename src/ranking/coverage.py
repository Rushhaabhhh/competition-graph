"""Audit both lists for every original input using stored evidence only."""

import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path

import src.profiling.catalog as catalog
import src.storage.db as db
import src.ranking.rank as rank


def evaluate(con):
    """Measure completion without network calls or search-history writes."""
    counts = {
        "inputs": 0, "with_business_results": 0, "with_talent_results": 0,
        "business_complete": 0, "talent_complete": 0, "both_complete": 0,
    }
    rows = []
    target = rank.CONFIG["target"]
    for company in con.execute("SELECT sno,name FROM companies WHERE sno IS NOT NULL ORDER BY sno"):
        local = {db.canonical(p["name"]): p for p in catalog.local_pool(con, company["name"])}
        query = local.pop(db.canonical(company["name"]), None)
        pool = rank.unique_candidates(query, local.values()) if query else []
        business = sum(p["qualifies"] for p in rank.rank_business(query, pool)) if query and query.get("offerings") else 0
        talent = sum(p["qualifies"] for p in rank.rank_talent(query, pool)) if query and query.get("skills") else 0
        counts["inputs"] += 1
        counts["with_business_results"] += business > 0
        counts["with_talent_results"] += talent > 0
        counts["business_complete"] += business >= target
        counts["talent_complete"] += talent >= target
        counts["both_complete"] += business >= target and talent >= target
        rows.append({
            "id": company["sno"], "name": company["name"],
            "business_qualified": business, "talent_qualified": talent,
            "business_result_count": min(business, target), "talent_result_count": min(talent, target),
            "has_offering_evidence": bool(query and query.get("offerings")),
            "hiring_evidence": query.get("hiring_evidence", "curated_or_inferred") if query and query.get("skills") else "missing",
        })
    return {"target": target, "totals": counts, "companies": rows}


def main():
    """Print coverage and optionally export company-level results as JSON."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    uri = Path(db.DB_PATH).resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as con:
        con.row_factory = sqlite3.Row
        report = evaluate(con)
    if args.output:
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report["totals"], indent=2))
    return int(report["totals"]["both_complete"] != report["totals"]["inputs"])


if __name__ == "__main__":
    raise SystemExit(main())
