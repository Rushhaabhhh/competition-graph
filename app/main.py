"""Local API, evaluation and build entry points."""

import argparse
import csv
import json
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import evaluation, review
from .engine import Engine
from .store import ROOT, SPINE, build, connect


def companies(db):
    return [
        {"id": k, "name": n}
        for k, n in db.execute(
            "SELECT id,name FROM company WHERE source IN ('raw','directory') ORDER BY name COLLATE NOCASE,id"
        )
    ]


def coverage(db):
    """Count actual top-25 outputs over every eligible input with providers offline."""
    totals = defaultdict(Counter)
    inputs = db.execute(
        "SELECT id,source FROM company WHERE source IN ('directory','raw') ORDER BY id"
    ).fetchall()
    with closing(Engine(db)) as engine:
        for key, source in inputs:
            report = engine.search(key)
            count = len(report["results"])
            cohort = totals[source]
            cohort["inputs"] += 1
            cohort["at_least_one"] += count > 0
            cohort["at_least_three"] += count >= 3
            cohort["full_25"] += count == 25
            cohort["with_evidence_ranked_results"] += (
                report.get("evidence_ranked_count", count) > 0
            )
            cohort["slots"] += count
            cohort["verified_slots"] += report["verified_count"]
            cohort["fallback_slots"] += report.get("fallback_count", 0)
            cohort["provisional_slots"] += report["provisional_count"]
    return dict(totals)


def evaluate(db):
    with closing(Engine(db)) as engine:
        directory = companies(db)
        by_name = {row["name"]: row["id"] for row in directory}
        details = []
        with (SPINE / "examples/business_pairs.csv").open() as f:
            for ref in csv.DictReader(f):
                report = engine.search(by_name[ref["target"]])
                rank = next(
                    (
                        row["rank"]
                        for row in report["results"]
                        if row["status"] == "verified"
                        and row["name"] == ref["candidate"]
                        and any(
                            m["workflow"] == ref["workflow"] or not ref["workflow"]
                            for m in row["product_matches"]
                            if m["relationship"] == "direct"
                        )
                    ),
                    None,
                )
                details.append({**ref, "rank_with_matching_workflow": rank})
        positives = [r for r in details if r["expected"] == "direct"]
        return {
            "inputs": len(directory),
            "reference_recall_at_25": sum(
                bool(r["rank_with_matching_workflow"]) for r in positives
            )
            / len(positives),
            "excluded_returned_in_scope": sum(
                bool(r["rank_with_matching_workflow"])
                for r in details
                if r["expected"] == "excluded"
            ),
            "pairs": details,
        }


class Handler(BaseHTTPRequestHandler):
    def send(self, status, data, kind="application/json"):
        payload = (
            json.dumps(data, default=str).encode()
            if kind == "application/json"
            else data
        )
        self.send_response(status)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        url = urlsplit(self.path)
        files = {
            "/": ("index.html", "text/html"),
            "/styles.css": ("styles.css", "text/css"),
            "/app.js": ("app.js", "text/javascript"),
        }
        if url.path in files:
            name, kind = files[url.path]
            return self.send(200, (ROOT / "web" / name).read_bytes(), kind)
        with closing(connect()) as db:
            if url.path == "/api/companies":
                return self.send(200, companies(db))
            if url.path == "/api/search":
                query = parse_qs(url.query)
                company = query.get("id", [""])[0]
                fresh = query.get("fresh") == ["1"]
                try:
                    with closing(Engine(db, self.server.online)) as engine:
                        return self.send(200, engine.search(company, fresh=fresh))
                except ValueError as exc:
                    return self.send(400, {"error": str(exc)})
                except (OSError, sqlite3.Error, KeyError, TypeError, RuntimeError):
                    self.log_error("Search failed for the requested ID")
                    return self.send(
                        500,
                        {
                            "error": "Search failed. Check the local database and provider settings."
                        },
                    )
        self.send(404, {"error": "Unknown endpoint"})


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "command",
        choices=[
            "build",
            "evaluate",
            "benchmark",
            "precompute",
            "coverage",
            "serve",
            "review-pool",
            "review-benchmark",
        ],
    )
    parser.add_argument("--port", type=int, default=8010)
    parser.add_argument("--offline", action="store_true")
    parser.add_argument(
        "--fresh",
        action="store_true",
        help="recompute benchmark results and pair scores",
    )
    parser.add_argument(
        "--online", action="store_true", help="enable providers for benchmark"
    )
    parser.add_argument(
        "--output", type=Path, default=ROOT / "data/dataset/evaluation.json"
    )
    parser.add_argument(
        "--before", type=Path, help="baseline target reports to compare"
    )
    parser.add_argument(
        "--reports", type=Path, default=ROOT / "data/dataset/companies.json"
    )
    parser.add_argument("--review-dir", type=Path, default=ROOT / "data/dataset/review")
    parser.add_argument("--sample-size", type=int, default=20)
    args = parser.parse_args()
    if args.command == "build":
        print(build())
    elif args.command == "precompute":
        from .precompute import run

        run(online=not args.offline)
    elif args.command == "benchmark":
        with closing(connect()) as db:
            evaluation.benchmark(
                db,
                Engine,
                online=args.online,
                output=args.output,
                before=args.before,
                fresh=args.fresh,
            )
    elif args.command == "review-pool":
        if args.sample_size < 1:
            parser.error("--sample-size must be positive")
        print(
            json.dumps(
                review.export(args.reports, args.review_dir, args.sample_size), indent=2
            )
        )
    elif args.command == "review-benchmark":
        print(json.dumps(review.evaluate(args.reports, args.review_dir), indent=2))
    elif args.command in {"coverage", "evaluate"}:
        with closing(connect()) as db:
            print(
                json.dumps(
                    coverage(db) if args.command == "coverage" else evaluate(db),
                    indent=2,
                )
            )
    else:
        with HTTPServer(("127.0.0.1", args.port), Handler) as server:
            server.online = not args.offline
            print(f"http://127.0.0.1:{args.port}", flush=True)
            server.serve_forever()


if __name__ == "__main__":
    main()
