"""CG command line entry points."""
from argparse import ArgumentParser
from contextlib import closing
from datetime import date
import json
from pathlib import Path
import sqlite3
from time import perf_counter

from .api import serve
from .catalog import decode
from .evaluation import audit, load_baseline
from .flows import Features, MIN_SUPPORT
from .profiles import rows
from .ranking import Model
from .releases import Release, activate, build
from .replay import evaluate


def benchmark(release, baseline, exact, exact_flow):
    result = audit(release.catalog, Model(), load_baseline(baseline) if baseline else None, exact)
    result["note"] = "Exact and baseline comparisons apply to the inherited scorer. Flow peers are audited separately."
    times = []
    flow = flow_entries = 0
    for (identity,) in release.catalog.db.execute("SELECT id FROM profile ORDER BY id LIMIT 5000"):
        start = perf_counter()
        data = release.competitors(identity)
        times.append((perf_counter() - start) * 1000)
        observed = sum(item["evidence_type"] == "profile_shared_sources" for item in data["talent_peers"])
        flow += bool(observed)
        flow_entries += observed
    context = []
    for company, role, market, band in release.db.execute("SELECT company,role,market,band FROM bundle ORDER BY company,role,market,band LIMIT 5000"):
        start = perf_counter()
        release.context(company, role, market, band)
        context.append((perf_counter() - start) * 1000)
    result["full_lookup"] = latency(times) | {"companies_with_unscoped_flow_peers": flow,
                                                 "unscoped_directed_flow_entries": flow_entries}
    result["bundle_read"] = latency(context)
    if exact_flow:
        db = release.db
        count = db.execute("SELECT count(DISTINCT company) FROM support").fetchone()[0]
        if count > 500:
            raise ValueError("Exact flow audit is limited to 500 companies with hiring evidence")
        features = Features(db, release.catalog)
        queries = expected = returned = matched = 0
        for company, role, market in db.execute("""SELECT company,role,market FROM support
                        WHERE band='' AND kind='employer' AND n>=?""", (MIN_SUPPORT,)):
            record = db.execute("SELECT payload FROM peer WHERE company=? AND role=? AND market=?",
                                (company, role, market)).fetchone()
            saved = {item["company_id"] for item in decode(record[0])} if record else set()
            truth = {item["company_id"] for item in features.find_peers(company, role, market, exhaustive=True)}
            queries += 1
            expected += len(truth)
            returned += len(saved)
            matched += len(saved & truth)
        result["flow_exact_reference"] = {"scopes_checked": queries, "matched": matched, "expected": expected,
                                          "returned": returned, "recall_at_20": matched / expected if expected else None}
    return result


def latency(timings):
    values = sorted(timings)
    return {"samples": len(values), **({f"p{q}_ms": round(values[(len(values) * q + 99)//100 - 1], 4)
                                        for q in (50, 95, 99)} if values else {})}


def main():
    parser = ArgumentParser(description="Build and query the Competition Graph")
    parser.add_argument("--store", type=Path, default=Path("releases"))
    commands = parser.add_subparsers(dest="command", required=True)
    stage = commands.add_parser("build")
    stage.add_argument("--companies", type=Path, required=True)
    stage.add_argument("--candidates", type=Path, required=True)
    stage.add_argument("--as-of", type=date.fromisoformat, required=True)
    stage.add_argument("--version", required=True)
    stage.add_argument("--kind", choices=("synthetic", "profile_reported_start"), required=True)
    stage.add_argument("--active-scopes", type=Path)
    commands.add_parser("activate").add_argument("version")
    for name in ("lookup", "context", "audit", "replay", "serve", "registry"):
        command = commands.add_parser(name)
        command.add_argument("--version")
        if name in ("lookup", "context"):
            command.add_argument("company")
            command.add_argument("--role", default="")
            command.add_argument("--market", default="")
        if name == "lookup":
            command.add_argument("--limit", type=int, default=20)
        if name == "context":
            command.add_argument("--seniority", default="")
        if name == "audit":
            command.add_argument("--baseline", type=Path)
            command.add_argument("--exact-anchors", type=int, default=0)
            command.add_argument("--exact-flow", action="store_true")
        if name == "replay":
            command.add_argument("--windows", type=Path, required=True)
        if name == "serve":
            command.add_argument("--port", type=int, default=8780)
            command.add_argument("--demo-candidates", type=Path, default=Path("data/candidates/candidates_IN_synthetic_2250.jsonl"))
    args = parser.parse_args()
    try:
        if args.command == "build":
            result = build(args.store, args.version, args.companies, args.candidates, args.as_of,
                           args.kind, args.active_scopes)
        elif args.command == "activate":
            result = activate(args.store, args.version)
        elif args.command == "serve":
            serve(args.store, args.version, args.port, args.demo_candidates if args.demo_candidates.is_file() else None)
            return
        else:
            with closing(Release(args.store, args.version)) as release:
                if args.command == "registry":
                    for profile in release.catalog.all_profiles():
                        print(json.dumps({field: profile[field] for field in ("id", "name", "slug", "domain")} |
                                         {"registry_version": release.manifest["registry_version"]}, ensure_ascii=False))
                    return
                if args.command == "lookup":
                    result = release.competitors(args.company, args.role, args.market, args.limit)
                elif args.command == "context":
                    result = release.context(args.company, args.role, args.market, args.seniority)
                elif args.command == "audit":
                    result = benchmark(release, args.baseline, args.exact_anchors, args.exact_flow)
                else:
                    result = evaluate(release, rows(args.windows))
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (ValueError, KeyError, TypeError, OSError, sqlite3.Error) as error:
        parser.exit(2, f"{error}\n")


if __name__ == "__main__":
    main()
