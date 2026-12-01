"""Compare three ranking modes on the same offline evidence and review pairs."""

from __future__ import annotations

import argparse
import csv
import json
from collections import Counter, defaultdict
from contextlib import closing
from math import ceil, log2
from pathlib import Path
import sqlite3
from statistics import mean, median
from time import perf_counter

from src.app import pipeline
from src.discovery import verifier
from src.ranking import rank, semantic
from src.storage import db
from src.storage.paths import EVALUATION

TRACKS = ("business", "talent")
TARGET = rank.CONFIG["target"]
REFERENCE = EVALUATION / "semantic_benchmark.csv"
BUSINESS_REFERENCE = EVALUATION / "business_discovery_reference.csv"


def _load_grades(path):
    grades = defaultdict(dict)
    queries = {}
    with path.open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            query = db.canonical(row["seed"])
            track = row["kind"]
            grade = int(row["label"])
            if track not in TRACKS or not 0 <= grade <= 3:
                raise ValueError(f"Invalid benchmark grade: {row}")
            key = db.canonical(row["candidate"])
            if key in grades[query, track] and grades[query, track][key] != grade:
                raise ValueError(f"Conflicting benchmark grade: {row}")
            grades[query, track][key] = grade
            queries.setdefault(query, row["seed"])
    return grades, queries


def graded_metrics(names: list[str], grades: dict[str, int]) -> dict[str, float | None]:
    """Use graded gains for nDCG and grade 2+ for precision and recall."""
    def dcg(gains):
        return sum((2**grade - 1) / log2(i + 2) for i, grade in enumerate(gains[:TARGET]))

    observed = [grades.get(db.canonical(name), 0) for name in names[:TARGET]]
    ideal = dcg(sorted(grades.values(), reverse=True))
    relevant = sum(grade >= 2 for grade in grades.values())
    retrieved = sum(grade >= 2 for grade in observed)
    return {
        "ndcg_at_25": dcg(observed) / ideal if ideal else None,
        "recall_at_25": retrieved / relevant if relevant else None,
        "precision_at_25": retrieved / TARGET,
    }


def _metric_summary(rows):
    output = {}
    for track in TRACKS:
        graded = [row[track]["metrics"] for row in rows if row[track]["metrics"] is not None]
        output[track] = {}
        for metric in ("ndcg_at_25", "recall_at_25", "precision_at_25"):
            values = [item[metric] for item in graded if item[metric] is not None]
            output[track][metric] = round(mean(values), 4) if values else None
    return output


def compare(con: sqlite3.Connection, inputs: list[str], grades):
    """Evaluate rank order, coverage, and warmed CPU ranking latency."""
    directory = semantic.model_dir()
    rankers = {mode: semantic.load_ranker(mode, directory) for mode in semantic.MODES[1:]}
    variants = {mode: [] for mode in semantic.MODES}
    warm_seconds = 0.0
    for index, name in enumerate(inputs):
        profile, candidates = rank.build_pool(con, name)
        key = db.canonical(name)
        started = perf_counter()
        # Precompute vectors outside the timed runs. No model downloads are attempted.
        rank.rank_tracks(con, profile, candidates, model=rankers["dense"])
        warm_seconds += perf_counter() - started
        # Rotate measurement order to reduce the effect of always running one mode first.
        offset = index % len(semantic.MODES)
        for mode in semantic.MODES[offset:] + semantic.MODES[:offset]:
            started = perf_counter()
            scored = rank.rank_tracks(con, profile, candidates, model=rankers.get(mode))
            results = [rank.finalize(rows, TARGET, track=track)[0] for track, rows in zip(TRACKS, scored)]
            elapsed_ms = (perf_counter() - started) * 1000
            row = {"name": name, "candidate_pool": len(candidates), "ranking_ms": round(elapsed_ms, 2)}
            for track, results_for_track in zip(TRACKS, results):
                names = [item["name"] for item in results_for_track]
                judgments = grades.get((key, track))
                row[track] = {"names": names, "metrics": graded_metrics(names, judgments) if judgments else None}
            variants[mode].append(row)

    summaries = {}
    for mode, rows in variants.items():
        times = sorted(row["ranking_ms"] for row in rows)
        baseline = variants["baseline"]
        summaries[mode] = {
            "ranking_ms_p50": round(median(times), 2),
            "ranking_ms_p95": times[ceil(0.95 * len(times)) - 1],
            "both_complete": sum(all(len(row[track]["names"]) == TARGET for track in TRACKS) for row in rows),
            **{
                track: {
                    "complete": sum(len(row[track]["names"]) == TARGET for row in rows),
                    "order_changed": sum(a[track]["names"] != b[track]["names"] for a, b in zip(rows, baseline)),
                    "membership_changed": sum(
                        set(a[track]["names"]) != set(b[track]["names"]) for a, b in zip(rows, baseline)
                    ),
                }
                for track in TRACKS
            },
            "metrics": _metric_summary(rows),
        }
    return {
        "inputs": len(inputs),
        "reference_pairs": {track: sum(len(refs) for (_, kind), refs in grades.items() if kind == track) for track in TRACKS},
        "vector_warmup_rank_seconds": round(warm_seconds, 2),
        "vector_cache_entries": con.execute("SELECT COUNT(*) FROM embedding_cache").fetchone()[0],
        "variants": summaries,
        "per_query": variants,
    }


