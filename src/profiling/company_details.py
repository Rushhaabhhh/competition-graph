"""Transfer company-level facts from an existing collection without provider calls."""

import argparse
import json
import re
import sqlite3
from contextlib import closing
from html import unescape
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

import src.storage.db as db
import src.profiling.evidence as evidence
from src.profiling.directory import read_json, validate_directory
from src.storage.paths import COMPANY_DETAILS, DIRECTORY


def _clean(value: str | None, limit: int) -> str | None:
    if not isinstance(value, str):
        return None
    return " ".join(unescape(value).split())[:limit].strip() or None


def _list(value: str | None, *, split_commas: bool = False) -> list[str]:
    if not value:
        return []
    if value.lstrip().startswith("["):
        items = json.loads(value)
    else:
        items = value.split(",") if split_commas else [value]
    return list(dict.fromkeys(text for item in items if (text := _clean(item, 160))))


def _website(value: str | None) -> str | None:
    if not evidence.host(value):
        return None
    url = urlsplit(value if "://" in value else "https://" + value)
    return url._replace(query="", fragment="").geturl()


def _latest(value: str | None, *, headcount: bool = False) -> dict | None:
    valid = []
    for item in json.loads(value or "[]"):
        amount, unit = item.get("amount"), item.get("unit")
        if item.get("rank") == "deprecated" or not isinstance(amount, str):
            continue
        if not re.fullmatch(r"\+?\d+" if headcount else r"\+?\d+(?:\.\d+)?", amount):
            continue
        if headcount and unit != "1":
            continue
        if not headcount and not re.fullmatch(r"https?://www\.wikidata\.org/entity/Q\d+", unit or ""):
            continue
        valid.append(item)
    if not valid:
        return None
    item = max(valid, key=lambda entry: (
        entry.get("point_in_time") or "", entry.get("rank") == "preferred",
        entry.get("statement_id") or "",
    ))
    return {
        "amount": int(item["amount"]) if headcount else item["amount"].lstrip("+"),
        "unit": item["unit"],
        "point_in_time": item.get("point_in_time"),
        "statement_id": item.get("statement_id"),
    }


def _record(row: sqlite3.Row, identity_issues: dict[str, str]) -> dict:
    record = {"id": row["id"], "name": row["name"]}
    if issue := identity_issues.get(str(row["id"])):
        return {**record, "identity_review": issue}
    sources = {
        name: {key: entry[key] for key in ("url", "retrieved_at", "dataset_id", "collected_at") if entry.get(key)}
        for name, entry in json.loads(row["sources"] or "{}").items() if entry.get("status") == "success"
    }
    countries = _list(row["country_codes_array"]) or _list(row["country_code"], split_commas=True)
    linkedin_count = row["employees_in_linkedin"]
    details = {
        "website": _website(row["website"]),
        "description": _clean(row["about"], 1000) or _clean(row["description"], 1000),
        "industries": _list(row["industries"]),
        "specialties": _list(row["specialties"], split_commas=True),
        "headquarters": _clean(row["headquarters"], 180),
        "country_codes": list(dict.fromkeys(code.upper() for code in countries if re.fullmatch(r"[A-Za-z]{2}", code))),
        "organization_type": _clean(row["organization_type"], 100),
        "company_size": _clean(row["company_size"], 100),
        "employees_linkedin": linkedin_count if isinstance(linkedin_count, int) and linkedin_count >= 0 else None,
        "employee_count": _latest(row["employee_count"], headcount=True),
        "revenue": _latest(row["revenue"]),
        "sources": sources,
    }
    return {**record, **{k: v for k, v in details.items() if v is not None and v != [] and v != {}}}


def export_details(source: Path, review_file: Path, output: Path) -> int:
    """Copy only selected company fields from the read-only source database."""
    identity_issues = json.loads(review_file.read_text(encoding="utf-8"))
    sql = """
        SELECT id,name,website,about,description,industries,specialties,headquarters,
               country_code,country_codes_array,organization_type,company_size,
               employees_in_linkedin,employee_count,revenue,sources
        FROM company_info ORDER BY id
    """
    with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as con:
        con.row_factory = sqlite3.Row
        records = [_record(row, identity_issues) for row in con.execute(sql)]
    upstream = {row["id"]: db.canonical(row["name"]) for row in validate_directory(records)}
    directory = {row["id"]: db.canonical(row["name"]) for row in read_json(DIRECTORY)}
    if upstream != directory:
        raise ValueError("Upstream company_info does not match the local company directory")
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=output.parent, delete=False) as temporary:
        path = Path(temporary.name)
        try:
            json.dump(records, temporary, indent=2, ensure_ascii=False)
            temporary.write("\n")
            temporary.close()
            path.replace(output)
        finally:
            path.unlink(missing_ok=True)
    return len(records)


