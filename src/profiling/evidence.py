"""Check the identity and provenance of company evidence before reuse."""

import re
from urllib.parse import urlsplit

import src.storage.db as db

_DIRECTORY_HOSTS = {
    "linkedin.com", "wikipedia.org", "crunchbase.com", "glassdoor.com", "g2.com",
    "capterra.com", "indeed.com", "reddit.com", "medium.com",
}
_NAME_SUFFIX = re.compile(r"\b(?:inc|incorporated|corporation|corp|llc|ltd|limited|plc)\b", re.I)


def host(value):
    """Normalize an ordinary hostname or HTTP URL without credentials."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = urlsplit(value if "://" in value else "//" + value)
        domain = (parsed.hostname or "").removeprefix("www.").rstrip(".").lower()
        if parsed.scheme not in ("", "https", "http") or parsed.username or parsed.password:
            return None
        if parsed.port not in (None, 80, 443):
            return None
        return domain if re.fullmatch(r"(?:[a-z0-9-]+\.)+[a-z][a-z0-9-]+", domain) else None
    except ValueError:
        return None


def same_site(left, right):
    """Check exact or subdomain membership."""
    return bool(left and right and (left == right or left.endswith("." + right) or right.endswith("." + left)))


def brand_key(value):
    """Normalize a company brand for comparison with a title or domain."""
    return db.canonical(_NAME_SUFFIX.sub("", value)).removeprefix("name:")


def official_hits(name, hits, website=None):
    """Keep first-party pages. An unknown domain needs both a brand and title match."""
    official = host(website)
    brand = brand_key(name)
    verified = []
    for item in hits:
        domain = host(item.get("url"))
        if not domain or any(same_site(domain, blocked) for blocked in _DIRECTORY_HOSTS):
            continue
        if official:
            accepted = same_site(domain, official)
        else:
            labels = domain.split(".")
            stem = labels[-3] if len(labels) >= 3 and labels[-2] in {"co", "com", "org", "net"} and len(labels[-1]) == 2 else labels[-2]
            title = brand_key(item.get("title") or "")
            accepted = len(brand) >= 3 and brand == stem.replace("-", "") and brand in title[:120]
        if accepted:
            verified.append(item)
    return verified


def trusted_business(profile):
    """Determine whether a profile can supply evidence for business ranking."""
    if profile.get("provider") in ("offline", "profile_catalog"):
        return True
    proof = profile.get("evidence")
    if not isinstance(proof, dict) or not isinstance(proof.get("official_urls"), list):
        return False
    website = host(profile.get("website"))
    return bool(website and any(same_site(website, host(url)) for url in proof["official_urls"]))
