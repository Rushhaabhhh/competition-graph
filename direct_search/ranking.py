"""Rank offering matches using lexical relevance, overlap and evidence quality."""

import json
import math
from collections import Counter
from pathlib import Path

from spine import discovery
from spine.search_cache import fingerprint

from . import categories, comparison, domains
from .store import ROOT

COMPARISON = json.loads((ROOT / "config/comparison.json").read_text())
COMPARISON_POLICY = fingerprint(
    [
        COMPARISON,
        Path(comparison.__file__).read_text(),
        Path(domains.__file__).read_text(),
        domains.CONFIG,
        Path(categories.__file__).read_text(),
        categories.CONFIG,
    ]
)


def document(card):
    """Build comparable text from product evidence, followed by descriptive context."""
    products = " ".join(
        f"{claim.get('product', '')} {claim['workflow'].replace('-', ' ')} {claim.get('quote', '')}"
        for claim in card["claims"]
        if claim.get("portfolio_scope") != "legacy"
    )
    return products or card.get("context", "")


class TextIndex:
    """Compute BM25 and TF-IDF cosine against one fixed search corpus."""

    def __init__(self, documents, config):
        self.config = config
        self.counts = {
            key: Counter(discovery.tokens(text)) for key, text in documents.items()
        }
        frequencies = Counter(
            term for counts in self.counts.values() for term in counts
        )
        self.idf = {
            term: math.log(1 + (len(documents) - count + 0.5) / (count + 0.5))
            for term, count in frequencies.items()
        }
        self.mean_length = sum(
            sum(counts.values()) for counts in self.counts.values()
        ) / max(1, len(documents))

    def features(self, query, key):
        query_terms = Counter(discovery.tokens(query))
        counts = self.counts[key]
        k1, b = self.config["bm25_k1"], self.config["bm25_b"]
        length = sum(counts.values())
        normalizer = k1 * (1 - b + b * length / max(1, self.mean_length))
        raw = sum(
            self.idf.get(term, 0) * count * (k1 + 1) / (count + normalizer)
            for term, count in counts.items()
            if term in query_terms
        )
        maximum = sum(self.idf.get(term, 0) * (k1 + 1) for term in query_terms)

        def vector(terms):
            return {
                term: (1 + math.log(count)) * self.idf.get(term, 0)
                for term, count in terms.items()
            }

        left, right = vector(query_terms), vector(counts)
        denominator = math.sqrt(
            sum(x * x for x in left.values()) * sum(x * x for x in right.values())
        )
        cosine = (
            sum(value * right.get(term, 0) for term, value in left.items())
            / denominator
            if denominator
            else 0
        )
        return {"bm25": raw / maximum if maximum else 0, "text_cosine": cosine}


def weights(card):
    """Use explicit offering importance when available, with equal primary defaults."""
    values = {}
    for claim in card["claims"]:
        if claim.get("portfolio_scope") != "legacy":
            workflow = claim["workflow"]
            values[workflow] = max(
                values.get(workflow, 0), float(claim.get("weight", 1))
            )
    return values


def jaccard(left, right):
    """Weighted intersection divided by weighted union."""
    keys = left.keys() | right.keys()
    denominator = sum(max(left.get(key, 0), right.get(key, 0)) for key in keys)
    return (
        sum(min(left.get(key, 0), right.get(key, 0)) for key in keys) / denominator
        if denominator
        else 0
    )


def _groups(candidates, cards):
    """Combine documented brands into one corporate competitor before comparison."""
    groups = {}
    for row in candidates:
        if row.get("status") == "rejected":
            continue
        card = cards.get(
            row["id"], {"company_id": row["id"], "name": row["name"], "claims": []}
        )
        group = card.get("group_id") or row["id"]
        groups.setdefault(group, []).append((row, card))
    for members in groups.values():
        members.sort(
            key=lambda pair: (
                pair[1].get("portfolio_owner") is not None,
                pair[0]["status"] != "verified",
                pair[0]["id"],
            )
        )
        base, card = members[0]
        combined = {**base}
        combined["name"] = (
            card.get("canonical_company") or card.get("portfolio_owner") or base["name"]
        )
        combined["parent_company"] = card.get("parent_company")
        combined["matches"] = list(
            {
                fingerprint(m): m for r, _ in members for m in r.get("matches", [])
            }.values()
        )
        combined["sources"] = list(
            {
                fingerprint(s): s for r, _ in members for s in r.get("sources", [])
            }.values()
        )
        combined["rejected_pairs"] = [
            pair for r, _ in members for pair in r.get("rejected_pairs", [])
        ]
        combined["cross_category_evidence"] = [
            pair for r, _ in members for pair in r.get("cross_category_evidence", [])
        ]
        if any(r["status"] == "verified" for r, _ in members):
            combined["status"] = "verified"
        combined["brands"] = sorted(
            {r["name"] for r, c in members if c.get("portfolio_owner")}
        )
        if any(not r.get("borrowed_from") for r, _ in members):
            combined.pop("borrowed_from", None)
        yield combined, card, tuple(c for _, c in members[1:])


def rank_order(row):
    """Sort by the evidence-supported score on the common search scope."""
    return (
        -row["ranking_score"],
        -row["competitive_strength"],
        -row["evidence_coverage"],
    )


