"""Load raw company data into the store.

Sources are data, never rules: a Ziplabs/LinkedIn-style export (JSON, JSONL or CSV), any
generic company CSV, and the researched catalog in data/reference/catalog (its offering names, quotes and
URLs only - the hand-assigned workflow/category labels are deliberately ignored).
"""

import csv
import json
import re
from pathlib import Path

from ..core import text
from ..config import CATALOG, RAW, ROOT


def _rows(path):
    path = Path(path)
    if path.suffix.lower() == ".csv":
        with path.open(encoding="utf-8", newline="") as handle:
            yield from csv.DictReader(handle)
    elif path.suffix.lower() in (".jsonl", ".ndjson"):
        with path.open(encoding="utf-8") as handle:
            for line in handle:
                if line.strip():
                    yield json.loads(line)
    else:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data = data.get("companies") or data.get("data") or list(data.values())
        yield from data


def _maybe_json(value):
    if isinstance(value, str) and value[:1] in "[{":
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value


def _labels(value):
    """Flatten LinkedIn-style objects/lists (industries, similar) into label strings."""
    value = _maybe_json(value)
    if not value:
        return []
    if isinstance(value, str):
        return text.split_list(value)
    if isinstance(value, dict):
        for key in ("name", "title", "label", "value", "industry"):
            if isinstance(value.get(key), str):
                return [value[key]]
        return [v for item in value.values() for v in _labels(item)]
    if isinstance(value, list):
        return [v for item in value for v in _labels(item)]
    return []


def _similar(value):
    """Return [{'name', 'url', 'slug'}] from the LinkedIn 'similar' field."""
    value = _maybe_json(value)
    if isinstance(value, dict):
        value = value.get("companies") or value.get("items") or list(value.values())
    result = []
    for item in value or []:
        if isinstance(item, str):
            result.append({"name": item, "url": None, "slug": None})
        elif isinstance(item, dict):
            url = item.get("url") or item.get("link") or item.get("links")
            if isinstance(url, list):
                url = url[0] if url else None
            slug = None
            if isinstance(url, str) and "/company/" in url:
                slug = url.rstrip("/").split("/company/")[-1].split("/")[0]
            name = item.get("name") or item.get("title") or slug
            if name:
                result.append({"name": text.clean(name), "url": url, "slug": slug})
    return result


def _locations(row):
    values = []
    for key in ("formatted_locations", "headquarters", "locations"):
        value = _maybe_json(row.get(key))
        if isinstance(value, list):
            values.extend(text.clean(v) if isinstance(v, str) else text.clean(" ".join(str(x) for x in v.values() if x)) if isinstance(v, dict) else "" for v in value)
        elif isinstance(value, dict):
            values.append(text.clean(" ".join(str(v) for v in value.values() if isinstance(v, (str, int)))))
        elif isinstance(value, str):
            values.append(text.clean(value))
    return [v for v in dict.fromkeys(values) if v][:20]


def _int(value):
    try:
        return int(float(str(value).replace(",", "")))
    except (TypeError, ValueError):
        return None


def _size(value):
    """'51-200 employees' -> geometric middle, used when no headcount exists."""
    numbers = [_int(n) for n in __import__("re").findall(r"\d[\d,]*", str(value or ""))]
    numbers = [n for n in numbers if n]
    if not numbers:
        return None
    return int((numbers[0] * numbers[-1]) ** 0.5) if len(numbers) > 1 else numbers[0]


def normalize_linkedin(row, source="ziplabs"):
    """Map one Ziplabs/LinkedIn company row onto the store schema."""
    slug = row.get("id") or row.get("slug")
    numeric = row.get("company_id")
    name = text.clean(row.get("name"))
    if not name:
        return None
    website = row.get("website") or row.get("website_simplified")
    domain = text.root_domain(website)
    description = text.clean(row.get("description"))
    if text.name_key(description) == text.name_key(name):
        description = ""  # head rows repeat the name; it is not a description
    about = text.clean(row.get("unformatted_about") or row.get("about"))
    country = row.get("country_code") or (_maybe_json(row.get("country_codes_array")) or [None])[0]
    fields = {
        "description": description,
        "about": about,
        "slogan": text.clean(row.get("slogan")),
        "specialties": text.split_list(row.get("specialties")),
        "organization_type": text.clean(row.get("organization_type")),
        "website": website,
        "founded": _int(row.get("founded")),
        "linkedin": row.get("url"),
        "stock": bool(_maybe_json(row.get("stock_info"))),
        "affiliated": [a["name"] for a in _similar(row.get("affiliated"))],
    }
    company_id = f"li:{slug}" if slug else f"li:{numeric}" if numeric else f"name:{text.name_key(name)}"
    return {
        "id": company_id,
        "name": name,
        "domain": domain,
        "country": (country or "").upper() or None,
        "employees": _int(row.get("employees_in_linkedin")) or _size(row.get("company_size")),
        "followers": _int(row.get("followers")),
        "industries": list(dict.fromkeys(_labels(row.get("industries")) or _labels(row.get("industry")))),
        "fields": fields,
        "similar": _similar(row.get("similar")),
        "locations": _locations(row),
        "source": source,
        "status": "indexed",
        "selectable": 0 if fields["organization_type"].lower() == "self-employed" else 1,
    }


