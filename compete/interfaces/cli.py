"""Command line interface.

    build        ingest reference data + raw exports, enrich, index, embed
    search       top competitors for one company
    serve        web application and JSON API
    precompute   warm the result cache for the directory companies
    evaluate     recall and stage-loss against data/benchmarks
    ...          ingest, enrich, index, embed, models, fit, doctor, stats, buckets

Run `python -m compete <command> --help` for options.
"""

import argparse
import json
import sys
import time

from ..config import REFERENCE, REPORTS, load
from ..core.store import Store
from ..evaluation import evaluate
from ..indexing import buckets, enrich, ingest
from ..integrations import semantic
from ..integrations.providers import Budget, Providers
from ..search import score
from ..search.pipeline import Engine


def _print_report(report, as_json):
    if as_json:
        print(json.dumps(report, indent=2, ensure_ascii=False, default=str))
        return
    target = report["target"]
    counts = report["counts"]
    print(f"\n{target['name']}  ({target.get('domain') or 'no domain'})")
    print(f"  {counts['returned']} competitors from a pool of {counts['pool']}; "
          f"{counts['rejected']} removed by verification" + ("  [cached]" if report.get("cache_hit") else ""))
    print()
    for row in report["results"]:
        print(f"{row['rank']:>3}. {row['name'][:38]:<38} {row['score']:>5}  {(row['explanation'] or '')[:90]}")
    if report["rejected"]:
        print("\n  removed by verification (sample):")
        for row in report["rejected"][:8]:
            print(f"    - {row['name'][:40]:<40} {', '.join(row['reasons'])}")
    diagnostics = report["diagnostics"]
    if diagnostics["provider_errors"] or diagnostics["notes"]:
        print("\n  provider notes: " + ", ".join(diagnostics["provider_errors"] + diagnostics["notes"]))
    print(f"\n  {diagnostics['seconds']}s")


def _parser():
    parser = argparse.ArgumentParser(prog="compete", description="Find the top competitors of any company.")
    parser.add_argument("--db", help="SQLite path (default data/runtime/compete.sqlite)")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("build", help="Ingest reference data and raw exports, enrich, index and embed")
    p.add_argument("paths", nargs="*", help="Extra raw files (JSON, JSONL or CSV)")

    p = sub.add_parser("ingest", help="Load raw company data")
    p.add_argument("paths", nargs="*", help="Ziplabs/LinkedIn JSON, JSONL or CSV, or a generic company CSV")
    p.add_argument("--catalog", action="store_true", help="Also load data/reference/catalog")
    p.add_argument("--reference", action="store_true", help="Also load data/reference")

    p = sub.add_parser("enrich", help="Compute roles, offerings, markets and quality tiers")
    p.add_argument("--online", action="store_true", help="Crawl company sites and use the LLM extractor")
    p.add_argument("--all", action="store_true", help="Re-enrich every company, not only changed ones")
    p.add_argument("--limit", type=int, help="LLM call budget for this run (page budget is 4x)")

    sub.add_parser("index", help="Rebuild term statistics, vectors, postings and buckets")
    sub.add_parser("embed", help="Embed new or changed offerings (needs the optional models)")
    sub.add_parser("models", help="Download and verify the optional ONNX models")

    p = sub.add_parser("search", help="Top competitors for one company")
    p.add_argument("query", nargs="+")
    p.add_argument("--online", action="store_true", help="Use web search, crawling and the LLM")
    p.add_argument("--fresh", action="store_true", help="Recompute instead of using the cached result")
    p.add_argument("--json", action="store_true", help="Print the full JSON report")
    p.add_argument("--limit", type=int, help="Number of competitors (default 25)")

    p = sub.add_parser("serve", help="Run the web application and JSON API")
    p.add_argument("--online", action="store_true", help="Instant answers plus online refinement in the background")
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--host", default="127.0.0.1")

    p = sub.add_parser("precompute", help="Warm the result cache for the directory companies")
    p.add_argument("--online", action="store_true", help="Online refinement (uses web search and LLM credits)")
    p.add_argument("--limit", type=int, help="Only the first N directory companies")

    p = sub.add_parser("evaluate", help="Recall and stage-loss against data/benchmarks")
    p.add_argument("--online", action="store_true")
    p.add_argument("--cached", action="store_true", help="Allow cached results")
    p.add_argument("--output", default=str(REPORTS / "evaluation.json"))
    p.add_argument("targets", nargs="*")

    sub.add_parser("fit", help="Fit scorer weights from labelled pairs")
    sub.add_parser("doctor", help="Check provider settings with one minimal live call each")
    sub.add_parser("stats", help="Store and bucket statistics")
    sub.add_parser("buckets", help="The largest induced cluster buckets")
    return parser


def _build(store, config, paths):
    if store.count("company") == 0:
        print("catalog:", ingest.load_seed(store), "companies")
    if (REFERENCE / "companies.json").exists():
        print("reference:", ingest.load_reference(store, REFERENCE))
    pack = REFERENCE / "first_party_offerings.json"
    if pack.exists():
        print("first-party evidence:", ingest.load_offering_records(store, pack, "spine"), "companies")
    for path in [*paths, *ingest.raw_files()]:
        print(f"raw {path}: {ingest.load_file(store, path, 'ziplabs')} rows")
    enrich.enrich_all(store, only_stale=True)
    buckets.build_index(store, config, log=print)
    model = semantic.Semantic()
    if model.available:
        print(f"embedded {semantic.embed_store(store, model)} offerings")
    else:
        print("semantic layer off (optional): pip install -r requirements-optional.txt && python -m compete models")


