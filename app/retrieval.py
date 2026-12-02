"""Collect scoped discovery channels with one bounded, cached request plan."""

import json
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPException
from urllib.error import HTTPError

from spine import discovery
from spine.search_cache import fingerprint

from . import alternatives, categories
from .store import ROOT

INDEXED_COMPARISONS = json.loads((ROOT / "catalog/discovery.json").read_text())


def indexed_pages(target):
    """Read dated candidate names from inspected public market and comparison sources."""
    return [
        {
            "title": row["scope"],
            "url": row["url"],
            "markdown": "",
            "catalog_entries": [
                name for name in row["companies"] if name != target["name"]
            ],
            "collected_on": row["collected_on"],
            "topic": row["scope"],
            "indexed": True,
            "aliases": row.get("aliases", {}),
            "excluded_names": row.get("excluded_names", []),
        }
        for row in INDEXED_COMPARISONS
        if target["name"] in row["targets"]
    ]


def indexed_identity(pages):
    """Return company aliases and non-company entries documented by these sources."""
    aliases = {
        alternatives.identity(label): name
        for page in pages
        if page.get("indexed")
        for label, name in page.get("aliases", {}).items()
    }
    excluded = {
        alternatives.identity(label)
        for page in pages
        if page.get("indexed")
        for label in page.get("excluded_names", [])
    }
    return aliases, excluded


def catalog_candidates(target, cards):
    """Retrieve sourced product peers across aliases of the same leaf category."""
    scoped = {
        category: claim["workflow"]
        for claim in [*target["claims"], *target.get("context_claims", [])]
        if (category := claim.get("category_id")) and claim.get("status") == "evidence"
    }
    for key, card in cards.items():
        if key == target["company_id"] or card.get("identity_status") != "evidence":
            continue
        for claim in [*card["claims"], *card.get("context_claims", [])]:
            category, error = categories.resolve(claim)
            if category in scoped and not error and claim.get("status") == "evidence":
                yield {
                    "key": key,
                    "workflow": scoped[category],
                    "source": "product_category",
                    "source_url": claim["source_url"],
                }


def collect(engine, target, config):
    """Merge existing evidence, workflow cache, provider leads and comparison pages."""
    labels = engine.inventory.labels[target["company_id"]]
    workflows = [item["workflow"] for item in labels["product"]]
    remote = list(catalog_candidates(target, engine.inventory.cards))
    for workflow in workflows:
        ids = (
            engine.cache.get("bucket", fingerprint([engine.rules_key, workflow])) or []
        )
        remote.extend(
            {"key": key, "workflow": workflow, "source": "bucket", "source_url": None}
            for key in ids
            if key in engine.inventory.cards
        )
    # Partially evidenced products participate in retrieval and receive the same verifier.
    for card in engine.inventory.cards.values():
        for claim in card.get("context_claims", []):
            if claim["workflow"] in workflows:
                remote.append(
                    {
                        "key": card["company_id"],
                        "workflow": claim["workflow"],
                        "source": "offering",
                        "source_url": claim["source_url"],
                    }
                )
    request = {
        "target": target["name"],
        "offerings": workflows,
        "context": target["context"][:800],
        "products": [
            {
                "product": claim["product"],
                "workflow": claim["workflow"],
                "quote": claim["quote"],
            }
            for claim in target["claims"][:12]
        ],
        "buyers": labels["buyer"],
        "market": labels["market"],
    }
    jobs, pages, proposals = [], indexed_pages(target), []
    routes = ("web", "llm")
    paused = {
        route: engine.cache.get("provider_pause", engine.providers.version(route))
        for route in routes
        if engine.online and engine.providers.enabled(route)
    }
    for route, failure in paused.items():
        if failure:
            engine.errors.add(
                f"{route}: temporarily paused after HTTP {failure['code']}"
            )
    with ThreadPoolExecutor(max_workers=config["workers"]) as workers:
        for query in alternatives.queries(target, config["comparison_query_limit"]):
            workflow = next(
                (
                    claim["workflow"]
                    for claim in target["claims"]
                    if f'"{claim["product"]}"' in query
                ),
                None,
            )
            key = fingerprint(["comparison-v1", query, config["comparison_page_limit"]])
            cached = engine.cache.get("comparison", key)
            if cached is not None:
                pages.extend(
                    {**page, "workflow": workflow, "query": query} for page in cached
                )
            elif "web" in paused and not paused["web"]:
                engine.calls["comparison"] += 1
                job = workers.submit(
                    alternatives.web_pages,
                    engine.providers.settings["FIRECRAWL_API_KEY"],
                    query,
                    config["comparison_timeout"],
                    config["comparison_page_limit"],
                )
                jobs.append(("comparison", key, job, workflow, query))
        for route, payload in (("llm", request),):
            key = fingerprint([route, engine.providers.version(route), payload])
            cached = engine.cache.get("leads", key)
            if cached is not None:
                proposals.extend(cached)
            elif route in paused and not paused[route]:
                engine.calls[route] += 1
                jobs.append(
                    (
                        route,
                        key,
                        workers.submit(
                            getattr(engine.providers, route),
                            payload,
                            config["provider_timeout"],
                        ),
                        None,
                        None,
                    )
                )
        for route, key, job, workflow, query in jobs:
            try:
                payload = job.result()
                kind = "comparison" if route == "comparison" else "leads"
                engine.cache.put(kind, key, payload, engine.card_ttl)
                if route == "comparison":
                    pages.extend(
                        {**page, "workflow": workflow, "query": query}
                        for page in payload
                    )
                else:
                    proposals.extend(payload)
            except (
                OSError,
                HTTPException,
                ValueError,
                KeyError,
                TypeError,
                IndexError,
            ) as error:
                engine._failure(route, error)
                if isinstance(error, HTTPError) and error.code in {
                    401,
                    402,
                    403,
                    429,
                    503,
                }:
                    provider = "web" if route == "comparison" else route
                    engine.cache.put(
                        "provider_pause",
                        engine.providers.version(provider),
                        {"code": error.code},
                        config["provider_cooldown_seconds"],
                    )
    return remote, pages, proposals


