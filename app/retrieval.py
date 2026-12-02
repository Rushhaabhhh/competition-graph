"""Collect scoped discovery channels with one bounded, cached request plan."""

from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPException

from spine import discovery
from spine.search_cache import fingerprint

from . import alternatives, categories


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
    jobs, pages, proposals = [], [], []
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
            elif engine.online and engine.providers.enabled("web"):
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
            elif engine.online and engine.providers.enabled(route):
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
    return remote, pages, proposals


def attach_comparisons(engine, target, pages, remote):
    """Resolve comparison names to known companies before candidate verification."""
    aliases = {}
    engine.comparison_evidence = {}
    for key, card in engine.inventory.cards.items():
        for label in [card["name"], *(claim["product"] for claim in card["claims"])]:
            aliases.setdefault(alternatives.identity(label), set()).add(key)
    known = set()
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
            options = alternatives.owner_candidates(
                lead["name"], engine.inventory.cards
            ) or aliases.get(alternatives.identity(lead["name"]), set())
            if len(options) > 1:
                continue
            if options:
                key = next(iter(options))
            else:
                key = "discovered:" + alternatives.identity(lead["name"])
                card = engine.inventory.cards.get(
                    key,
                    {
                        "company_id": key,
                        "name": lead["name"],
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
                if source not in snippets:
                    snippets = [*snippets, source]
                    card = {
                        **card,
                        "context": " ".join(item["quote"] for item in snippets),
                        "lead_sources": snippets,
                    }
                engine.cache.put(
                    "lead_card",
                    key,
                    {"rules_key": engine.rules_key, "card": card},
                    engine.card_ttl,
                )
                engine.inventory.cards[key] = card
                aliases.setdefault(alternatives.identity(lead["name"]), set()).add(key)
            signal = key, page.get("workflow"), lead["source_url"]
            evidence = {
                "url": lead["source_url"],
                "quote": lead["quote"],
                "kind": "comparison",
            }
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
                    "source": "comparison",
                    "source_url": lead["source_url"],
                }
            )
    return remote
