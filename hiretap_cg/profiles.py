"""Canonical identity and evidence extraction for Ziplabs company records."""
from collections import defaultdict
from datetime import date
from html import unescape
import json
from pathlib import Path
import re
import unicodedata
from urllib.parse import urlsplit

from . import vocabulary as vocab

MAX_TERMS = 128
MAX_UPDATES = 512

# Close industry categories share candidates, while product evidence still gates the result.
INDUSTRY_FAMILIES = {
    "marketing services": "marketing services", "advertising services": "marketing services",
    "it services and it consulting": "software and it", "software development": "software and it",
    "technology information and internet": "software and it",
}
SYSTEM_ROLE_ALIASES = {
    "sre": "software engineering", "site reliability engineer": "software engineering",
    "devops engineer": "software engineering", "backend developer": "software engineering",
    "backend engineer": "software engineering",
}
CAPABILITY_GROUPS = {
    **vocab.OFFERING_ROLES,
    "event management": "event operations", "interior design": "visual design",
    "dental clinic": "dental care", "root canal": "dental care", "dental care": "dental care",
    "video production": "video production", "social media marketing": "marketing",
}
HISTORY_SOURCES = {"confirmed_start", "ats_hired", "profile_reported_start"}


def clean(value):
    if not isinstance(value, str):
        return ""
    value = unicodedata.normalize("NFKC", unescape(value[:16000]))
    return " ".join(re.sub(r"<[^>]*>", " ", value).split())


def key(value):
    return " ".join(re.findall(r"[^\W_]+", clean(value).casefold()))


def company_id(value):
    if type(value) not in (str, int) or not (0 < len(str(value).strip()) <= 160):
        raise ValueError("A stable company ID is required")
    return str(value).strip()


def get_day(value):
    return date.fromisoformat(str(value)[:10])


def window_start(as_of):
    try:
        return as_of.replace(year=as_of.year - 1)
    except ValueError:
        return as_of.replace(year=as_of.year - 1, day=28)


def rows(path):
    with Path(path).open(encoding="utf-8") as source:
        for number, line in enumerate(source, 1):
            if not line.strip():
                continue
            try:
                value = json.loads(line)
                if not isinstance(value, dict):
                    raise ValueError("expected a JSON object")
            except ValueError as error:
                raise ValueError(f"{path}:{number}: {error}") from error
            yield value


def slug(url):
    try:
        path = urlsplit(clean(url)).path.strip("/").split("/")
    except ValueError:
        return ""
    return path[1].casefold() if len(path) >= 2 and path[0] == "company" else ""


def domain(url):
    url = clean(url)
    if not url:
        return ""
    try:
        hostname = urlsplit(url if "://" in url else "//" + url).hostname
    except ValueError:
        return ""
    return (hostname or "").removeprefix("www.").lower()


def link_slugs(row, field):
    return sorted({token for link in row.get(field) or [] if isinstance(link, dict)
                   if (token := slug(link.get("Links")))})


def metros(value):
    return {vocab.CITY_ALIASES[match] for match in vocab.CITY_PATTERN.findall(key(value))}


def role_key(value):
    normalized = key(value)
    if normalized in SYSTEM_ROLE_ALIASES:
        return SYSTEM_ROLE_ALIASES[normalized]
    return next((family for family, pattern in vocab.ROLE_PATTERNS.items() if pattern.search(normalized)), normalized)


def market_key(value):
    normalized = key(value)
    return vocab.CITY_ALIASES.get(normalized, normalized)


def fields(row, name):
    raw_about = clean(row.get("about"))
    description = [
        re.sub(r"^[\d,.]+\s+followers on linkedin[.\s]*", "", part.strip(), flags=re.I)
        for part in clean(row.get("description")).split("|") if key(part) != key(name)
    ]
    return {"about": raw_about, "description": " ".join(description),
            "specialties": clean(row.get("specialties")), "slogan": clean(row.get("slogan"))}


def matches(sources, dictionary):
    evidence = {}
    for label, phrases in dictionary.items():
        for section, padded in sources.items():
            hit = next((phrase for phrase in phrases if f" {phrase} " in padded), None)
            if hit:
                evidence[label] = {"field": section, "phrase": hit}
                break
    return evidence


def lexical_terms(sources):
    features = {}
    for field, text in sources.items():
        strength = {"specialties": 1.25, "about": 1.0, "description": .90, "slogan": .60}[field]
        remaining = 1000
        for section in re.split(r"[.,!?;|/]+", text):
            raw = key(section).split()[:remaining]
            remaining -= len(raw)
            eligible = [len(word) >= 3 and word.isalpha() and word not in vocab.STOP_WORDS for word in raw]
            for index, word in enumerate(raw):
                if not eligible[index]:
                    continue
                features[word] = max(strength, features.get(word, 0))
                if index and eligible[index - 1]:
                    phrase = raw[index - 1] + " " + word
                    features[phrase] = max(strength * 1.35, features.get(phrase, 0))
            if not remaining:
                break
    # Bound document width deterministically. Order by distinct explanatory clues.
    return dict(sorted(features.items(), key=lambda item: (-item[1], item[0]))[:MAX_TERMS])


