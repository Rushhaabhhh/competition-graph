"""Build an atomic DuckDB snapshot plus partitioned Parquet evidence."""

from __future__ import annotations

import hashlib
import json
import os
import re
from urllib.parse import urlsplit
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

import duckdb

from . import extract, io

MODULE = Path(__file__).parent
DEFAULT_RULES = MODULE.parent / "config" / "workflows.json"
TABLES = {"seed", "identity_signal", "offering", "page_observation", "discovery_hint"}
IDENTITY_EXTRAS = {"registry_id", "group_id", "legal_status"}
CITIES = {"cab-booking", "bike-taxi-booking", "auto-rickshaw-booking", "ride-hailing",
          "mobility_cab_aggregator", "mobility_bike_taxi", "mobility_auto_rickshaw"}
COUNTRY_MARKETS = {"us-personal-checking", "in-personal-savings", "us-fresh-grocery-retail",
                   "in-domestic-business-parcel"}
BROAD = {"analytics", "cloud-security", "collaboration", "content-management", "creative-suite",
         "data-platform", "database", "design-tools", "devops", "financial-software", "identity",
         "network-security", "productivity"}


def rows(connection, sql, params=None):
    """Return JSON-friendly dictionaries for small reports and bounded user queries."""
    cursor = connection.execute(sql, params or [])
    names = [entry[0] for entry in cursor.description]
    return [dict(zip(names, item, strict=True)) for item in cursor.fetchall()]


def _load(connection, stage, table, collection):
    if table not in TABLES:
        raise ValueError(f"unknown staging table {table}")
    path = stage / f"{table}.ndjson"
    io.jsonl(path, collection)
    _import(connection, table, path)
    path.unlink()


def _import(connection, table, path):
    if path.stat().st_size:
        columns = [item[:2] for item in connection.execute(f"DESCRIBE {table}").fetchall()]
        typed = "{" + ", ".join(f"'{name}':'{kind}'" for name, kind in columns) + "}"
        connection.execute(f"INSERT INTO {table} SELECT * FROM read_json(?, format='newline_delimited', columns={typed})",
                           [str(path)])


def _seed_inputs(inputs, versions):
    for raw in inputs.get("raw", []):
        for row in io.records(raw):
            record = io.normalize(row, "raw", versions[raw])
            if record:
                yield record

    details = {row["id"]: row for path in inputs.get("details", []) for row in io.records(path)}
    for path in inputs.get("directory", []):
        for entry in io.records(path):
            row = details.get(entry["id"], {})
            if row and io.name_key(entry["name"]) != io.name_key(row.get("name")):
                raise ValueError(f"Directory identity conflict on ID {entry['id']}")
            if row.get("identity_review"):
                row = {**row, "website": None}
            source_version = versions[path]
            if row:
                source_version = hashlib.sha256("".join([versions[path], *(versions[p] for p in inputs["details"])]).encode()).hexdigest()
            yield io.normalize({**row, **entry}, "directory", source_version, directory_id=entry["id"])

    for path in inputs.get("reviewed", []):
        for entry in io.records(path):
            if entry.get("directory_id") is None:
                record = io.normalize(entry, "reviewed", versions[path])
                if record and record["declared_domain"]:
                    record["company_id"] = f"reviewed:{record['declared_domain']}:{record['name_key']}"
                    yield record


def _claim(source, version, row):
    domain = io.host(row.get("domain"))
    record = {field: row.get(field) for field in IDENTITY_EXTRAS}
    if record["legal_status"] not in ("active", "inactive", "dissolved"):
        record["legal_status"] = None
    return {
        **record, "company_id": row.get("company_id"), "domain": domain, "registered_domain": io.root_domain(domain),
        "linkedin_id": str(row["linkedin_id"]) if row.get("linkedin_id") else None,
        "linkedin_slug": io.linkedin_slug(row.get("linkedin_slug")), "name_key": io.name_key(row.get("name")),
        "status": "evidence" if row.get("status") == "evidence" and io.host(row.get("source_url")) else "inferred",
        "source": source, "version": version, "source_url": row.get("source_url"),
        "quote": io.text(row.get("quote")) or None, "observed_on": io.day(row.get("observed_on")),
    }


