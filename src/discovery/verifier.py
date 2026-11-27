"""Admit business candidates only when a public offering supports substitution."""

import math
import re
from dataclasses import dataclass
from urllib.parse import unquote, urlsplit

from src.profiling import evidence
from src.storage import db

CUSTOMERS = {"B2B", "B2C", "B2B2C"}
# These umbrella tags can retrieve leads. A shared umbrella cannot verify a match.
RETRIEVAL_ONLY = {
    "analytics", "cloud-security", "collaboration", "content-management",
    "creative-suite", "data-platform", "design-tools", "devops",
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


def public_offerings(profile, *, scoped=False):
    """Return well-formed, specific, first-party product claims with provenance."""
    domain = evidence.host(profile.get("website"))
    if not domain or profile.get("unavailable"):
        return []
    scope = profile.get("direct_competitor_scope") if scoped else None
    verified = []
    for item in profile.get("offerings") or []:
        if not isinstance(item, dict):
            continue
        tag = item.get("name")
        if (not isinstance(tag, str) or not tag or tag in RETRIEVAL_ONLY
                or item.get("is_unspecified") or tag.endswith(("_unspecified", "/unspecified"))
                or (scope is not None and tag not in scope)):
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
        markets = item.get("markets") or []
        if not isinstance(markets, list) or any(not isinstance(market, str) for market in markets):
            continue
        verified.append(item)
    return verified


@dataclass(frozen=True)
class OfferingMatch:
    """A pair of public claims supporting one direct competitive workflow."""

    query: dict
    candidate: dict
    buyer_compatibility: float
    market_overlap: float

    def proof(self):
        return {
            "offering": self.query["name"],
            "input_industry": self.query["industry"],
            "candidate_industry": self.candidate["industry"],
            "input_source_url": self.query["source_url"],
            "candidate_source_url": self.candidate["source_url"],
        }


def business_pool(query, candidates):
    """Yield each qualifying candidate and its supporting offering pairs."""
    query_offers = public_offerings(query, scoped=True)
    if not query_offers:
        return
    query_name = db.canonical(query["name"])
    query_site = evidence.host(query.get("website"))
    for candidate in candidates:
        if (db.canonical(candidate["name"]) == query_name
                or evidence.same_site(query_site, evidence.host(candidate.get("website")))):
            continue
        matches = {}
        for peer in public_offerings(candidate):
            for offer in query_offers:
                if offer["name"] != peer["name"]:
                    continue
                buyers = customer_similarity(offer["customer_type"], peer["customer_type"])
                if not buyers:
                    continue
                left, right = ({market.strip().casefold() for market in item.get("markets") or [] if market.strip()}
                               for item in (offer, peer))
                shared = left & right
                if left and right and not shared and "global" not in left | right:
                    continue
                overlap = len(shared) / len(left | right) if shared else 0.0
                match = OfferingMatch(offer, peer, buyers, overlap)
                previous = matches.get(offer["name"])
                if previous is None or (buyers, overlap) > (previous.buyer_compatibility, previous.market_overlap):
                    matches[offer["name"]] = match
        if matches:
            yield candidate, list(matches.values())
