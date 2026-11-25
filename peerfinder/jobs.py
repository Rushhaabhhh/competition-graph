"""Snapshot documented public job boards or import supplied posting JSON."""

import argparse
import html
import json
import re
import urllib.parse
import urllib.request
from collections import Counter
from contextlib import closing
from datetime import date

from . import db

ENDPOINTS = {
    "greenhouse": "https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true",
    "lever": "https://api.lever.co/v0/postings/{slug}?mode=json",
    "lever-eu": "https://api.eu.lever.co/v0/postings/{slug}?mode=json",
    "ashby": "https://api.ashbyhq.com/posting-api/job-board/{slug}",
}
ROLE_PATTERNS = {
    "sre": r"site reliability|\bsre\b|devops|infrastructure engineer",
    "ml": r"machine learning|\bml engineer|applied scientist|ai engineer",
    "data": r"data engineer|data scien|analytics engineer|data analyst",
    "security": r"security engineer|security analyst|cybersecurity",
    "frontend": r"front[ -]?end|web developer",
    "backend": r"back[ -]?end|distributed systems|server software",
    "engineering": r"engineer|developer|software",
    "design": r"design|\bux\b",
    "sales": r"sales|account executive|business development",
    "product": r"product manager|product management",
}
LEVELS = {
    "intern": r"\bintern\b|internship|co-op",
    "principal": r"principal|distinguished",
    "staff": r"\bstaff\b",
    "senior": r"senior|\bsr\b|lead",
    "junior": r"junior|\bjr\b|entry.level|new grad|graduate",
    "management": r"manager|director|vice president|head of",
}
SKILL_ALIASES = {
    "python": r"python", "java": r"java", "javascript": r"javascript|node\.js",
    "typescript": r"typescript", "go": r"golang|go programming", "rust": r"rust",
    "ruby": r"ruby", "sql": r"sql", "kubernetes": r"kubernetes|k8s",
    "aws": r"amazon web services|aws", "azure": r"azure",
    "gcp": r"google cloud platform|gcp", "react": r"react(?:\.js)?",
    "terraform": r"terraform", "backend": r"back[ -]?end",
    "distributed-systems": r"distributed systems",
    "data-engineering": r"data engineering", "machine-learning": r"machine learning",
    "ux-design": r"ux design|user experience design", "sre": r"site reliability|sre",
    "cybersecurity": r"cybersecurity|cyber security",
    "solutions-engineering": r"solutions? engineering",
}


def _clean(value):
    text = re.sub(r"<[^>]*>", " ", html.unescape(value or ""))
    return " ".join(text.split())


def _first_category(patterns, title):
    return next((key for key, pattern in patterns.items() if re.search(pattern, title, re.I)), None)


def summarize(raw):
    """Derive role, seniority and skill counts from unique requisitions."""
    rows = raw if isinstance(raw, list) else raw.get("jobs")
    if not isinstance(rows, list):
        raise ValueError("Expected a job list or an object with a jobs list")
    seen, roles, levels, skills = set(), Counter(), Counter(), Counter()
    geographies = Counter()
    for row in rows:
        if not isinstance(row, dict):
            continue
        requisition = row.get("requisition_id") or row.get("requisitionId") or row.get("internal_job_id") or row.get("id") or row.get("jobUrl")
        title = row.get("title") or row.get("text")
        if not requisition or not isinstance(title, str) or str(requisition) in seen:
            continue
        seen.add(str(requisition))
        if role := _first_category(ROLE_PATTERNS, title):
            roles[role] += 1
        if level := _first_category(LEVELS, title):
            levels[level] += 1
        description = next(
            (row[k] for k in ("content", "descriptionPlain", "descriptionHtml", "description")
             if isinstance(row.get(k), str) and row[k]), "",
        )
        text = f"{title} {_clean(description)}"
        for skill, aliases in SKILL_ALIASES.items():
            if re.search(rf"(?<!\w)(?:{aliases})(?!\w)", text, re.I):
                skills[skill] += 1
        location = row.get("location") or (row.get("categories") or {}).get("location")
        if isinstance(location, dict):
            location = location.get("name")
        if isinstance(location, str) and location.strip():
            geographies[location.strip()] += 1
    return {
        "posting_count": len(seen),
        "skills": sorted(skills),
        "skill_counts": dict(sorted(skills.items())),
        "roles": {key: value / roles.total() for key, value in sorted(roles.items())},
        "seniority": {key: value / levels.total() for key, value in sorted(levels.items())},
        "hiring_geography": dict(sorted(geographies.items())),
    }


def save_snapshot(con, company_id, raw, source_url, provider, when):
    """Save source JSON and publish the most recent normalized snapshot."""
    when = date.fromisoformat(when).isoformat()
    record = summarize(raw)
    record.update(career_site=provider, hiring_evidence="observed", hiring_source_url=source_url, hiring_snapshot_date=when)
    with con:
        con.execute(
            """INSERT INTO job_snapshots VALUES(?,?,?,?)
               ON CONFLICT(company_id,snapshot_date,source_url) DO UPDATE SET raw_json=excluded.raw_json""",
            (company_id, when, source_url, json.dumps(raw, ensure_ascii=False)),
        )
        con.execute(
            """INSERT INTO observed_talent VALUES(?,?,?)
               ON CONFLICT(company_id) DO UPDATE SET snapshot_date=excluded.snapshot_date,record_json=excluded.record_json
               WHERE excluded.snapshot_date>=observed_talent.snapshot_date""",
            (company_id, when, json.dumps(record, ensure_ascii=False)),
        )
    return record


def main():
    """Collect one employer's already-verified public board or import its JSON."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("company", help="Company ID or name")
    parser.add_argument("--provider", required=True, choices=(*ENDPOINTS, "workday", "custom"))
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--board", help="Verified public board identifier")
    source.add_argument("--file", type=argparse.FileType("r", encoding="utf-8"))
    parser.add_argument("--source-url", help="Public source URL for imported JSON")
    parser.add_argument("--date", default=date.today().isoformat())
    args = parser.parse_args()
    with closing(db.connect()) as con:
        company = db.get_company(con, args.company)
        if company is None:
            parser.error("Company is absent from the local company directory")
        if args.board:
            if args.provider not in ENDPOINTS or not re.fullmatch(r"[a-zA-Z0-9_.-]+", args.board):
                parser.error("This provider or board identifier does not support live collection")
            url = ENDPOINTS[args.provider].format(slug=args.board)
            with urllib.request.urlopen(url, timeout=20) as response:
                raw = json.load(response)
        else:
            info = urllib.parse.urlsplit(args.source_url or "")
            if info.scheme != "https" or not info.hostname or info.username or info.password:
                parser.error("Supply the official HTTPS --source-url with --file")
            url = args.source_url
            raw = json.load(args.file)
        result = save_snapshot(con, company["id"], raw, url, args.provider, args.date)
        print(f"{company['name']}: {result['posting_count']} distinct postings, {len(result['skills'])} observed skills")


if __name__ == "__main__":
    main()