def business_recall(con, references):
    """Audit a source-backed reference set independently of ranking weights."""
    groups = defaultdict(dict)
    with references.open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            groups[row["target"], row["scope_kind"], row["scope_id"]][row["candidate"]] = row["source_url"]

    report = []
    for (name, kind, identifier), expected in groups.items():
        query, candidates = rank.build_pool(con, name)
        scope = None if kind == "company" else {"kind": kind, "id": identifier}
        _, discovery = pipeline.business_discovery_sources(query, candidates, scope=scope)
        decisions = list(verifier.decisions(query, candidates, scope=scope))
        admitted = {
            db.canonical(decision.candidate["name"]) for decision in decisions
            if any(scope is not None or match.company_eligible for match in decision.matches)
        }
        ordered = rank.rank_business(query, candidates, decisions=decisions, scope=scope)
        top = {db.canonical(brand) for row in ordered[:TARGET]
               for brand in row["features"]["verified_brands"]}

        cases = []
        for candidate, source in expected.items():
            key = db.canonical(candidate)
            cases.append({
                "candidate": candidate, "reference_url": source,
                "discovery_routes": sorted({entry["route"] for entry in discovery.get(key, [])}),
                "admitted": key in admitted, "top_25": key in top,
            })
        report.append({
            "target": name, "scope": scope or {"kind": "company"},
            "references": len(cases), "discovered": sum(bool(row["discovery_routes"]) for row in cases),
            "verified": sum(row["admitted"] for row in cases), "top_25": sum(row["top_25"] for row in cases),
            "by_route": dict(sorted(Counter(route for row in cases for route in row["discovery_routes"]).items())),
            "cases": cases,
        })
    return {"benchmark": "offline business discovery reference", "scopes": report}


def main():
    """Run the benchmark without writing to the application database."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--grades", type=Path, default=REFERENCE, help="CSV with seed,candidate,kind,label columns")
    parser.add_argument("--business-recall", type=Path, nargs="?", const=BUSINESS_REFERENCE,
                        help="Audit offline business discovery against the optional reference CSV")
    parser.add_argument("--inputs", type=Path, help="Optional JSON file with a companies list")
    parser.add_argument("--output", type=Path, help="Write per-query rankings and summary to JSON")
    args = parser.parse_args()
    uri = Path(db.DB_PATH).resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as source, closing(db.connect(":memory:")) as snapshot:
        source.backup(snapshot)
        if args.business_recall:
            report = business_recall(snapshot, args.business_recall)
        else:
            grades, graded_inputs = _load_grades(args.grades)
            names = dict(graded_inputs)
            if args.inputs:
                names.update({db.canonical(row["name"]): row["name"]
                              for row in json.loads(args.inputs.read_text())["companies"]})
            if not names:
                parser.error("At least one input company is required")
            snapshot.executescript(db.SCHEMA)
            snapshot.execute("DELETE FROM embedding_cache")
            report = compare(snapshot, list(names.values()), grades)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.business_recall:
        report["scopes"] = [{key: value for key, value in row.items() if key != "cases"} for row in report["scopes"]]
    print(json.dumps({key: value for key, value in report.items() if key != "per_query"}, indent=2))


if __name__ == "__main__":
    main()
