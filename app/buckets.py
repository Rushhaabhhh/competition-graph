"""Persist reusable, evidence-linked candidates and prepared company results."""

import json
import re
import time

from .store import ROOT

_REUSE = json.loads((ROOT / "config/reuse_buckets.json").read_text())

from spine import discovery, io, sieve, verify
from spine.search_cache import fingerprint

from . import categories


def initialize(db):
    """Create durable bucket and prepared-result tables."""
    db.executescript("""
    CREATE TABLE IF NOT EXISTS evaluated_bucket(
        bucket TEXT NOT NULL, origin_id TEXT NOT NULL, candidate_id TEXT NOT NULL,
        payload TEXT NOT NULL, expires REAL NOT NULL,
        PRIMARY KEY(bucket,origin_id,candidate_id)
    );
    CREATE INDEX IF NOT EXISTS evaluated_bucket_lookup ON evaluated_bucket(bucket,expires);
    CREATE TABLE IF NOT EXISTS prepared_result(
        company_id TEXT PRIMARY KEY, policy TEXT NOT NULL, target_hash TEXT NOT NULL,
        payload TEXT NOT NULL, expires REAL NOT NULL
    );
    """)
    db.commit()


def keys(card):
    """Prefer explicit workflow buckets and retain exact industry clusters."""
    values = {
        "workflow:" + claim["workflow"]
        for claim in card["claims"]
        if claim.get("portfolio_scope") != "legacy"
    }
    for claim in [*card.get("claims", []), *card.get("context_claims", [])]:
        category, error = categories.resolve(claim)
        if (
            category
            and not error
            and claim.get("status") == "evidence"
            and not claim.get("category_error")
        ):
            values.add("category:" + category)
            if claim.get("market_source_url"):
                values.update(
                    f"market:{category}:{country.casefold()}"
                    for country in claim.get("countries", [])
                    if country.casefold() != "global"
                )
    # A description can mention customers' industries or the company's own employees.
    # Those mentions cannot establish the product that this company sells.
    signals = " ".join([card.get("name", ""), *card.get("industries", [])])
    for key, pattern in _REUSE.items():
        if re.search(pattern, signals, re.IGNORECASE):
            values.add("offering:" + key)
    values.update(
        "industry:" + io.name_key(industry)
        for industry in card.get("industries", [])
        if industry
    )
    return sorted(values)


def share(db, target, report, ttl):
    """Store observed candidates with their originating target and evidence."""
    expires = time.time() + ttl
    with db:
        db.execute(
            "DELETE FROM evaluated_bucket WHERE origin_id=?", (target["company_id"],)
        )
        db.executemany(
            "INSERT OR REPLACE INTO evaluated_bucket VALUES(?,?,?,?,?)",
            [
                (bucket, target["company_id"], row["id"], json.dumps(row), expires)
                for bucket in keys(target)
                for row in [*report["results"], *report.get("qualified_reserve", [])]
                if row["status"] in {"verified", "unverified", "doubtful"}
                and row.get("sources")
                and not row.get("fallback")
                and not row.get("borrowed_from")
                and (
                    not bucket.startswith("workflow:")
                    or bucket.removeprefix("workflow:") in row.get("workflows", [])
                )
                and (
                    not bucket.startswith(("category:", "market:"))
                    or any(
                        bucket in pair_keys(pair)
                        for pair in row.get("product_matches", [])
                    )
                )
            ],
        )


def pair_keys(pair):
    """Share only the scoped category and markets supported by the admitted pair."""
    if not pair.get("category_gate", {}).get("passed"):
        return set()
    category = pair["target_category_id"]
    return {
        f"category:{category}",
        *(
            f"market:{category}:{country}"
            for country in pair.get("shared_countries", [])
        ),
    }


