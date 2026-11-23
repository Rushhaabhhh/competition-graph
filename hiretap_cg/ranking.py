"""Independent business and talent scoring with explicit evidence gates."""
from dataclasses import dataclass, field
import math

DIRECT_WEIGHTS = {"text": .34, "offering": .30, "industry": .12, "market": .10, "model": .08, "customer": .06}
TALENT_WEIGHTS = {"hiring_role_market": .30, "shared_feeders": .30, "capability": .25, "listed_market": .15}
FEATURE_WEIGHTS = {"direct": DIRECT_WEIGHTS, "talent": TALENT_WEIGHTS}
EVIDENCE_ORDER = {"shared_feeders": 0, "observed_starts": 1, "shared_job_demand": 2,
                  "inferred_talent_overlap": 3, "inferred_business_overlap": 0}


@dataclass
class Model:
    weights: dict = field(default_factory=lambda: {name: weights.copy() for name, weights in FEATURE_WEIGHTS.items()})
    version: str = "cg-hybrid-v1"

    def __post_init__(self):
        if set(self.weights) != set(FEATURE_WEIGHTS):
            raise ValueError("Model must define separate direct and talent weights")
        for relation, weights in self.weights.items():
            if set(weights) != set(FEATURE_WEIGHTS[relation]):
                raise ValueError(f"Invalid {relation} feature schema")
            if any(not math.isfinite(w) or w < 0 for w in weights.values()) or not math.isclose(sum(weights.values()), 1):
                raise ValueError("Weights must be nonnegative and sum to 1 for each relationship")

    def score(self, relation, features):
        weights = self.weights[relation]
        known = [(weights[key], value) for key, value in features.items() if value is not None]
        coverage = sum(weight for weight, _ in known)
        relevance = sum(weight * value for weight, value in known) / coverage if coverage else 0.0
        # Avoid placing a pair supported by one perfect indicator above every
        # better documented pair. The lower scale is explicit and uncalibrated.
        return round(100 * relevance * (.72 + .28 * coverage), 2), round(100 * coverage, 2)


def jaccard(a, b):
    return len(a & b) / len(a | b) if a and b else None


def commercial_conflict(left, right):
    a, b = set(left["models"]), set(right["models"])
    if not a or not b or a & b:
        return False
    protected = {"manufacturer", "distributor", "recruiter"}
    return bool(a & protected or b & protected)


def excluded(left, right):
    return (left["id"] == right["id"]
            or bool(left["slug"] and left["slug"] == right["slug"])
            or left["slug"] in right["affiliated"] or right["slug"] in left["affiliated"])


def direct(left, right):
    if excluded(left, right) or commercial_conflict(left, right):
        return None
    country = set(left["countries"]) & set(right["countries"])
    if not country:
        return None
    city = set(left["metros"]) & set(right["metros"])
    market_overlap = jaccard(set(left["markets"]), set(right["markets"]))
    if market_overlap == 0 or ((left["local"] or right["local"]) and not city):
        return None
    a, b = left["vector"], right["vector"]
    common = a.keys() & b.keys()
    text = min(1.0, math.fsum(a[term] * b[term] for term in common))
    offerings = set(left["offerings"]) & set(right["offerings"])
    industry = bool(left["industry"] and left["industry"] == right["industry"])
    related = bool(left["industry_family"] and left["industry_family"] == right["industry_family"])
    linked = left["slug"] in right["similar"] or right["slug"] in left["similar"]
    meaningful = sum(" " not in term for term in common) >= 2 and bool(common)
    school = any("education" in company["industry"] or "school" in company["industry"] for company in (left, right))
    if related:
        qualified = (meaningful and text >= (.19 if industry else .24)
                     or bool(offerings) and text >= (.105 if industry else .145) and not school)
    else:
        qualified = (len(offerings) >= 2 and text >= .20 and not school
                     or linked and meaningful and text >= .30)
    if not qualified:
        return None
    evidence = {
        "shared_offerings": sorted(offerings),
        "shared_keywords": sorted(common, key=lambda term: (-a[term] * b[term], term))[:5],
        "offering_sources": {profile["id"]: {name: profile["offerings"][name] for name in sorted(offerings)}
                             for profile in (left, right)},
        "shared_countries": sorted(country),
        "shared_office_metros": sorted(city),
        "stated_shared_markets": sorted(set(left["markets"]) & set(right["markets"])),
        "industry_group": left["industry_family"] if related else "",
    }
    features = {
        "text": text if a and b else None,
        "offering": jaccard(set(left["offerings"]), set(right["offerings"])),
        "industry": (1.0 if industry else .65 if related else 0.0)
                    if left["industry"] and right["industry"] else None,
        "market": market_overlap if market_overlap is not None else (.70 if city else .35),
        "model": jaccard(set(left["models"]), set(right["models"])),
        "customer": jaccard(set(left["customers"]), set(right["customers"])),
    }
    return "inferred_business_overlap", features, evidence