def normalize_generic(row, source="csv"):
    """Generic company CSV: name, website/domain, description, industry, country, employees."""
    lower = {str(k).strip().lower(): v for k, v in row.items()}
    if "about" in lower or "specialties" in lower or "company_id" in lower:
        return normalize_linkedin(lower, source)
    name = text.clean(lower.get("name") or lower.get("company") or lower.get("company_name"))
    if not name:
        return None
    website = lower.get("website") or lower.get("domain") or lower.get("url")
    return {
        "id": f"{source}:{text.name_key(name)}",
        "name": name,
        "domain": text.root_domain(website),
        "country": (lower.get("country") or lower.get("country_code") or "").upper() or None,
        "employees": _int(lower.get("employees")) or _size(lower.get("company_size")),
        "industries": text.split_list(lower.get("industry") or lower.get("industries")),
        "fields": {"description": text.clean(lower.get("description")), "website": website, "specialties": text.split_list(lower.get("specialties"))},
        "source": source,
        "status": "indexed",
        "selectable": 1,
    }


def load_file(store, path, source=None):
    """Ingest a raw file. Rows that look like LinkedIn exports use the rich mapping."""
    count = 0
    source = source or Path(path).stem
    for row in _rows(path):
        if not isinstance(row, dict):
            continue
        item = normalize_linkedin(row, source) if ("about" in row or "specialties" in row or "employees_in_linkedin" in row) else normalize_generic(row, source)
        if item:
            store.upsert_company(item)
            count += 1
    store.commit()
    return count


def load_seed(store, catalog=CATALOG):
    """Import the researched catalog (data/reference/catalog) as plain data: names, URLs, verbatim excerpts."""
    catalog = Path(catalog)
    seen = 0
    companies = {}

    def add(name, domain, offerings):
        key = text.name_key(name)
        item = companies.setdefault(key, {"name": name, "domain": text.root_domain(domain), "offerings": []})
        item["offerings"].extend(offerings)

    imported = catalog / "imported-offerings.json"
    if imported.exists():
        for company in json.loads(imported.read_text(encoding="utf-8"))["companies"]:
            add(company["name"], company.get("domain"), company.get("offerings", []))
    parents = {}
    research = catalog / "research.json"
    if research.exists():
        for company in json.loads(research.read_text(encoding="utf-8"))["companies"]:
            add(company["name"], company.get("domain"), company.get("offerings", []))
            if (company.get("ownership") or {}).get("parent"):
                parents[text.name_key(company["name"])] = company["ownership"]["parent"]
    brands = catalog / "brands.tsv"
    if brands.exists():
        with brands.open(encoding="utf-8", newline="") as handle:
            for row in csv.DictReader(handle, delimiter="\t"):
                parents[text.name_key(row["brand"])] = row["parent"]
    offerings_tsv = catalog / "offerings.tsv"
    if offerings_tsv.exists():
        with offerings_tsv.open(encoding="utf-8", newline="") as handle:
            for row in csv.DictReader(handle, delimiter="\t"):
                add(row["company"], row["domain"], [{"product": row["product"], "quote": row["excerpt"], "source_url": row["url"]}])
    for key, item in companies.items():
        company_id = f"seed:{key}"
        item.setdefault("parent", parents.get(key))
        existing = store.by_alias("domain:" + item["domain"]) if item["domain"] else []
        target = existing[0] if existing else company_id
        if not existing:
            store.upsert_company({"id": company_id, "name": item["name"], "domain": item["domain"], "source": "seed", "status": "indexed", "selectable": 1,
                                  "fields": {"parent": item.get("parent")} if item.get("parent") else {}})
        for offering in item["offerings"]:
            product = text.clean(offering.get("product"))
            quote = text.clean(offering.get("quote"))
            if not product and not quote:
                continue
            store.add_offering(target, {
                "name": product[:160],
                "description": quote if quote != product else "",
                "quote": quote or product,
                "source_url": offering.get("source_url"),
                "source_tier": 1,
                "method": "seed",
            })
        seen += 1
    # Comparison pages collected earlier are cached web nominations, not verdicts.
    discovery = catalog / "discovery.json"
    if discovery.exists():
        for row in json.loads(discovery.read_text(encoding="utf-8")):
            for target in row["targets"]:
                key = text.name_key(target)
                nominations = store.get("nominations", key) or []
                nominations.append({"url": row["url"], "scope": row.get("scope"), "names": row["companies"], "observed": row.get("collected_on")})
                store.put("nominations", key, nominations)
    store.commit()
    return seen


# ---------------------------------------------------------------- reference data folder
_VERSION_PREFIX = re.compile(r"^\d+(?:\.\d+)*-[\w-]+/")


def _label(tag):
    """Turn a dataset tag such as 'raster-photo-editing' into a readable bucket label."""
    if not tag:
        return None
    value = _VERSION_PREFIX.sub("", str(tag)).replace("_", " ").replace("-", " ").strip()
    return value or None


