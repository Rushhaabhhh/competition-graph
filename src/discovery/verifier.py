"""Admit business candidates only when a public offering supports substitution."""

import math
import re
from dataclasses import dataclass
from datetime import date
from urllib.parse import unquote, urlsplit

from src.profiling import business_lines, evidence
from src.storage import db

# Use a city rather than a country for local passenger booking.
CITY_WORKFLOWS = {"mobility_cab_aggregator", "mobility_bike_taxi", "mobility_auto_rickshaw",
                  "bike-taxi-booking", "cab-booking", "auto-rickshaw-booking", "ride-hailing"}
CATEGORY_LEVEL_WORKFLOWS = {"cloud-iaas"}
WORKFLOW_FIELDS = ("workflow", "entity_role", "buyer_outcome", "delivery_mode")
REASONS = {
    "shared_public_offering": "Public evidence supports the same scoped offering for compatible buyers.",
    "same_company": "The candidate resolves to the input company.",
    "same_corporate_group": "The records identify both companies as part of the same group.",
    "discontinued_offering": "A matching offering is recorded as discontinued.",
    "different_outcome": "The documented offerings give buyers different outcomes.",
    "different_role": "The documented services play different roles for the buyer.",
    "different_workflow": "The documented offerings serve different workflows.",
    "different_delivery": "The documented offerings use incompatible delivery models.",
    "different_buyer": "The supported offerings serve incompatible buyer types.",
    "different_market": "The offerings have disjoint documented markets.",
    "missing_city_evidence": "Both local offerings need evidence for the same city.",
    "incomplete_workflow": "A structured claim for the shared customer workflow is missing.",
    "missing_input_evidence": "The input company has no usable public offering in this scope.",
    "missing_candidate_evidence": "The candidate has no usable public offering evidence.",
    "stale_evidence": "The evidence is past its recorded validity date.",
    "conflicting_evidence": "The evidence is flagged as conflicting and needs review.",
    "unresolved_identity": "No usable company website is attached to this candidate.",
    "lookup_unavailable": "Candidate lookup did not return usable public evidence.",
    "lookup_pending": "This discovered candidate has not been checked in this run.",
    "secondary_capability": "The shared workflow is documented as a secondary capability.",
    "unclassified_product": "The offering needs a reviewed product identity and primary or secondary role.",
    "scope_only_substitute": "The product evidence supports a functional substitute in this business line. Shared buyer and workload evidence is needed for the company list.",
    "outside_scope": "The documented offerings do not match the selected offering scope.",
}
CUSTOMERS = {"B2B", "B2C", "B2B2C"}
# These umbrella tags can retrieve leads. A shared umbrella cannot verify a match.
RETRIEVAL_ONLY = {
    "analytics", "cloud-security", "collaboration", "content-management",
    "creative-suite", "data-platform", "database", "design-tools", "devops",
    "financial-software", "identity", "network-security", "productivity",
}
_NON_OFFERING_PATH = re.compile(
    r"(?:^|/)(?:blog|careers?|communities|community|compare|comparison|integrations?|"
    r"jobs?|news|newsroom|partners?|press|reviews?|tag)(?:/|$)", re.I,
)
_GENERIC_EXCERPTS = {"features", "home", "learn more", "operations", "overview", "products", "solutions"}
_NON_OFFERING_TITLE = re.compile(
    r"\b(?:alternatives|careers?|comparisons?|integrations?|job board|jobs|reviews?|vs\.?|what is)\b", re.I,
)


def public_offering_url(url):
    """Identify public pages that can support an offering claim."""
    if not isinstance(url, str) or not url.startswith(("https://", "http://")) or not evidence.host(url):
        return False
    return not _NON_OFFERING_PATH.search(unquote(urlsplit(url).path))


def product_heading(title):
    """Reject discovery headlines that describe jobs, comparisons or integrations."""
    return isinstance(title, str) and bool(title.strip()) and not _NON_OFFERING_TITLE.search(title)


def customer_similarity(left, right):
    """Keep the existing compatibility rule for direct buyer types."""
    if left not in CUSTOMERS or right not in CUSTOMERS:
        return 0.0
    return 1.0 if left == right else (0.5 if {left, right} == {"B2B", "B2B2C"} else 0.0)


