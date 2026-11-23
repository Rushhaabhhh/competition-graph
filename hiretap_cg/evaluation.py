"""Benchmark retrieval, compare standalone outputs, and fit optional ranking weights."""
from collections import Counter, defaultdict
from contextlib import closing
import json
import math
from pathlib import Path
import random
import sqlite3
import statistics
from time import perf_counter

from .engine import lookup
from .ranking import FEATURE_WEIGHTS, Model, direct, pick, talent

RELATIONS = {"direct": "direct_competitors", "talent": "talent_peers"}


def load_baseline(path):
    with closing(sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)) as baseline:
        return {entry["company_id"]: entry
                for (payload,) in baseline.execute("SELECT payload FROM results")
                if (entry := json.loads(payload))}


def audit(catalog, model, baseline=None, exact_anchors=0):
    count = catalog.db.execute("SELECT count(*) FROM profile").fetchone()[0]
    if exact_anchors < 0 or (exact_anchors and count > 5000):
        raise ValueError("Exact recall audit requires a compact reference catalog of at most 5,000 companies")
    sampler = random.Random(47)
    profiles = {p["id"]: p for p in catalog.all_profiles()} if exact_anchors else {}
    anchors = set(sampler.sample(list(profiles), min(count, exact_anchors)))
    timings = []
    totals, previous = Counter(), Counter()
    checks = {label: Counter() for label in RELATIONS.values()}
    for number, (company_id,) in enumerate(catalog.db.execute("SELECT id FROM profile ORDER BY id"), 1):
        started = perf_counter()
        output = lookup(catalog, company_id, model=model)
        elapsed = (perf_counter() - started) * 1000
        if len(timings) < 10000:
            timings.append(elapsed)
        elif (replacement := sampler.randrange(number)) < len(timings):
            timings[replacement] = elapsed
        old = baseline.get(company_id) if baseline is not None else None
        if old:
            previous["shared_catalog"] += 1
            previous["companies_with_both"] += bool(old["direct_competitors"] and old["talent_peers"])
        for relation, label in RELATIONS.items():
            matches = output[label]
            totals[label + "_entries"] += len(matches)
            totals[label + "_companies"] += bool(matches)
            totals[label + "_candidates_scored"] += output["retrieval"][label]["candidate_count"]
            actual = {row["company_id"] for row in matches}
            if old:
                prior = {row["company_id"] for row in old["explanations"][label]}
                previous[label + "_entries"] += len(prior)
                previous[label + "_companies"] += bool(prior)
                previous[label + "_retained"] += len(prior & actual)
                previous[label + "_added"] += len(actual - prior)
                previous[label + "_removed"] += len(prior - actual)
            if company_id in anchors:
                exact = pick(profiles[company_id], profiles.values(), relation, model, 20)
                expected = {row["company_id"] for row in exact}
                checks[label]["matched"] += len(actual & expected)
                checks[label]["expected"] += len(expected)
        totals["companies_with_both"] += bool(output["direct_competitors"] and output["talent_peers"])
        for link in output["talent_peers"]:
            totals[link["evidence_type"] + "_entries"] += 1
    ordered = sorted(timings)
    report = {
        "companies": count, "new": dict(totals),
        "lookup_ms": {"sample_size": len(timings), "p50": round(statistics.median(timings), 3),
                      "p95": round(ordered[math.ceil(.95 * len(ordered)) - 1], 3),
                      "p99": round(ordered[math.ceil(.99 * len(ordered)) - 1], 3)},
    }
    if baseline is not None:
        report["baseline"] = dict(previous)
    if anchors:
        for tally in checks.values():
            tally["recall_at_20"] = round(tally["matched"] / tally["expected"], 4) if tally["expected"] else None
        report["exact_reference"] = {"anchor_companies": len(anchors), "retrieval": checks}
    return report


