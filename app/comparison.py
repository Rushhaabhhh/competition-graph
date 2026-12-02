"""Evidence-driven product, segment and overall-company comparison."""

from __future__ import annotations

from collections import Counter
from datetime import date
from typing import Any

from spine import io, sieve

from . import categories, domains


def terms(value: Any) -> set[str]:
    return domains.normalized(value)


def overlap(left: Any, right: Any) -> float | None:
    a, b = terms(left), terms(right)
    return len(a & b) / len(a | b) if a and b else None


def metric(value, coverage=1.0, basis=""):
    return {
        "value": value,
        "coverage": coverage if value is not None else 0.0,
        "basis": basis,
    }


def combine(values, weights):
    available = sum(
        weights[k] * v["coverage"] for k, v in values.items() if v["value"] is not None
    )
    support = sum(
        weights[k] * v["coverage"] * v["value"]
        for k, v in values.items()
        if v["value"] is not None
    )
    return metric(
        support / available if available else None, available / sum(weights.values())
    )


def score_bounds(assessment):
    """Report points on the fixed rubric and the range left by missing evidence."""
    observed = assessment["value"]
    if observed is None:
        return None
    coverage = assessment["coverage"]
    lower = observed * coverage
    return {
        "lower": round(100 * lower, 2),
        "observed": round(100 * observed, 2),
        "upper": round(100 * min(1.0, lower + 1 - coverage), 2),
    }


def offerings(card):
    """Select active source-backed products and deduplicate repeated observations."""
    found = {}
    for c in [*card.get("claims", []), *card.get("context_claims", [])]:
        if c.get("portfolio_scope") == "legacy" or c.get("active_status") in {
            "inactive",
            "discontinued",
            "conflicting",
        }:
            continue
        if (
            categories.is_capability(c)
            or c.get("status") != "evidence"
            or not sieve._proof(card, c)
        ):
            continue
        bound = categories.bind(c)
        if bound["category_error"]:
            continue
        found.setdefault(
            (bound["product_id"], bound["category_id"], c["workflow"]), bound
        )
    return [found[k] for k in sorted(found)]


def _segments(card, claim):
    reference = card.get("portfolio_reference") or {}
    return (
        reference.get("workflow_segments", {}).get(claim["workflow"])
        or domains.describe(claim)["segments"]
    )


def _embedded_capabilities(card):
    return [
        claim
        for claim in card.get("claims", [])
        if categories.is_capability(claim)
        and claim.get("status") == "evidence"
        and sieve._proof(card, claim)
    ]


def profile(card):
    """Distinguish researched scope from an independently sourced portfolio denominator."""
    products = offerings(card)
    observed = {segment for claim in products for segment in _scope_segments(claim)}
    reference = card.get("portfolio_reference")
    expected = reference.get("segments", []) if reference else []
    researched = {
        s
        for c in products
        if sum(
            w
            for f, w in domains.describe(c)["critical"].items()
            if domains.describe(c)["facets"].get(f)
        )
        >= 0.7
        for s in _segments(card, c)
    }
    total = sum(s.get("weight", 1) for s in expected)
    completeness = (
        sum(s.get("weight", 1) for s in expected if s["id"] in researched) / total
        if total
        else None
    )
    return {
        "id": card["company_id"],
        "name": card.get("canonical_company", card["name"]),
        "industries": card.get("industries", []),
        "offerings": products,
        "embedded_capabilities": _embedded_capabilities(card),
        "categories": sorted(observed),
        "portfolio_reference": reference,
        "portfolio_completeness": round(100 * completeness, 2)
        if completeness is not None
        else None,
        "portfolio_basis": "Cited catalog reference, not a claim that all real-world business has been researched"
        if reference
        else "Full company portfolio is unknown",
        "weight_assumption": reference.get(
            "weight_basis", "Equal weights across cited reference segments"
        )
        if reference
        else "Equal weights within documented offerings; full company overlap remains unknown",
    }


def _buyers(c):
    explicit = c.get("buyer_segments")
    if explicit:
        return explicit
    evidence = next(
        (
            o
            for o in c.get("observations", [])
            if o["field"] in {"buyer", "buyer_segments"}
        ),
        None,
    )
    return c.get("buyer") if evidence else None


