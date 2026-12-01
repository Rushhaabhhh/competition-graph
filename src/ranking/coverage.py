"""Audit both lists for every original input using stored evidence only."""

import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path

import src.profiling.catalog as catalog
from src.discovery import verifier
import src.storage.db as db
import src.ranking.rank as rank


def evaluate(con):
    """Measure completion without network calls or search-history writes."""
    counts = {
        "inputs": 0, "with_business_results": 0, "with_talent_results": 0,
        "business_complete": 0, "talent_complete": 0, "both_complete": 0,
        "observed_hiring_with_skills": 0,
    }
    rows = []
    target = rank.CONFIG["target"]
    for company in con.execute("SELECT sno,name FROM companies WHERE sno IS NOT NULL ORDER BY sno"):
        local = {db.canonical(p["name"]): p for p in catalog.local_pool(con, company["name"])}
        query = local.pop(db.canonical(company["name"]), None)
        pool = rank.unique_candidates(query, local.values()) if query else []
        business_rows = rank.rank_business(query, pool) if query else []
        business = len(business_rows)
        matched_lines = {scope["id"] for row in business_rows for scope in row["features"]["business_lines"]}
        talent = sum(p["qualifies"] for p in rank.rank_talent(query, pool)) if query and query.get("skills") else 0
        counts["inputs"] += 1
        counts["with_business_results"] += business > 0
        counts["with_talent_results"] += talent > 0
        counts["business_complete"] += business >= target
        counts["talent_complete"] += talent >= target
        counts["both_complete"] += business >= target and talent >= target
        hiring = query.get("hiring_evidence", "curated_or_inferred") if query and query.get("skills") else "missing"
        counts["observed_hiring_with_skills"] += hiring == "observed"
        rows.append({
            "id": company["sno"], "name": company["name"],
            "business_qualified": business, "talent_qualified": talent,
            "business_result_count": min(business, target), "talent_result_count": min(talent, target),
            "has_offering_evidence": bool(query and verifier.public_offerings(query, scoped=True)),
            "business_lines_with_results": len(matched_lines),
            "hiring_evidence": hiring,
            "hiring_source_url": query.get("hiring_source_url") if query else None,
            "hiring_snapshot_date": query.get("hiring_snapshot_date") if query else None,
        })
    return {"target": target, "totals": counts, "companies": rows}


def main():
    """Print coverage and optionally export company-level results as JSON."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--minimum-complete", type=int, help="Minimum number of inputs with both lists complete")
    args = parser.parse_args()
    if args.minimum_complete is not None and args.minimum_complete < 0:
        parser.error("--minimum-complete must be nonnegative")
    uri = Path(db.DB_PATH).resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as con:
        con.row_factory = sqlite3.Row
        report = evaluate(con)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    totals = report["totals"]
    required = totals["inputs"] if args.minimum_complete is None else args.minimum_complete
    print(json.dumps(totals, indent=2))
    print(f"Both lists complete: {totals['both_complete']} / {required} required")
    return int(totals["both_complete"] < required)


if __name__ == "__main__":
    raise SystemExit(main())
