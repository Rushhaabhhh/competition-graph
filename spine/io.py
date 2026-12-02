"""Read source snapshots and normalize public company identifiers."""

from __future__ import annotations

import bz2
import gzip
import hashlib
import json
import re
from datetime import date, datetime
from html import unescape
from pathlib import Path
from urllib.parse import urlsplit

import tldextract

_SUFFIX = tldextract.TLDExtract(suffix_list_urls=(), cache_dir=None, include_psl_private_domains=True)


def text(value):
    """Normalize text for quote comparisons."""
    return " ".join(unescape(value).split()) if isinstance(value, str) else ""


def name_key(value):
    """Ignore punctuation and legal suffixes in explicit identity comparisons."""
    value = re.sub(r"\b(?:incorporated|corporation|corp|inc|limited|ltd|llc|plc|pvt|private)\b",
                   " ", text(value).casefold())
    return "".join(ch for ch in value if ch.isalnum())


def host(url):
    """Return a normalized public-looking domain, excluding credentials and special ports."""
    if not isinstance(url, str) or not url.strip():
        return None
    url = url.strip()
    try:
        parsed = urlsplit(url if "://" in url else "//" + url)
        domain = (parsed.hostname or "").rstrip(".").encode("idna").decode().lower().removeprefix("www.")
        if (parsed.scheme not in ("", "https", "http") or parsed.username or parsed.password
                or parsed.port not in (None, 80, 443)):
            return None
    except (ValueError, UnicodeError):
        return None
    suffix = _SUFFIX(domain)
    if suffix.top_domain_under_public_suffix and re.fullmatch(r"[a-z0-9.-]+", domain):
        return domain
    return None


def root_domain(domain):
    """Use the packaged public suffix list without external requests."""
    return _SUFFIX(domain).top_domain_under_public_suffix if domain else None


def first_party(domain, url):
    """Require the declared company host or a subdomain it controls."""
    site = host(url)
    return bool(domain and site and (site == domain or site.endswith("." + domain)))


def linkedin_slug(value):
    """Normalize a LinkedIn slug or public company URL."""
    if not isinstance(value, str):
        return None
    slug = value.strip().casefold().strip("/")
    if "/" in slug:
        parsed = urlsplit(value if "://" in value else "https://" + value)
        if not first_party("linkedin.com", parsed.geturl()):
            return None
        match = re.fullmatch(r"/company/([a-z0-9-]+)(?:/(?:about|people|jobs))?/?", parsed.path)
        slug = match[1] if match else ""
    return slug if re.fullmatch(r"[a-z0-9][a-z0-9-]*", slug) else None


def day(value):
    """Accept an ISO date or an archive timestamp."""
    if isinstance(value, (date, datetime)):
        return value.isoformat()[:10]
    try:
        return date.fromisoformat(str(value)[:10]).isoformat()
    except ValueError:
        try:
            return datetime.strptime(str(value), "%Y%m%d%H%M%S").date().isoformat()
        except ValueError:
            return None


def open_text(path):
    """Open a plain, gzip, or bzip2 UTF-8 snapshot."""
    opener = {".gz": gzip.open, ".bz2": bz2.open}.get(Path(path).suffix, open)
    return opener(path, "rt", encoding="utf-8")


def records(path):
    """Stream NDJSON, including line-formatted dump arrays, or load a compact JSON array."""
    if Path(path).suffix == ".parquet":
        from contextlib import closing

        import duckdb

        with closing(duckdb.connect()) as connection:
            cursor = connection.execute("SELECT * FROM read_parquet(?)", [str(path)])
            fields = [item[0] for item in cursor.description]
            while batch := cursor.fetchmany(5000):
                yield from (dict(zip(fields, row, strict=True)) for row in batch)
        return
    with open_text(path) as handle:
        first = next((line.strip() for line in handle if line.strip()), "")
        if first == "[":
            second = next((line.strip() for line in handle if line.strip()), "")
            # Wikidata's dump uses one object per line. Local pretty-printed arrays do not.
            try:
                initial = json.loads(second.rstrip(","))
            except json.JSONDecodeError:
                with open_text(path) as array:
                    yield from json.load(array)
                return
            if isinstance(initial, dict):
                yield initial
            for line in handle:
                line = line.strip().rstrip(",")
                if line and line != "]":
                    yield json.loads(line)
        elif first.startswith("["):
            yield from json.loads(first + handle.read())
        elif first:
            yield json.loads(first)
            for line in handle:
                if line.strip():
                    yield json.loads(line)