def judgment_rows(catalog, records):
    seen = set()
    for row in records:
        anchor, candidate = str(row["company_id"]), str(row["candidate_id"])
        relation, label = row["relation"], row["relevance"]
        if relation not in RELATIONS or type(label) is not int or not 0 <= label <= 2 or anchor == candidate:
            raise ValueError("Judgments require valid relation and relevance 0, 1 or 2")
        identity = anchor, relation, candidate
        if identity in seen:
            raise ValueError(f"Duplicate judgment {identity}")
        seen.add(identity)
        left, right = catalog.get(anchor), catalog.get(candidate)
        if left is None or right is None:
            raise ValueError(f"Judgment references unknown IDs: {identity}")
        yield identity, label, left, right


def score_gradient(weights, features):
    coverage = sum(w for w, x in zip(weights, features) if x is not None)
    if not coverage:
        return 0, [0.0] * len(weights)
    mass = sum(w * x for w, x in zip(weights, features) if x is not None)
    score = mass * (.72 / coverage + .28)
    gradient = [x * (.72 / coverage + .28) - .72 * mass / coverage**2 if x is not None else 0.0
                for x in features]
    return score, gradient


def fit(catalog, records, version):
    groups = defaultdict(list)
    for (anchor, relation, _), label, left, right in judgment_rows(catalog, records):
        match = direct(left, right) if relation == "direct" else talent(left, right)
        if match:
            basis, features, _ = match
            groups[relation, anchor, basis, label].append(tuple(features[factor] for factor in FEATURE_WEIGHTS[relation]))
    model = Model(version=version)
    sampler = random.Random(47)
    trained = []
    for relation, seed in FEATURE_WEIGHTS.items():
        pairs = []
        informative_anchors = set()
        considered = 0
        for (family, anchor, basis, high), positives in groups.items():
            if family != relation:
                continue
            for low in range(high):
                negatives = groups.get((family, anchor, basis, low), [])
                for a in sampler.sample(positives, min(12, len(positives))):
                    for b in sampler.sample(negatives, min(12, len(negatives))):
                        if a == b:
                            continue
                        informative_anchors.add(anchor)
                        considered += 1
                        if len(pairs) < 15000:
                            pairs.append((a, b))
                        elif (replacement := sampler.randrange(considered)) < len(pairs):
                            pairs[replacement] = a, b
        if len(pairs) < 10 or len(informative_anchors) < 5:
            continue
        weights = list(seed.values())
        for _ in range(60):
            gradient = [0.0] * len(weights)
            for a, b in pairs:
                score_a, grad_a = score_gradient(weights, a)
                score_b, grad_b = score_gradient(weights, b)
                factor = 1.0 / (1.0 + math.exp(score_a - score_b))
                for i, (x, y) in enumerate(zip(grad_a, grad_b)):
                    gradient[i] += factor * (x - y) / len(pairs)
            weights = [max(.01, weight + .05 * (g - .20 * (weight - start)))
                       for weight, g, start in zip(weights, gradient, seed.values())]
            total = sum(weights)
            weights = [weight / total for weight in weights]
        model.weights[relation] = dict(zip(seed, weights))
        trained.append(relation)
    if not trained:
        raise ValueError("Need at least five judged anchors and ten informative within-tier pairs per trained relationship")
    return {"version": version, "weights": model.weights, "trained_relationships": trained}


def measure(catalog, records, model):
    groups = defaultdict(dict)
    for (anchor, relation, candidate), label, _, _ in judgment_rows(catalog, records):
        groups[anchor, relation][candidate] = label
    totals = defaultdict(Counter)
    for (anchor, relation), labels in groups.items():
        output = lookup(catalog, anchor, model=model)[RELATIONS[relation]][:5]
        known = [labels[row["company_id"]] for row in output if row["company_id"] in labels]
        tally = totals[relation]
        tally["scopes"] += 1
        tally["returned"] += len(output)
        tally["judged"] += len(known)
        tally["relevant"] += sum(label == 2 if relation == "direct" else label > 0 for label in known)
    return {relation: {**tally,
                       "precision_among_judged": round(tally["relevant"] / tally["judged"], 4) if tally["judged"] else None,
                       "judgment_coverage": round(tally["judged"] / tally["returned"], 4) if tally["returned"] else None}
            for relation, tally in totals.items()}
