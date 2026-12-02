"""Prepare prominent inputs and publish one reproducible dataset directory."""

import json
import math
import sqlite3
from contextlib import closing
from datetime import UTC, datetime

from spine import sieve
from spine.search_cache import fingerprint

from .. import alternatives, buckets, comparison, ranking
from ..engine import RANKING, Engine
from ..store import CONFIG, ROOT, connect

DATASET = ROOT / "data/dataset"
CHECKPOINTS = ROOT / "data/interim/top100"
SETTINGS = json.loads((ROOT / "config/precompute.json").read_text())


def write_json(path, value):
    """Publish a complete JSON file atomically, preserving the last good file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, indent=2, default=str) + "\n")
    temporary.replace(path)


def select(db):
    """Select curated inputs by supplied directory order and observed headcount."""
    inputs = db.execute(
        "SELECT id,card FROM company WHERE source='directory'"
    ).fetchall()
    rows = []
    for key, payload in inputs:
        card = json.loads(payload)
        position = card.get("directory_id") or int(key.split(":")[-1])
        employees = max(0, card.get("employees_linkedin") or 0)
        score = SETTINGS["directory_weight"] * (
            1 - math.log1p(position) / math.log1p(len(inputs))
        ) + SETTINGS["employee_weight"] * min(
            1, math.log1p(employees) / math.log1p(SETTINGS["employee_reference"])
        )
        rows.append(
            {
                "id": key,
                "name": card["name"],
                "employees_linkedin": employees,
                "directory_position": position,
                "selection_score": round(score, 6),
            }
        )
    return sorted(rows, key=lambda row: (-row["selection_score"], row["name"]))[
        : SETTINGS["target_count"]
    ]


def import_sources(engine):
    """Load inspected public-directory name projections into the normal page cache."""
    path = DATASET / "sources.json"
    if not path.exists():
        return 0
    records = json.loads(path.read_text())
    imported = 0
    for record in records:
        if not record["entries"] or record["id"] not in engine.inventory.cards:
            continue
        target = engine.inventory.cards[record["id"]]
        query = alternatives.queries(target, CONFIG["comparison_query_limit"])[0]
        key = fingerprint(["comparison-v1", query, CONFIG["comparison_page_limit"]])
        pages = engine.cache.get("comparison", key) or []
        page = {
            "title": record["name"] + " competitors",
            "url": record["url"],
            "markdown": "",
            "catalog_entries": list(dict.fromkeys(record["entries"])),
            "collected_on": record["collected_on"],
            "projection": record.get(
                "projection", "Named entities from inspected public directory headings"
            ),
        }
        if page not in pages:
            pages = [p for p in pages if p["url"] != record["url"]] + [page]
            engine.cache.put("comparison", key, pages, engine.card_ttl)
        imported += 1
    return imported


def checkpoint(row):
    return CHECKPOINTS / (row["id"].replace(":", "-") + ".json")


def run(online=True):
    """Resume serial searches, expand shared buckets, then publish measured coverage."""
    CHECKPOINTS.mkdir(parents=True, exist_ok=True)
    with closing(connect()) as db, closing(Engine(db, online=online)) as engine:
        selected = select(db)
        print(
            f"Loaded {import_sources(engine)} inspected public directories", flush=True
        )
        # Rebuild this generated index from original observations. Borrowed relations cannot
        # recursively spread across unrelated buckets, and source responses stay untouched.
        with engine.cache.connection:
            engine.cache.connection.execute(
                "DELETE FROM evaluated_bucket WHERE json_extract(payload,'$.borrowed_from') IS NOT NULL"
            )
        for row in selected:
            path = checkpoint(row)
            if path.exists():
                buckets.share(
                    engine.cache.connection,
                    engine.inventory.cards[row["id"]],
                    json.loads(path.read_text()),
                    engine.card_ttl,
                )
    write_json(CHECKPOINTS / "selection.json", selected)
    failures = []
    with closing(connect()) as db, closing(Engine(db, online=online)) as engine:
        for iteration in range(SETTINGS["passes"]):
            for row in selected:
                try:
                    target = engine.inventory.cards[row["id"]]
                    saved = None
                    # Without focal product evidence the strict comparator cannot return
                    # a relationship. Reuse an exact current-policy empty result offline;
                    # newly available target facts change its fingerprint and force work.
                    if (
                        not online
                        and not comparison.offerings(target)
                        and not target.get("context")
                    ):
                        saved = engine.cache.connection.execute(
                            "SELECT payload FROM prepared_result WHERE company_id=? AND policy=? AND target_hash=? AND expires>strftime('%s','now')",
                            (row["id"], engine.version, fingerprint(target)),
                        ).fetchone()
                    report = (
                        json.loads(saved[0])
                        if saved
                        else engine.search(row["id"], use_prepared=False)
                    )
                    buckets.save_prepared(
                        engine.cache.connection,
                        engine.inventory.cards[row["id"]],
                        engine.version,
                        report,
                        engine.card_ttl,
                    )
                    write_json(checkpoint(row), report)
                    print(
                        f"pass={iteration + 1} {row['name']}: {len(report['results'])} results, "
                        f"{report['verified_count']} verified",
                        flush=True,
                    )
                except (OSError, ValueError, RuntimeError, sqlite3.Error) as error:
                    failures.append(
                        {"id": row["id"], "error": f"{type(error).__name__}: {error}"}
                    )
                    print(f"FAILED {row['name']}: {error}", flush=True)
    publish(selected, failures)


def publish(selected, failures=()):
    """Export prepared reports and measure bucket retrieval through the existing reranker."""
    chosen = {row["id"] for row in selected}
    companies = []
    similar = []
    with closing(connect()) as db, closing(Engine(db, online=False)) as engine:
        inputs = [
            {
                "id": key,
                "name": card["name"],
                "website": "https://" + card["domain"] if card.get("domain") else None,
                "industries": card.get("industries", []),
                "description": card.get("context", ""),
                "employees_linkedin": card.get("employees_linkedin"),
                "countries": card.get("registration_countries", []),
                "offerings": card.get("claims", []),
                "readiness": card.get("readiness_class"),
            }
            for key, card in sorted(engine.local.items())
            if card.get("directory_source") in {"directory", "raw"}
        ]
        for row in selected:
            saved = engine.cache.connection.execute(
                "SELECT payload FROM prepared_result WHERE company_id=? AND policy=? AND expires>strftime('%s','now')",
                (row["id"], engine.version),
            ).fetchone()
            if saved:
                companies.append({**row, "report": json.loads(saved[0])})
        for key, card in engine.local.items():
            if key in chosen or card.get("directory_source") not in {
                "directory",
                "raw",
            }:
                continue
            bucket_keys = buckets.keys(card)
            rows = buckets.candidates(
                engine.cache.connection,
                card,
                engine.inventory,
                lambda _: sieve.UNKNOWN,
                origins=chosen,
            )
            # Release the bucket read cursor before a verdict cache miss writes to SQLite.
            rows = [
                row
                for row in rows
                if engine._verdict(card, engine.inventory.cards[row["id"]], None)[
                    "status"
                ]
                != sieve.REJECTED
            ]
            results = (
                ranking.rank(card, rows, engine.inventory.cards, RANKING)[0]
                if rows
                else []
            )
            similar.append(
                {
                    "id": key,
                    "name": card["name"],
                    "bucket_eligible": bool(bucket_keys),
                    "result_count": len(results),
                    "candidate_ids": [row["id"] for row in results],
                    "bucket_candidate_count": len(rows),
                }
            )
        policy = engine.version
    reports = [row["report"] for row in companies]
    if selected and not reports:
        raise RuntimeError(
            "No prepared reports match this build policy. Keeping the previous exports."
        )
    completed = {row["id"] for row in companies}
    limit = RANKING["limit"]
    result_slots = sum(len(report["results"]) for report in reports)
    evidence_counts = [
        report.get("evidence_ranked_count", len(report["results"]))
        for report in reports
    ]
    fallback_counts = [report.get("fallback_count", 0) for report in reports]
    with closing(connect()) as db:
        bucket_count, entries, candidates = db.execute(
            "SELECT COUNT(DISTINCT bucket), COUNT(*), COUNT(DISTINCT candidate_id) FROM evaluated_bucket WHERE expires>strftime('%s','now')"
        ).fetchone()
    summary = {
        "selection": "Supplied directory prominence and observed LinkedIn employer size; not a global size ranking",
        "selection_config": SETTINGS,
        "top100": {
            "selected": len(selected),
            "processed_current_policy": len(reports),
            "result_slots": result_slots,
            "unfilled_slots": len(selected) * limit - result_slots,
            "without_documented_offerings": sum(
                not report["profile"]["offerings"] for report in reports
            ),
            "any_results": sum(bool(r["results"]) for r in reports),
            "full_25": sum(len(r["results"]) == RANKING["limit"] for r in reports),
            "with_at_least_3_results": sum(len(r["results"]) >= 3 for r in reports),
            "with_at_least_10_results": sum(len(r["results"]) >= 10 for r in reports),
            "with_evidence_ranked_results": sum(count > 0 for count in evidence_counts),
            "with_at_least_3_evidence_ranked_results": sum(
                count >= 3 for count in evidence_counts
            ),
            "full_25_evidence_ranked": sum(count == limit for count in evidence_counts),
            "evidence_ranked_slots": sum(evidence_counts),
            "fallback_slots": sum(fallback_counts),
            "with_only_fallback": sum(
                bool(leads) and not evidence
                for evidence, leads in zip(
                    evidence_counts, fallback_counts, strict=True
                )
            ),
            "with_comparison_sources": sum(r["comparison_pages"] > 0 for r in reports),
            "with_indexed_comparison_sources": sum(
                r.get("indexed_comparison_pages", 0) > 0 for r in reports
            ),
            "with_indexed_comparison_leads_returned": sum(
                any(
                    "indexed_comparison" in row.get("lead_channels", [])
                    for row in r["results"]
                )
                for r in reports
            ),
            "full_25_verified": sum(
                r["verified_count"] == RANKING["limit"] for r in reports
            ),
            "verified_slots": sum(r["verified_count"] for r in reports),
            "provisional_slots": sum(r["provisional_count"] for r in reports),
            "qualified_reserve_slots": sum(
                len(r.get("qualified_reserve", [])) for r in reports
            ),
            "full_lists": [
                row["name"]
                for row in companies
                if len(row["report"]["results"]) == limit
            ],
        },
        "similar_inputs": {
            "method": "Offline retrieval from the priority 100's shared buckets with current-target rejection checks and the product reranker",
            "tested": len(similar),
            "bucket_eligible": sum(r["bucket_eligible"] for r in similar),
            "with_bucket_candidates": sum(
                r["bucket_candidate_count"] > 0 for r in similar
            ),
            "bucket_candidate_slots": sum(r["bucket_candidate_count"] for r in similar),
            "any_results": sum(r["result_count"] > 0 for r in similar),
            "at_least_10": sum(r["result_count"] >= 10 for r in similar),
            "full_25": sum(r["result_count"] == RANKING["limit"] for r in similar),
            "status": "All borrowed matches are provisional, not independently verified target pairs",
        },
        "reuse_index": {
            "buckets": bucket_count,
            "origin_candidate_bucket_entries": entries,
            "distinct_candidates": candidates,
        },
        "failures": [failure for failure in failures if failure["id"] not in completed],
        "recovered_failures": [
            failure for failure in failures if failure["id"] in completed
        ],
        "built_at": datetime.now(UTC).isoformat(),
        "policy_hash": policy,
    }
    write_json(
        DATASET / "companies.json",
        {
            "meta": {
                "built_at": summary["built_at"],
                "policy_hash": policy,
                "database": "companies.sqlite",
                "result_limit": RANKING["limit"],
            },
            "companies": companies,
        },
    )
    write_json(DATASET / "similar-companies.json", similar)
    write_json(DATASET / "inputs.json", inputs)
    write_json(DATASET / "coverage.json", summary)
    print(json.dumps(summary, indent=2), flush=True)
    return summary