def check_compatibility(left, right, row):
    """Validate category, problem and shared core evidence without computing a score."""
    gate = categories.gate(left, right, row)
    if categories.is_capability(left) or categories.is_capability(right):
        gate.update(passed=False, reason="embedded_capability", category_match=None)
    if not gate["passed"]:
        return gate, None
    for scope, field in (("country", "countries"), ("city", "cities")):
        if scope not in (left.get("market_scope"), right.get("market_scope")):
            continue
        markets = [
            terms(c.get(field)) - {"global"} if c.get("market_source_url") else set()
            for c in (left, right)
        ]
        if not all(markets) or not markets[0] & markets[1]:
            gate.update(
                passed=False,
                reason="market_conflict" if all(markets) else "market_evidence_unknown",
            )
            return gate, None
    features = domains.compare(left, right)
    core_names = categories.CONFIG["categories"][left["category_id"]]["core_facets"]
    shared_core = [
        facet["name"]
        for facet in features["facets"]
        if facet["name"] in core_names and (facet["value"] or 0) > 0
    ]
    if not shared_core:
        measured = any(
            f["value"] is not None
            for f in features["facets"]
            if f["name"] in core_names
        )
        gate.update(
            passed=False,
            reason="no_shared_core_capabilities"
            if measured
            else "core_capabilities_unknown",
        )
        return gate, features
    gate["shared_core_facets"] = shared_core
    return gate, features


