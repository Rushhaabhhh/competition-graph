"""Build and query a source-neutral company lead inventory."""

from __future__ import annotations

import json
import math
import re
from collections import Counter, defaultdict
from pathlib import Path

from . import io, verify
from .build import rows

SETTINGS = Path(__file__).resolve().parent.parent / "config" / "discovery.json"
_STOP = {
    "a", "an", "and", "are", "as", "at", "be", "business", "by", "company", "for", "from",
    "global", "has", "in", "is", "it", "leading", "of", "on", "or", "our", "services",
    "solutions", "that", "the", "their", "through", "to", "with", "we", "your",
}
_B2B = re.compile(r"\b(?:b2b|enterprise|business customers|merchants|IT teams)\b", re.I)
_B2C = re.compile(r"\b(?:b2c|consumers|households|shoppers|passengers)\b", re.I)


def config():
    """Return the local candidate pool and network policy."""
    return json.loads(SETTINGS.read_text())


def tokens(text):
    return [term for term in re.findall(r"[a-z0-9]{2,}", text.casefold()) if term not in _STOP]


def labels(card, rules):
    """Expose verified labels and retrieval-only hints as separate claims."""
    claims = card["claims"]
    confirmed = {claim["workflow"] for claim in claims}
    context = card["context"]
    inferred = [key for key, rule in rules.items() if key not in confirmed and (
        re.search(rule["pattern"], context, re.I)
        or (rule.get("lead_pattern") and re.search(rule["lead_pattern"], context, re.I))
    )]
    buyers = [{"value": buyer, "status": "evidence"} for buyer in sorted({
        claim["buyer"] for claim in claims if claim["buyer"]
    })]
    if not buyers and (_B2B.search(context) or _B2C.search(context)):
        buyers = [{"value": kind, "status": "inferred"} for kind, regex in (("B2B", _B2B), ("B2C", _B2C))
                  if regex.search(context)]
    return {
        "product": ([{"workflow": key, "status": "evidence"} for key in sorted(confirmed)]
                    + [{"workflow": key, "status": "inferred"} for key in inferred]),
        "buyer": buyers,
        "market": {"status": card.get("market_status", "missing"),
                   "countries": sorted({country for claim in claims for country in claim["countries"]}),
                   "cities": sorted({city for claim in claims for city in claim["cities"]})},
        "liveness": card["liveness_status"],
    }


def local_cards(connection):
    """Load every raw and curated row into the lead inventory."""
    cards = {}
    for row in rows(connection, """SELECT r.*,c.resolved_linkedin_slug AS slug,c.description,c.about,c.slogan,
        c.specialties,c.similar_leads FROM readiness r JOIN company c USING(company_id) ORDER BY r.company_id"""):
        row["context"] = " ".join(value for value in [
            row.pop("description"), row.pop("about"), row.pop("slogan"),
            *row.pop("specialties"), *row["industries"],
        ] if value)[:2200]
        similar = row.pop("similar_leads")
        row["similar"] = json.loads(similar) if similar else []
        row["claims"], row["hints"], row["context_claims"] = [], [], []
        cards[row["company_id"]] = row
    for claim in rows(connection, "SELECT * FROM active_offering ORDER BY company_id,workflow,product,source_url"):
        cards[claim["company_id"]]["claims"].append(claim)
    for claim in rows(connection, """SELECT o.* EXCLUDE (countries,cities,market_source_url,market_quote),
        CASE WHEN m.as_of - o.market_observed_on BETWEEN 0 AND 90 THEN o.countries ELSE [] END AS countries,
        CASE WHEN m.as_of - o.market_observed_on BETWEEN 0 AND 90 THEN o.cities ELSE [] END AS cities,
        CASE WHEN m.as_of - o.market_observed_on BETWEEN 0 AND 90 THEN o.market_source_url END AS market_source_url,
        CASE WHEN m.as_of - o.market_observed_on BETWEEN 0 AND 90 THEN o.market_quote END AS market_quote
        FROM offering o JOIN readiness r USING(company_id)
        CROSS JOIN metadata m WHERE r.identity_status='evidence'
        AND ((o.status='evidence' AND o.offering_role='secondary')
             OR (o.source='reviewed_catalog' AND o.entity_role='job_board' AND o.status='lead'))
        AND (o.observed_on IS NULL OR o.observed_on BETWEEN m.as_of - INTERVAL 12 MONTH AND m.as_of)
        AND (o.expires_on IS NULL OR o.expires_on >= m.as_of)
        ORDER BY company_id,workflow,product,source_url"""):
        cards[claim["company_id"]]["context_claims"].append(claim)
    for hint in rows(connection, "SELECT * FROM discovery_hint ORDER BY company_id,name,source"):
        cards[hint["company_id"]]["hints"].append(hint)
    return cards


