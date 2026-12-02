"""Company evidence warehouse and competitor search CLI."""

from __future__ import annotations

import argparse
import json
from contextlib import closing
from pathlib import Path

import duckdb

from . import archive, compare, io, providers, refresh, verify
from .search import Search
from .search_cache import Cache
from .build import DEFAULT_RULES, build, rows

INPUTS = ("raw", "directory", "details", "reviewed", "identity", "wikidata", "pages")


def _print(value):
    print(json.dumps(value, ensure_ascii=False, indent=2, default=str))


def main():
    """Build, inspect, and query direct-competitor evidence."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--store", type=Path, default=Path("data"), help="snapshot output directory")
    commands = parser.add_subparsers(dest="command", required=True)
    builder = commands.add_parser("build", help="publish a new evidence snapshot")
    for field in INPUTS:
        builder.add_argument(f"--{field}", type=Path, action="append")
    builder.add_argument("--rules", type=Path, default=DEFAULT_RULES)
    builder.add_argument("--as-of", help="ISO date, defaults to the current date")
    commands.add_parser("report", help="show scope readiness and raw coverage")
    profile = commands.add_parser("profile", help="inspect a company's evidence")
    profile.add_argument("company")
    finder = commands.add_parser("find", help="return up to 25 verified direct competitors")
    finder.add_argument("company")
    finder.add_argument("--scope", help="select a specific offering workflow")
    finder.add_argument("--limit", type=int, default=25)
    pool = commands.add_parser("pool", help="show resolved discovery candidates before the sieve")
    pool.add_argument("company")
    pool.add_argument("--scope", help="select a specific offering workflow")
    for command in (finder, pool):
        command.add_argument("--pool-size", type=int, help="maximum distinct company candidates")
        command.add_argument("--offline", action="store_true", help="disable new network requests")
        command.add_argument("--env-file", type=Path, help="optional credentials file")

    pool_audit = commands.add_parser("pool-audit", help="measure offline candidate pool breadth and optional reviewed recall")
    pool_audit.add_argument("--references", type=Path)
    audit = commands.add_parser("audit", help="audit evidence decidability on reviewed pairs")
    audit.add_argument("pairs", type=Path)
    pair_audit = commands.add_parser("verify-audit", help="show offering-pair verdicts for reviewed examples")
    pair_audit.add_argument("pairs", type=Path)
    experiment = commands.add_parser("compare-verifiers", help="compare verifiers on frozen candidate evidence")
    mode = experiment.add_mutually_exclusive_group(required=True)
    mode.add_argument("--company")
    mode.add_argument("--replay", type=Path, help="read an earlier frozen pool and its evidence")
    experiment.add_argument("--scope")
    experiment.add_argument("--save", type=Path, help="save the fixed pool and evidence for later replay")
    experiment.add_argument("--reuse-pool", type=Path, help="reload current evidence for these same candidate IDs")
    probe = commands.add_parser("probe", help="join local Common Crawl index Parquet shards")
    probe.add_argument("index", nargs="+")
    probe.add_argument("--output", required=True, type=Path)
    probe.add_argument("--per-kind", type=int, default=2)
    captures = commands.add_parser("capture", help="read bounded WARC ranges into a source snapshot")
    captures.add_argument("manifest", type=Path)
    captures.add_argument("--output", required=True, type=Path)
    captures.add_argument("--errors", required=True, type=Path)
    captures.add_argument("--limit", required=True, type=int)
    storage = captures.add_mutually_exclusive_group(required=True)
    storage.add_argument("--warc-root", type=Path)
    storage.add_argument("--allow-network", action="store_true")
    wat = commands.add_parser("scan-wat", help="extract archive backlinks for the current input slugs")
    wat.add_argument("wat", type=Path, nargs="+")
    wat.add_argument("--version", required=True)
    wat.add_argument("--output", required=True, type=Path)
    refresh_page = commands.add_parser("refresh-page", help="explicit one-page first-party evidence refresh")
    refresh_page.add_argument("company")
    refresh_page.add_argument("url")
    refresh_page.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    try:
        if args.command == "build":
            report = build(args.store, {field: getattr(args, field) for field in INPUTS},
                           rules_path=args.rules, as_of=args.as_of)
            _print({"snapshot": report["snapshot"], "raw": report["raw"], "totals": report["totals"]})
        elif args.command == "compare-verifiers" and args.replay:
            if args.scope or args.save or args.reuse_pool:
                raise ValueError("--replay uses the scope and pool stored in the frozen file")
            _print(compare.replay(json.loads(args.replay.read_text())))
        elif args.command == "report":
            _print(json.loads((args.store / "current" / "report.json").read_text()))
        elif args.command == "capture":
            if not 1 <= args.limit <= 100_000:
                raise ValueError("capture limit must be between 1 and 100000")
            _print(archive.capture(args.manifest, args.output, args.errors, limit=args.limit,
                                   warc_root=args.warc_root, allow_network=args.allow_network))
        else:
            with closing(duckdb.connect(str(args.store / "current" / "spine.duckdb"), read_only=True)) as connection:
                if args.command in {"find", "pool"}:
                    env_file = args.env_file or (Path(".env") if Path(".env").is_file() else None)
                    provider = providers.Providers(providers.environment(env_file))
                    with closing(Cache(args.store / "search.sqlite3")) as cache:
                        search = Search(connection, cache, provider, offline=args.offline)
                        _print(search.run(args.company, scope=args.scope, pool_size=args.pool_size,
                                          limit=getattr(args, "limit", 25), pool_only=args.command == "pool"))
                elif args.command in {"compare-verifiers", "verify-audit"}:
                    with closing(Cache(args.store / "search.sqlite3")) as cache:
                        search = Search(connection, cache, providers.Providers({}), offline=True)
                        if args.command == "verify-audit":
                            _print(compare.references(search, args.pairs))
                        else:
                            keys = None
                            if args.reuse_pool:
                                previous = json.loads(args.reuse_pool.read_text())
                                if (verify.resolve(connection, args.company)["company_id"] != previous["target"]["company_id"]
                                        or args.scope != previous["scope"]):
                                    raise ValueError("frozen pool belongs to a different target or scope")
                                keys = [card["company_id"] for card in previous["candidates"]]
                            frozen = compare.freeze(search, args.company, scope=args.scope, pool_ids=keys)
                            if args.save:
                                args.save.write_text(json.dumps(frozen, default=str, ensure_ascii=False) + "\n")
                            _print(compare.replay(frozen))
                elif args.command == "pool-audit":
                    with closing(Cache(args.store / "search.sqlite3")) as cache:
                        search = Search(connection, cache, providers.Providers({}), offline=True)
                        _print(search.audit(args.references))
                elif args.command == "profile":
                    profile = verify.resolve(connection, args.company)
                    _print({"profile": profile, "evidence": rows(connection, """SELECT * FROM evidence
                        WHERE company_id=? ORDER BY dimension,field,source_url""", [profile["company_id"]])})
                elif args.command == "refresh-page":
                    profile = verify.resolve(connection, args.company)
                    if profile["identity_status"] != "evidence":
                        raise ValueError("first-party refresh requires a verified identity")
                    io.jsonl(args.output, [refresh.page(profile["domain"], args.url)])
                    _print({"captured": str(args.output)})
                elif args.command == "audit":
                    _print(verify.audit(connection, args.pairs))
                elif args.command == "probe":
                    cursor = archive.probe(connection, args.index, per_kind=args.per_kind)
                    names = [column[0] for column in cursor.description]
                    counts = {}
                    domains = set()
                    with args.output.open("w", encoding="utf-8") as handle:
                        while batch := cursor.fetchmany(5000):
                            for item in batch:
                                row = dict(zip(names, item, strict=True))
                                domains.add(row["domain"])
                                counts[row["page_type"]] = counts.get(row["page_type"], 0) + 1
                                handle.write(json.dumps(row, default=str) + "\n")
                    _print({"domains_with_selected_pages": len(domains), "pages_by_type": counts, "manifest": str(args.output)})
                else:
                    wanted = {row[0] for row in connection.execute(
                        "SELECT DISTINCT resolved_linkedin_slug FROM company WHERE resolved_linkedin_slug IS NOT NULL"
                    ).fetchall()}
                    io.jsonl(args.output, (claim for path in args.wat
                                             for claim in archive.wat_links(path, args.version, wanted)))
                    _print({"identity_manifest": str(args.output)})
    except (ValueError, OSError, duckdb.Error) as exc:
        parser.exit(1, f"Error: {exc}\n")


if __name__ == "__main__":
    main()