def product_pair(left, right, row, config):
    """Categories nominate; capability, lifecycle, buyer and substitution evidence decide."""
    left, right = categories.bind(left), categories.bind(right)
    gate, features = check_compatibility(left, right, row)
    if not gate["passed"]:
        return blocked_pair(left, right, gate)
    a, b = features["left"], features["right"]
    buyer = overlap(_buyers(left), _buyers(right))
    use_case = overlap(
        left.get("use_cases") or left.get("workloads"),
        right.get("use_cases") or right.get("workloads"),
    )
    stage_match = bool(set(a["stages"]) & set(b["stages"]))
    if a["domain"] == b["domain"] == "it_services" and a["stages"] and b["stages"]:
        use_case = len(set(a["stages"]) & set(b["stages"])) / len(set(a["stages"]))
        if use_case == 0 and features["related"]:
            use_case = config["related_service_workflow"]
    admitted = row.get("status") == "verified" and any(
        m.get("target_product") == left["product"]
        and m.get("candidate_product") == right["product"]
        and m.get("target_source_url") == left["source_url"]
        and m.get("candidate_source_url") == right["source_url"]
        and m.get("verification") != "evidence_fallback"
        for m in row.get("matches", [])
    )
    api = overlap(left.get("api_families"), right.get("api_families"))
    deployment = overlap(
        a["facets"].get("deployment") or a["facets"].get("delivery"),
        b["facets"].get("deployment") or b["facets"].get("delivery"),
    )
    migration = overlap(left.get("migration_formats"), right.get("migration_formats"))
    compatibility = combine(
        {
            "api": metric(api),
            "deployment": metric(deployment),
            "migration": metric(migration),
        },
        {"api": 0.4, "deployment": 0.4, "migration": 0.2},
    )
    substitution = None
    substitution_coverage = 1.0
    substitution_basis = "Replacement evidence is missing"
    shared_tasks = domains.substitution_tasks(left) & domains.substitution_tasks(right)
    scoped_substitution = bool(
        shared_tasks
        and left["category_id"] == right["category_id"]
        and row.get("identity_verified")
        and left.get("source") == right.get("source") == "reviewed_catalog"
        and not gate["cross_category"]
        and (features["value"] or 0) >= config["scoped_task_minimum_overlap"]
    )
    if (
        a["domain"] == b["domain"] == "it_services"
        and stage_match
        and use_case
        and buyer != 0
        and (
            buyer is not None
            or admitted
            or (
                terms(a["facets"].get("service_scope"))
                & terms(b["facets"].get("service_scope"))
            )
            - {"business_applications"}
        )
    ):
        substitution = config["service_substitution"]
        substitution_basis = "Same observed service lifecycle and scope; contract and delivery differences remain"
    elif api and api > 0 and buyer != 0 and use_case:
        substitution = config["compatible_api_substitution"]
        substitution_basis = (
            "Documented shared API family; feature/version limitations remain"
        )
    elif migration and migration > 0 and buyer != 0 and use_case:
        substitution = config["migration_substitution"]
        substitution_basis = (
            "Documented migration format; application changes may be required"
        )
    elif (
        admitted
        and a["domain"] not in {"databases", "it_services"}
        and features["matched_weight"] >= config["direct_critical_min"]
        and buyer != 0
        and use_case
    ):
        substitution = config["migration_substitution"]
        substitution_basis = "Verifier-admitted offering and observed critical functionality and use case"
    elif scoped_substitution:
        substitution = config["scoped_task_substitution"]
        substitution_coverage = config["scoped_task_evidence_weight"]
        substitution_basis = "Both first-party product sources document the same core task. Compatibility outside that task remains unassessed."
    limitations = list(
        dict.fromkeys([*left.get("limitations", []), *right.get("limitations", [])])
    )
    if limitations and substitution is not None:
        substitution *= 0.9
    conflict = buyer == 0 or any(
        left.get(k) and right.get(k) and left[k] != right[k] for k in ("entity_role",)
    )
    geo = overlap(left.get("countries"), right.get("countries"))
    if geo == 0 and "global" not in terms(
        [*(left.get("countries") or []), *(right.get("countries") or [])]
    ):
        conflict = True
    # Managed and self-managed products may compete nearby, but are not identical delivery.
    delivery_conflict = deployment == 0
    direct = (
        row.get("identity_verified", False)
        and not gate["cross_category"]
        and not conflict
        and not delivery_conflict
        and (
            scoped_substitution
            and use_case != 0
            or features["coverage"] >= config["direct_critical_min"]
            and (features["value"] or 0) >= config["direct_functionality_min"]
            and (buyer is None or buyer >= config["buyer_min"])
            and (use_case or 0) >= config["workflow_min"]
        )
        and (substitution or 0) >= config["direct_substitution_min"]
    )
    if conflict:
        relation = "not_competitor"
    elif direct:
        relation = "direct"
    elif (
        features["related"]
        or features["matched_weight"] > 0
        and a["domain"] == b["domain"]
    ):
        relation = "adjacent"
    elif (
        buyer
        and left.get("budget_category")
        and left.get("budget_category") == right.get("budget_category")
    ):
        relation = "indirect"
    else:
        relation = "unknown"
    if (
        row.get("status") == "verified"
        and row.get("matches")
        and not admitted
        and not scoped_substitution
        and not (left.get("observations") and right.get("observations"))
        and relation != "not_competitor"
    ):
        relation = "unknown"
    # Explicit pair rejections take precedence over new capability scores. A
    # separately cited product can still compete without reviving this pair.
    if any(
        m.get("target_product") == left["product"]
        and m.get("candidate_product") == right["product"]
        and m.get("target_source_url") == left["source_url"]
        and m.get("candidate_source_url") == right["source_url"]
        for m in row.get("rejected_pairs", [])
    ):
        relation = "not_competitor"
    dimensions = {
        "functionality": metric(
            features["value"],
            features["coverage"],
            "Critical domain facets, not category equality",
        ),
        "workflow": metric(
            use_case, basis="Explicit service stage or cited use-case attributes"
        ),
        "buyer": metric(
            buyer,
            0.5 if buyer is not None else 0,
            basis="Cited customer attributes; default B2B is ignored",
        ),
        "substitution": metric(substitution, substitution_coverage, substitution_basis),
        "compatibility": compatibility,
    }
    assessed = combine(dimensions, config["product_weights"])
    supported = (
        assessed["value"] * assessed["coverage"]
        if assessed["value"] is not None
        else None
    )
    return {
        "target_product_id": left["product_id"],
        "candidate_product_id": right["product_id"],
        "target_category_id": left["category_id"],
        "candidate_category_id": right["category_id"],
        "category_gate": gate,
        "category_match": gate["category_match"],
        "functional_overlap": features["matched_weight"],
        "competitive_substitutability": substitution,
        "target_product": left["product"],
        "candidate_product": right["product"],
        "category": categories.CONFIG["categories"][left["category_id"]]["name"],
        "workflow": left["workflow"],
        "relationship": relation,
        "dimensions": dimensions,
        "score": supported,
        "score_basis": "Fixed-rubric supported contribution; not full product equivalence",
        "supported_score": supported,
        "strength_bounds": score_bounds(assessed),
        "shared_tasks": sorted(shared_tasks),
        "integration_evidence": sorted(
            terms(left.get("integrated_workflows"))
            & terms(right.get("integrated_workflows"))
        )
        if all(
            any(
                o["field"] == "integrated_workflows"
                for o in claim.get("observations", [])
            )
            for claim in (left, right)
        )
        else [],
        "assessed_weight": assessed["coverage"],
        "critical_capability_coverage": features["coverage"],
        "critical_capability_match": features["matched_weight"],
        "capability_comparison": features["facets"],
        "limitations": limitations,
        "substitution_basis": substitution_basis,
        "geography": geo,
        "shared_countries": sorted(
            terms(left.get("countries")) & terms(right.get("countries")) - {"global"}
        )
        if left.get("market_source_url") and right.get("market_source_url")
        else [],
        "candidate_business_unit": right.get("business_unit"),
        "target_business_unit": left.get("business_unit"),
        "sources": [
            {
                "product_id": c["product_id"],
                "url": c["source_url"],
                "quote": c["quote"],
                "observed_on": c.get("observed_on"),
                "source": c.get("source"),
            }
            for c in (left, right)
        ],
        "attribute_sources": [
            o for c in (left, right) for o in c.get("observations", [])
        ],
    }


