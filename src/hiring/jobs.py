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

import src.storage.db as db
import src.profiling.evidence as evidence
import src.discovery.inventory as inventory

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
    "semiconductor": r"silicon|asic|physical design|semiconductor|chip design",
    "manufacturing": r"manufactur|process engineer|maintenance technician",
    "finance": r"accountant|financial analyst|credit analyst|audit|investment bank",
    "clinical": r"clinical|nurs(?:e|ing)|pharmacist|medical technologist",
    "supply-chain": r"supply chain|procurement|logistics|warehouse",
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
    "asic-design": r"asic design|chip design",
    "verilog": r"systemverilog|system verilog|verilog",
    "rtl-design": r"rtl design|register.transfer level",
    "network-engineering": r"network engineering|routing and switching",
    "credit-risk": r"credit risk",
    "financial-modeling": r"financial modell?ing",
    "financial-reporting": r"financial reporting",
    "internal-audit": r"internal audit",
    "clinical-trials": r"clinical trials?",
    "good-manufacturing-practice": r"good manufacturing practices?|cgmp|gmp",
    "regulatory-affairs": r"regulatory affairs",
    "quality-management": r"quality management systems?|iso 9001",
    "lean-manufacturing": r"lean manufacturing|six sigma",
    "supply-chain-planning": r"supply chain planning|demand planning",
    "inventory-management": r"inventory management",
    "preventive-maintenance": r"preventive maintenance|preventative maintenance",
    "cash-handling": r"cash handling|cash register operation",
    "visual-merchandising": r"visual merchandising",
    "food-safety": r"food safety|haccp",
    "hotel-property-management": r"hotel property management systems?|opera pms|opera cloud",
    "hotel-revenue-management": r"hotel revenue management|yield management",
    "field-service": r"field service engineer|field service engineering",
    "industrial-controls": r"programmable logic controllers?|industrial automation",
    "material-handling": r"material handling|package handl(?:er|ing)",
    "customs-clearance": r"customs clearance|customs brokerage",
    "commercial-driving": r"commercial driver.s licen[cs]e|c1 licen[cs]e",
}


def _clean(value):
    text = re.sub(r"<[^>]*>", " ", html.unescape(value or ""))
    return " ".join(text.split())


def _first_category(patterns, title):
    return next((key for key, pattern in patterns.items() if re.search(pattern, title, re.I)), None)


def summarize(raw):
    """Derive role, seniority and skill counts from unique requisitions."""
    rows = raw if isinstance(raw, list) else raw.get("jobs") if isinstance(raw, dict) else None
    if not isinstance(rows, list):
        raise ValueError("Expected a job list or an object with a jobs list")
    seen, roles, levels, skills = set(), Counter(), Counter(), Counter()
    geographies, role_seniority = Counter(), Counter()
    for row in rows:
        if not isinstance(row, dict):
            continue
        requisition = row.get("requisition_id") or row.get("posting_id") or row.get("requisitionId") or row.get("internal_job_id") or row.get("jobReqId") or row.get("refNumber") or row.get("id") or row.get("jobUrl")
        title = row.get("title") or row.get("text") or row.get("name")
        if not requisition or not isinstance(title, str) or str(requisition) in seen:
            continue
        seen.add(str(requisition))
        role = _first_category(ROLE_PATTERNS, title)
        level = _first_category(LEVELS, title)
        if role:
            roles[role] += 1
        if level:
            levels[level] += 1
        if role and level:
            role_seniority[f"{role}/{level}"] += 1
        description = next(
            (row[k] for k in ("content", "descriptionPlain", "descriptionHtml", "description", "jobDescription")
             if isinstance(row.get(k), str) and row[k]), "",
        )
        if not description and isinstance(row.get("jobAd"), dict):
            sections = row["jobAd"].get("sections") or {}
            description = " ".join(
                section.get("text", "") for key in ("jobDescription", "qualifications")
                if isinstance(section := sections.get(key), dict)
            )
        text = f"{title} {_clean(description)}"
        for skill, aliases in SKILL_ALIASES.items():
            if re.search(rf"(?<!\w)(?:{aliases})(?!\w)", text, re.I):
                skills[skill] += 1
        location = row.get("location") or (row.get("categories") or {}).get("location")
        if isinstance(location, dict):
            location = location.get("name") or ", ".join(location[k] for k in ("city", "country") if location.get(k))
        if isinstance(location, str) and location.strip():
            geographies[location.strip()] += 1
    return {
        "posting_count": len(seen),
        "skills": sorted(skills),
        "skill_counts": dict(sorted(skills.items())),
        "roles": {key: value / roles.total() for key, value in sorted(roles.items())},
        "seniority": {key: value / levels.total() for key, value in sorted(levels.items())},
        "role_seniority": dict(sorted(role_seniority.items())),
        "hiring_geography": dict(sorted(geographies.items())),
    }