def _doc(card):
    return " ".join([
        card["context"], *(" ".join((claim["product"], claim["workflow"], claim["quote"]))
                           for claim in card["claims"]),
    ])


class Inventory:
    """Index text and workflow labels from local and cached company records equally."""

    def __init__(self, cards, rules):
        self.cards, self.rules = cards, rules
        self.lookups = {"name": defaultdict(set), "domain": defaultdict(set), "slug": defaultdict(set)}
        self.postings = defaultdict(dict)
        self.sizes = {}
        self.workflows = defaultdict(set)
        self.labels = {}
        for key, card in cards.items():
            key_name = io.name_key(card["name"])
            self.lookups["name"][key_name].add(key)
            for field in ("domain", "slug"):
                if card.get(field):
                    self.lookups[field][card[field]].add(key)
            card_labels = labels(card, rules)
            self.labels[key] = card_labels
            for item in card_labels["product"]:
                self.workflows[item["workflow"]].add(key)
            counts = Counter(tokens(_doc(card))[:600])
            self.sizes[key] = sum(counts.values())
            for word, frequency in counts.items():
                self.postings[word][key] = frequency
        self.mean_length = max(1, sum(self.sizes.values()) / max(1, len(self.sizes)))

    def resolve(self, name, domain=None, slug=None):
        """Return an unambiguous identity supported by the supplied keys."""
        matches = self.lookups["name"].get(io.name_key(name), set())
        if slug:
            matches = self.lookups["slug"].get(slug, set())
        if domain:
            matches = {key for key in matches if io.first_party(self.cards[key]["domain"], domain)
                       or io.first_party(domain, self.cards[key]["domain"])}
        return next(iter(matches)) if len(matches) == 1 else None

    def _text(self, query):
        hits, shared = Counter(), Counter()
        rare = set()
        for word in set(tokens(query)):
            documents = self.postings.get(word)
            if not documents:
                continue
            idf = math.log1p((len(self.sizes) - len(documents) + 0.5) / (len(documents) + 0.5))
            for key, frequency in documents.items():
                normalizer = 1.2 * (0.25 + 0.75 * self.sizes[key] / self.mean_length)
                hits[key] += idf * frequency * 2.2 / (frequency + normalizer)
                shared[key] += 1
                if idf >= 3 and len(word) >= 5:
                    rare.add(key)
        candidates = [key for key in hits if shared[key] >= 2 or key in rare]
        return sorted(candidates, key=lambda key: (-hits[key], self.cards[key]["name"].casefold(), key))

    def _ordered(self, target, candidates):
        return [key for key in candidates if key != target["company_id"]
                and not (target["identity_status"] == self.cards[key]["identity_status"] == "evidence"
                         and verify._family(target, self.cards[key]))
                and self.cards[key]["liveness_status"] != "registered_inactive"]

    def retrieve(self, target, scope, settings, remote):
        """Fuse scoped workflow, text, and sourced lead rankings without an origin bonus."""
        target_id = target["company_id"]
        workflows = ([scope] if scope else [item["workflow"] for item in self.labels[target_id]["product"]])
        ranked = {}
        for workflow in workflows or [None]:
            queries = [claim["product"] + " " + claim["quote"] for claim in target["claims"]
                       if claim["workflow"] == workflow]
            query = " ".join([workflow or "", *queries, target["context"][:240] if not queries else ""])
            keys = self._ordered(target, self._text(query))
            ranked["text", workflow] = [(key, None) for key in keys[:settings["pool_size"]]]
            if workflow:
                exact = sorted(self.workflows[workflow], key=lambda key: (
                    not any(claim["workflow"] == workflow for claim in self.cards[key]["claims"]),
                    self.cards[key]["name"].casefold(), key,
                ))
                ranked["workflow", workflow] = [(key, None) for key in self._ordered(target, exact)[:settings["pool_size"]]]

        for lead in [*target["hints"], *[dict(item, source="similar") for item in target["similar"]], *remote]:
            if lead.get("key"):
                key = lead["key"]
            else:
                key = self.resolve(lead["name"], slug=lead.get("slug"))
            workflow = lead.get("workflow")
            if key not in self.cards or (scope and workflow and scope != workflow):
                continue
            if key not in self._ordered(target, [key]):
                continue
            ranked.setdefault((lead["source"], workflow), []).append((key, lead.get("source_url")))

        signals = defaultdict(list)
        per_line = defaultdict(dict)
        for (route, workflow), ranking in ranked.items():
            seen = set()
            for key, url in ranking:
                if key in seen:
                    continue
                seen.add(key)
                contribution = 1 / (settings["rrf_constant"] + len(seen))
                signals[key].append({"route": route, "workflow": workflow, "source_url": url,
                                     "contribution": contribution})
                if workflow:
                    per_line[workflow][key] = per_line[workflow].get(key, 0) + contribution

        totals = {}
        for key, items in signals.items():
            best_by_route = {}
            for item in items:
                route = item["route"]
                best_by_route[route] = max(best_by_route.get(route, 0), item["contribution"])
            totals[key] = sum(best_by_route.values())
        order = lambda key, scores: (-scores[key], self.cards[key]["name"].casefold(), key)
        selected = dict.fromkeys(
            key for workflow in sorted(per_line)
            for key in sorted(per_line[workflow], key=lambda key: order(key, per_line[workflow]))
            [:settings["per_offering_floor"]]
        )
        selected.update(dict.fromkeys(sorted(totals, key=lambda key: order(key, totals))))
        return [{"company_id": key, "name": self.cards[key]["name"], "domain": self.cards[key]["domain"],
                 "score": round(totals[key], 8), "labels": self.labels[key],
                 "channels": [{k: v for k, v in item.items() if k != "contribution"} for item in signals[key]]}
                for key in list(selected)[:settings["pool_size"]]]