def segment_rankings(rows, limit):
    """Rank shortlisted candidates independently for each evidenced product area."""
    by_segment = {}
    for row in rows:
        for name, assessment in row["segments"].items():
            by_segment.setdefault(name, []).append(
                {
                    "id": row["id"],
                    "name": row["name"],
                    **{
                        key: assessment[key]
                        for key in (
                            "relationship",
                            "competitive_strength",
                            "evidence_coverage",
                        )
                    },
                }
            )
    for group in by_segment.values():
        group.sort(
            key=lambda row: (
                -row["competitive_strength"],
                -row["evidence_coverage"],
                row["name"].casefold(),
                row["id"],
            )
        )
        last = None
        for position, row in enumerate(group, 1):
            key = (row["competitive_strength"], row["evidence_coverage"])
            if key != last:
                tied_rank, last = position, key
            row["rank"] = tied_rank
    return {name: rows[:limit] for name, rows in sorted(by_segment.items())}


def rank(
    target,
    candidates,
    cards,
    config,
    *,
    cache=None,
    ttl=900,
    as_of=None,
    review_queue=None,
    reserve=None,
    policy=None,
):
    """Rank documented competitive relationships; lexical similarity cannot admit a lead."""
    from datetime import date

    if not comparison.offerings(target):
        if review_queue is not None:
            review_queue.extend(
                {
                    "id": row["id"],
                    "name": row["name"],
                    "relationship": "unknown",
                    "competitive_strength": None,
                    "reason": "The focal company lacks documented product/service offerings.",
                    "sources": row.get("sources", []),
                }
                for row in candidates
                if row.get("status") != "rejected"
            )
        return [], 0
    day = as_of or date.today().isoformat()
    documents = {key: document(card) for key, card in cards.items()}
    index = TextIndex(documents, config)
    admitted = []
    for row, card, related in _groups(candidates, cards):
        key = fingerprint(
            [
                "product-comparison-v2",
                policy,
                target["company_id"],
                card["company_id"],
                COMPARISON_POLICY,
                day,
                target,
                card,
                related,
                row.get("matches", []),
                row.get("rejected_pairs", []),
                row.get("cross_category_evidence", []),
                row["status"],
                row.get("sources", []),
            ]
        )
        judged = cache.get("product_comparison", key) if cache else None
        if judged is None:
            judged = comparison.compare(target, card, row, COMPARISON, day, related)
            if cache:
                cache.put("product_comparison", key, judged, ttl)
        if not judged["ranked_match"]:
            if review_queue is not None and judged["relationship"] != "not_competitor":
                review_queue.append(
                    {
                        "id": row["id"],
                        "name": row["name"],
                        "relationship": judged["relationship"],
                        "competitive_strength": judged["competitive_strength"],
                        "reason": judged["unranked_reason"],
                        "sources": row.get("sources", []),
                    }
                )
            continue
        lexical = (
            index.features(document(target), card["company_id"])
            if card["company_id"] in documents
            else {"bm25": 0, "text_cosine": 0}
        )
        row.update(judged)
        # Do not leak older sieve/bucket matches through the legacy API field.
        supported_pairs = {
            (
                p["target_product"],
                p["candidate_product"],
                p["sources"][0]["url"],
                p["sources"][1]["url"],
            )
            for p in judged["product_matches"]
        }
        row["matches"] = [
            m
            for m in row.get("matches", [])
            if (
                m.get("target_product"),
                m.get("candidate_product"),
                m.get("target_source_url"),
                m.get("candidate_source_url"),
            )
            in supported_pairs
        ]
        row["status"] = (
            "verified" if "direct" in judged["product_relationships"] else "doubtful"
        )
        row["score"] = judged["ranking_score"] / 100
        row["coverage"] = (
            judged["portfolio_overlap"] / 100
            if judged["portfolio_overlap"] is not None
            else None
        )
        row["workflows"] = sorted({p["workflow"] for p in judged["product_matches"]})
        row["features"] = {
            **lexical,
            **{
                k: v / 100 if v is not None else None
                for k, v in judged["metrics"].items()
            },
            "offering": row["coverage"],
        }
        row["reason"] = (
            "Documented product overlap in "
            + ", ".join(judged["categories"])
            + (
                f"; weighted overlap {judged['portfolio_overlap']:.1f}% of the cited portfolio reference. "
                if judged["portfolio_overlap"] is not None
                else "; full company portfolio overlap remains unknown. "
            )
            + "Product-level scope and remaining limitations are shown below."
        )
        admitted.append(row)
    admitted.sort(key=lambda row: (*rank_order(row), row["id"]))
    shortlist = admitted[: config["shortlist"]]
    last_key = None
    last_company_key = None
    company_position = 0
    for position, row in enumerate(shortlist, 1):
        key = rank_order(row)
        if key != last_key:
            tied_rank = position
            last_key = key
        row["position"] = position
        row["rank"] = tied_rank
        row["company_rank"] = None
        if row["ranking_scope"] == "overall":
            company_position += 1
            if key != last_company_key:
                company_rank = company_position
                last_company_key = key
            row["company_rank"] = company_rank
    if reserve is not None:
        reserve.extend(shortlist[config["limit"] :])
    return shortlist[: config["limit"]], len(shortlist)
