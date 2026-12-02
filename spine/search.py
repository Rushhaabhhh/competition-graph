"""Run local-first, open-universe business discovery and the shared evidence sieve."""

from __future__ import annotations

import csv
import json
import time
from collections import Counter
from datetime import date, timedelta
from pathlib import Path
from itertools import zip_longest
from urllib.error import HTTPError
from urllib.parse import urlsplit

from . import discovery, extract, io, refresh, sieve, verify
from .build import DEFAULT_RULES
from .search_cache import fingerprint

_ARTIFACT_VERSION = "search-v1"


class Search:
    """Search the 500-company directory and raw slice against a shared changing inventory."""

    def __init__(self, connection, cache, providers, *, offline=False, settings=None, fetch=None):
        self.connection, self.cache, self.providers = connection, cache, providers
        self.settings = discovery.config() if settings is None else settings
        self.rules = json.loads(DEFAULT_RULES.read_text())
        self.rules_key = fingerprint([self.rules, io.snapshot_id(Path(extract.__file__)), _ARTIFACT_VERSION])
        self.verifier_key = fingerprint([io.snapshot_id(Path(module.__file__)) for module in (sieve, verify)])
        snapshot_date = connection.execute("SELECT as_of FROM metadata").fetchone()[0]
        effective = max(date.today(), snapshot_date)
        self.as_of = effective.isoformat()
        self.product_since = (effective - timedelta(days=365)).isoformat()
        self.market_since = (effective - timedelta(days=90)).isoformat()
        self.local = discovery.local_cards(connection)
        self.online = not offline and any(providers.enabled(route) for route in ("llm", "web"))
        self.fetch = refresh.page if fetch is None else fetch
        self._reindex()

    @property
    def card_ttl(self):
        return self.settings["fresh_card_days"] * 86400

    @property
    def negative_ttl(self):
        return self.settings["negative_hours"] * 3600

    def _reindex(self):
        cards = dict(self.local)
        for entry in self.cache.current("card"):
            if entry["rules_key"] != self.rules_key:
                continue
            key = entry["card"]["company_id"]
            cached = entry["card"]
            cached = {**cached, "claims": [{"source": "live_first_party", **claim}
                                          for claim in cached["claims"]]}
            if key in cards:
                current = cards[key]
                # The warehouse wins on an authoritative identity change or closure.
                if current["identity_status"] == "conflict" or current["liveness_status"] == "registered_inactive":
                    continue
                if current["domain"] and not io.first_party(current["domain"], cached["domain"]):
                    continue
                claims = {fingerprint(claim): claim for claim in [*current["claims"], *cached["claims"]]}
                cards[key] = {**current, "claims": list(claims.values()),
                              "identity_status": "evidence", "domain": cached["domain"],
                              "liveness_status": cached["liveness_status"],
                              "identity_source_url": cached["identity_source_url"]}
            else:
                cards[key] = cached
        for key, card in cards.items():
            for field in ("claims", "context_claims"):
                current_claims = []
                for claim in card.get(field, ()):
                    observed = io.day(claim.get("observed_on"))
                    expires = io.day(claim.get("expires_on"))
                    if ((observed and not self.product_since <= observed <= self.as_of)
                            or (expires and expires < self.as_of)):
                        continue
                    market_date = io.day(claim.get("market_observed_on"))
                    if market_date and not self.market_since <= market_date <= self.as_of:
                        claim = {**claim, "countries": [], "cities": [], "market_source_url": None,
                                 "market_quote": None}
                    current_claims.append(claim)
                card = {**card, field: current_claims}
            cards[key] = card
        self.inventory = discovery.Inventory(cards, self.rules)

    def _take(self, route, maximum):
        remaining = self.deadline - time.monotonic()
        if not self.online or route in self.unavailable or remaining <= 0 or self.calls[route] >= maximum:
            return None
        self.calls[route] += 1
        return min(4 if route == "web" else 8, remaining)

    def _failure(self, route, error):
        if isinstance(error, HTTPError):
            self.errors.add(f"{route}: HTTP {error.code}")
            if error.code in {401, 402, 403, 429} and route != "page":
                self.unavailable.add(route)
        else:
            self.errors.add(f"{route}: {type(error).__name__}")

    def _page(self, domain, url):
        if not isinstance(url, str) or not url.startswith(("https://", "http://")) or not io.first_party(domain, url):
            return None
        cached = self.cache.get("page", url)
        if cached is not None:
            return cached.get("page")
        timeout = self._take("page", self.settings["max_pages"])
        if timeout is None:
            return None
        try:
            snapshot = self.fetch(domain, url, timeout=timeout)
        except (OSError, ValueError) as exc:
            self._failure("page", exc)
            self.cache.put("page", url, {"page": None}, min(self.negative_ttl, 3600))
            return None
        if io.first_party(domain, snapshot.get("url")) and isinstance(snapshot.get("html"), str):
            self.cache.put("page", url, {"page": snapshot}, self.card_ttl)
            return snapshot
        return None

    @staticmethod
    def _publisher(page, profile, url, *, require_linkedin=False):
        key = io.name_key(profile["name"])
        for node in page.data:
            if (extract.has_type(node, {"Organization", "LocalBusiness", "Corporation"})
                    and io.first_party(profile["domain"], node.get("url") or url)
                    and io.name_key(node.get("name")) == key):
                if not require_linkedin:
                    return True
                return bool(profile.get("slug") and any(
                    io.linkedin_slug(link) == profile["slug"] for link in io.values(node.get("sameAs"))
                ))
        return bool(not require_linkedin and key and io.name_key(page.site_name) == key)

    def _enrich(self, card, urls, *, require_linkedin=False):
        """Accept evidence only from a corroborated first-party publisher."""
        domain = card.get("domain")
        if not domain or card["identity_status"] == "conflict" or card["liveness_status"] == "registered_inactive":
            return card
        verified = card["identity_status"] == "evidence"
        identity_url = card.get("identity_source_url")
        extracted = []
        visited = False
        for url in dict.fromkeys(value for value in urls if isinstance(value, str)):
            snapshot = self._page(domain, url)
            if not snapshot:
                continue
            actual = snapshot["url"]
            parsed = extract.Page(snapshot["html"])
            if not verified and self._publisher(parsed, card, actual, require_linkedin=require_linkedin):
                verified, identity_url = True, actual
            visited = True
            for claim in extract.product_claims(parsed, actual, {**card, "name_key": io.name_key(card["name"])}, self.rules):
                source_date = io.day(snapshot.get("observed_on"))
                if claim.get("market_quote") and (not source_date or
                        (date.fromisoformat(self.as_of) - date.fromisoformat(source_date)).days > 90):
                    claim = {**claim, "countries": [], "cities": [], "market_quote": None}
                extracted.append({**claim, "source_url": actual, "observed_on": source_date,
                                  "market_source_url": actual if claim.get("market_quote") else None,
                                  "market_observed_on": source_date if claim.get("market_quote") else None,
                                  "source": "live_first_party"})
        if not verified or not visited:
            return card
        known = {fingerprint(claim): claim for claim in [*card["claims"], *extracted]}
        claims = list(known.values())
        enriched = {**card, "identity_status": "evidence", "identity_source_url": identity_url,
                    "liveness_status": "website_recent", "claims": claims,
                    "market_status": "evidence" if claims and all(
                        claim["market_source_url"] for claim in claims) else "partial" if claims else "missing"}
        self.cache.put("card", enriched["company_id"], {"card": enriched, "rules_key": self.rules_key}, self.card_ttl)
        return enriched

    def _resolve(self, lead):
        name, website = io.text(lead.get("name"))[:180], lead.get("website")
        domain = io.host(website)
        if not name:
            return None
        key = self.inventory.resolve(name, domain=domain, slug=lead.get("slug"))
        if key:
            card = self.inventory.cards[key]
            if not card["claims"] and card["domain"]:
                enriched = self._enrich(card, [lead.get("product_url"), website])
                self.inventory.cards[key] = enriched
            return key
        if domain:
            # A homepage can identify a brand but cannot override another known entity on that domain.
            if self.inventory.lookups["domain"].get(domain):
                return None
        if domain in {"linkedin.com", "wikipedia.org", "crunchbase.com", "github.com", "g2.com", "capterra.com"}:
            return None
        cache_key = fingerprint([io.name_key(name), domain, self.rules_key])
        if self.cache.get("unresolved", cache_key) is not None:
            return None
        if not domain:
            self.cache.put("unresolved", cache_key, {"reason": "missing_domain"}, self.negative_ttl)
            return None
        card = {"company_id": "external:" + domain, "directory_id": None, "name": name,
                "domain": domain, "group_id": None, "identity_status": "inferred",
                "market_status": "missing", "liveness_status": "unknown",
                "claims": [], "hints": [], "similar": [], "context": "", "industries": [], "slug": None}
        product_url = lead.get("product_url")
        urls = [product_url, website] if product_url != website else [website]
        tried = self.calls["page"]
        enriched = self._enrich(card, urls)
        if enriched["identity_status"] == "evidence":
            self.inventory.cards[enriched["company_id"]] = enriched
            self.inventory.lookups["domain"][domain].add(enriched["company_id"])
            self.inventory.lookups["name"][io.name_key(name)].add(enriched["company_id"])
            return enriched["company_id"]
        if self.calls["page"] > tried:
            self.cache.put("unresolved", cache_key, {"reason": "publisher_unconfirmed"}, self.negative_ttl)
        return None

    def _get_leads(self, route, request, stable_key):
        if not self.providers.enabled(route):
            return []
        key = fingerprint([route, self.providers.version(route), stable_key, _ARTIFACT_VERSION])
        saved = self.cache.get("discovery", key)
        if saved is not None:
            return saved
        cap = self.settings["max_llm_calls" if route == "llm" else "max_web_queries"]
        # Keep part of the search budget available to corroborate the names returned.
        if route == "web" and not request.get("purpose") and self.deadline - time.monotonic() < 7:
            return []
        timeout = self._take(route, cap)
        if timeout is None:
            return []
        try:
            leads = getattr(self.providers, route)(request, timeout)
        except (OSError, ValueError, TypeError, KeyError, IndexError) as exc:
            self._failure(route, exc)
            return []
        return self.cache.put("discovery", key, leads, self.card_ttl)

    def _expand(self, target, scope, initial, detector):
        key = target["company_id"]
        target_labels = self.inventory.labels[key]
        offerings = [scope] if scope else (sorted(detector["alternatives_by_offering"], key=lambda tag: (
            detector["alternatives_by_offering"][tag], tag
        )) or [item["workflow"] for item in target_labels["product"]])
        request = {"target": target["name"], "offerings": offerings[:10], "context": target["context"][:450],
                   "buyers": target_labels["buyer"], "market": target_labels["market"],
                   "already_found": [row["name"] for row in initial[:25]]}
        stable = [key, scope, self.rules_key, fingerprint({
            **{k: v for k, v in request.items() if k != "already_found"},
            "offerings": sorted(request["offerings"]),
        })]
        llm = self._get_leads("llm", request, stable)
        web = []
        # Share the web budget between expansion and targeted evidence recovery.
        expansion_queries = max(1, self.settings["max_web_queries"] - 1)
        for workflow in (offerings or [None])[:expansion_queries]:
            market = " ".join(target_labels["market"]["cities"][:1] or target_labels["market"]["countries"][:1])
            terms = workflow.replace("-", " ") if workflow else " ".join(discovery.tokens(target["context"])[:6])
            query = f'{target["name"]} {terms} {market} product alternatives'
            web.extend(self._get_leads("web", {"query": query, "workflow": workflow}, query))
        # Interleave independent routes so one provider cannot exhaust identity lookup.
        leads = [item for pair in zip_longest(llm, web) for item in pair if item]
        resolved, pending = [], []
        for lead in leads:
            key = self._resolve(lead)
            if key is None:
                pending.append({"name": io.text(lead.get("name")), "route": lead["route"]})
            else:
                workflow = lead.get("workflow")
                resolved.append({"key": key, "source": lead["route"], "source_url": lead.get("source_url"),
                                 "workflow": workflow if workflow in offerings else None})
        return resolved, pending

    def _urls(self, card, *, search_site=False, workflow=None):
        domain = card["domain"]
        if not domain:
            return []
        urls = ["https://" + domain + "/", "https://www." + domain + "/"]
        if search_site:
            terms = workflow.replace("-", " ") if workflow else "official products pricing services"
            query = f'site:{domain} "{card["name"]}" {terms}'
            hits = self._get_leads("web", {"query": query, "purpose": "evidence"}, query)
            return [*[lead["product_url"] for lead in hits if io.first_party(domain, lead.get("product_url"))],
                    *urls]
        return urls

    def _fill_target(self, target):
        if target["domain"]:
            return self._enrich(target, self._urls(target, search_site=True)[:3])
        if target.get("slug"):
            query = f'"{target["name"]}" official website {target["slug"]}'
            for result in self._get_leads("web", {"query": query, "purpose": "evidence"}, query)[:2]:
                url = result["product_url"]
                domain = io.host(url)
                if not domain:
                    continue
                # A matching LinkedIn backlink must corroborate a domain absent from the dataset.
                proposed = {**target, "domain": domain}
                refreshed = self._enrich(proposed, [url], require_linkedin=True)
                if refreshed["identity_status"] == "evidence":
                    return refreshed
        return target

    def _recover(self, target, pool, scope):
        """Spend the remaining capture budget on leads tied to a specific offering."""
        if not self.online or not target["claims"]:
            return {}
        workflows = {claim["workflow"] for claim in target["claims"] if not scope or claim["workflow"] == scope}
        eligible = []
        for lead in pool:
            card = self.inventory.cards[lead["company_id"]]
            routes = {signal["route"] for signal in lead["channels"]
                      if signal.get("workflow") in workflows or signal.get("workflow") is None}
            if not routes & {"workflow", "web", "llm", "product_alternative_leads", "disclosed_competitors"}:
                continue
            result = self._verdict(target, card, scope)
            if result["status"] == sieve.UNKNOWN and result["reason"] != "missing_target_offering":
                eligible.append((len(routes), lead, card))
        recovered = {}
        for _, lead, card in sorted(eligible, key=lambda row: (-row[0], -row[1]["score"])):
            if self.calls["page"] >= self.settings["max_pages"] or time.monotonic() >= self.deadline:
                break
            if not card["domain"]:
                if card["identity_status"] == "inferred" and card.get("slug"):
                    updated = self._fill_target(card)
                else:
                    continue
            else:
                workflow = next((signal["workflow"] for signal in lead["channels"]
                                 if signal["workflow"] in workflows), scope)
                urls = self._urls(card, search_site=bool(workflow), workflow=workflow)
                updated = self._enrich(card, urls[:2])
            if updated != card:
                recovered[card["company_id"]] = updated
        return recovered

    def _verdict(self, target, candidate, scope):
        fields = ("company_id", "claims", "context_claims", "domain", "identity_status", "group_id", "liveness_status")
        left, right = ({field: card[field] for field in fields} for card in (target, candidate))
        key = fingerprint([self.verifier_key, self.as_of, scope, left, right])
        saved = self.cache.get("verdict", key)
        if saved is not None:
            return saved
        value = sieve.verdict(left, right, scope)
        return self.cache.put("verdict", key, value, self.card_ttl)

    def run(self, company, *, scope=None, limit=25, pool_size=None, pool_only=False):
        """Return resolved leads, or run the sieve and return verified direct results."""
        if not 1 <= limit <= 25 or (pool_size is not None and not 1 <= pool_size <= 500):
            raise ValueError("result limit must be 1–25 and pool size 1–500")
        self.calls, self.errors, self.unavailable = Counter(), set(), set()
        hits_before = self.cache.hits.copy()
        self.deadline = time.monotonic() + self.settings["network_seconds"]
        identity = verify.resolve(self.connection, company)
        if identity["directory_source"] not in {"directory", "raw"}:
            raise ValueError("search inputs are limited to the original directory and raw sample")
        key = identity["company_id"]
        target = self.inventory.cards[key]
        settings = {**self.settings, "pool_size": pool_size or self.settings["pool_size"]}
        route_key = fingerprint([key, scope, self.rules_key])
        saved_leads = self.cache.get("pool_leads", route_key) or {"resolved": [], "pending": []}
        resolved, pending = saved_leads["resolved"], saved_leads["pending"]
        initial = self.inventory.retrieve(target, scope, settings, resolved)
        detected = discovery.thin_pool(target, scope, initial, self.inventory, settings)
        if detected["reasons"] and self.online:
            if "cold_target" in detected["reasons"]:
                refreshed = self._fill_target(target)
                if refreshed != target:
                    self._reindex()
                    target = self.inventory.cards[key]
                    initial = self.inventory.retrieve(target, scope, settings, resolved)
                    detected = discovery.thin_pool(target, scope, initial, self.inventory, settings)
            if detected["reasons"]:
                more, remaining = self._expand(target, scope, initial, detected)
                resolved = list({fingerprint(lead): lead for lead in [*resolved, *more]}.values())
                resolved_names = {io.name_key(self.inventory.cards[lead["key"]]["name"])
                                  for lead in more if lead["key"] in self.inventory.cards}
                pending = [lead for lead in {fingerprint(lead): lead for lead in [*pending, *remaining]}.values()
                           if io.name_key(lead["name"]) not in resolved_names]
                self.cache.put("pool_leads", route_key, {"resolved": resolved, "pending": pending}, self.card_ttl)
                if more:
                    self._reindex()

        target = self.inventory.cards[key]
        pool = self.inventory.retrieve(target, scope, settings, resolved)
        results, verdicts, partial = [], [], []
        if not pool_only:
            recovered = self._recover(target, pool, scope)
            if recovered:
                self._reindex()
                pool = [{**lead, "domain": self.inventory.cards[lead["company_id"]]["domain"],
                         "labels": self.inventory.labels[lead["company_id"]]} for lead in pool]
            for lead in pool:
                candidate = self.inventory.cards[lead["company_id"]]
                result = self._verdict(target, candidate, scope)
                verdicts.append({"company_id": candidate["company_id"], "name": candidate["name"],
                                 "status": result["status"], "reason": result["reason"],
                                 "offering_pairs": result["pairs"]})
                if result["status"] == sieve.PARTIAL:
                    partial.append(verdicts[-1])
                if result["status"] == sieve.DIRECT:
                    results.append({"id": candidate["company_id"], "name": candidate["name"],
                                    "group_id": candidate["group_id"], "liveness": candidate["liveness_status"],
                                    "matches": result["matches"]})
            results.sort(key=lambda row: (-len(row["matches"]),
                -sum(bool(match["buyer_segments"]) for match in row["matches"]),
                -sum(bool(match["markets"]) for match in row["matches"]), row["name"].casefold(), row["id"]))
            groups, unique = set(), []
            denominator = len({claim["workflow"] for claim in target["claims"]
                               if not scope or claim["workflow"] == scope})
            for result in results:
                group = result.pop("group_id") or self.inventory.cards[result["id"]]["domain"] or result["id"]
                if group not in groups:
                    groups.add(group)
                    unique.append({**result, "rank": len(unique) + 1,
                                   "documented_workflow_coverage": round(len(result["matches"]) / denominator, 4)})
                if len(unique) == limit:
                    break
            results = unique
        return {
            "target": {k: target[k] for k in ("company_id", "name", "domain", "identity_status", "directory_id")},
            "labels": self.inventory.labels[key], "scope": scope,
            "reason": None if results or pool_only else (
                "insufficient_target_evidence" if not any(not scope or c["workflow"] == scope for c in target["claims"])
                else "no_verified_candidates"
            ),
            "candidate_pool": pool, "results": results, "partial_overlaps": partial, "verdicts": verdicts,
            "unresolved_leads": pending,
            "detector": discovery.thin_pool(target, scope, pool, self.inventory, settings),
            "discovery": {
                "enabled": self.online, "calls": dict(self.calls), "errors": sorted(self.errors),
                "initial_detector": detected,
                "cache_hits": {kind: count - hits_before.get(kind, 0) for kind, count in self.cache.hits.items()
                               if count > hits_before.get(kind, 0)},
            },
        }


    def audit(self, references=None):
        """Measure offline pool breadth and recall on a supplied reviewed pair list."""
        cutoffs = (50, 100, 200, 300)
        cohorts = {"directory": [], "raw": []}
        settings = {**self.settings, "pool_size": max(cutoffs)}
        for key, card in self.inventory.cards.items():
            source = card.get("directory_source")
            if source not in cohorts:
                continue
            leads = self.inventory.retrieve(card, None, settings, [])
            counts = {self.inventory.cards[item["company_id"]]["group_id"] or item["company_id"] for item in leads}
            cohorts[source].append(len(counts))

        output = {"scope": "offline local and cached inventory", "cohorts": {
            name: {"inputs": len(counts), "nonempty": sum(count > 0 for count in counts),
                   "at_least_25": sum(count >= 25 for count in counts),
                   "at_least_30": sum(count >= 30 for count in counts)}
            for name, counts in cohorts.items()
        }}
        if references is None:
            return output
        cases = {}
        with Path(references).open(newline="", encoding="utf-8") as handle:
            for row in csv.DictReader(handle):
                if row.get("expected") == "direct":
                    key = row["target"], row.get("workflow") or None
                    cases.setdefault(key, {})[io.name_key(row["candidate"])] = None
        hits, capture25, capture30 = Counter(), Counter(), Counter()
        eligible = 0
        details = []
        for (name, workflow), expected in cases.items():
            try:
                profile = verify.resolve(self.connection, name)
            except ValueError:
                leads = []
            else:
                leads = self.inventory.retrieve(self.inventory.cards[profile["company_id"]], workflow, settings, [])
            rankings = [io.name_key(item["name"]) for item in leads]
            scored = {k: len(set(expected) & set(rankings[:k])) for k in cutoffs}
            if len(expected) >= 30:
                eligible += 1
                top_30 = set(list(expected)[:30])
                for k in cutoffs:
                    found = len(top_30 & set(rankings[:k]))
                    capture25[k] += found >= 25
                    capture30[k] += found == 30
            hits.update(scored)
            details.append({"target": name, "workflow": workflow, "reference": len(expected),
                            "hits": scored, "missing_at_300": sorted(set(expected) - set(rankings))})
        expected_count = sum(len(group) for group in cases.values())
        output["reference"] = {
            "pairs": expected_count, "query_scopes": len(cases),
            "recall_at_k": {k: round(hits[k] / expected_count, 4) if expected_count else None for k in cutoffs},
            "eligible_scopes_with_30_references": eligible,
            "capture_25_of_30": {k: round(capture25[k] / eligible, 4) if eligible else None for k in cutoffs},
            "capture_30_of_30": {k: round(capture30[k] / eligible, 4) if eligible else None for k in cutoffs},
            "details": details,
        }
        return output
