"""Reuse evidence-backed company profiles from an existing profiling database."""

import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from . import db

# Translate only equivalent offerings. Broader industry labels remain context.
OFFERING_MAP = {
    "saas_crm": "crm",
    "saas_erp": "erp",
    "saas_hcm": "hcm",
    "fintech_payment_processing": "payments",
    "internet_cloud_infrastructure": "cloud-iaas",
}


def _decoded(value, default):
    return json.loads(value) if value else default


def _profiles(source):
    by_company = {
        row["company_id"]: row for row in source.execute(
            """SELECT company_id,source_company_id FROM company_source
               WHERE source_file='company_profiles.json'"""
        )
    }
    active = {
        row["company_id"]: row for row in source.execute(
            """SELECT * FROM (
                   SELECT *, ROW_NUMBER() OVER (
                       PARTITION BY company_id ORDER BY
                       CASE source WHEN 'human' THEN 0 WHEN 'llm' THEN 1 ELSE 2 END,
                       created_at DESC,id DESC
                   ) AS priority
                   FROM label_run WHERE status='labelled'
               ) WHERE priority=1"""
        )
    }
    bucket_rows = {}
    for item in source.execute(
        """SELECT b.*,n.name FROM company_bucket b JOIN taxonomy_node n
           ON n.taxonomy_version=b.taxonomy_version AND n.id=b.bucket_id
           WHERE n.is_unspecified=0 AND b.weight>0 ORDER BY b.weight DESC,b.bucket_id"""
    ):
        bucket_rows.setdefault(item["run_id"], []).append(item)
    sectors = {
        (r[0], r[1]): r[2] for r in source.execute("SELECT taxonomy_version,id,name FROM taxonomy_node")
    }
    scoped = {}
    has_external = source.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='ollama_candidate'"
    ).fetchone()
    if has_external:
        for input_id, candidate_id in source.execute(
            """SELECT input_company_id,candidate_id FROM ollama_candidate
               WHERE status='verified' AND candidate_id IS NOT NULL"""
        ):
            if input_id in by_company:
                scoped.setdefault(candidate_id, set()).add(by_company[input_id]["source_company_id"])

    for row in source.execute(
        """SELECT p.*,c.website FROM profiles p JOIN company c ON c.id=p.company_id"""
    ):
        source_id = row["company_id"]
        original = by_company.get(source_id)
        verified_external = source_id in scoped and original is None
        if original is None and not verified_external:
            continue
        run = active.get(source_id)
        buckets = bucket_rows.get(run["id"], []) if run else []
        version = run["taxonomy_version"] if run else None
        specific = [b for b in buckets if b["level"] == 3]
        tags = [{
            "name": OFFERING_MAP.get(b["bucket_id"], f"{version}/{b['bucket_id']}"),
            "role": b["role"],
            "weight": b["weight"],
        } for b in specific]
        l1 = _decoded(row["buckets_l1_json"], [])
        l2 = _decoded(row["buckets_l2_json"], [])
        attributes = _decoded(row["attributes_json"], {})
        industries = _decoded(row["industries_json"], [])
        record = {
            "name": row["name"],
            "website": row["website"],
            "sector": sectors.get((version, l1[0]["id"])) if l1 else None,
            "industry": sectors.get((version, l2[0]["id"])) if l2 else (industries[0] if industries else None),
            "offering": specific[0]["name"] if specific else None,
            "offerings": tags,
            "capabilities": attributes.get("capabilities", []),
            "customer_type": attributes.get("customer_type"),
            "business_model": attributes.get("business_model"),
            "geography": sorted({g["country"] for g in _decoded(row["geo_json"], []) if g.get("country")}),
            "scale": {"headcount": row["employees_linkedin"]},
            "skills": [], "roles": {}, "seniority": {},
            "provider": "profile_catalog",
            "confidence": row["label_confidence"] or 0.0,
            "evidence": {
                "source": "Competiton-Finder profiling database", "source_id": source_id,
                "label_source": row["label_source"], "taxonomy_version": version,
                "quotes": [b["evidence"] for b in specific if b["evidence"]],
            },
            "description": (row["clean_text"] or "")[:600],
            "input_scope": sorted(scoped.get(source_id, set())) if verified_external else [],
        }
        yield original["source_company_id"] if original else None, record