def _wikidata(path, wanted_ids, wanted_slugs):
    def property_values(item, prop):
        return [value for statement in item.get("claims", {}).get(prop, [])
                if statement.get("rank") != "deprecated"
                and (value := statement.get("mainsnak", {}).get("datavalue", {}).get("value"))]

    for item in io.records(path):
        slugs = sorted({slug for value in property_values(item, "P4264")
                        if (slug := io.linkedin_slug(value)) in wanted_slugs})
        numbers = sorted({str(value) for value in property_values(item, "P14756") if str(value) in wanted_ids})
        websites = property_values(item, "P856")
        if not (numbers or slugs) or not websites:
            continue
        qid = item["id"]
        parents = {value.get("id") for value in property_values(item, "P749") if isinstance(value, dict)}
        for site in sorted(set(filter(io.host, websites))):
            for key in numbers or slugs:
                yield {"linkedin_id" if numbers else "linkedin_slug": key,
                       "domain": site, "registry_id": qid, "status": "evidence", "quote": site,
                       "source_url": f"https://www.wikidata.org/wiki/{qid}",
                       "group_id": "wikidata:" + next(iter(parents)) if len(parents) == 1 and None not in parents else None}


def _page_rows(inputs):
    for path in inputs.get("pages", []):
        for page in io.records(path):
            html, url = page.get("html"), page.get("url")
            observed = io.day(page.get("observed_on"))
            if (isinstance(html, str) and io.host(url) and observed and page.get("http_status", 200) == 200
                    and len(html) <= 4 * 1024 * 1024):
                yield path, page, html, url, observed


def _resolve_reviewed(entry, connection):
    if entry.get("directory_id") is not None:
        candidate = connection.execute("SELECT company_id,name_key FROM seed WHERE directory_id=? ORDER BY version LIMIT 1",
                                       [entry["directory_id"]]).fetchone()
        return candidate[0] if candidate and candidate[1] == io.name_key(entry["name"]) else None
    domain = io.host(entry.get("website"))
    if not domain:
        return None
    return f"reviewed:{domain}:{io.name_key(entry['name'])}"


def _identity_signals(inputs, versions, connection, as_of):
    for path in inputs.get("identity", []):
        for row in io.records(path):
            yield _claim(row.get("source") or "bulk_identity", row.get("version") or versions[path], row)
    if inputs.get("wikidata"):
        slugs = {x[0] for x in connection.execute("SELECT DISTINCT linkedin_slug FROM seed WHERE linkedin_slug IS NOT NULL").fetchall()}
        ids = {x[0] for x in connection.execute("SELECT DISTINCT linkedin_id FROM seed WHERE linkedin_id IS NOT NULL").fetchall()}
        for path in inputs["wikidata"]:
            for row in _wikidata(path, ids, slugs):
                yield _claim("wikidata", versions[path], row)
    for path in inputs.get("reviewed", []):
        for entry in io.records(path):
            key = _resolve_reviewed(entry, connection)
            site = io.host(entry.get("website"))
            trusted = [offer for offer in entry.get("offerings", [])
                       if io.first_party(site, offer.get("source_url")) and io.text(offer.get("quote"))]
            if key and site and trusted:
                group = entry.get("corporate_group_id")
                group_url = entry.get("corporate_group_source_url")
                yield _claim("reviewed_catalog", versions[path], {
                    "company_id": key, "domain": site, "status": "evidence",
                    "group_id": "reviewed:" + group if group else None,
                    "source_url": group_url or trusted[0]["source_url"], "quote": entry["name"],
                })
    for path, page, html, url, observed in _page_rows(inputs):
        if observed > as_of or not re.fullmatch(r"https?://[^/]+/?", url, re.I) or "sameAs" not in html:
            continue
        for claim in extract.structured_identity(extract.Page(html), url, version=page.get("version") or versions[path],
                                                observed_on=observed):
            yield _claim(claim["source"], claim["version"], claim)


def _discovery_hints(inputs, connection):
    for path in inputs.get("reviewed", []):
        for entry in io.records(path):
            company_id = _resolve_reviewed(entry, connection)
            if not company_id:
                continue
            for label in ("disclosed_competitors", "product_alternative_leads"):
                for lead in entry.get(label, []):
                    if io.text(lead.get("name")) and io.host(lead.get("source_url")):
                        yield {"company_id": company_id, "name": lead["name"], "source": label,
                               "source_url": lead["source_url"], "workflows": lead.get("workflows") or []}


