"""Snapshot verified career boards from a reviewed manifest."""

import argparse
import json
from contextlib import closing
from datetime import date
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import urlopen

import src.storage.db as db
import src.hiring.jobs as jobs
from src.hiring import smartrecruiters, workday
from src.storage.paths import ROOT


def collect(con, manifest):
    """Collect approved boards and report failures without mislabelling them as empty."""
    result = []
    for row in manifest:
        name, url = row["name"], row["url"]
        try:
            if row.get("provider") in {"workday", "smartrecruiters"}:
                snapshot = collect_public_sample(con, row)
            else:
                board = jobs.board_from_url(url) if row.get("board_name") else jobs.board_from_hits(
                    name, [{"url": url, "title": name}],
                )
                if not board:
                    result.append({"name": name, "status": "board_identity_unconfirmed"})
                    continue
                snapshot = jobs.capture_board(con, name, board, urlopen)
        except HTTPError as exc:
            result.append({"name": name, "status": f"http_{exc.code}"})
        except (OSError, ValueError, KeyError) as exc:
            result.append({"name": name, "status": type(exc).__name__})
        else:
            if snapshot is None:
                result.append({"name": name, "status": "no_postings", "postings": 0, "skills": 0})
                continue
            result.append({
                "name": name,
                "status": "observed" if snapshot["skills"] else "no_matched_skills",
                "postings": snapshot["posting_count"],
                "skills": len(snapshot["skills"]),
            })
    return result


def collect_public_sample(con, row):
    """Cache a dated job-posting sample under the verified employer."""
    name, url, provider = row["name"], row["url"], row["provider"]
    company = db.get_company(con, name)
    if company is None:
        raise ValueError(f"Employer is absent from the directory: {name}")
    today = date.today().isoformat()
    cached = con.execute(
        "SELECT raw_json FROM job_snapshots WHERE company_id=? AND snapshot_date=? AND source_url=?",
        (company["id"], today, url),
    ).fetchone()
    if cached:
        return jobs.summarize(json.loads(cached[0]))
    if provider == "workday":
        raw = workday.snapshot(url, urlopen)
    else:
        raw = smartrecruiters.snapshot(url, row.get("board_name", name), urlopen)
    if not raw["jobs"]:
        if raw["listing"].get("total", raw["listing"].get("totalFound")):
            raise ValueError("Openings were listed but their descriptions could not be collected")
        return None
    return jobs.save_snapshot(con, company["id"], raw, url, provider, today)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=ROOT / "config/career_boards.json")
    parser.add_argument("--company", action="append", help="Collect a named employer, repeatable")
    args = parser.parse_args()
    manifest = json.loads(args.manifest.read_text())
    if args.company:
        wanted = {name.casefold() for name in args.company}
        manifest = [row for row in manifest if row["name"].casefold() in wanted]
        if wanted != {row["name"].casefold() for row in manifest}:
            parser.error("Requested employer is missing from the manifest")
    with closing(db.connect()) as con:
        db.load_directory(con)
        print(json.dumps(collect(con, manifest), indent=2))


if __name__ == "__main__":
    main()