def import_catalog(con, source_path: Path) -> dict:
    """Upsert catalog profiles by original ID or verified external identity."""
    totals = {"original": 0, "with_offerings": 0, "external": 0, "skipped": 0}
    originals = {row["sno"]: row for row in con.execute("SELECT * FROM companies WHERE sno IS NOT NULL")}
    with closing(sqlite3.connect(source_path.resolve().as_uri() + "?mode=ro", uri=True)) as source:
        source.row_factory = sqlite3.Row
        with con:
            for original_id, p in _profiles(source):
                name_key = db.canonical(p["name"])
                if original_id is not None:
                    row = originals.get(original_id)
                    if row is None or db.canonical(row["name"]) != name_key:
                        totals["skipped"] += 1
                        continue
                    company_id = row["id"]
                    totals["original"] += 1
                else:
                    key = db.canonical(p["name"], p["website"])
                    if key.startswith("name:"):
                        totals["skipped"] += 1
                        continue
                    row = con.execute(
                        "SELECT * FROM companies WHERE canonical_id=? OR lower(name)=lower(?)",
                        (key, p["name"]),
                    ).fetchall()
                    if len(row) > 1 or (row and row[0]["sno"] is not None):
                        totals["skipped"] += 1
                        continue
                    company_id = row[0]["id"] if row else con.execute(
                        """INSERT INTO companies(name,canonical_id,website,source_meta)
                           VALUES(?,?,?,'{"_all":"profile_catalog"}')""",
                        (p["name"], key, p["website"]),
                    ).lastrowid
                    totals["external"] += 1
                totals["with_offerings"] += bool(p["offerings"])
                con.execute(
                    """UPDATE companies SET website=coalesce(website,?),headcount=coalesce(headcount,?)
                       WHERE id=?""", (p["website"], p["scale"]["headcount"], company_id),
                )
                con.execute(
                    """INSERT INTO catalog_profiles(company_id,record_json) VALUES(?,?)
                       ON CONFLICT(company_id) DO UPDATE SET record_json=excluded.record_json
                       WHERE catalog_profiles.record_json!=excluded.record_json""",
                    (company_id, json.dumps(p, sort_keys=True, ensure_ascii=False)),
                )
    return totals


def main():
    """Import normalized input and verified external profiles into the local catalog."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    args = parser.parse_args()
    with closing(db.connect()) as con:
        db.load_directory(con)
        print(json.dumps(import_catalog(con, args.source), indent=2))


def local_pool(con, input_name: str) -> list[dict]:
    """Load reusable original profiles, observed hiring, and scoped external records."""
    from .seed import SEED

    input_row = db.get_company(con, input_name)
    source_id = input_row["sno"] if input_row else None
    pool = {db.canonical(p["name"]): {**p, "provider": "offline"} for p in SEED.values()}
    for row in con.execute(
        """SELECT c.name,c.sno,p.record_json AS profile,t.record_json AS talent
           FROM companies c LEFT JOIN catalog_profiles p ON p.company_id=c.id
           LEFT JOIN observed_talent t ON t.company_id=c.id
           WHERE p.company_id IS NOT NULL OR t.company_id IS NOT NULL"""
    ):
        profile = _decoded(row["profile"], {})
        scope = profile.get("input_scope", [])
        if scope and source_id not in scope:
            continue
        key = db.canonical(row["name"])
        if key not in pool and not profile.get("offerings") and not profile.get("industry") and not row["talent"] and key != db.canonical(input_name):
            continue
        if key in pool:
            existing = pool[key]
            extra = [p for p in profile.get("offerings", []) if p["name"] not in {o["name"] for o in existing["offerings"]}]
            merged = {**profile, **existing, "offerings": [*existing["offerings"], *extra]}
        else:
            merged = {"name": row["name"], "offerings": [], "skills": [], **profile}
        if row["talent"]:
            merged.update(json.loads(row["talent"]))
        pool[key] = merged
    return list(pool.values())


if __name__ == "__main__":
    main()