def _base_offering(key, url, source_version, *, source, observed_on=None, **extra):
    return {
        "company_id": key, "source_url": url, "source": source, "version": source_version,
        "observed_on": observed_on, **extra,
    }


def _catalog_offerings(inputs, versions, connection, rules):
    for path in inputs.get("reviewed", []):
        for entry in io.records(path):
            key = _resolve_reviewed(entry, connection)
            domain = io.host(entry.get("website"))
            if not key or not domain:
                continue
            for item in entry.get("offerings", []):
                url = item.get("source_url")
                if not io.first_party(domain, url) or not io.text(item.get("quote")):
                    continue
                tag = item.get("name", "")
                workflow = item.get("workflow") or tag
                role = item.get("offering_role")
                valid = tag and tag not in BROAD and not tag.endswith(("unspecified", "unknown"))
                valid = valid and bool(item.get("product_name")) and bool(io.name_key(item.get("product_owner")))
                valid = valid and io.name_key(item.get("product_owner")) == io.name_key(entry["name"])
                market_url = item.get("market_source_url")
                market_supported = io.first_party(domain, market_url)
                detail_url = item.get("workload_source_url") or url
                rule = rules.get(workflow, {})
                scope = item.get("market_scope") or rule.get("market_scope")
                if tag.rsplit("/", 1)[-1] in CITIES:
                    scope = "city"
                elif tag in COUNTRY_MARKETS and not scope:
                    scope = "country"
                yield _base_offering(key, url, versions[path], source="reviewed_catalog",
                    observed_on=io.day(item.get("observed_date")), expires_on=io.day(item.get("evidence_expires_on")),
                    quote=io.text(item.get("quote")), workflow=workflow,
                    product=item.get("product_name"), offering_role=role,
                    buyer=item.get("customer_type") if item.get("customer_type") in {"B2B", "B2C", "B2B2C"} else None,
                    buyer_segments=io.values(item.get("buyer_segments")) if io.first_party(domain, detail_url) else [],
                    countries=io.values(item.get("markets")) if market_supported else [],
                    cities=io.values(item.get("cities")) if market_supported else [],
                    market_scope=scope,
                    market_source_url=market_url if market_supported else None,
                    market_quote=io.text(item.get("market_quote")) or None,
                    market_observed_on=io.day(item.get("market_observed_on") or item.get("observed_date")) if market_supported else None,
                    buyer_source_url=detail_url if io.first_party(domain, detail_url) else None,
                    category_level=tag in {"cloud-iaas", "cloud-paas"} or item.get("comparison_granularity")=="category",
                    entity_role=item.get("entity_role"), delivery_mode=item.get("delivery_mode"),
                    workloads=io.values(item.get("workloads")) if io.first_party(domain, detail_url) else [],
                    action=rule.get("action"), object=rule.get("object"), output=rule.get("output"),
                    active_status="conflicting" if item.get("evidence_conflict") else item.get("active_status"),
                    status="evidence" if valid and role in {"primary", "secondary"} else "lead")


def _archive_rows(inputs, versions, connection, rules, rule_version, as_of):
    companies = {}
    for row in rows(connection, """SELECT i.company_id,i.domain,c.name_key FROM identity i JOIN company c USING(company_id)
                                 WHERE i.domain IN (SELECT domain FROM identity GROUP BY domain HAVING count(*)=1)"""):
        companies[row["domain"]] = row
    for path, page, html, url, observed in _page_rows(inputs):
        if observed > as_of:
            continue
        domain = io.host(url)
        company = companies.get(domain)
        while not company and "." in domain:
            domain = domain.split(".", 1)[1]
            company = companies.get(domain)
        if not company:
            continue
        digest = hashlib.sha256(html.encode()).hexdigest()
        cache_key = hashlib.sha256(json.dumps([digest, urlsplit(url).path, company["domain"],
                                                company["name_key"], rule_version]).encode()).hexdigest()
        cached = connection.execute("SELECT payload FROM page_cache WHERE cache_key=?", [cache_key]).fetchone()
        if cached:
            claims = json.loads(cached[0])
        else:
            claims = list(extract.product_claims(extract.Page(html), url, company, rules))
            connection.execute("INSERT INTO page_cache VALUES (?,?)", [cache_key, json.dumps(claims)])
        yield (company["company_id"], url, page.get("source") or "page_snapshot",
               page.get("version") or versions[path], observed, digest, page.get("archive"), claims)