def jsonl(path, rows):
    """Write a stable NDJSON projection."""
    with Path(path).open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


def snapshot_id(path):
    """Hash a file incrementally so large sources stay disk-backed."""
    with Path(path).open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def values(value):
    """Extract human labels from the raw feed's heterogeneous scalar/list/object values."""
    if isinstance(value, str):
        return [text(value)] if text(value) else []
    if isinstance(value, dict):
        return [label for field in ("name", "label", "title", "country_code", "industry")
                for label in values(value.get(field))]
    if isinstance(value, list):
        return list(dict.fromkeys(label for item in value for label in values(item)))
    return []


def similar_leads(value):
    """Keep only company identity hints from the source's similar-company entries."""
    if isinstance(value, dict):
        value = value.get("companies") or [value]
    if not isinstance(value, list):
        return []
    result = []
    for row in value[:40]:
        if not isinstance(row, dict):
            continue
        url = row.get("url") or row.get("Links") or row.get("link")
        name = text(row.get("name") or row.get("title"))
        slug = linkedin_slug(url) if isinstance(url, str) and url.startswith(("https://", "http://")) else None
        if slug or name:
            result.append({"name": name, "slug": slug, "source_url": url if slug else None})
    return result


def normalize(row, namespace, source_version, *, directory_id=None):
    """Project raw identity and useful context, including genuine LinkedIn zero counts."""
    name = text(row.get("name"))
    if not name:
        return None
    number = str(row.get("company_id", ""))
    number = str(int(number)) if number.isdigit() and int(number) > 0 else None
    slug = linkedin_slug(row.get("url")) or linkedin_slug(row.get("id"))
    if directory_id is not None:
        key = f"directory:{directory_id}"
    elif number or slug:
        key = f"linkedin:{number or slug}"
    else:
        key = f"{namespace}:{hashlib.sha256(json.dumps(row, sort_keys=True).encode()).hexdigest()[:24]}"
    domain = host(row.get("website")) or host(row.get("website_simplified"))
    if domain and first_party("linkedin.com", domain):
        domain = None
    description = text(row.get("description"))
    if name_key(re.sub(r"\s*\|.*", "", description)) == name_key(name):
        description = text(description.partition("|")[2])
        if re.fullmatch(r"[\d,.]+\s+followers?(?: on LinkedIn)?[.!]?", description, re.I):
            description = ""
    about = text(row.get("about"))
    if name_key(about) == name_key(name):
        about = ""
    countries = values(row.get("country_codes_array") or row.get("country_codes") or row.get("country_code"))
    return {
        "company_id": key, "directory_id": directory_id, "name": name, "name_key": name_key(name),
        "linkedin_id": number, "linkedin_slug": slug, "declared_domain": domain,
        "declared_root": root_domain(domain),
        "description": description or None, "about": about or None,
        "slogan": text(row.get("slogan")) or None,
        "specialties": values(row.get("specialties")), "industries": values(row.get("industries")),
        "similar_leads": similar_leads(row.get("similar")),
        "countries": sorted({c.upper() for c in countries if re.fullmatch("[a-zA-Z]{2}", c)}),
        "employees_linkedin": row.get("employees_in_linkedin", row.get("employees_linkedin")),
        "source": namespace, "version": source_version, "observed_on": day(row.get("observed_on")),
    }