def _public_offerings(profile, *, scoped=False, scope=None):
    """Return well-formed, specific, first-party product claims with provenance."""
    domain = evidence.host(profile.get("website"))
    if not domain or profile.get("unavailable"):
        return []
    verified = []
    for item in profile.get("offerings") or []:
        if not isinstance(item, dict):
            continue
        tag = item.get("name")
        if (not isinstance(tag, str) or not tag or tag in RETRIEVAL_ONLY
                or item.get("is_unspecified") or tag.endswith(("_unspecified", "/unspecified"))
                or (scoped and (not owned_product(profile, item) or not business_lines.in_scope(profile, item, scope)))):
            continue
        weight = item.get("weight")
        if not isinstance(weight, (float, int)) or not math.isfinite(weight) or weight <= 0:
            continue
        url, quote = item.get("source_url"), item.get("quote")
        if (item.get("source_kind") not in ("reviewed_public", "public_product_page")
                or not public_offering_url(url)
                or not evidence.official_hits("", [{"url": url}], website=domain)
                or not isinstance(quote, str) or len(quote.split()) < 2
                or quote.strip().casefold().rstrip(".") in _GENERIC_EXCERPTS
                or not isinstance(item.get("industry"), str) or not item["industry"].strip()
                or not isinstance(item.get("title"), str) or not item["title"].strip()
                or not isinstance(item.get("customer_type"), str) or item["customer_type"] not in CUSTOMERS):
            continue
        if item["source_kind"] == "public_product_page" and not re.fullmatch(
            r"[a-f0-9]{64}", str(item.get("source_snapshot_hash", ""))
        ):
            continue
        owner = item.get("product_owner")
        if owner is not None and (not isinstance(owner, str) or db.canonical(owner) != db.canonical(profile["name"])):
            continue
        markets = item.get("markets") or []
        if not isinstance(markets, list) or any(not isinstance(market, str) for market in markets):
            continue
        verified.append(item)
    return verified


def evidence_issue(item, today):
    """Return the recorded blocker for an offering, when present."""
    if item.get("active_status") == "discontinued":
        return "discontinued_offering"
    if item.get("evidence_conflict"):
        return "conflicting_evidence"
    expires = item.get("evidence_expires_on")
    if expires is not None:
        try:
            if date.fromisoformat(expires) < today:
                return "stale_evidence"
        except (TypeError, ValueError):
            return "stale_evidence"
    return None


def public_offerings(profile, *, scoped=False, scope=None):
    """Return current, specific, first-party claims that can enter verification."""
    today = date.today()
    return [item for item in _public_offerings(profile, scoped=scoped, scope=scope) if not evidence_issue(item, today)]


def owned_product(profile, claim):
    """Check that the product identity and role are documented for this company."""
    owner, product = claim.get("product_owner"), claim.get("product_name")
    return (
        claim.get("offering_role") in ("primary", "secondary")
        and isinstance(product, str) and bool(product.strip())
        and isinstance(owner, str) and db.canonical(owner) == db.canonical(profile["name"])
    )


def profile_completeness(profile, *, scope=None, lookup_status="not_attempted"):
    """Report evidence dimensions without guessing the size of an undocumented portfolio."""
    current = public_offerings(profile)
    primary = [claim for claim in current if owned_product(profile, claim) and claim["offering_role"] == "primary"]
    lines = {business_lines.line_for(claim)[0] for claim in primary}
    review = profile.get("portfolio_review") or {}
    expected = set(review.get("business_lines") or [])
    missing = sorted(expected - lines)
    required_workflows = set(review.get("required_workflows") or [])
    workflows = {claim.get("workflow") or claim["name"] for claim in primary}
    missing_workflows = sorted(required_workflows - workflows)
    scoped = public_offerings(profile, scoped=True, scope=scope)
    portfolio_status = ("documented" if (expected or required_workflows) and not (missing or missing_workflows) and review.get("source_url")
                        else "partial" if current else "missing")
    kind = (scope or {}).get("kind", "company")
    return {
        "portfolio_status": portfolio_status,
        "scope": scope or {"kind": "company"},
        "scope_claims": len(scoped),
        "primary_products": sorted({claim["product_name"] for claim in primary}),
        "business_lines": sorted(lines),
        "missing_business_lines": missing,
        "missing_workflows": missing_workflows,
        "inventory_source": review.get("source_url"),
        "secondary_claims": sum(owned_product(profile, claim) and claim["offering_role"] == "secondary"
                                for claim in current),
        "unclassified_claims": sum(not owned_product(profile, claim) for claim in current),
        "documented_buyer_segments": sum(bool(claim.get("buyer_segments")) for claim in scoped),
        "documented_markets": sum(bool(claim.get("markets")) for claim in scoped),
        "current_claims": len(current),
        "stale_or_conflicted_claims": len(_public_offerings(profile)) - len(current),
        "lookup_status": lookup_status,
        "needs_enrichment": not scoped or (kind == "company" and portfolio_status != "documented"),
    }