def save_snapshot(con, company_id, raw, source_url, provider, when):
    """Save source JSON and publish the most recent normalized snapshot."""
    when = date.fromisoformat(when).isoformat()
    record = summarize(raw)
    record.update(career_site=provider, hiring_evidence="observed", hiring_source_url=source_url, hiring_snapshot_date=when)
    if provider in ("workday", "smartrecruiters") and isinstance(raw, dict) and "sample_limit" in raw:
        record["sample_limit"] = raw["sample_limit"]
        listing = raw.get("listing", {})
        record["source_openings"] = listing.get("total", listing.get("totalFound"))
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
        latest = con.execute(
            "SELECT record_json FROM observed_talent WHERE company_id=?", (company_id,)
        ).fetchone()
        inventory.index_profile(con, company_id, "talent", json.loads(latest[0]))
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


def board_from_url(url):
    """Identify supported public posting boards from known ATS hosts."""
    domain = evidence.host(url)
    parsed = urllib.parse.urlsplit(url or "")
    parts = parsed.path.strip("/").split("/")
    if domain in {"job-boards.greenhouse.io", "boards.greenhouse.io"} and parsed.path == "/embed/job_app":
        parts = urllib.parse.parse_qs(parsed.query).get("for", [])
    if not parts or not re.fullmatch(r"[A-Za-z0-9_-]+", parts[0]):
        return None
    ats = {
        "boards.greenhouse.io": "greenhouse", "job-boards.greenhouse.io": "greenhouse",
        "jobs.lever.co": "lever", "jobs.eu.lever.co": "lever-eu",
        "jobs.ashbyhq.com": "ashby",
    }.get(domain)
    return (ats, parts[0]) if ats else None


def board_from_hits(name, hits, website=None):
    """Find an ATS link on an official careers page or a matching employer board."""
    official = evidence.official_hits(name, hits, website)
    for hit in official:
        for link in re.findall(r'https://[^\s<>\])"\']+', hit.get("markdown") or ""):
            if board := board_from_url(link):
                return board
    brand = evidence.brand_key(name)
    for hit in hits:
        board = board_from_url(hit.get("url"))
        title = evidence.brand_key(hit.get("title") or "")
        if board and len(brand) >= 3 and brand == evidence.brand_key(board[1]) and brand in title:
            return board
    return None


def capture_board(con, name, board, opener, website=None):
    """Fetch observed jobs once per day and store a reusable talent profile."""
    provider, slug = board
    source_url = ENDPOINTS[provider].format(slug=slug)
    today = date.today().isoformat()
    company = db.get_company(con, name)
    if company:
        cached = con.execute(
            "SELECT raw_json FROM job_snapshots WHERE company_id=? AND snapshot_date=? AND source_url=?",
            (company["id"], today, source_url),
        ).fetchone()
        if cached:
            return save_snapshot(con, company["id"], json.loads(cached[0]), source_url, provider, today)
    with opener(source_url, timeout=20) as response:
        raw = json.load(response)
    if not summarize(raw)["posting_count"]:
        return None
    if company is None:
        with con:
            con.execute(
                """INSERT OR IGNORE INTO companies(name,canonical_id,website,source_meta)
                   VALUES(?,?,?,'{"_all":"public_job_board"}')""",
                (name, db.canonical(name), website),
            )
        company = db.get_company(con, name)
    return save_snapshot(con, company["id"], raw, source_url, provider, today)


if __name__ == "__main__":
    main()
