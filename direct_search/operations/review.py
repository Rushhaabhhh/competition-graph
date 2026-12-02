"""Export blind review pools and score externally supplied judgments."""

import csv
import json
import math
from collections import defaultdict
from itertools import zip_longest
from statistics import mean

from ..store import ROOT
from .evaluation import reference

COMPANY_ID = ("target_id", "candidate_id")
PRODUCT_ID = (*COMPANY_ID, "target_product_id", "candidate_product_id", "workflow")


def _reports(path):
    rows = json.loads(path.read_text())["companies"]
    return {row["id"]: row["report"] for row in rows}


def _write(path, rows):
    if not rows:
        raise ValueError(f"No rows available for {path.name}")
    with path.open("x", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def _product_row(key, report, candidate, pair):
    return {
        "target_id": key,
        "candidate_id": candidate["id"],
        "target": report["target"],
        "candidate": candidate["name"],
        **{field: pair[field] for field in PRODUCT_ID[2:]},
        "target_product": pair["target_product"],
        "candidate_product": pair["candidate_product"],
        "target_source": pair["sources"][0]["url"],
        "candidate_source": pair["sources"][1]["url"],
        "target_excerpt": pair["sources"][0]["quote"],
        "candidate_excerpt": pair["sources"][1]["quote"],
        "grade": "",
        "relationship": "",
        "reviewer": "",
    }


def export(reports_path, output, size):
    """Pool displayed results, pre-rank candidates and cross-category controls."""
    development = {
        row["target"] for row in reference(ROOT / "benchmarks/relevance.csv")
    }
    by_sector = defaultdict(list)
    for key, report in sorted(_reports(reports_path).items()):
        if report["target"] in development or not report["profile"]["offerings"]:
            continue
        industries = report["profile"]["industries"]
        sector = industries[0] if industries else "Unspecified"
        by_sector[sector].append((key, report, sector))
    selected = [
        item
        for round_ in zip_longest(*(by_sector[key] for key in sorted(by_sector)))
        for item in round_
        if item is not None
    ][:size]
    all_offers = [
        (key, report["target"], claim)
        for key, report, _ in selected
        for claim in report["profile"]["offerings"]
    ]
    if any(
        (output / name).exists() for name in ("company-pairs.csv", "product-pairs.csv")
    ):
        raise FileExistsError(
            "Choose a new review directory to preserve existing judgments"
        )
    company_rows, product_rows = [], []
    for key, report, sector in selected:
        suggestions = {row["id"]: row for row in report["candidate_pool"][:50]}
        suggestions.update({row["id"]: row for row in report["results"]})
        for row in suggestions.values():
            company_rows.append(
                {
                    "target_id": key,
                    "target": report["target"],
                    "sector": sector,
                    "candidate_id": row["id"],
                    "candidate": row["name"],
                    "source_urls": " | ".join(
                        sorted(
                            {
                                source["url"]
                                for source in row.get("sources", [])
                                if source.get("url")
                            }
                        )
                    ),
                    "grade": "",
                    "reviewer": "",
                }
            )
        for row in report["results"]:
            for pair in row.get("product_matches", []):
                product_rows.append(_product_row(key, report, row, pair))
        claim = report["profile"]["offerings"][0]
        for other, name, alternate in all_offers:
            if other == key or claim["category_id"] == alternate["category_id"]:
                continue
            pair = {
                "target_product_id": claim["product_id"],
                "candidate_product_id": alternate["product_id"],
                "workflow": claim["workflow"],
                "target_product": claim["product"],
                "candidate_product": alternate["product"],
                "sources": [
                    {"url": c["source_url"], "quote": c["quote"]}
                    for c in (claim, alternate)
                ],
            }
            product_rows.append(
                _product_row(key, report, {"id": other, "name": name}, pair)
            )
            break
    output.mkdir(parents=True, exist_ok=True)
    _write(
        output / "company-pairs.csv",
        sorted(
            company_rows,
            key=lambda row: (row["target"], row["candidate"], row["candidate_id"]),
        ),
    )
    _write(
        output / "product-pairs.csv",
        sorted(
            product_rows,
            key=lambda row: (
                row["target"],
                row["candidate"],
                row["target_product"],
                row["candidate_product"],
            ),
        ),
    )
    return {
        "targets": len(selected),
        "sectors": len({r[2] for r in selected}),
        "company_pairs": len(company_rows),
        "product_pairs": len(product_rows),
    }


def judgments(path, ids):
    """Load completed reviewer judgments and leave blank entries unjudged."""
    result = {}
    with path.open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            if not row["grade"].strip():
                continue
            key = tuple(row[field].strip() for field in ids)
            grade = int(row["grade"])
            if (
                not all(key)
                or grade not in {0, 1, 2}
                or not row["reviewer"].strip()
                or key in result
            ):
                raise ValueError(f"Invalid or duplicate reviewed pair {key}")
            if (
                ids == PRODUCT_ID
                and row["relationship"]
                not in {
                    0: {"not_competitor"},
                    1: {"adjacent"},
                    2: {"direct"},
                }[grade]
            ):
                raise ValueError(
                    f"Product relationship does not match the grade for {key}"
                )
            result[key] = {**row, "grade": grade}
    return result


def _ratio(numerator, denominator):
    return numerator / denominator if denominator else None


def _dcg(grades):
    return sum(
        (2**grade - 1) / math.log2(index + 2) for index, grade in enumerate(grades)
    )


def measure(reports, companies, products):
    """Separate retrieval, ranking, product accuracy and judgment coverage."""
    results, bands = {}, defaultdict(list)
    for target in sorted({key[0] for key in [*companies, *products]}):
        report = reports[target]
        returned = report["results"][:25]
        reference_grades = {
            key[1]: value["grade"]
            for key, value in companies.items()
            if key[0] == target
        }
        known = [reference_grades.get(row["id"]) for row in returned]
        positive = {key for key, value in reference_grades.items() if value > 0}
        pool = {row["id"] for row in report["candidate_pool"][:50]}
        matched_products = {
            (
                target,
                row["id"],
                pair["target_product_id"],
                pair["candidate_product_id"],
                pair["workflow"],
            ): pair
            for row in returned
            for pair in row.get("product_matches", [])
        }
        graded_products = [
            (pair, products[key])
            for key, pair in matched_products.items()
            if key in products
        ]
        classifiable = [
            (pair, truth) for pair, truth in graded_products if truth["grade"] > 0
        ]
        judged = [g for g in known if g is not None]
        complete = bool(reference_grades) and len(judged) == len(returned)
        ideal = sorted(reference_grades.values(), reverse=True)[:25]
        for row, grade in zip(returned, known):
            if grade is not None:
                score = row["ranking_score"]
                bands[min(9, int(score / 10))].append((score, grade))
        results[target] = {
            "name": report["target"],
            "returned": len(returned),
            "candidate_recall_at_50": _ratio(len(positive & pool), len(positive)),
            "reference_positives": len(positive),
            "precision_at_25": sum(g > 0 for g in judged) / 25 if complete else None,
            "judged_precision_at_25": _ratio(sum(g > 0 for g in judged), len(judged)),
            "company_judgment_coverage": _ratio(len(judged), len(returned)),
            "ndcg_at_25": _ratio(_dcg(judged), _dcg(ideal)) if complete else None,
            "product_match_precision": _ratio(
                sum(t["grade"] > 0 for _, t in graded_products), len(graded_products)
            ),
            "product_judgment_coverage": _ratio(
                len(graded_products), len(matched_products)
            ),
            "direct_adjacent_accuracy": _ratio(
                sum(p["relationship"] == t["relationship"] for p, t in classifiable),
                len(classifiable),
            ),
            "zero_overlap_leakage": sum(
                row["portfolio_overlap"] == 0 for row in returned
            ),
            "negative_product_pairs_returned": sum(
                truth["grade"] == 0 for _, truth in graded_products
            ),
        }
    metric_names = (
        "candidate_recall_at_50",
        "precision_at_25",
        "product_match_precision",
        "direct_adjacent_accuracy",
        "ndcg_at_25",
    )
    overall = {}
    for field in metric_names:
        values = [row[field] for row in results.values() if row[field] is not None]
        overall[field] = {
            "mean": mean(values) if values else None,
            "targets": len(values),
        }
    overall["zero_overlap_leakage"] = (
        sum(row["zero_overlap_leakage"] for row in results.values())
        if results
        else None
    )
    overall["negative_product_pairs_returned"] = (
        sum(row["negative_product_pairs_returned"] for row in results.values())
        if products
        else None
    )
    return {
        "status": "reviewer-supplied judgments"
        if results
        else "awaiting independent review",
        "targets": results,
        "overall": overall,
        "score_calibration": {
            f"{band * 10}–{(band + 1) * 10}": {
                "judged": len(values),
                "mean_ranking_score": mean(x for x, _ in values),
                "mean_relevance_grade": mean(y for _, y in values),
            }
            for band, values in sorted(bands.items())
        },
    }


def evaluate(reports_path, sheets):
    """Evaluate snapshot reports with a separate set of reviewer-supplied grades."""
    return measure(
        _reports(reports_path),
        judgments(sheets / "company-pairs.csv", COMPANY_ID),
        judgments(sheets / "product-pairs.csv", PRODUCT_ID),
    )