def thin_pool(target, scope, pool, inventory, settings):
    """Use evidence strength, independent support, and scoped alternatives as discovery triggers."""
    claims = [claim for claim in target["claims"] if not scope or claim["workflow"] == scope]
    workflows = {claim["workflow"] for claim in claims}
    counts = dict.fromkeys(sorted(workflows), 0)
    plausible = corroborated = 0
    for item in pool:
        candidate = inventory.cards[item["company_id"]]
        matching = {query["workflow"] for query in claims for offer in candidate["claims"]
                    if verify._pair(query, offer)[0]}
        for workflow in matching:
            counts[workflow] += 1
        if not matching:
            continue
        plausible += 1
        sources = {"inventory" if signal["route"] in ("text", "workflow") else (
            io.root_domain(io.host(signal["source_url"])) or signal["route"]
        ) for signal in item["channels"]}
        # Model proposals have no independent source. A company page can appear in both web and inventory.
        sources.discard("llm")
        if len(sources) >= 2:
            corroborated += 1
    reasons = []
    if not claims or target["identity_status"] != "evidence":
        reasons.append("cold_target")
    if plausible < settings["min_plausible"]:
        reasons.append("few_plausible_after_screening")
    if corroborated < settings["min_corroborated"]:
        reasons.append("low_independent_support")
    if any(count < settings["min_offering_alternatives"] for count in counts.values()):
        reasons.append("sparse_offering")
    return {"reasons": reasons, "plausible": plausible, "corroborated": corroborated,
            "alternatives_by_offering": counts}
