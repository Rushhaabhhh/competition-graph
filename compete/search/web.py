"""Read web comparison pages without an LLM.

"Best X", "X alternatives" and "X vs Y" pages share one structure across every industry:
a list of entries (headings, numbered or bulleted items), each a product or company name,
often linked to its site, followed by a short description. This module extracts those
entries generically. Names are leads; descriptions are third-party text (tier 3).
"""

import re
from urllib.parse import urlsplit

from ..core import text

# Sites that publish about companies rather than being one. Pages from them are sources,
# never candidates, and links to them are never a company's website.
NON_COMPANY_SITES = {
    "linkedin.com", "wikipedia.org", "crunchbase.com", "facebook.com", "twitter.com", "x.com", "instagram.com",
    "youtube.com", "glassdoor.com", "indeed.com", "bloomberg.com", "zoominfo.com", "g2.com", "capterra.com",
    "reddit.com", "quora.com", "medium.com", "tracxn.com", "pitchbook.com", "owler.com", "cbinsights.com",
    "dnb.com", "ambitionbox.com", "naukri.com", "justdial.com", "yelp.com", "trustpilot.com", "gartner.com",
    "getapp.com", "softwareadvice.com", "trustradius.com", "producthunt.com", "alternativeto.net", "slant.co",
    "sourceforge.net", "saasworthy.com", "pcmag.com", "techradar.com", "zapier.com", "forbes.com", "cnet.com",
    "tomsguide.com", "zdnet.com", "github.com", "apps.apple.com", "play.google.com", "google.com", "bing.com",
    "amazon.com/dp", "pinterest.com", "tiktok.com", "similarweb.com", "statista.com", "comparably.com",
}

_ENTRY = re.compile(r"^\s*(?:#{2,4}\s+|\d{1,2}\\?[.)]\s+|[-*•]\s+(?=\*\*|\[))(.*)$")
_BOLD_LINE = re.compile(r"^\s*\*\*([^*]{2,80})\*\*\s*$")
_LINK = re.compile(r"\[([^\]]{1,120})\]\((https?://[^)\s]+)\)")
_LEAD_NUMBER = re.compile(r"^(?:#?\d{1,2}\\?[.):]?\s+)")
_CUT = re.compile(r"\s+(?:[-–—|:]|\()\s*|:\s+")
_VS = re.compile(r"(.+?)\s+(?:vs\.?|versus)\s+(.+?)(?:\s*[:|\-–(?]|$)", re.IGNORECASE)
_COMPARISON = re.compile(r"\b(?:alternatives?|competitors?|vs\.?|versus|compared?|comparison|best|top \d+|rivals?|similar)\b", re.IGNORECASE)


def is_publisher(domain):
    return bool(domain) and any(domain == site or domain.endswith("." + site) for site in NON_COMPANY_SITES)


def names_entity(name, value):
    """Check for the full normalized name at word boundaries."""
    key = text.name_key(name)
    words = text.name_key(re.sub(r"[()]", " ", text.clean(value)))
    keys = {key, key.replace(" ", "")} if len(key) >= 5 else {key}
    return any(key and f" {key} " in f" {words} " for key in keys)


def homepage_names_entity(name, url, title):
    """Check a home page for its site brand, excluding incidental title mentions."""
    domain = text.root_domain(url)
    if not domain or is_publisher(domain) or urlsplit(url).path not in ("", "/"):
        return False
    key = text.name_key(name)
    if not key or not names_entity(name, title):
        return False
    if domain.split(".")[0].replace("-", "") == key.replace(" ", ""):
        return True
    brand_parts = re.split(r"\s+[–—-]\s+|\s*\|\s*|:\s+", title)
    return any(text.name_key(part) == key for part in brand_parts)


def _clean_name(raw):
    """'1. **[Photopea](url)** – free browser editor' -> 'Photopea'."""
    value = _LINK.sub(lambda m: m.group(1), raw)
    value = value.replace("**", "").replace("__", "").replace("`", "").replace("\\", "").strip()
    value = _LEAD_NUMBER.sub("", value)
    value = _CUT.split(value, maxsplit=1)[0]
    value = re.sub(r"\s+(?:review|pricing|overview|features)$", "", value, flags=re.IGNORECASE)
    return value.strip(" .*#:-–—")


def _proper(name):
    words = name.split()
    if not words or len(words) > 5 or len(name) > 50:
        return False
    if not any(ch.isupper() or ch.isdigit() for ch in name):
        return False  # "photo editing software" is a topic, not a name
    lower = sum(1 for w in words if w[:1].islower() and w.lower() not in {"for", "of", "and", "by", "the", "de", "&"})
    return lower <= max(0, len(words) // 3)


def entries(page, exclude=()):
    """Extract (name, website, description, position) entries from one page's markdown."""
    from .discovery import plausible_name

    body = page.get("text") or ""
    page_domain = text.root_domain(page.get("url"))
    excluded = {text.name_key(x) for x in exclude if x}
    lines = body.splitlines()
    found, position = [], 0
    for index, line in enumerate(lines[:1500]):
        match = _ENTRY.match(line) or _BOLD_LINE.match(line)
        if not match:
            continue
        raw = match.group(1)
        name = _clean_name(raw)
        if not name or not _proper(name) or not plausible_name(name):
            continue
        key = text.name_key(name)
        if not key or key in excluded or any(key == e or key.startswith(e + " ") for e in excluded):
            continue
        description, website = [], None
        for link_text, url in _LINK.findall(raw):
            domain = text.root_domain(url)
            if domain and domain != page_domain and not is_publisher(domain):
                website = url
                break
        for follow in lines[index + 1 : index + 8]:
            if _ENTRY.match(follow) or _BOLD_LINE.match(follow):
                break
            stripped = follow.strip()
            if not stripped:
                continue
            if website is None:
                for link_text, url in _LINK.findall(stripped):
                    domain = text.root_domain(url)
                    if domain and domain != page_domain and not is_publisher(domain) and text.name_key(link_text).split()[:1] == key.split()[:1]:
                        website = url
                        break
            description.append(_LINK.sub(lambda m: m.group(1), stripped).replace("**", ""))
            if sum(len(d) for d in description) > 500:
                break
        position += 1
        found.append({"name": name, "website": website, "description": text.clean(" ".join(description))[:500], "position": position})
    title = page.get("title") or ""
    vs = _VS.search(title)
    if vs:
        for part in (vs.group(1), vs.group(2)):
            name = _clean_name(part)
            if name and text.name_key(name) not in excluded and _proper(name) and plausible_name(name):
                found.append({"name": name, "website": None, "description": "", "position": 1})
    unique = {}
    for entry in found:
        unique.setdefault(text.name_key(entry["name"]), entry)
    return list(unique.values())


def is_comparison(page, subject_names):
    """Only pages about alternatives to / comparisons with the subject are read."""
    head = " ".join([page.get("title") or "", (page.get("text") or "")[:1500]])
    if not _COMPARISON.search(head):
        return False
    keys = [text.name_key(n) for n in subject_names if n]
    lowered = text.name_key(head)
    return any(k and k in lowered for k in keys)
