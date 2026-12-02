"""Extract conservative, source-backed claims from archived HTML."""

from __future__ import annotations

import json
import re
from html.parser import HTMLParser
from urllib.parse import urlsplit

from . import archive, io

_UNRELATED = re.compile(r"\b(?:job board|compare|alternatives?|competitors?|powered by|integration with|resellers? of)\b", re.I)
_CONSUMER = re.compile(r"\b(?:consumers?|individuals?|personal use|personal checking|households?|shoppers?|passengers?)\b", re.I)
_BUSINESS = re.compile(r"\b(?:business(?:es)?|enterprise(?:s)?|teams?|merchants?|developers?|organizations?)\b", re.I)
_COMMERCIAL = re.compile(r"\b(?:buy|pricing|book|subscribe|contact sales|request a demo|free trial|try (?:it |for )?(?:now|free)|our service|we (?:provide|offer))\b", re.I)


class Page(HTMLParser):
    """Read visible text blocks, titles and JSON-LD without following links."""

    def __init__(self, html):
        super().__init__(convert_charrefs=True)
        self.blocks = []
        self.data = []
        self.headings = []
        self.site_name = None
        self.buffer = []
        self.script = None
        self.ignore = None
        self.feed(html)
        self.flush()

    def flush(self):
        part = io.text(" ".join(self.buffer))
        if part:
            self.blocks.append(part)
        self.buffer.clear()

    def handle_starttag(self, tag, attrs):
        if tag == "meta":
            meta = dict(attrs)
            if meta.get("property") == "og:site_name":
                self.site_name = io.text(meta.get("content"))
        if tag in ("h1", "h2", "h3", "p", "div", "li", "title", "br"):
            self.flush()
        if tag == "script":
            self.ignore = tag
            if dict(attrs).get("type") == "application/ld+json":
                self.script = []
        elif tag in ("style", "noscript"):
            self.ignore = tag

    def handle_endtag(self, tag):
        if tag == "script" and self.script is not None:
            try:
                self.data.extend(nodes(json.loads("".join(self.script))))
            except (ValueError, TypeError):
                pass
            self.script = None
        if tag == self.ignore:
            self.ignore = None
        if tag == "h1":
            heading = io.text(" ".join(self.buffer))
            if heading:
                self.headings.append(heading)
        if tag in ("h1", "h2", "h3", "p", "div", "li", "title"):
            self.flush()

    def handle_data(self, data):
        if self.script is not None:
            self.script.append(data)
        elif self.ignore is None:
            self.buffer.append(data)


def nodes(value):
    """Expand schema.org entity arrays and graphs."""
    if isinstance(value, list):
        for child in value:
            yield from nodes(child)
    elif isinstance(value, dict):
        yield value
        yield from nodes(value.get("@graph", []))


def has_type(item, types):
    actual = item.get("@type", [])
    actual = [actual] if isinstance(actual, str) else actual
    return isinstance(actual, list) and any(str(t).rsplit("/", 1)[-1] in types for t in actual)


def _owned(node, company, organizations):
    """Require a named seller/provider that resolves to this publisher."""
    provider = node.get("provider") or node.get("seller")
    if not provider and isinstance(node.get("offers"), dict):
        provider = node["offers"].get("seller")
    if isinstance(provider, dict) and provider.get("@id") in organizations:
        provider = {**organizations[provider["@id"]], **provider}
    if isinstance(provider, dict):
        url = provider.get("url")
        if url and not io.first_party(company["domain"], url):
            return False
        return io.name_key(provider.get("name")) == company["name_key"]
    return False


def structured_identity(page, url, *, version, observed_on):
    """Emit exact self-identification from first-party Organization markup."""
    domain = io.host(url)
    if not domain or archive.page_type(urlsplit(url).path) != "home":
        return
    for node in page.data:
        if not has_type(node, {"Organization", "Corporation", "LocalBusiness"}) or not io.first_party(domain, node.get("url")):
            continue
        for link in io.values(node.get("sameAs")):
            slug = io.linkedin_slug(link) if link.startswith(("http://", "https://")) else None
            if slug and io.text(node.get("name")):
                yield {
                    "linkedin_slug": slug, "domain": domain, "name": node["name"],
                    "source": "archive_same_as", "version": version, "source_url": url,
                    "status": "evidence", "quote": link, "observed_on": observed_on,
                }