@dataclass(frozen=True)
class OfferingMatch:
    """A pair of public claims supporting one direct competitive workflow."""

    query: dict
    candidate: dict
    buyer_compatibility: float
    market_overlap: float | None

    @property
    def buyer_segments(self):
        """Return comparable buyer segments when both product claims record them."""
        left, right = (_values(claim.get("buyer_segments")) for claim in (self.query, self.candidate))
        return sorted(left & right) if left and right else None

    @property
    def shared_workloads(self):
        """Return the intersection of explicitly documented product workloads."""
        left, right = (_values(claim.get("workloads")) for claim in (self.query, self.candidate))
        return sorted(left & right)

    @property
    def company_eligible(self):
        """Category-level claims need a documented buyer segment and workload in common."""
        category_only = any(
            claim["name"] in CATEGORY_LEVEL_WORKFLOWS or claim.get("comparison_granularity") == "category"
            for claim in (self.query, self.candidate)
        )
        return not category_only or bool(self.buyer_segments and self.shared_workloads)

    def proof(self):
        return {
            "offering": self.query["name"],
            "input_industry": self.query["industry"],
            "candidate_industry": self.candidate["industry"],
            "input_source_url": self.query["source_url"],
            "candidate_source_url": self.candidate["source_url"],
            "input_product": self.query.get("product_name") or self.query["title"],
            "candidate_product": self.candidate.get("product_name") or self.candidate["title"],
            "product_owner": self.candidate.get("product_owner"),
            "offering_role": self.candidate.get("offering_role"),
            "role_evidence_quote": self.candidate.get("role_evidence_quote"),
            "buyer_compatibility": self.buyer_compatibility,
            "substitutability": "documented_product_overlap" if self.company_eligible else "category_level_substitute",
            "documented_buyer_segments": self.buyer_segments,
            "documented_workloads": self.shared_workloads,
            "input_workload_source_url": self.query.get("workload_source_url"),
            "candidate_workload_source_url": self.candidate.get("workload_source_url"),
            "evidence_status": "verified",
            "workflow": self.query.get("workflow") or self.query["name"],
            "buyer_outcome": self.query.get("buyer_outcome"),
            "input_quote": self.query["quote"],
            "candidate_quote": self.candidate["quote"],
            "market_status": "overlap" if self.market_overlap is not None else "unknown",
            "input_market_source_url": self.query.get("market_source_url"),
            "candidate_market_source_url": self.candidate.get("market_source_url"),
        }


@dataclass(frozen=True)
class Decision:
    """One business candidate verdict, with the evidence used when available."""

    candidate: dict
    status: str
    reason: str
    matches: tuple[OfferingMatch, ...] = ()
    evidence: tuple[str, ...] = ()

    def audit_row(self, *, company_scope=False):
        scoped_only = company_scope and self.matches and not any(pair.company_eligible for pair in self.matches)
        reason = "scope_only_substitute" if scoped_only else self.reason
        return {
            "name": self.candidate["name"], "status": "scoped_only" if scoped_only else self.status,
            "reason": reason, "explanation": REASONS[reason], "source_urls": list(self.evidence),
            "business_lines": sorted({business_lines.line_for(match.query)[1] for match in self.matches}),
        }


def _values(items):
    if not isinstance(items, list):
        return set()
    return {item.strip().casefold() for item in items if isinstance(item, str) and item.strip()}


def _same_workflow(offer, peer):
    return offer["name"] == peer["name"] or bool(
        offer.get("workflow") and offer.get("workflow") == peer.get("workflow")
    )


def _compare(offer, peer):
    """Compare claims for one workflow without consulting the scoring model."""
    for field, reason in (
        ("entity_role", "different_role"), ("buyer_outcome", "different_outcome"),
        ("workflow", "different_workflow"), ("delivery_mode", "different_delivery"),
    ):
        if offer.get(field) and peer.get(field) and offer[field] != peer[field]:
            return "rejected", reason, None
    if any(offer.get(field) or peer.get(field) for field in WORKFLOW_FIELDS) and not all(
        offer.get(field) and peer.get(field) for field in WORKFLOW_FIELDS
    ):
        return "unverified", "incomplete_workflow", None

    buyers = customer_similarity(offer["customer_type"], peer["customer_type"])
    if not buyers:
        return "rejected", "different_buyer", None

    left, right = (_values(claim.get("buyer_segments")) for claim in (offer, peer))
    if (left and right and not left & right
            and all(claim.get("buyer_segments_complete") is True for claim in (offer, peer))):
        return "rejected", "different_buyer", None

    left, right = _values(offer.get("markets")), _values(peer.get("markets"))
    if (left and right and not left & right and "global" not in (left | right)
            and all(item.get("markets_complete", True) for item in (offer, peer))):
        return "rejected", "different_market", None
    if any(
        item.get("market_scope") == "city" or item["name"].rsplit("/", 1)[-1] in CITY_WORKFLOWS
        for item in (offer, peer)
    ):
        left, right = _values(offer.get("cities")), _values(peer.get("cities"))
        if not left or not right:
            return "unverified", "missing_city_evidence", None
        if not left & right:
            return "rejected", "different_market", None

    overlap = None
    if left and right and (left & right or "global" in (left | right)):
        overlap = 1.0 if "global" in (left | right) else len(left & right) / len(left | right)
    return "verified", "shared_public_offering", OfferingMatch(offer, peer, buyers, overlap)


