"""Explainable competition scoring. Weights follow the supplied V1 plan."""

BUSINESS_WEIGHTS = {
    "offering": .25, "customers": .20, "use_cases": .15,
    "markets": .15, "industry": .15, "business_model": .10,
}
TALENT_WEIGHTS = {
    "skills": .25, "roles": .20, "seniority": .15, "hiring_geography": .15,
    "demand": .10, "movement": .10, "compensation": .05,
}


def jaccard(left, right):
    if not left or not right:
        return None
    return len(left & right) / len(left | right)


def calculate(weights, components, evidence_reliability):
    available = sum(weights[k] for k, v in components.items() if v is not None)
    if not available:
        return None
    score = sum(weights[k] * v for k, v in components.items() if v is not None) / available
    coverage = available / sum(weights.values())
    return {
        "score": round(score * 100, 1),
        "evidence_coverage": round(coverage * 100, 1),
        # This is a transparent completeness heuristic, not a calibrated probability.
        "confidence": round(coverage * evidence_reliability * 100, 1),
        "confidence_method": "evidence coverage multiplied by source reliability heuristic",
        "component_scores": {
            k: {"score": None if components[k] is None else round(components[k] * 100, 1),
                "weight": weight, "available": components[k] is not None}
            for k, weight in weights.items()
        },
        "model_version": "weighted-v1",
    }


def business(left, right, vectors, dense=None):
    a, b = vectors[left.id], vectors[right.id]
    cosine = sum(a[t] * b[t] for t in a.keys() & b.keys()) if a and b else None
    if cosine is not None:
        cosine = min(1, cosine)
    if dense is not None:
        semantic = max(0.0, min(1.0, sum(float(a) * float(b) for a, b in zip(dense[left.id], dense[right.id]))))
        cosine = (cosine + semantic) / 2 if cosine is not None else semantic
    left_offerings = set(left.enrichment["offerings"])
    right_offerings = set(right.enrichment["offerings"])
    offering = jaccard(left_offerings, right_offerings)
    if offering is not None and cosine is not None:
        offering = max(offering, cosine)
    elif offering is None:
        offering = cosine
    components = {
        "offering": offering,
        "customers": jaccard(set(left.enrichment["customer_segments"]), set(right.enrichment["customer_segments"])),
        "use_cases": None,
        "markets": jaccard(
            {x["market"] for x in left.enrichment["markets_served"]},
            {x["market"] for x in right.enrichment["markets_served"]},
        ),
        "industry": float(left.industry == right.industry) if left.industry and right.industry else None,
        "business_model": jaccard(set(left.enrichment["business_models"]), set(right.enrichment["business_models"])),
    }
    return calculate(BUSINESS_WEIGHTS, components, .65)


def talent(evidence, left_capabilities, right_capabilities):
    observed = evidence["evidence_type"] == "shared_hiring_demand"
    if observed:
        # Each scope already has a specific matching role and city.
        components = {"roles": 1.0, "hiring_geography": 1.0}
        reliability = .65
    else:
        shared = set(evidence["shared_capabilities"])
        components = {"roles": len(shared) / len(set(left_capabilities) | set(right_capabilities))}
        # Office location is a fallback, not observed hiring geography.
        reliability = .35
    components = {key: components.get(key) for key in TALENT_WEIGHTS}
    return calculate(TALENT_WEIGHTS, components, reliability)