def load_details(con: sqlite3.Connection, source: Path = COMPANY_DETAILS) -> int:
    """Match the snapshot to directory rows by workbook ID and normalized name."""
    if not source.is_file():
        return 0
    originals = {
        row["sno"]: row for row in con.execute("SELECT id,sno,name FROM companies WHERE sno IS NOT NULL")
    }
    records = json.loads(source.read_text(encoding="utf-8"))
    seen = set()
    values = []
    for record in records:
        source_id = record["id"]
        row = originals.get(source_id)
        if source_id in seen or not row or db.canonical(row["name"]) != db.canonical(record["name"]):
            raise ValueError(f"Duplicate or mismatched company in details snapshot: {source_id}")
        seen.add(source_id)
        values.append((row["id"], json.dumps(record, sort_keys=True, ensure_ascii=False)))
    if seen != originals.keys():
        raise ValueError("Company details snapshot does not match the directory")
    with con:
        con.executemany(
            """INSERT INTO company_details(company_id,record_json) VALUES(?,?)
               ON CONFLICT(company_id) DO UPDATE SET record_json=excluded.record_json
               WHERE company_details.record_json!=excluded.record_json""",
            values,
        )
    return len(values)


def merge_profile(profile: dict, details: dict) -> dict:
    """Fill missing business context, preserving known taxonomy and reviewed identities."""
    if not details or details.get("identity_review"):
        return profile
    existing = evidence.host(profile.get("website"))
    incoming = evidence.host(details.get("website"))
    if existing and incoming and not evidence.same_site(existing, incoming):
        return profile
    fields = {
        "website": details.get("website"),
        "description": details.get("description"),
        "industry": next(iter(details.get("industries", [])), None),
        "geography": details.get("country_codes"),
    }
    return {
        **profile,
        **{key: value for key, value in fields.items() if value and not profile.get(key)},
        "company_details": details,
    }


def enrichment_website(con: sqlite3.Connection, company: sqlite3.Row) -> str | None:
    """Use the stored site for evidence retrieval, except on flagged source identities."""
    row = con.execute(
        """SELECT d.record_json, p.record_json AS catalog
           FROM company_details d LEFT JOIN catalog_profiles p ON p.company_id=d.company_id
           WHERE d.company_id=?""",
        (company["id"],),
    ).fetchone()
    if not row:
        return company["website"]
    details = json.loads(row["record_json"])
    if details.get("identity_review"):
        catalog = json.loads(row["catalog"] or "{}")
        return catalog.get("website") if catalog.get("provider") == "reviewed_official" else None
    return company["website"] or details.get("website")


def business_context(profile: dict) -> str:
    """Provide bounded source text to business retrieval and text ranking."""
    details = profile.get("company_details", {})
    return " ".join(filter(None, (
        ", ".join(details.get("industries", [])[:4]),
        ", ".join(details.get("specialties", [])[:8]),
        " ".join(details.get("description", "").split()[:65]),
    )))


def main() -> None:
    """Refresh the export from an upstream SQLite file, then load the local database."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, help="Path to upstream companies.sqlite3")
    parser.add_argument("--identity-review", type=Path, help="Path to upstream label_identity_review.json")
    args = parser.parse_args()
    if bool(args.source) != bool(args.identity_review):
        parser.error("--source and --identity-review must be supplied together")
    if args.source:
        COMPANY_DETAILS.parent.mkdir(parents=True, exist_ok=True)
        export_details(args.source, args.identity_review, COMPANY_DETAILS)
    with closing(db.connect()) as con:
        db.load_directory(con)
        count = load_details(con)
    print(f"Loaded {count} company detail records into {db.DB_PATH}")


if __name__ == "__main__":
    main()
