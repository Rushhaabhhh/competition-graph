"""Fill open result slots with relevant leads without changing product judgments."""

from collections import defaultdict
from math import log1p

from spine import discovery, io, sieve, verify

from . import alternatives, categories, comparison, retrieval

_GENERIC = {
    "platform",
    "digital",
    "technology",
    "technologies",
    "product",
    "products",
    "customers",
    "data",
    "management",
    "systems",
    "support",
    "provide",
    "experience",
    "team",
    "teams",
    "engineering",
    "software",
    "world",
    "industry",
    "innovative",
    "people",
    "industries",
    "operations",
    "work",
    "years",
    "enterprise",
    "enterprises",
    "group",
    "development",
    "design",
    "ai",
    "context",
    "use",
    "users",
    "company",
    "worldwide",
    "fully",
    "powered",
}
_NAMED_ROUTES = {
    "comparison",
    "indexed_comparison",
    "disclosed_competitors",
    "product_alternative_leads",
}


def complete(
    target, ranked, pool, extracted, inventory, classify, limit, evidence, pages=()
):
    """Append high-overlap leads with their signals, after all ranked product matches."""
    remaining = limit - len(ranked)
    if remaining <= 0:
        return []
    cards, postings = inventory.cards, inventory.postings
    aliases, noncompanies = retrieval.indexed_identity(pages)
    topic_terms = [
        set(discovery.tokens(page["topic"])) - _GENERIC
        for page in pages
        if page.get("topic")
    ]

    def identity(name):
        return alternatives.identity(aliases.get(alternatives.identity(name), name))

    def terms(card):
        return (
            set(discovery.tokens(discovery._doc(card)))
            - set(discovery.tokens(card["name"]))
            - _GENERIC
        )

    def scope(claims):
        return {c["workflow"] for c in claims}, {
            key for c in claims if (key := categories.resolve(c)[0])
        }

    def group(card):
        return card.get("group_id") or card.get("domain") or card["company_id"]

    focal_terms = terms(target)
    weights = {
        term: log1p(len(cards) / (1 + len(postings.get(term, ()))))
        for term in focal_terms
    }
    weight_total = sum(weights.values())
    focal_products = comparison.offerings(target)
    focal_workflows, focal_categories = scope(focal_products)
    industries = {io.name_key(value) for value in target.get("industries", [])}
    used_ids = {r["id"] for r in ranked}
    used_names = {identity(target["name"])}
    used_groups = {group(target)}
    for row in ranked:
        used_names.update(
            identity(name) for name in [row["name"], *row.get("brands", [])]
        )
        if row["id"] in cards:
            used_groups.add(group(cards[row["id"]]))

    source_rows = {row["id"]: row for row in extracted}
    source_order = {row["id"]: index for index, row in enumerate(extracted)}
    signals = defaultdict(list)
    for lead in pool:
        signals[lead["company_id"]].extend(lead["channels"])
    candidates = []
    for key in signals.keys() | evidence.keys():
        card = cards[key]
        name = identity(card["name"])
        if (
            key in used_ids
            or name in used_names
            or name in noncompanies
            or group(card) in used_groups
            or verify._family(target, card)
            or card.get("liveness_status") == "registered_inactive"
            or alternatives._NOISE.search(card["name"])
        ):
            continue
        # A generic recruitment board cannot be a substitute for a product vendor.
        job_board = any(
            c.get("entity_role") == "job_board" for c in card.get("context_claims", [])
        )
        if (
            focal_categories
            and job_board
            and not focal_workflows.intersection(c["workflow"] for c in card["claims"])
        ):
            continue
        candidate_products = comparison.offerings(card)
        candidate_workflows, candidate_categories = scope(candidate_products)
        shared_categories = focal_categories & candidate_categories
        shared_workflows = focal_workflows & candidate_workflows
        if (
            focal_categories
            and candidate_categories
            and not shared_categories
            and not any(
                categories.gate(left, right, {})["passed"]
                for left in focal_products
                for right in candidate_products
            )
        ):
            continue
        observed = source_rows.get(key, {})
        comparisons = evidence.get(key, [])
        routes = {entry["route"] for entry in signals[key]} | {
            s["kind"] for s in comparisons
        }
        named = routes & _NAMED_ROUTES
        comparison_sources = {
            io.root_domain(io.host(url))
            for url in [
                *(s["url"] for s in comparisons),
                *(
                    s["source_url"]
                    for s in signals[key]
                    if s["route"] in _NAMED_ROUTES and s.get("source_url")
                ),
            ]
        } - {None, ""}
        candidate_terms = terms(card)
        shared = focal_terms & candidate_terms
        strength = sum(weights[term] for term in sorted(shared)) / max(1, weight_total)
        shared_industries = industries & {
            io.name_key(value) for value in card.get("industries", [])
        }
        scoped_text = not topic_terms or any(
            len(words & candidate_terms) >= min(2, max(1, len(words)))
            for words in topic_terms
        )
        bilateral_overlap = len(shared) / max(1, len(focal_terms | candidate_terms))
        text_match = scoped_text and (
            (len(shared) >= 3 and strength >= 0.09 and bilateral_overlap >= 0.13)
            or (bool(shared_industries) and len(shared) >= 2 and strength >= 0.12)
        )
        if not (
            comparison_sources or shared_categories or shared_workflows or text_match
        ):
            continue
        if classify(key) == sieve.REJECTED:
            continue
        sources = {
            s["url"]: s for s in reversed([*comparisons, *observed.get("sources", [])])
        }
        for signal in signals[key]:
            url = signal.get("source_url")
            if url:
                sources.setdefault(url, {"url": url, "quote": ""})
        top_terms = sorted(shared, key=lambda term: (-weights[term], term))[:5]
        explanation = []
        scopes = list(dict.fromkeys(s["scope"] for s in comparisons if s.get("scope")))
        if scopes:
            explanation.append("Named in research on " + ", ".join(scopes))
        elif named and comparison_sources:
            explanation.append("Named in a comparison or competitor disclosure")
        if shared_workflows:
            explanation.append(
                "shared offering areas: "
                + ", ".join(sorted(shared_workflows)).replace("-", " ")
            )
        elif shared_categories:
            explanation.append(
                "shared product categories: "
                + ", ".join(
                    sorted(
                        key.rsplit("/", 1)[-1].replace("-", " ")
                        for key in shared_categories
                    )
                )
            )
        if text_match:
            explanation.append("shared profile terms: " + ", ".join(top_terms))
        score = (
            0.43 * bool(comparison_sources)
            + 0.06 * (len(comparison_sources) > 1)
            + 0.27 * bool(shared_categories or shared_workflows)
            + 0.31 * strength
            + 0.06 * bool(shared_industries)
            + 0.03 * ("similar" in routes)
            + 0.22 * ("indexed_comparison" in routes)
        )
        # Named route order only breaks otherwise comparable leads. Ignore inventory origin.
        named_position = source_order.get(key, len(extracted))
        row = {
            "id": key,
            "name": card.get("canonical_company")
            or card.get("portfolio_owner")
            or aliases.get(alternatives.identity(card["name"]), card["name"]),
            "status": "unverified",
            "fallback": True,
            "product_matches": [],
            "sources": list(sources.values()),
            "workflows": sorted(shared_workflows),
            "reason": ". ".join(explanation)
            + ". Product fit still needs verification.",
            "lead_overlap": round(score / 1.38 * 100, 2),
            "lead_channels": sorted(routes),
        }
        candidates.append((score, named_position, name, row))
    results = []
    for _, _, _, row in sorted(
        candidates, key=lambda item: (-item[0], item[1], item[2], item[3]["id"])
    ):
        key = group(cards[row["id"]])
        name = identity(row["name"])
        if key in used_groups or name in used_names:
            continue
        used_groups.add(key)
        used_names.add(name)
        position = len(ranked) + len(results) + 1
        results.append({**row, "position": position, "rank": position})
        if len(results) == remaining:
            break
    return results