def claim_scopes(profile, field, role, market):
    return {(claim["role"], claim["market"]): claim for claim in profile[field]
            if (not role or role == claim["role"]) and (not market or market == claim["market"])}


def talent(left, right, role="", market=""):
    if excluded(left, right):
        return None
    shared_metros = set(left["metros"]) & set(right["metros"])
    if market:
        shared_metros &= {market}
    a_roles, b_roles = left["capabilities"], right["capabilities"]
    capabilities = {family: sorted(set(a_roles[family]) & set(b_roles[family]))
                    for family in a_roles.keys() & b_roles.keys() if not role or role == family}
    capabilities = {family: clues for family, clues in sorted(capabilities.items()) if clues}
    a_starts = claim_scopes(left, "starts", role, market)
    b_starts = claim_scopes(right, "starts", role, market)
    a_posts = claim_scopes(left, "posts", role, market)
    b_posts = claim_scopes(right, "posts", role, market)
    shared_starts = a_starts.keys() & b_starts.keys()
    shared_posts = a_posts.keys() & b_posts.keys()
    supported = []
    feeders = []
    for scope in sorted(shared_starts):
        a, b = a_starts[scope], b_starts[scope]
        if min(a["count"], b["count"]) >= 2:
            supported.append({"role": scope[0], "market": scope[1],
                              "source_counts": {left["id"]: a["sources"], right["id"]: b["sources"]}})
        for identity in sorted(a["feeders"].keys() & b["feeders"].keys()):
            if min(a["feeders"][identity], b["feeders"][identity]) >= 2:
                feeders.append({"role": scope[0], "market": scope[1], "company_id": identity,
                                "left_count": a["feeders"][identity], "right_count": b["feeders"][identity]})
    evidence = {"shared_capabilities": capabilities, "shared_office_metros": sorted(shared_metros)}
    observed_overlap = None
    feeder_overlap = None
    if supported:
        level = "shared_feeders" if feeders else "observed_starts"
        observed_overlap = len(supported) / len(a_starts.keys() | b_starts.keys())
        observed_feeders = {(row["role"], row["market"], row["company_id"]) for row in feeders}
        all_feeders = {(scope[0], scope[1], employer)
                       for profiles in (a_starts, b_starts) for scope, claim in profiles.items()
                       for employer in claim["feeders"]}
        feeder_overlap = len(observed_feeders) / len(all_feeders) if feeders else None
        evidence.update(start_scopes=supported[:12], shared_feeders=feeders[:12])
    elif shared_posts:
        level = "shared_job_demand"
        observed_overlap = len(shared_posts) / len(a_posts.keys() | b_posts.keys())
        evidence["announcement_scopes"] = [
            {"role": scope[0], "market": scope[1],
             "announcements": {left["id"]: a_posts[scope]["sources"], right["id"]: b_posts[scope]["sources"]}}
            for scope in sorted(shared_posts)[:12]]
    elif capabilities and shared_metros:
        level = "inferred_talent_overlap"
    else:
        return None
    a_scope_roles = {family for family in a_roles if not role or family == role}
    b_scope_roles = {family for family in b_roles if not role or family == role}
    features = {
        "hiring_role_market": observed_overlap,
        "shared_feeders": feeder_overlap,
        "capability": len(capabilities) / len(a_scope_roles | b_scope_roles) if capabilities else None,
        "listed_market": .6 if shared_metros else None,
    }
    return level, features, evidence


def pick(anchor, candidates, relation, model, limit, role="", market=""):
    results = []
    for candidate in candidates:
        match = direct(anchor, candidate) if relation == "direct" else talent(anchor, candidate, role, market)
        if match is None:
            continue
        basis, features, reasons = match
        score, coverage = model.score(relation, features)
        results.append({"company_id": candidate["id"], "name": candidate["name"],
                        "relevance": score, "coverage": coverage, "evidence_type": basis,
                        "reasons": reasons, "factors": features})
    results.sort(key=lambda item: (EVIDENCE_ORDER[item["evidence_type"]],
                                   -item["relevance"], -item["coverage"],
                                   item["name"].casefold(), item["company_id"]))
    return results[:limit]


def status(profile, relation, matches, role="", market=""):
    if matches:
        return "available"
    if relation == "direct":
        evidence = bool(profile["countries"] and (profile["vector"] or profile["offerings"]))
    else:
        known_roles = set(profile["capabilities"]) if not role else {role} & set(profile["capabilities"])
        known_markets = set(profile["metros"]) if not market else {market} & set(profile["metros"])
        evidence = bool(claim_scopes(profile, "starts", role, market)
                        or claim_scopes(profile, "posts", role, market) or (known_roles and known_markets))
    return "no_qualified_match" if evidence else "insufficient_evidence"