def _archive_spools(inputs, versions, connection, stage, rules, rule_version, as_of):
    with (stage / "archive_offerings.ndjson").open("w", encoding="utf-8") as offers, (
        stage / "page_observation.ndjson"
    ).open("w", encoding="utf-8") as observations:
        for key, url, source, version, observed, digest, location, claims in _archive_rows(
            inputs, versions, connection, rules, rule_version, as_of
        ):
            evidence = _base_offering(key, url, version, source=source, observed_on=observed,
                                      content_hash=digest, archive=location)
            observations.write(json.dumps(evidence) + "\n")
            for claim in claims:
                market = {"market_source_url": url, "market_observed_on": observed} if claim.get("market_quote") else {}
                offers.write(json.dumps({**evidence, **claim, **market,
                                         "buyer_source_url": url if claim["buyer"] else None}) + "\n")
    _import(connection, "page_observation", stage / "page_observation.ndjson")
    _import(connection, "offering", stage / "archive_offerings.ndjson")
    (stage / "page_observation.ndjson").unlink()
    (stage / "archive_offerings.ndjson").unlink()


def _quoted(value):
    return "'" + str(value).replace("'", "''") + "'"


def _report(connection):
    totals = rows(connection, """SELECT count(*) AS companies,
        count(*) FILTER (WHERE domain IS NOT NULL) AS with_domain,
        count(*) FILTER (WHERE identity_status='evidence') AS verified_identities,
        count(*) FILTER (WHERE product_status='evidence') AS with_primary_offering,
        count(*) FILTER (WHERE buyer_status='evidence') AS with_buyer,
        count(*) FILTER (WHERE market_status='evidence') AS complete_market,
        count(*) FILTER (WHERE liveness_status IN ('website_recent','registered_active')) AS recent_signals,
        count(*) FILTER (WHERE readiness_class='A') AS class_a,
        count(*) FILTER (WHERE readiness_class='B') AS class_b,
        count(*) FILTER (WHERE readiness_class='C') AS class_c
        FROM readiness""")[0]
    raw = rows(connection, """SELECT count(*) AS rows, count(DISTINCT company_id) AS unique_keys,
        count(declared_domain) AS with_domain, count(description) AS with_clean_description,
        count(about) AS with_about, count(*) FILTER (WHERE length(industries)>0) AS with_industry,
        count(*) FILTER (WHERE length(specialties)>0) AS with_specialties,
        count(*) FILTER (WHERE employees_linkedin=0) AS zero_employees_linkedin
        FROM seed WHERE source='raw'""")[0]
    strata = rows(connection, """SELECT directory_source,readiness_class,count(*) AS companies,
        count(*) FILTER (WHERE domain IS NOT NULL) AS with_domain,
        count(*) FILTER (WHERE product_status='evidence') AS with_primary_offering,
        count(*) FILTER (WHERE buyer_status='evidence') AS with_buyer,
        count(*) FILTER (WHERE market_status='evidence') AS complete_market
        FROM readiness GROUP BY ALL ORDER BY 1,2""")
    countries = rows(connection, """SELECT country,readiness_class,count(*) AS companies FROM (
        SELECT unnest(CASE WHEN length(registration_countries)=0 THEN ['unknown'] ELSE registration_countries END) AS country,
        readiness_class FROM readiness
        ) GROUP BY ALL ORDER BY 1,2""")
    tier_and_buyer = rows(connection, """WITH buyers AS (
        SELECT company_id, CASE WHEN count(DISTINCT buyer)=1 THEN min(buyer) ELSE 'mixed' END AS buyer
        FROM active_offering WHERE buyer IS NOT NULL GROUP BY 1
    )
    SELECT CASE WHEN employees_linkedin IS NULL OR employees_linkedin=0 THEN 'unknown'
                WHEN employees_linkedin>=1000 THEN '1000+'
                WHEN employees_linkedin>=50 THEN '50-999' ELSE '1-49' END AS linkedin_size_band,
           coalesce(buyer,'unknown') AS buyer, readiness_class,count(*) AS companies
    FROM readiness LEFT JOIN buyers USING(company_id) GROUP BY ALL ORDER BY 1,2,3""")
    evidence = rows(connection, "SELECT source,dimension,count(*) AS rows FROM evidence GROUP BY ALL ORDER BY 1,2")
    return {"raw": raw, "totals": totals, "by_input_source": strata, "by_country": countries,
            "by_size_and_buyer": tier_and_buyer, "evidence": evidence}