def candidates(db, target, inventory, classify, *, origins=None):
    """Borrow candidates, then check this target's identity and offering compatibility."""
    buckets = keys(target)
    if not buckets or origins is not None and not origins:
        return []
    placeholders = ",".join("?" for _ in buckets)
    params = [*buckets, target["company_id"], time.time()]
    origin_filter = ""
    if origins is not None:
        origin_filter = " AND origin_id IN (" + ",".join("?" for _ in origins) + ")"
        params.extend(sorted(origins))
    entries = db.execute(
        f"SELECT bucket,origin_id,payload FROM evaluated_bucket WHERE bucket IN ({placeholders}) "
        f"AND origin_id<>? AND expires>?{origin_filter} ORDER BY bucket,origin_id,candidate_id",
        params,
    )
    found = {}
    statuses = {}
    priorities = {}
    for bucket, origin, payload in entries:
        row = json.loads(payload)
        card = inventory.cards.get(row["id"])
        if not card or row.get("borrowed_from"):
            continue
        if row["id"] == target["company_id"] or io.name_key(row["name"]) == io.name_key(
            target["name"]
        ):
            continue
        if (
            verify._family(target, card)
            or card.get("liveness_status") == "registered_inactive"
        ):
            continue
        # Broad software industries need an offering connection. Exact IT services clusters can
        # nominate peers for sparse company descriptions while the row remains provisional.
        if bucket in {
            "industry:softwaredevelopment",
            "industry:financialservices",
            "industry:hospitalsandhealthcare",
            "industry:technologyinformationandinternet",
        }:
            shared = {claim["workflow"] for claim in target["claims"]} & set(
                row.get("workflows", [])
            )
            origin_card = inventory.cards.get(origin, {})
            stop = {
                "software",
                "business",
                "services",
                "solutions",
                "customers",
                "global",
                "platform",
                "company",
            }
            left = set(discovery.tokens(target.get("context", ""))) - stop
            right = set(discovery.tokens(origin_card.get("context", ""))) - stop
            related = (
                len(left & right) >= 3
                and len(left & right) / max(1, len(left | right)) >= 0.06
            )
            if not shared and not related:
                continue
        if row["id"] not in statuses:
            statuses[row["id"]] = classify(row["id"])
        if statuses[row["id"]] == sieve.REJECTED:
            continue
        kind = bucket.split(":", 1)[0]
        priorities[row["id"]] = min(
            priorities.get(row["id"], 4),
            {"market": 0, "category": 1, "workflow": 2, "offering": 3, "industry": 4}[
                kind
            ],
        )
        candidate = found.setdefault(
            row["id"],
            {
                "id": row["id"],
                "name": card["name"],
                "sources": row["sources"],
                "status": "doubtful",
                "matches": [],
                "borrowed_from": [],
                "reason": "Candidate retrieved from a shared offering or industry bucket. Target-specific fit needs verification.",
            },
        )
        if origin not in candidate["borrowed_from"]:
            candidate["borrowed_from"].append(origin)
    return sorted(
        found.values(),
        key=lambda row: (priorities[row["id"]], -len(row["borrowed_from"]), row["id"]),
    )


def prepared(db, target, policy, online=False, limit=25):
    """Read a versioned warm result without global cache-generation invalidation."""
    row = db.execute(
        "SELECT payload FROM prepared_result WHERE company_id=? AND policy=? AND target_hash=? AND expires>?",
        (target["company_id"], policy, fingerprint(target), time.time()),
    ).fetchone()
    if row:
        report = json.loads(row[0])
        if (
            online
            and report.get("evidence_ranked_count", len(report["results"])) < limit
        ):
            return None
        return {
            **report,
            "source_run_calls": report.get("source_run_calls", report["calls"]),
            "calls": {},
            "cache_hit": True,
            "prepared": True,
        }
    return None


def save_prepared(db, target, policy, report, ttl):
    with db:
        db.execute(
            "INSERT OR REPLACE INTO prepared_result VALUES(?,?,?,?,?)",
            (
                target["company_id"],
                policy,
                fingerprint(target),
                json.dumps(report),
                time.time() + ttl,
            ),
        )
