"""Reference post-score boost and timestamp-checked offline comparisons."""
from collections import Counter, defaultdict
from datetime import date
from math import log2
from statistics import mean

from .histories import normalized_title

VARIANTS = ("baseline", "employer_prevalence", "own", "own_market", "competitor", "talent", "combined")


def candidate_adjustments(candidates, bundle, variant, max_boost=4., market_prevalence=None, explain=False):
    if variant not in VARIANTS or not 0 <= max_boost <= 100:
        raise ValueError("Invalid ranking parameters")
    families = bundle.get("families", {})
    indices = {kind: {item["key"]: item for item in group["items"]} for kind, group in families.items()}
    output = {}
    for candidate in candidates:
        total, reasons = 0., []
        if variant == "employer_prevalence":
            if candidate.get("eligible", True):
                total = (market_prevalence or {}).get(str(candidate.get("current_company_id") or ""), 0.)
        elif bundle.get("status") == "available" and variant != "baseline" and candidate.get("eligible", True):
            for kind, key, portion in (("employer", str(candidate.get("current_company_id") or ""), .65),
                                       ("title", normalized_title(candidate.get("title")), .35)):
                item = indices.get(kind, {}).get(key)
                if not item:
                    continue
                family = families[kind]
                reliability = family["reliability"]
                own = item["own_prevalence"] if variant == "own" else item["own_lift"] / 3
                values = {"own": own}
                if variant in ("competitor", "combined"):
                    values["competitor"] = item["competitor_lift"] / 3 * .30
                if variant in ("talent", "combined"):
                    values["talent"] = item["talent_lift"] / 3 * .20
                for source, strength in values.items():
                    contribution = strength * reliability[source] * portion
                    total += contribution
                    count = item.get("evidence_counts", {}).get(source, 0)
                    if explain and contribution > 0 and count >= 3:
                        reasons.append({"family": kind, "source": source,
                                        "observations": count, "scope": family["scope_used"],
                                        "description": f"{source.capitalize()} {kind} pattern supported by {count} synthetic observations."})
        output[candidate["candidate_id"]] = (max_boost * min(1., total), reasons)
    return output


def adjusted_order(candidates, bundle, variant, max_boost=4., market_prevalence=None, adjustments=None,
                   max_movement=5):
    """Keep eligibility and strata, bound displacement in both directions, and preserve ties."""
    if adjustments is None:
        adjustments = candidate_adjustments(candidates, bundle, variant, max_boost, market_prevalence)
    if not max_movement or not any(delta for delta, _ in adjustments.values()):
        return list(candidates)
    ranked = []
    group = 0
    last = None
    for position, candidate in enumerate(candidates):
        strata = candidate.get("sort_group", 0)
        if position and strata != last:
            group += 1
        last = strata
        delta = adjustments[candidate["candidate_id"]][0]
        ranked.append((group, float(candidate["base_score"]) + delta, position, candidate))
        current = position
        while current:
            previous = ranked[current - 1]
            if (previous[0] != group or previous[1] >= ranked[current][1]
                    or position - (current - 1) > max_movement or current - previous[2] > max_movement):
                break
            ranked[current - 1], ranked[current] = ranked[current], previous
            current -= 1
    return [item[-1] for item in ranked]


def evaluate(release, windows, k=15):
    summary = {variant: [] for variant in VARIANTS}
    slices = defaultdict(lambda: {variant: [] for variant in VARIANTS})
    missing = positives = query_count = 0
    for query in windows:
        if date.fromisoformat(query["searched_on"]) < date.fromisoformat(release.manifest["as_of"]):
            raise ValueError("Replay cannot use a bundle built after the search")
        candidates = [row for row in query["candidates"] if row.get("eligible", True)]
        ids = [row["candidate_id"] for row in candidates]
        if len(set(ids)) != len(ids):
            raise ValueError("Candidate IDs must be unique within a window")
        labels = set(query["positive_ids"])
        target = labels.intersection(ids)
        positives += len(labels)
        missing += len(labels - target)
        query_count += 1
        if not target:
            continue
        slice_key = " | ".join(str(query.get(field) or "all") for field in ("role", "market", "seniority"))
        bundle = release.context(query["company_id"], query.get("role", ""), query.get("market", ""),
                                 query.get("seniority", ""))
        market = release.market_prevalence(
            {str(row["current_company_id"]) for row in candidates if row.get("current_company_id")},
            query.get("role", ""), query.get("market", ""), query.get("seniority", ""))
        for variant in VARIANTS:
            order = adjusted_order(candidates, bundle, variant, market_prevalence=market)[:k]
            relevant = [row["candidate_id"] in target for row in order]
            dcg = sum(flag / log2(index + 2) for index, flag in enumerate(relevant))
            ideal = sum(1 / log2(index + 2) for index in range(min(k, len(target))))
            employers = Counter(row.get("current_company_id") for row in order if row.get("current_company_id"))
            outcome = (float(any(relevant)), dcg / ideal, max(employers.values(), default=0) / max(1, len(order)))
            summary[variant].append(outcome)
            slices[slice_key][variant].append(outcome)
    def metrics(groups):
        return {key: {name: round(mean(row[i] for row in group), 5) if group else None
                      for i, name in enumerate(("hit", "ndcg", "largest_employer_share"))}
                for key, group in groups.items()}

    return {"k": k, "windows": query_count, "windows_with_retrieved_positives": len(summary["baseline"]),
            "positive_count": positives, "positives_missing_from_window": missing,
            "variants": metrics(summary),
            "slices": {scope: {"windows_with_retrieved_positives": len(groups["baseline"]), "variants": metrics(groups)}
                       for scope, groups in sorted(slices.items())}}