def hiring_posts(row, as_of):
    postings = defaultdict(set)
    for update in (row.get("updates") or [])[:MAX_UPDATES]:
        if not isinstance(update, dict):
            continue
        repost = update.get("repost")
        if isinstance(repost, dict) and any(repost.values()):
            continue
        body = update.get("text")
        if not isinstance(body, str) or not vocab.HIRING.search(body[:220]) or vocab.THIRD_PARTY.search(body):
            continue
        try:
            observed = get_day(update.get("date"))
        except ValueError:
            continue
        if not window_start(as_of) < observed <= as_of:
            continue
        cities = {city for label in vocab.MARKET_LABEL.finditer(body) for city in metros(label[1])}
        if len(cities) != 1:
            continue
        labels = [label[1] for label in vocab.ROLE_LABEL.finditer(body)]
        marker = vocab.HIRING.search(body[:220])
        title = key(" ".join(labels)) if labels else key(body[marker.end():marker.end() + 120])
        reference = clean(str(update.get("post_url") or update.get("post_id") or ""))
        if not reference:
            continue
        for role, pattern in vocab.ROLE_PATTERNS.items():
            if pattern.search(title):
                postings[(role, next(iter(cities)))].add((str(observed), reference))
    return [{"role": role, "market": market, "sources": sorted(refs)[:12], "count": len(refs)}
            for (role, market), refs in sorted(postings.items())]


def normalize(row, as_of):
    identity = company_id(row["company_id"])
    name = clean(row["name"])
    if not name:
        raise ValueError(f"Missing company name for {identity}")
    linked_slug = clean(row.get("id")).casefold() or slug(row.get("url"))
    sources = fields(row, name)
    normalized = {field: " " + key(text) + " " for field, text in sources.items()}
    offerings = matches(normalized, vocab.OFFERING_ALIASES)
    capabilities = defaultdict(set)
    for role, phrases in vocab.TALENT_CAPABILITIES.items():
        for capability in phrases:
            if any(f" {capability} " in text for text in normalized.values()):
                # Normalize abbreviations into the same sparse key.
                capabilities[role].add("search engine optimization" if capability == "seo" else capability)
    for offering in offerings:
        if role := CAPABILITY_GROUPS.get(offering):
            capabilities[role].add(offering)
    countries = sorted({text.upper() for text in [row.get("country_code"), *(row.get("country_codes_array") or [])]
                        if isinstance(text, str) and re.fullmatch("[a-zA-Z]{2}", text)})
    cities = metros(row.get("headquarters"))
    for location in (row.get("locations") or [])[:100]:
        if isinstance(location, dict):
            location = location.get("city") or location.get("name")
        cities.update(metros(location))
    industry = key(row.get("industries"))
    industry = vocab.INDUSTRY_ALIASES.get(industry, industry)
    explicit_markets = set()
    for text in sources.values():
        for match in re.finditer(r"\b(?:serving clients in|customers in|markets served)\s*[:\-]?\s*([^.!?;]{3,80})", text, re.I):
            explicit_markets.update(metros(match[1]))
    return {
        "id": identity, "slug": linked_slug, "name": name, "domain": domain(row.get("website_simplified") or row.get("website")),
        "industry": industry, "industry_family": INDUSTRY_FAMILIES.get(industry, industry),
        "countries": countries, "metros": sorted(cities), "markets": sorted(explicit_markets),
        "offerings": offerings, "capabilities": {role: sorted(values) for role, values in sorted(capabilities.items())},
        "models": list(matches(normalized, vocab.BUSINESS_MODELS)),
        "customers": list(matches(normalized, vocab.CUSTOMER_SEGMENTS)),
        "terms": lexical_terms(sources), "posts": hiring_posts(row, as_of), "starts": [],
        "similar": link_slugs(row, "similar"), "affiliated": link_slugs(row, "affiliated"),
        "local": industry in vocab.LOCAL_INDUSTRIES or bool(vocab.LOCAL_TERMS & set(key(sources["about"]).split())),
    }


def normalized_start(row, as_of):
    source = row["source"]
    if source not in HISTORY_SOURCES or row.get("tenant"):
        raise ValueError("CG imports shared, authorized start evidence only")
    started = get_day(row["started_on"])
    observed = get_day(row["observed_on"])
    if observed < started:
        raise ValueError("Evidence observed before its start date")
    destination = company_id(row["destination"])
    feeder = company_id(row["previous_employer"]) if row.get("previous_employer") else ""
    if feeder == destination or not window_start(as_of) < started <= observed <= as_of:
        return None
    role, market = role_key(row["role"]), market_key(row["market"])
    if not role or not market:
        return None
    strength = {"confirmed_start": 3, "ats_hired": 2, "profile_reported_start": 1}[source]
    return company_id(row["event_id"]), destination, role, market, feeder, source, strength
