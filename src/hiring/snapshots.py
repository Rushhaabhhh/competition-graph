"""Replay saved hiring samples while preserving newer or richer observed profiles."""

import json
from datetime import date

from src.hiring import jobs
from src.profiling import evidence
from src.storage import db
from src.storage.paths import HIRING_SNAPSHOTS


def load(con, path=HIRING_SNAPSHOTS):
    """Import known employers, keeping single or sparse samples as raw evidence."""
    counts = {"archived": 0, "published": 0, "unmatched": 0}
    if not path.is_file():
        return counts
    batches = json.loads(path.read_text(encoding="utf-8"))["snapshots"]
    for batch in sorted(batches, key=lambda batch: batch["snapshot_date"]):
        when = date.fromisoformat(batch["snapshot_date"]).isoformat()
        for name, raw in batch["companies"].items():
            company = db.get_company(con, name)
            if company is None:
                counts["unmatched"] += 1
                continue
            site = evidence.host(raw.get("company_website"))
            if site and company["website"] and not evidence.same_site(site, evidence.host(company["website"])):
                counts["unmatched"] += 1
                continue
            url = raw["source_url"]
            if not url.startswith("https://") or not evidence.host(url):
                raise ValueError(f"Invalid hiring source for {name}")
            summary = jobs.summarize(raw)
            company_id = company["id"]
            existing = con.execute(
                "SELECT 1 FROM job_snapshots WHERE company_id=? AND snapshot_date=? AND source_url=?",
                (company_id, when, url),
            ).fetchone()
            if existing:
                continue
            prior = con.execute(
                "SELECT snapshot_date,record_json FROM observed_talent WHERE company_id=?",
                (company_id,),
            ).fetchone()
            prior_record = json.loads(prior["record_json"]) if prior else {}
            enough_evidence = summary["posting_count"] >= 2 and summary["skills"]
            preserves_existing = not prior or (
                when >= prior["snapshot_date"]
                and summary["posting_count"] >= prior_record.get("posting_count", 0)
            )
            if enough_evidence and preserves_existing:
                jobs.save_snapshot(con, company_id, raw, url, "custom", when)
                counts["published"] += 1
            else:
                with con:
                    con.execute(
                        "INSERT OR IGNORE INTO job_snapshots VALUES(?,?,?,?)",
                        (company_id, when, url, json.dumps(raw, ensure_ascii=False)),
                    )
            counts["archived"] += 1
    return counts
