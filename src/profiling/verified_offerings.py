"""Load source-backed offerings for directory companies and external candidates."""

import json

from src.discovery import inventory
from src.profiling import evidence
from src.storage import db
from src.storage.paths import VERIFIED_OFFERINGS

CUSTOMERS = {"B2B", "B2C", "B2B2C"}


def load(con, path=VERIFIED_OFFERINGS):
    """Merge specific offerings into the catalog, keyed by directory ID or domain."""
    if not path.exists():
        return 0
    profiles = json.loads(path.read_text(encoding="utf-8"))
    with con:
        for profile in profiles:
            name, website = profile["name"], profile["website"]
            domain = evidence.host(website)
            offerings = profile["offerings"]
            if not domain or not offerings or any(
                not item["quote"].strip()
                or not evidence.same_site(domain, evidence.host(item["source_url"]))
                or any(field in item and not evidence.same_site(domain, evidence.host(item[field]))
                       for field in ("market_source_url", "workload_source_url"))
                or item["customer_type"] not in CUSTOMERS
                for item in offerings
            ):
                raise ValueError(f"Invalid offering evidence for {name}")
            aliases = profile.get("website_aliases", [])
            if aliases and (
                not isinstance(aliases, list)
                or any(not evidence.host(alias) for alias in aliases)
                or not evidence.same_site(domain, evidence.host(profile.get("identity_source_url")))
            ):
                raise ValueError(f"Invalid website alias evidence for {name}")
            if (source_id := profile.get("directory_id")) is not None:
                company = con.execute("SELECT id,name FROM companies WHERE sno=?", (source_id,)).fetchone()
                if not company or db.canonical(company["name"]) != db.canonical(name):
                    raise ValueError(f"Directory identity mismatch for {name}")
            else:
                existing = con.execute(
                    "SELECT id,name,website FROM companies WHERE canonical_id=? OR lower(name)=lower(?)",
                    (db.canonical(name, website), name),
                ).fetchall()
                if len(existing) > 1 or (
                    existing and not any(
                        evidence.same_site(evidence.host(site), evidence.host(existing[0]["website"]))
                        for site in [website, *aliases]
                    )
                ):
                    raise ValueError(f"External identity conflict for {name}")
                company = existing[0] if existing else None
                if company is None:
                    company_id = con.execute(
                        "INSERT INTO companies(name, canonical_id, website) VALUES(?,?,?)",
                        (name, db.canonical(name, website), website),
                    ).lastrowid
            if company:
                company_id = company["id"]
            prior = con.execute("SELECT record_json FROM catalog_profiles WHERE company_id=?", (company_id,)).fetchone()
            record = json.loads(prior[0]) if prior else {}
            if "direct_competitor_scope" in profile:
                scope = profile["direct_competitor_scope"]
                if not isinstance(scope, list) or not scope or any(
                    tag not in {item["name"] for item in offerings} for tag in scope
                ):
                    raise ValueError(f"Invalid direct competitor scope for {name}")
                record["direct_competitor_scope"] = scope
            if aliases:
                record.update(website=website, website_aliases=aliases, identity_source_url=profile["identity_source_url"])
                con.execute("UPDATE companies SET website=? WHERE id=? AND website IS NOT ?",
                            (website, company_id, website))
            if group := profile.get("corporate_group_id"):
                record["corporate_group_id"] = group
                if profile.get("corporate_parent"):
                    record["corporate_parent"] = profile["corporate_parent"]
                    record["corporate_group_source_url"] = profile["corporate_group_source_url"]
            for field in ("portfolio_review", "disclosed_competitors", "product_alternative_leads"):
                if field in profile:
                    record[field] = profile[field]
            first = offerings[0]
            for key, fallback in (
                ("name", name), ("website", website), ("sector", first["industry"]),
                ("industry", first["industry"]), ("offering", first["title"]), ("provider", "reviewed_official"),
            ):
                if not record.get(key):
                    record[key] = fallback
            if record.get("customer_type") not in CUSTOMERS:
                record["customer_type"] = first["customer_type"]
            if not record.get("geography"):
                record["geography"] = sorted({market for item in offerings for market in item.get("markets", [])})
            by_tag = {item["name"]: item for item in record.get("offerings", [])}
            for item in offerings:
                previous = by_tag.get(item["name"], {})
                by_tag[item["name"]] = {
                    **previous, **item, "source_kind": "reviewed_public",
                    "weight": previous.get("weight", item.get("weight", 1.0 if not by_tag else 0.7)),
                    "role": previous.get("role", item.get("role", "core" if not by_tag else "adjacent")),
                }
            record["offerings"] = list(by_tag.values())
            proof = record.get("evidence")
            proof = proof.copy() if isinstance(proof, dict) else {}
            proof["official_urls"] = sorted({
                *proof.get("official_urls", []), *(item["source_url"] for item in offerings),
            })
            record["evidence"] = proof
            con.execute(
                """INSERT INTO catalog_profiles(company_id,record_json) VALUES(?,?)
                   ON CONFLICT(company_id) DO UPDATE SET record_json=excluded.record_json
                   WHERE catalog_profiles.record_json!=excluded.record_json""",
                (company_id, json.dumps(record, sort_keys=True, ensure_ascii=False)),
            )
            inventory.index_profile(con, company_id, "business", record)
    return len(profiles)