def _match_quality(match):
    return (match.company_eligible, match.buyer_compatibility, match.market_overlap is not None,
            match.market_overlap or 0.0)


def _source_urls(*claims):
    return tuple(dict.fromkeys(claim["source_url"] for claim in claims))


def decisions(query, candidates, *, scope=None):
    """Evaluate each candidate once against the input's scoped public offerings."""
    today = date.today()
    query_offers = _public_offerings(query, scoped=True, scope=scope)
    allow_secondary = (scope or {}).get("kind") == "feature"
    active = [offer for offer in query_offers if not evidence_issue(offer, today)]
    query_name = db.canonical(query["name"])
    query_site = evidence.host(query.get("website"))
    group = query.get("corporate_group_id")

    for candidate in candidates:
        site = evidence.host(candidate.get("website"))
        if db.canonical(candidate["name"]) == query_name or evidence.same_site(query_site, site):
            yield Decision(candidate, "rejected", "same_company")
            continue
        if group and group == candidate.get("corporate_group_id"):
            yield Decision(candidate, "rejected", "same_corporate_group")
            continue
        if not active:
            issue = next((issue for claim in query_offers if (issue := evidence_issue(claim, today))), None)
            yield Decision(candidate, "unverified", issue or "missing_input_evidence", evidence=_source_urls(*query_offers))
            continue
        if not site:
            yield Decision(candidate, "unverified", "unresolved_identity")
            continue
        peers = _public_offerings(candidate)
        if not peers:
            yield Decision(candidate, "unverified", "missing_candidate_evidence")
            continue

        matches = {}
        failures = []
        for offer in active:
            for peer in peers:
                if not _same_workflow(offer, peer):
                    continue
                issue = evidence_issue(peer, today)
                if issue:
                    status = "rejected" if issue == "discontinued_offering" else "unverified"
                    failures.append((status, issue, _source_urls(offer, peer)))
                    continue
                if not owned_product(candidate, peer):
                    failures.append(("unverified", "unclassified_product", _source_urls(offer, peer)))
                    continue
                if not allow_secondary and peer["offering_role"] == "secondary":
                    failures.append(("rejected", "secondary_capability", _source_urls(offer, peer)))
                    continue
                status, reason, match = _compare(offer, peer)
                if match is None:
                    failures.append((status, reason, _source_urls(offer, peer)))
                    continue
                previous = matches.get(offer["name"])
                if previous is None or _match_quality(match) > _match_quality(previous):
                    matches[offer["name"]] = match
        if matches:
            claims = tuple(claim for match in matches.values() for claim in (match.query, match.candidate))
            yield Decision(candidate, "verified", "shared_public_offering", tuple(matches.values()), _source_urls(*claims))
        elif failures:
            status, reason, urls = next((failure for failure in failures if failure[0] == "unverified"), failures[0])
            yield Decision(candidate, status, reason, evidence=urls)
        else:
            current_peers = [peer for peer in peers if not evidence_issue(peer, today)]
            if not current_peers:
                reason = evidence_issue(peers[0], today)
                status = "rejected" if reason == "discontinued_offering" else "unverified"
                yield Decision(candidate, status, reason, evidence=_source_urls(*peers))
                continue
            roles = {claim.get("entity_role") for claim in active}
            other_roles = {claim.get("entity_role") for claim in current_peers}
            distinct_roles = None not in (roles | other_roles) and not roles & other_roles
            reason = "different_role" if distinct_roles else "outside_scope"
            yield Decision(candidate, "rejected", reason, evidence=_source_urls(*active, *current_peers))


def business_pool(query, candidates):
    """Yield only candidates with an accepted offering pair."""
    for decision in decisions(query, candidates):
        eligible = tuple(match for match in decision.matches if match.company_eligible)
        if eligible:
            yield decision.candidate, eligible