def _publish(output, target):
    link = output / f".current-{os.getpid()}"
    link.unlink(missing_ok=True)
    link.symlink_to(target.relative_to(output), target_is_directory=True)
    os.replace(link, output / "current")


def build(output, inputs, *, rules_path=DEFAULT_RULES, as_of=None):
    """Stream local snapshots into a new, reproducible warehouse and publish it atomically."""
    effective_date = date.fromisoformat(as_of) if as_of else date.today()
    as_of = effective_date.isoformat()
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    rules_path = Path(rules_path).resolve()
    inputs = {key: [Path(path).resolve() for path in paths] for key, paths in inputs.items() if paths}
    if not inputs.get("raw") and not inputs.get("directory"):
        raise ValueError("supply at least one raw input or original directory")
    versions = {path: io.snapshot_id(path) for paths in inputs.values() for path in paths}
    rule_version = io.snapshot_id(rules_path)
    code = {p.name: io.snapshot_id(p) for p in sorted(MODULE.iterdir()) if p.suffix in (".sql", ".py")}
    manifest = {"as_of": as_of, "rules_sha256": rule_version, "code": code,
                "inputs": {key: [{"path": str(path), "sha256": versions[path]} for path in paths]
                           for key, paths in sorted(inputs.items())}}
    build_id = hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()[:20]
    target = output / "snapshots" / build_id
    if target.exists():
        _publish(output, target)
        return json.loads((target / "report.json").read_text())
    rules = json.loads(rules_path.read_text())
    prior = output / "current" / "spine.duckdb"
    with TemporaryDirectory(dir=output, prefix=".build-") as directory:
        stage = Path(directory)
        connection = duckdb.connect(str(stage / "spine.duckdb"))
        try:
            connection.execute("CREATE TABLE metadata(as_of DATE)")
            connection.execute("INSERT INTO metadata VALUES (?)", [effective_date])
            connection.execute((MODULE / "schema.sql").read_text())
            if prior.is_file():
                connection.execute(f"ATTACH {_quoted(prior)} AS prior (READ_ONLY)")
                connection.execute("INSERT INTO page_cache SELECT * FROM prior.main.page_cache")
                connection.execute("DETACH prior")

            _load(connection, stage, "seed", _seed_inputs(inputs, versions))
            _load(connection, stage, "identity_signal", _identity_signals(inputs, versions, connection, as_of))
            connection.execute("""
                INSERT INTO identity_signal (company_id,domain,registered_domain,name_key,status,source,version,observed_on)
                SELECT company_id,declared_domain,declared_root,name_key,'inferred',source,version,observed_on
                FROM seed WHERE declared_domain IS NOT NULL
            """)
            connection.execute((MODULE / "identity.sql").read_text())
            _load(connection, stage, "offering", _catalog_offerings(inputs, versions, connection, rules))
            _load(connection, stage, "discovery_hint", _discovery_hints(inputs, connection))
            _archive_spools(inputs, versions, connection, stage, rules, rule_version + code["extract.py"], as_of)
            connection.execute((MODULE / "readiness.sql").read_text())
            connection.execute((MODULE / "evidence.sql").read_text())
            report = {"snapshot": build_id, "as_of": as_of, **_report(connection)}
            connection.execute(f"COPY readiness TO {_quoted(stage / 'profiles.parquet')} (FORMAT PARQUET, COMPRESSION ZSTD)")
            connection.execute(f"COPY (SELECT * FROM evidence) TO {_quoted(stage / 'evidence')} "
                               "(FORMAT PARQUET, PARTITION_BY (source,version), COMPRESSION ZSTD)")
        finally:
            connection.close()
        (stage / "report.json").write_text(json.dumps(report, indent=2, default=str) + "\n", encoding="utf-8")
        (stage / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        target.parent.mkdir(exist_ok=True)
        try:
            stage.rename(target)
        except OSError:
            if not target.is_dir():
                raise
        _publish(output, target)
    return report