def _markets(area):
    """Read explicitly listed product countries or cities from structured evidence."""
    areas = area if isinstance(area, list) else [area]
    countries, cities = set(), set()
    for item in areas:
        if not isinstance(item, dict):
            continue
        parent = item.get("containedInPlace") if has_type(item, {"City"}) else item
        country = io.text(parent.get("identifier")) if isinstance(parent, dict) and has_type(parent, {"Country"}) else ""
        if not re.fullmatch("[A-Z]{2}", country):
            continue
        countries.add(country)
        city = io.text(item.get("name")) if item is not parent else ""
        if city:
            cities.add(country + ":" + city)
    if not countries:
        return {}
    return {
        "countries": sorted(countries), "cities": sorted(cities),
        "market_quote": json.dumps(area, ensure_ascii=False, sort_keys=True),
    }


def product_claims(page, url, company, rules):
    """Yield exact source excerpts for specifically named, owned commercial offerings."""
    path = urlsplit(url).path
    kind = archive.page_type(path)
    if kind not in {"home", "product", "pricing", "docs"} or _UNRELATED.search(path.replace("-", " ")):
        return
    organizations = {node["@id"]: node for node in page.data if isinstance(node.get("@id"), str)}
    candidates = [
        (io.text(node.get("name")), io.text(node.get("description")), node.get("areaServed"))
        for node in page.data
        if has_type(node, {"Product", "Service", "SoftwareApplication"}) and _owned(node, company, organizations)
    ]
    # Rules can classify an explicitly named commercial page even when the site has no JSON-LD.
    commercial_page = kind in {"product", "pricing"} and any(_COMMERCIAL.search(block) for block in page.blocks)
    if commercial_page:
        heading = next(iter(page.headings or page.blocks), "")
        if heading and 2 <= len(heading.split()) <= 14 and not _UNRELATED.search(heading):
            candidates.extend((heading, block, None) for block in page.blocks if _COMMERCIAL.search(block))
            special_rules = [rule["pattern"] for rule in rules.values() if rule.get("support_pattern")]
            candidates.extend((heading, block, None) for block in page.blocks
                              if 15 <= len(block) <= 600 and any(re.search(pattern, block, re.I) for pattern in special_rules))
    emitted = set()
    corpus = page.blocks + [io.text(node.get("description")) for node in page.data]
    for name, quote, area in candidates:
        if not name or not 15 <= len(quote) <= 600 or _UNRELATED.search(name + " " + quote):
            continue
        if not any(quote in block for block in corpus):
            continue
        for workflow, rule in rules.items():
            if not re.search(rule["pattern"], quote, re.I) or not re.search(rule["name_pattern"], name, re.I):
                continue
            support = None
            if rule.get("support_pattern"):
                support = next((block for block in corpus if 15 <= len(block) <= 600
                                and re.search(rule["support_pattern"], block, re.I)
                                and not _UNRELATED.search(block)), None)
                if not support:
                    continue
            key = name.casefold(), workflow
            if key in emitted:
                continue
            emitted.add(key)
            buyer = "B2B" if _BUSINESS.search(quote) and not _CONSUMER.search(quote) else (
                "B2C" if _CONSUMER.search(quote) and not _BUSINESS.search(quote) else None
            )
            yield {
                "product": name, "workflow": workflow, "offering_role": "primary",
                "buyer": buyer, "buyer_segments": [], "countries": [], "cities": [],
                "market_scope": rule.get("market_scope"), "category_level": rule.get("category_level", False),
                "entity_role": rule.get("entity_role"), "delivery_mode": rule.get("delivery_mode"),
                "workloads": [], "quote": quote, "support_quote": support, "status": "evidence",
                "action": rule["action"], "object": rule["object"], "output": rule["output"],
                **_markets(area),
            }