def blocked_pair(left, right, gate):
    """Return an auditable gate result with no competitive scores calculated."""
    unknown = gate["reason"] in {
        "unknown_category",
        "core_capabilities_unknown",
        "market_evidence_unknown",
        "cross_category_substitution_unproven",
    }
    return {
        "target_product": left["product"],
        "candidate_product": right["product"],
        "target_product_id": left["product_id"],
        "candidate_product_id": right["product_id"],
        "target_category_id": gate["target_category_id"],
        "candidate_category_id": gate["candidate_category_id"],
        "workflow": left["workflow"],
        "relationship": "unknown" if unknown else "not_competitor",
        "category_gate": gate,
        "category_match": gate["category_match"],
        "functional_overlap": None,
        "competitive_substitutability": None,
        "score": None,
        "supported_score": None,
        "critical_capability_coverage": 0,
        "critical_capability_match": 0,
    }


def _confidence(pairs, sources, coverage, config, as_of):
    proof = [s for p in pairs for s in [*p["sources"], *p["attribute_sources"]]]
    publishers = {io.root_domain(io.host(s["url"])) for s in proof if s.get("url")}
    additional = (
        {io.root_domain(io.host(s["url"])) for s in sources if s.get("url")}
        - publishers
        - {None}
    )
    specificity = (
        sum(p["critical_capability_coverage"] for p in pairs) / len(pairs)
        if pairs
        else 0
    )
    reliability = sum(
        config["reviewed_catalog_reliability"]
        if s.get("source") == "reviewed_catalog"
        else config["captured_source_reliability"]
        for s in proof
    ) / max(1, len(proof))
    recency = []
    for s in proof:
        if s.get("observed_on"):
            try:
                age = (
                    date.fromisoformat(as_of)
                    - date.fromisoformat(s["observed_on"][:10])
                ).days
                if age >= 0:
                    recency.append(2 ** (-age / config["recency_half_life_days"]))
            except ValueError:
                pass
    signals = {
        "reliability": reliability,
        "specificity": specificity,
        "corroboration": min(1, len(additional) / config["corroboration_publishers"]),
        "recency": sum(recency) / len(recency) if recency else None,
        "coverage": coverage,
    }
    # Fixed weights: an unmeasured factor earns no confidence credit, without being
    # asserted to be a negative fact. No blanket catalog cap flattens all results.
    confidence = sum(
        config["confidence_weights"][k] * v for k, v in signals.items() if v is not None
    )
    return {
        "score": round(100 * confidence, 2),
        "signals": signals,
        "calibrated_probability": False,
    }


def _scope_segments(claim):
    """Use verified product areas for display, independent of financial reporting."""
    return [
        categories.CONFIG["categories"][claim["category_id"]]["name"]
        if segment == claim["workflow"] and not segment.startswith("it-services/")
        else domains.label(segment)
        for segment in domains.describe(claim)["segments"]
    ]


def _pair_order(pair):
    bounds = pair["strength_bounds"]
    return (pair["supported_score"], bounds["observed"], pair["assessed_weight"])


def aggregate_offerings(weights, matches):
    """Aggregate product scores on a fixed denominator, including uncovered offerings."""
    total = sum(weights.values())
    if not total:
        return metric(None)
    measured = sum(
        weights[key] * pair["assessed_weight"] for key, pair in matches.items()
    )
    support = sum(
        weights[key] * pair["supported_score"] for key, pair in matches.items()
    )
    return metric(support / measured if measured else None, measured / total)


