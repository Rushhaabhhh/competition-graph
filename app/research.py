"""Import source-inspected product attributes, portfolio references and ownership."""

import json
from copy import deepcopy
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

from spine import io

FILE = Path(__file__).resolve().parents[1] / "catalog/research.json"
IMPORTED = FILE.with_name("imported-offerings.json")
SOURCE_POLICY = FILE.parents[1] / "config/source_policy.json"
POLICY = json.loads(SOURCE_POLICY.read_text())


def check_observation(domain, product, observation):
    """Accept only a reviewed source whose publisher can support the specific claim."""
    url = observation["url"]
    parts = urlsplit(url)
    if (
        parts.scheme != "https"
        or not parts.hostname
        or not observation.get("quote", "").strip()
    ):
        raise ValueError("Attribute observations require an HTTPS citation and excerpt")
    if io.first_party(domain, url):
        return "first_party"
    kind = observation.get("source_type")
    if (
        kind not in POLICY["third_party_claims"].get(observation["field"], [])
        or io.root_domain(parts.hostname)
        not in POLICY["third_party_publishers"].get(kind, [])
        or io.name_key(observation.get("subject_product", "")) != io.name_key(product)
        or not observation.get("observed_on")
    ):
        raise ValueError(
            "External evidence requires an approved publisher, claim type, product and observation date"
        )
    date.fromisoformat(observation["observed_on"])
    return kind


def load(cards, path=FILE, *, supplement=False):
    """Attach cited facts by publisher and explicit entity/product aliases."""
    if not path.exists():
        return
    data = json.loads(path.read_text())
    for record in data.get("companies", []):
        aliases = {io.name_key(v) for v in [record["name"], *record.get("aliases", [])]}
        identity = record.get("identity_migration")
        if identity:
            key = f"directory:{identity['directory_id']}"
            card = cards.get(key)
            if not io.first_party(
                record["domain"], identity["url"]
            ) or not identity.get("quote"):
                raise ValueError(
                    "Domain migrations need an official citation and excerpt"
                )
            if (
                card
                and card["identity_status"] == "conflict"
                and not card.get("domain")
                and card.get("liveness_status") != "registered_inactive"
                and io.name_key(card["name"]) == io.name_key(record["name"])
            ):
                card.update(
                    domain=record["domain"],
                    identity_status="evidence",
                    identity_source_url=identity["url"],
                )
        matches = [
            c
            for c in cards.values()
            if io.name_key(c["name"]) in aliases
            and io.first_party(record["domain"], c.get("domain"))
        ]
        if not matches:
            key = "research:" + record["domain"]
            cards[key] = {
                "company_id": key,
                "name": record["name"],
                "domain": record["domain"],
                "directory_source": "reviewed",
                "identity_status": "evidence",
                "liveness_status": "unknown",
                "group_id": None,
                "claims": [],
                "context_claims": [],
                "context": "",
                "hints": [],
                "similar": [],
                "slug": None,
            }
            matches = [cards[key]]
        for card in matches:
            if (
                card["identity_status"] == "conflict"
                or card["liveness_status"] == "registered_inactive"
            ):
                continue
            if not supplement:
                card["canonical_company"] = record["name"]
            if record.get("ownership"):
                owner = record["ownership"]
                if not io.first_party(owner["authority_domain"], owner["source_url"]):
                    raise ValueError("Ownership needs its cited corporate publisher")
                card["group_id"] = "corporate:" + record["domain"]
                card["parent_company"] = owner["parent"]
                card["ownership_source"] = owner["source_url"]
            if record.get("portfolio"):
                card["portfolio_reference"] = record["portfolio"]
            for claim in [*card["claims"], *card.get("context_claims", [])]:
                claim["business_unit"] = record.get("unit_by_workflow", {}).get(
                    claim["workflow"], claim.get("business_unit")
                )
            for offering in record.get("offerings", []):
                offering = deepcopy(offering)
                if not io.first_party(record["domain"], offering["source_url"]):
                    raise ValueError("Offering needs first-party product evidence")
                aliases_product = {
                    io.name_key(n)
                    for n in [offering["product"], *offering.get("aliases", [])]
                }
                if supplement and any(
                    c["workflow"] == offering["workflow"] and c.get("observations")
                    for c in card["claims"]
                ):
                    continue
                card["claims"] = [
                    c
                    for c in card["claims"]
                    if io.name_key(c["product"]) not in aliases_product
                    or supplement
                    and c["workflow"] != offering["workflow"]
                ]
                if offering.get("aliases"):
                    card["context_claims"] = [
                        c
                        for c in card.get("context_claims", [])
                        if c["workflow"] != offering["workflow"]
                        or io.name_key(c["product"]) not in aliases_product
                    ]
                claim = {
                    "buyer": None,
                    "buyer_segments": [],
                    "workloads": [],
                    "countries": [],
                    "cities": [],
                    "market_scope": None,
                    "market_source_url": None,
                    "delivery_mode": None,
                    "entity_role": None,
                    "category_level": False,
                    "offering_role": "primary",
                    "active_status": "active",
                    "status": "evidence",
                    "source": "reviewed_catalog",
                    "observed_on": None,
                    "portfolio_scope": "direct",
                    **offering,
                }
                # Each enriched attribute has its own inspected quote and URL.
                observed_tools = set()
                for observation in offering.get("observations", []):
                    observation["source_type"] = check_observation(
                        record["domain"], offering["product"], observation
                    )
                    field = observation["field"]
                    if field == "facets.tools":
                        observed_tools.update(observation["value"])
                    elif field.startswith("facets."):
                        claim.setdefault("facets", {})[field.split(".", 1)[1]] = (
                            observation["value"]
                        )
                    else:
                        claim[field] = observation["value"]
                    if field in {"countries", "cities"}:
                        claim["market_source_url"] = observation["url"]
                if observed_tools:
                    claim.setdefault("facets", {})["tools"] = sorted(observed_tools)
                card["claims"].append(claim)
                card["identity_status"] = "evidence"
