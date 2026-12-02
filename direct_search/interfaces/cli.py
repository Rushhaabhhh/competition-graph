"""Dispatch the local application and offline maintenance commands."""

import argparse
import json
from contextlib import closing
from pathlib import Path

from ..engine import Engine
from ..operations import audit, evaluation, review
from ..store import ROOT, build, connect
from .http import serve


def main() -> None:
    """Dispatch a command with its existing flags and default paths."""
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
        from ..operations import precompute

        precompute.run(online=not args.offline)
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
                    audit.coverage(db)
                    if args.command == "coverage"
                    else audit.evaluate(db),
                    indent=2,
                )
            )
    else:
        serve(args.port, online=not args.offline)