def compare(target, candidate, row, config, as_of, related_cards=()):
    """Compare each evidenced offering and aggregate the best match per focal product."""
    focal = profile(target)
    right = {}
    for card in (candidate, *related_cards):
        for claim in offerings(card):
            right.setdefault(
                (claim["product_id"], claim["category_id"], claim["workflow"]), claim
            )
    row = {
        **row,
        "identity_verified": target.get("identity_status")
        == candidate.get("identity_status")
        == "evidence",
    }
    claims = focal["offerings"]
    pairs = [
        product_pair(left, other, row, config)
        for left in claims
        for other in right.values()
    ]
    best = {}
    for pair in pairs:
        if pair["relationship"] not in {"direct", "adjacent"}:
            continue
        key = (pair["target_product_id"], pair["workflow"])
        if key not in best or _pair_order(pair) > _pair_order(best[key]):
            best[key] = pair
    selected = list(best.values())
    evidence_by_product = {}
    weights_by_product = {}
    scope_matches = {}
    financial_products = {}
    for claim in claims:
        key = claim["product_id"]
        weight = float(claim.get("weight", 1))
        pair = best.get((key, claim["workflow"]))
        weights_by_product[key] = max(weights_by_product.get(key, 0), weight)
        if pair and (
            key not in evidence_by_product
            or _pair_order(pair) > _pair_order(evidence_by_product[key])
        ):
            evidence_by_product[key] = pair
        for segment in _segments(target, claim):
            products = financial_products.setdefault(segment, {})
            previous_weight, previous = products.get(key, (0, None))
            products[key] = (
                max(weight, previous_weight),
                pair
                if pair
                and (previous is None or _pair_order(pair) > _pair_order(previous))
                else previous,
            )
        for segment in _scope_segments(claim):
            if pair:
                previous = scope_matches.get(segment)
                if previous is None or _pair_order(pair) > _pair_order(previous):
                    scope_matches[segment] = pair
    segments = {
        name: {
            "name": name,
            "relationship": pair["relationship"],
            "competitive_strength": pair["strength_bounds"]["observed"],
            "evidence_coverage": round(100 * pair["assessed_weight"], 2),
        }
        for name, pair in sorted(scope_matches.items())
    }
    expected = (focal["portfolio_reference"] or {}).get("segments", [])
    denominator = sum(segment.get("weight", 1) for segment in expected)
    linked_segments = []
    direct_families = set()
    reference_weights = {}
    reference_matches = {}
    for segment in expected:
        key = segment["id"]
        products = financial_products.get(key, {})
        segment_weight = segment.get("weight", 1)
        total = sum(weight for weight, _ in products.values())
        if not total:
            # A referenced but uncovered segment consumes its full denominator.
            reference_weights[key, None] = segment_weight
            continue
        for product, (weight, pair) in products.items():
            reference_weights[key, product] = segment_weight * weight / total
            if pair:
                reference_matches[key, product] = pair
        if any(pair for _, pair in products.values()):
            linked_segments.append(segment["name"])
        if any(
            pair and pair["relationship"] == "direct" for _, pair in products.values()
        ):
            direct_families.add(segment.get("family", key.split("/")[0]))
    portfolio_support = sum(reference_weights[key] for key in reference_matches)
    full_overlap = portfolio_support / denominator if denominator else None
    documented = (
        sum(weights_by_product[key] for key in evidence_by_product)
        / sum(weights_by_product.values())
        if weights_by_product
        else None
    )
    completeness = (focal["portfolio_completeness"] or 0) / 100
    thresholds = config["portfolio_thresholds"]
    if completeness > thresholds["overall"]:
        ranking_scope = "overall"
    elif completeness >= thresholds["tentative"]:
        ranking_scope = "tentative"
    elif completeness >= thresholds["provisional"]:
        ranking_scope = "provisional"
    else:
        ranking_scope = "segment"

    ranked_match = bool(selected and full_overlap != 0 and row["identity_verified"])
    documented_assessment = (
        aggregate_offerings(weights_by_product, evidence_by_product)
        if ranked_match
        else metric(None)
    )
    overall_basis = ranking_scope == "overall"
    mapped_products = {
        product for _, product in reference_weights if product is not None
    }
    reference_basis = overall_basis or bool(
        reference_weights and mapped_products == set(weights_by_product)
    )
    assessed = (
        aggregate_offerings(reference_weights, reference_matches)
        if ranked_match and reference_basis
        else documented_assessment
    )
    bounds = score_bounds(assessed)
    documented_bounds = score_bounds(documented_assessment)
    overall_assessed = (
        ranked_match
        and overall_basis
        and assessed["coverage"] >= config["minimum_assessed_weight"]
    )
    metric_weights, metric_pairs = (
        (reference_weights, reference_matches)
        if reference_basis
        else (weights_by_product, evidence_by_product)
    )
    dimensions = {}
    total_weight = sum(metric_weights.values())
    for field in config["product_weights"]:
        known = [
            (
                metric_weights[key] * pair["dimensions"][field]["coverage"],
                pair["dimensions"][field]["value"],
            )
            for key, pair in metric_pairs.items()
            if pair["dimensions"][field]["value"] is not None
        ]
        measured = sum(weight for weight, _ in known)
        dimensions[field] = metric(
            sum(weight * value for weight, value in known) / measured
            if measured
            else None,
            measured / total_weight if total_weight else 0,
        )
    product_direct = any(pair["relationship"] == "direct" for pair in selected)
    capability_categories = {
        claim.get("category_id") for claim in focal["embedded_capabilities"]
    } - {None}
    capability_lead = (
        not selected
        and capability_categories
        and (
            any(
                claim["category_id"] in capability_categories
                for claim in right.values()
            )
            or any(
                claim.get("category_id") in capability_categories
                for card in (candidate, *related_cards)
                for claim in _embedded_capabilities(card)
            )
        )
    )
    if not selected:
        relation = (
            "not_competitor"
            if not capability_lead
            and pairs
            and all(p["relationship"] == "not_competitor" for p in pairs)
            else "unknown"
        )
    elif not overall_assessed:
        relation = "unclassified"
    elif (
        len(direct_families) >= 2
        and full_overlap >= config["company_direct_overlap_min"]
    ):
        relation = "direct"
    elif len(direct_families) >= config["ecosystem_segments_min"] and any(
        pair.get("integration_evidence") for pair in selected
    ):
        relation = "ecosystem"
    elif product_direct:
        relation = "specialist"
    else:
        relation = "adjacent"
    conf = _confidence(
        selected, row.get("sources", []), assessed["coverage"], config, as_of
    )
    return {
        "relationship": relation,
        "ranking_scope": ranking_scope
        if overall_assessed or ranking_scope != "overall"
        else "tentative",
        "ranked_match": ranked_match,
        "unranked_reason": (
            "The matched product has no overlap with the cited focal portfolio."
            if selected and full_overlap == 0
            else "The product owner still needs verified identity evidence."
            if selected and not row["identity_verified"]
            else "The overlap is limited to a feature of a different product."
            if capability_lead
            else "The candidate needs a documented comparable product."
            if not selected
            else None
        ),
        "product_relationships": sorted({p["relationship"] for p in selected}),
        "competitive_strength": bounds["observed"] if bounds else None,
        "documented_scope_strength": documented_bounds["observed"]
        if documented_bounds
        else None,
        "documented_scope_bounds": documented_bounds,
        "ranking_score": bounds["lower"] if bounds else None,
        "ranking_basis": "portfolio_reference"
        if reference_basis
        else "documented_offerings",
        "overall_competitive_strength": bounds["observed"]
        if overall_assessed
        else None,
        "overall_company_strength": bounds["observed"] if overall_assessed else None,
        "supported_strength": bounds["lower"] if bounds else None,
        "documented_lower_bound": documented_bounds["lower"]
        if documented_bounds
        else None,
        "strength_bounds": bounds,
        "portfolio_overlap": round(100 * full_overlap, 4)
        if full_overlap is not None
        else None,
        "documented_portfolio_overlap": round(100 * documented, 4)
        if documented is not None
        else None,
        "portfolio_completeness": focal["portfolio_completeness"],
        "portfolio_basis": focal["portfolio_basis"],
        "reference_segments": linked_segments,
        "segments": segments,
        "categories": list(segments),
        "evidence_confidence": conf["score"],
        "evidence_coverage": round(100 * assessed["coverage"], 2),
        "confidence_details": conf,
        "metrics": {
            k: round(100 * m["value"] * m["coverage"], 2)
            if m["value"] is not None
            else None
            for k, m in dimensions.items()
        },
        "metric_details": dimensions,
        "product_matches": selected,
        "weight_assumption": focal["weight_assumption"],
        "unknown_fields": [k for k, m in dimensions.items() if m["coverage"] < 1],
        "rejected_product_pairs": sum(
            p["relationship"] == "not_competitor" for p in pairs
        ),
        "product_gate_exclusions": dict(
            Counter(
                p["category_gate"]["reason"]
                for p in pairs
                if not p["category_gate"]["passed"]
            )
        ),
    }