def _precompute(store, config, online, limit):
    engine = Engine(store, config, online=online)
    directory = REFERENCE / "companies.json"
    if directory.exists():
        names = [row["name"] for row in json.loads(directory.read_text(encoding="utf-8"))]
    else:
        names = [row[0] for row in store.db.execute("SELECT name FROM company WHERE selectable=1 ORDER BY name")]
    names = names[:limit] if limit else names
    started, missing = time.time(), 0
    for index, name in enumerate(names, 1):
        try:
            if not engine.peek(name):
                engine.search(name)
        except LookupError:
            missing += 1
        if index % 25 == 0 or index == len(names):
            print(f"{index}/{len(names)} warmed in {round(time.time() - started)}s ({missing} not found)")


def _serve(store, config, online, host, port):
    from .server import serve

    if not online:
        return serve(Engine(store, config, online=False), host, port)
    # Instant offline answers in the foreground; online refinement on a background worker
    # with its own database connection.
    db_path = store.path

    def make_online(shared=None):
        return Engine(shared or Store(db_path), config, online=True)

    return serve(Engine(store, config, online=False), host, port, make_online)


def main(argv=None):
    args = _parser().parse_args(argv)
    config = load()
    store = Store(args.db) if args.db else Store()
    try:
        return _run(args, config, store) or 0
    finally:
        store.close()


def _run(args, config, store):
    command = args.command
    if command == "build":
        _build(store, config, args.paths)
    elif command == "ingest":
        total = sum(ingest.load_file(store, path) for path in args.paths)
        if args.catalog:
            total += ingest.load_seed(store)
        if args.reference:
            print(ingest.load_reference(store, REFERENCE))
        print(f"ingested {total} rows ({store.count('company')} companies in store)")
    elif command == "enrich":
        providers = Providers(store, config, online=args.online)
        limits = dict(config["budgets"])
        if args.limit:
            limits.update(llm_calls=args.limit, page_fetches=args.limit * 4, seconds=10**9)
        elif args.online:
            limits.update(llm_calls=10**9, page_fetches=10**9, seconds=10**9)
        count = enrich.enrich_all(store, providers, Budget(limits), crawl=args.online, use_llm=args.online,
                                  only_stale=not args.all, log=print)
        print(f"enriched {count} companies")
    elif command == "index":
        buckets.build_index(store, config, log=print)
    elif command == "embed":
        model = semantic.Semantic()
        if not model.available:
            print("Semantic layer unavailable: pip install -r requirements-optional.txt && python -m compete models", file=sys.stderr)
            return 1
        print(f"embedded {semantic.embed_store(store, model, log=print)} offerings")
    elif command == "models":
        semantic.download()
        print("models verified in data/models")
    elif command == "search":
        try:
            report = Engine(store, config, online=args.online).search(" ".join(args.query), fresh=args.fresh, limit=args.limit)
        except LookupError as error:
            print(error, file=sys.stderr)
            return 1
        _print_report(report, args.json)
    elif command == "serve":
        _serve(store, config, args.online, args.host, args.port)
    elif command == "precompute":
        _precompute(store, config, args.online, args.limit)
    elif command == "evaluate":
        result = evaluate.run(Engine(store, config, online=args.online), args.targets or None, fresh=not args.cached)
        REPORTS.mkdir(parents=True, exist_ok=True)
        with open(args.output, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(result, indent=2, ensure_ascii=False, default=str))
        print(json.dumps(result["summary"], indent=2))
    elif command == "fit":
        rows = score.training_rows(store)
        model, accuracy = score.fit(rows, config["score"])
        store.set_meta("score_model", model)
        store.commit()
        print(json.dumps({"pairs": len(rows), "training_accuracy": accuracy, "model": model}, indent=2))
    elif command == "doctor":
        print(json.dumps(Providers(store, config, online=True).doctor(), indent=2))
    elif command == "stats":
        print(json.dumps({
            "companies": store.count("company"),
            "selectable": store.count("company", "selectable=1"),
            "discovered": store.count("company", "status='discovered'"),
            "offerings": store.count("offering"),
            "embeddings": store.count("embedding"),
            "by_quality": dict(store.db.execute("SELECT quality, COUNT(*) FROM company GROUP BY quality").fetchall()),
            "by_role": dict(store.db.execute("SELECT role, COUNT(*) FROM company GROUP BY role").fetchall()),
            "buckets": dict(store.db.execute("SELECT kind, COUNT(*) FROM bucket GROUP BY kind").fetchall()),
            "edges": dict(store.db.execute("SELECT status, COUNT(*) FROM edge GROUP BY status").fetchall()),
            "labels": store.count("label"),
        }, indent=2))
    elif command == "buckets":
        for row in store.db.execute("SELECT id, label, size FROM bucket WHERE kind='cluster' AND parent IS NULL ORDER BY size DESC LIMIT 40"):
            print(f"{row[2]:>6}  {row[0]:<14} {row[1]}")
    return 0
