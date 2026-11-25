"""Snapshot verified career boards from a reviewed manifest."""

import argparse
import json
from contextlib import closing
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import urlopen

import src.storage.db as db
import src.hiring.jobs as jobs
from src.storage.paths import ROOT


def collect(con, manifest):
    """Collect approved boards and report failures without mislabelling them as empty."""
    result = []
    for row in manifest:
        name, url = row["name"], row["url"]
        board = jobs.board_from_hits(name, [{"url": url, "title": name}])
        if not board:
            result.append({"name": name, "status": "board_identity_unconfirmed"})
            continue
        try:
            snapshot = jobs.capture_board(con, name, board, urlopen)
        except HTTPError as exc:
            result.append({"name": name, "status": f"http_{exc.code}"})
        except (OSError, ValueError) as exc:
            result.append({"name": name, "status": type(exc).__name__})
        else:
            result.append({
                "name": name,
                "status": "observed" if snapshot else "no_postings",
                "postings": snapshot["posting_count"] if snapshot else 0,
            })
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=ROOT / "config/career_boards.json")
    args = parser.parse_args()
    with closing(db.connect()) as con:
        print(json.dumps(collect(con, json.loads(args.manifest.read_text())), indent=2))


if __name__ == "__main__":
    main()