def _existing(store, name, domain):
    if domain:
        found = store.by_alias("domain:" + domain)
        if found:
            return found[0]
    found = store.by_alias(text.name_key(name))
    return found[0] if found else None


def _company(store, name, website, source, **extra):
    domain = text.root_domain(website)
    company_id = _existing(store, name, domain) or f"{source}:{text.name_key(name)}"
    store.upsert_company({"id": company_id, "name": name, "domain": domain, "source": source, "status": "indexed", "selectable": 1, **extra})
    return company_id


def _nominate(store, target, url, names, scope):
    key = text.name_key(target)
    pages = store.get("nominations", key) or []
    if any(page["url"] == url and page["names"] == names for page in pages):
        return
    pages.append({"url": url, "scope": scope, "names": names, "observed": None})
    store.put("nominations", key, pages)


def load_reference(store, folder):
    """Load a reference folder: directory list, offering records, reviewed profiles.

    Every field is used generically: titles and quotes become offering text, industry and
    tags become bucket labels, corporate parents become ownership links, and disclosed
    competitors become cited nominations. Nothing is keyed to a specific company.
    """
    folder = Path(folder)
    counts = {}
    directory = folder / "companies.json"
    if directory.exists():
        rows = json.loads(directory.read_text(encoding="utf-8"))
        for row in rows:
            _company(store, text.clean(row["name"]), None, "directory", selectable=1)
        counts["directory"] = len(rows)

    offerings_file = folder / "verified_offerings.json"
    if offerings_file.exists():
        counts["offerings"] = load_offering_records(store, offerings_file)

    profiles_file = folder / "reviewed_company_profiles.json"
    if profiles_file.exists():
        rows = json.loads(profiles_file.read_text(encoding="utf-8"))
        for row in rows:
            for profile in [row, *(row.get("additional_profiles") or [])]:
                company_id = _company(
                    store, text.clean(row["name"]), row.get("website"), "reference",
                    industries=[l for l in (profile.get("industry"), _label(profile.get("tag"))) if l],
                )
                store.add_offering(company_id, {
                    "name": text.clean(profile.get("offering"))[:160],
                    "description": text.clean("; ".join(filter(None, [profile.get("offering"), *(profile.get("use_cases") or [])]))),
                    "buyer": text.clean("; ".join(filter(None, [profile.get("customer_type"), *(profile.get("buyer_segments") or [])]))),
                    "quote": text.clean(profile.get("offering")),
                    "source_url": profile.get("evidence_url"),
                    "source_tier": 2,
                    "method": "seed",
                })
        counts["profiles"] = len(rows)
    store.commit()
    return counts


def load_offering_records(store, path, source="reference"):
    """Offering records: [{name, website, corporate_parent?, offerings: [...], disclosed_competitors?}].

    The same shape is used by the reference catalog and Data-Spine's first-party evidence
    pack. Category tags become bucket labels; nothing else about them is interpreted."""
    rows = json.loads(Path(path).read_text(encoding="utf-8"))
    for row in rows:
        name = text.clean(row["name"])
        labels = [o.get("industry") for o in row.get("offerings", [])] + [_label(o.get("name")) for o in row.get("offerings", [])]
        fields = {"website": row.get("website"), "parent": row.get("corporate_parent")}
        company_id = _company(
            store, name, row.get("website"), source,
            industries=[l for l in dict.fromkeys(labels) if l],
            fields={k: v for k, v in fields.items() if v},
            group_id=("group:" + text.name_key(row["corporate_group_id"])) if row.get("corporate_group_id") else None,
        )
        for alias in row.get("website_aliases") or []:
            store.add_alias("domain:" + (text.root_domain(alias) or alias), company_id, "domain")
        for item in row.get("offerings", []):
            buyers = [item.get("customer_type")] + list(item.get("buyer_segments") or [])
            uses = list(item.get("use_cases") or []) + list(item.get("workloads") or [])
            store.add_offering(company_id, {
                "name": text.clean(item.get("product_name") or item.get("title") or _label(item.get("name")))[:160],
                "description": text.clean("; ".join(filter(None, [item.get("title"), *uses]))),
                "buyer": text.clean("; ".join(b for b in buyers if b)),
                "outcome": text.clean(item.get("buyer_outcome")),
                "delivery": text.clean(item.get("delivery_mode")),
                "quote": text.clean(item.get("quote")),
                "source_url": item.get("source_url"),
                "source_tier": 1,
                "method": "seed",
            })
        for field, scope in (("disclosed_competitors", "competitor disclosure"), ("product_alternative_leads", "named alternative")):
            for lead in row.get(field) or []:
                _nominate(store, name, lead.get("source_url"), [lead["name"]], scope)
    store.commit()
    return len(rows)


def raw_files(root=ROOT):
    """Raw company exports picked up by `build`: data/raw/* and Data-Spine's sample path."""
    root = Path(root)
    found = sorted(p for p in RAW.glob("*") if p.suffix.lower() in (".json", ".jsonl", ".ndjson", ".csv"))
    spine_sample = root / "Demo-Standalone" / "data" / "companies_IN_sample_1000.jsonl"
    if spine_sample.exists():
        found.append(spine_sample)
    return found