def attach_comparisons(engine, target, pages, remote):
    """Resolve scoped comparison names and report whether the inventory changed."""
    aliases = {}
    engine.comparison_evidence = {}
    for key, card in engine.inventory.cards.items():
        for label in [card["name"], *(claim["product"] for claim in card["claims"])]:
            aliases.setdefault(alternatives.identity(label), set()).add(key)
    known = set()
    updated = False
    canonical, noncompanies = indexed_identity(pages)
    scoped_names = sorted(
        {
            name
            for page in pages
            if page.get("indexed")
            for name in page["catalog_entries"]
        },
        key=lambda name: (-len(name), name.casefold()),
    )
    terms = set(
        discovery.tokens(
            " ".join(
                claim["workflow"] + " " + claim["quote"] for claim in target["claims"]
            )
        )
    )
    for page in pages:
        for lead in alternatives.extract(
            page,
            target["name"],
            target_aliases=[claim["product"] for claim in target["claims"]],
            offering_terms=terms,
        ):
            name = lead["name"]
            key = alternatives.identity(name)
            if key in noncompanies:
                continue
            name = canonical.get(key, name)
            if not page.get("indexed"):
                name = next(
                    (
                        vendor
                        for vendor in scoped_names
                        if name.casefold().startswith(vendor.casefold() + " ")
                    ),
                    name,
                )
            alias = alternatives.identity(name)
            options = aliases.get(alias) or alternatives.owner_candidates(
                name, engine.inventory.cards
            )
            if len(options) > 1:
                continue
            if options:
                key = next(iter(options))
            else:
                key = "discovered:" + alias
                card = engine.inventory.cards.get(
                    key,
                    {
                        "company_id": key,
                        "name": name,
                        "domain": None,
                        "group_id": None,
                        "identity_status": "inferred",
                        "liveness_status": "unknown",
                        "directory_source": "discovered",
                        "claims": [],
                        "context_claims": [],
                        "context": "",
                        "hints": [],
                        "similar": [],
                        "slug": None,
                        "industries": [],
                    },
                )
                snippets = card.get("lead_sources", [])
                source = {"url": lead["source_url"], "quote": lead["quote"]}
                if page.get("topic"):
                    source.update(scope=page["topic"], observed_on=page["collected_on"])
                if source not in snippets:
                    snippets = [*snippets, source]
                    card = {
                        **card,
                        "context": " ".join(
                            item.get("scope", item["quote"]) for item in snippets
                        ),
                        "lead_sources": snippets,
                    }
                    engine.cache.put(
                        "lead_card",
                        key,
                        {"rules_key": engine.rules_key, "card": card},
                        engine.card_ttl,
                    )
                    engine.inventory.cards[key] = card
                    updated = True
                aliases.setdefault(alias, set()).add(key)
            route = "indexed_comparison" if page.get("indexed") else "comparison"
            signal = key, page.get("workflow"), lead["source_url"], route
            evidence = {
                "url": lead["source_url"],
                "quote": lead["quote"],
                "kind": route,
            }
            if page.get("topic"):
                evidence.update(scope=page["topic"], observed_on=page["collected_on"])
            sources = engine.comparison_evidence.setdefault(key, [])
            if evidence not in sources:
                sources.append(evidence)
            if signal in known:
                continue
            known.add(signal)
            remote.append(
                {
                    "key": key,
                    "workflow": page.get("workflow"),
                    "source": route,
                    "source_url": lead["source_url"],
                }
            )
    return updated
