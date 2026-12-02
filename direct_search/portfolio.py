"""Import independently sourced products into the shared company inventory."""

import csv
import json
import math
from collections import defaultdict

from spine import io


def load(cards, offerings, brands, observed_on):
    """Add reviewed claims by verified publisher and preserve existing directory IDs."""
    by_publisher = defaultdict(list)
    for card in cards.values():
        if card["domain"]:
            by_publisher[io.root_domain(card["domain"])].append(card)

    with brands.open(encoding="utf-8", newline="") as handle:
        ownership = {
            row["brand"]: row for row in csv.DictReader(handle, delimiter="\t")
        }
    with offerings.open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle, delimiter="\t"):
            company, domain = row["company"], row["domain"]
            if not io.first_party(domain, row["url"]) or row["scope"] not in {
                "direct",
                "partial",
                "legacy",
            }:
                raise ValueError(f"Invalid catalog offering for {company}")
            matches = [
                card
                for card in by_publisher[io.root_domain(domain)]
                if io.name_key(card["name"]) == io.name_key(company)
                and io.first_party(card["domain"], row["url"])
            ]
            if len(matches) > 1:
                raise ValueError(f"Ambiguous catalog company {company}")
            if matches:
                card = matches[0]
                if (
                    card["identity_status"] == "conflict"
                    or card["liveness_status"] == "registered_inactive"
                ):
                    continue
                card["identity_status"] = "evidence"
            else:
                company_id = f"portfolio:{domain}:{io.name_key(company)}"
                card = {
                    "company_id": company_id,
                    "name": company,
                    "domain": domain,
                    "directory_source": "reviewed",
                    "group_id": None,
                    "identity_status": "evidence",
                    "liveness_status": "unknown",
                    "context": "",
                    "claims": [],
                    "context_claims": [],
                    "hints": [],
                    "similar": [],
                    "slug": None,
                }
                cards[company_id] = card
                by_publisher[io.root_domain(domain)].append(card)
            claim = {
                "workflow": row["workflow"],
                "product": row["product"],
                "source_url": row["url"],
                "quote": row["excerpt"],
                "source": "reviewed_catalog",
                "observed_on": observed_on,
                "status": "evidence",
                "active_status": None if row["scope"] == "legacy" else "active",
                "buyer": "B2B",
                "buyer_segments": [],
                "workloads": [],
                "market_scope": None,
                "market_source_url": None,
                "countries": [],
                "cities": [],
                "delivery_mode": None,
                "entity_role": None,
                "category_level": False,
                "offering_role": "secondary"
                if row["scope"] == "partial"
                else "primary",
                "portfolio_scope": row["scope"],
            }
            # Optional structured attributes share the reviewed product citation. They
            # are never extracted from unrelated company positioning or job descriptions.
            for field in (
                "capabilities",
                "use_cases",
                "technologies",
                "buyer_segments",
                "workloads",
                "countries",
                "cities",
            ):
                if row.get(field):
                    value = json.loads(row[field])
                    if not isinstance(value, list) or not all(
                        isinstance(v, str) and v.strip() for v in value
                    ):
                        raise ValueError(
                            f"{field} must be a JSON array of controlled strings"
                        )
                    claim[field] = sorted(set(value))
            for field in (
                "buyer",
                "entity_role",
                "delivery_mode",
                "market_scope",
                "budget_category",
            ):
                if row.get(field):
                    claim[field] = row[field]
            if row.get("buyer"):
                claim["buyer_source_url"] = row["url"]
            if row.get("market_scope"):
                claim["market_source_url"] = row["url"]
            if row.get("weight"):
                importance = float(row["weight"])
                if not math.isfinite(importance) or importance <= 0:
                    raise ValueError("Offering weight must be finite and positive")
                claim["weight"] = importance
            field = "context_claims" if row["scope"] == "partial" else "claims"
            card[field] = [
                existing
                for existing in card[field]
                if (existing["workflow"], existing["product"].casefold())
                != (claim["workflow"], claim["product"].casefold())
            ]
            card[field].append(claim)
            owner = ownership.get(company)
            if owner:
                if not io.first_party(owner["parent_domain"], owner["source_url"]):
                    raise ValueError(f"Invalid ownership evidence for {company}")
                card["portfolio_owner"] = owner["parent"]
                card["group_id"] = f"portfolio-owner:{owner['parent_domain']}"
                for parent in by_publisher[owner["parent_domain"]]:
                    parent["group_id"] = card["group_id"]
