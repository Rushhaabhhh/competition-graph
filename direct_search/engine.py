"""Orchestrate discovery, a single verification path and deterministic ranking."""

import csv
import json
import time
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from spine import discovery, extract, io, providers, refresh, sieve, verify
from spine.search import Search
from spine.search_cache import Cache, fingerprint

from . import (
    alternatives,
    buckets,
    categories,
    comparison,
    domains,
    leads,
    ranking,
    retrieval,
    verification,
)
from .store import CONFIG, DB, ROOT, SPINE

RANKING = json.loads((ROOT / "config/ranking.json").read_text())
_CLASSIFICATION_VERSION = io.snapshot_id(Path(comparison.__file__))
_RESOLUTION_VERSION = fingerprint(
    [
        io.snapshot_id(Path(discovery.__file__)),
        io.snapshot_id(Path(verify.__file__)),
        io.snapshot_id(SPINE / "spine/search.py"),
    ]
)


def provider_settings(local_env, spine_env):
    """Load shared provider defaults and override them with nonempty local settings."""
    shared = providers.environment(spine_env if spine_env.exists() else None)
    local = providers.environment(local_env if local_env.exists() else None)
    return {**shared, **{key: value for key, value in local.items() if value}}


_VERIFIER_VERSION = fingerprint(
    [
        *[
            io.snapshot_id(Path(m.__file__))
            for m in (verify, sieve, extract, verification, categories, domains)
        ],
        categories.CONFIG,
        domains.CONFIG,
    ]
)
_IMPLEMENTATION_VERSION = fingerprint(
    [
        *[
            io.snapshot_id(Path(m.__file__))
            for m in (
                alternatives,
                buckets,
                comparison,
                categories,
                domains,
                leads,
                ranking,
                retrieval,
                verification,
            )
        ],
        io.snapshot_id(Path(__file__)),
        io.snapshot_id(SPINE / "spine/search.py"),
        ranking.COMPARISON,
        domains.CONFIG,
        categories.CONFIG,
        retrieval.INDEXED_COMPARISONS,
    ]
)


class Engine(Search):
    """Reuse Data-Spine's publisher resolution and bounded first-party collection."""

    def __init__(self, db, online=False):
        self.local = {
            key: json.loads(card)
            for key, card in db.execute("SELECT id,card FROM company")
        }
        meta = dict(db.execute("SELECT key,value FROM meta"))
        self.rules = json.loads((SPINE / "config/workflows.json").read_text())
        self.rules_key = fingerprint([meta["version"], self.rules])
        self.verifier_key = _VERIFIER_VERSION
        self.settings = discovery.config()
        self.cache = Cache(DB)
        self.cache.connection.execute("PRAGMA busy_timeout=60000")
        buckets.initialize(self.cache.connection)
        self.providers = providers.Providers(
            provider_settings(ROOT / ".env", SPINE / ".env")
        )
        self.review_version = fingerprint([self.verifier_key, "cited-pair-review-v1"])
        self.online = online
        self.fetch = refresh.page
        effective = max(date.today(), date.fromisoformat(meta["as_of"]))
        self.as_of = effective.isoformat()
        self.product_since = (effective - timedelta(days=365)).isoformat()
        self.market_since = (effective - timedelta(days=90)).isoformat()
        self._reindex()
        self.references = SPINE / "examples/business_pairs.csv"
        self.versions = {
            "algorithm": _IMPLEMENTATION_VERSION,
            "taxonomy": categories.CONFIG["version"],
            "scoring": ranking.COMPARISON["version"],
            "portfolio_catalog": meta["version"],
            "entity_resolution": _RESOLUTION_VERSION,
            "product_matching": ranking.COMPARISON_POLICY,
            "classification": _CLASSIFICATION_VERSION,
            "source_snapshot": meta["snapshot"],
        }
        self.version = fingerprint(
            [
                self.rules_key,
                self.verifier_key,
                CONFIG,
                RANKING,
                self.settings,
                self.as_of,
                _IMPLEMENTATION_VERSION,
                self.versions,
            ]
        )

    def close(self):
        self.cache.close()

    def _reindex(self):
        """Index cached proposals as leads while preserving authoritative company cards."""
        super()._reindex()
        cards = dict(self.inventory.cards)
        for entry in self.cache.current("lead_card"):
            if (
                entry["rules_key"] == self.rules_key
                and entry["card"]["company_id"] not in cards
            ):
                cards[entry["card"]["company_id"]] = entry["card"]
        categories.prepare(cards, categories.registry(self.local))
        self.inventory = discovery.Inventory(cards, self.rules)

    def _result_key(self, key):
        generation = self.cache.connection.execute(
            """SELECT COUNT(*),MAX(expires) FROM search_cache
               WHERE kind IN ('card','bucket','comparison','lead_card') AND expires>?""",
            (time.time(),),
        ).fetchone()
        modes = [
            self.providers.version(route)
            for route in ("web", "llm")
            if self.providers.enabled(route)
        ]
        bucket_generation = self.cache.connection.execute(
            "SELECT COUNT(*),MAX(expires) FROM evaluated_bucket WHERE expires>?",
            (time.time(),),
        ).fetchone()
        return fingerprint(
            [self.version, key, self.online, modes, generation, bucket_generation]
        )

    def search(self, key, *, fresh=False, use_prepared=True):
        """Return ranked direct matches and explicitly provisional alternatives."""
        started = time.monotonic()
        target = self.inventory.cards.get(key)
        if not target or target.get("directory_source") not in {"directory", "raw"}:
            raise ValueError("Choose a company from the input directory.")
        saved = (
            None
            if fresh or not use_prepared
            else buckets.prepared(
                self.cache.connection,
                target,
                self.version,
                self.online,
                RANKING["limit"],
            )
        )
        if saved:
            return saved
        cached = None if fresh else self.cache.get("result", self._result_key(key))
        if cached:
            return {
                **cached,
                "source_run_calls": cached["calls"],
                "calls": {},
                "cache_hit": True,
            }
        self.calls, self.errors, self.unavailable = Counter(), set(), set()
        self.rejected_pairs = {}
        self.deadline = time.monotonic() + self.settings["network_seconds"]
        if self.online and not target["claims"]:
            updated = self._fill_target(target)
            if updated != target:
                self._reindex()
                target = self.inventory.cards[key]

        remote, pages, proposals = retrieval.collect(self, target, CONFIG)
        self.deadline = time.monotonic() + CONFIG["evidence_seconds"]
        unresolved = []
        for lead in proposals:
            candidate_id = self._resolve(lead)
            if candidate_id:
                remote.append(
                    {
                        "key": candidate_id,
                        "source": lead["route"],
                        "workflow": lead.get("workflow"),
                        "source_url": lead.get("source_url"),
                    }
                )
            else:
                unresolved.append(lead["name"])
        if proposals:
            self._reindex()
        self.comparison_evidence = {}
        if pages and retrieval.attach_comparisons(self, target, pages, remote):
            self._reindex()
        bucket_seeds = {
            row["id"]: row
            for row in buckets.candidates(
                self.cache.connection, target, self.inventory, lambda _: sieve.UNKNOWN
            )
        }
        remote.extend(
            {
                "key": key,
                "source": "evaluated_bucket",
                "source_url": row["sources"][0].get("url"),
            }
            for key, row in bucket_seeds.items()
        )
        pool = self.inventory.retrieve(target, None, self.settings, remote)
        retrieval_scores = {lead["company_id"]: lead["score"] for lead in pool}
        if self._recover(target, pool, None):
            self._reindex()
        # Canonical identity or products may have changed during recovery.
        target = self.inventory.cards[key]
        verdicts, direct, reasons = verification.inspect(self, target, pool)

        reviewed, pending = [], []
        for card, verdict in direct:
            known = [
                match
                for match in verdict["matches"]
                if match.get("verification") == "reviewed_catalog"
            ]
            uncertain = [
                match
                for match in verdict["matches"]
                if match.get("verification") != "reviewed_catalog"
            ]
            if known:
                reviewed.append((card, {**verdict, "matches": known}))
            if uncertain:
                pending.append((card, {**verdict, "matches": uncertain}))
        judge_mode = "deterministic"
        judge_rejected = set()
        if pending:
            live_review = bool(self.online and self.providers.gemini_key)
            judge_mode = "gemini" if live_review else "deterministic"
            pending = verification.review(
                self, pending, reasons, CONFIG, judge_rejected, allow_calls=live_review
            )
            if any(
                match.get("verification") == "evidence_fallback"
                for _, verdict in pending
                for match in verdict["matches"]
            ):
                judge_mode = "evidence_fallback"

        accepted = {}
        for card, verdict in reviewed + pending:
            accepted.setdefault(card["company_id"], []).extend(verdict["matches"])
        rows = []
        excluded = set()
        bucket_only = {
            lead["company_id"]
            for lead in pool
            if all(
                channel["route"] == "evaluated_bucket" for channel in lead["channels"]
            )
        }
        for candidate_id, verdict in verdicts.items():
            card = self.inventory.cards[candidate_id]
            if verification.rejected(target, card, verdict):
                excluded.add(candidate_id)
                continue
            verdict["matches"] = accepted.get(candidate_id, [])
            if candidate_id in judge_rejected and not verdict["matches"]:
                excluded.add(candidate_id)
                continue
            row = verification.materialize(target, card, verdict)
            claims = comparison.offerings(card)
            if not claims:
                claims = [
                    claim
                    for claim in card.get("claims", [])
                    if categories.is_capability(claim) and sieve._proof(card, claim)
                ]
            if row is None and claims:
                row = {
                    "id": candidate_id,
                    "name": card["name"],
                    "status": "unverified",
                    "matches": [],
                    "sources": [
                        {"url": c["source_url"], "quote": c["quote"]} for c in claims
                    ],
                }
            if row:
                row["candidate_match_score"] = retrieval_scores[candidate_id]
                if candidate_id in bucket_only:
                    row["borrowed_from"] = bucket_seeds[candidate_id]["borrowed_from"]
                row["rejected_pairs"] = self.rejected_pairs.get(candidate_id, [])
                row["sources"].extend(self.comparison_evidence.get(candidate_id, []))
                rows.append(row)

        def classify(candidate_id):
            if candidate_id in excluded:
                return sieve.REJECTED
            if candidate_id not in verdicts:
                card = self.inventory.cards[candidate_id]
                verdicts[candidate_id] = self._verdict(target, card, None)
            verdict = verdicts[candidate_id]
            if verification.rejected(
                target, self.inventory.cards[candidate_id], verdict
            ):
                return sieve.REJECTED
            return (
                verdict["status"]
                if verdict["status"] != sieve.DIRECT or candidate_id in accepted
                else sieve.UNKNOWN
            )

        provisional = alternatives.fallback_rows(
            target,
            pool,
            pages,
            self.inventory,
            excluded,
            [],
            CONFIG["pool_size"],
            classify,
        )
        existing = {row["id"] for row in rows}
        rows.extend(
            {**row, "matches": []} for row in provisional if row["id"] not in existing
        )
        review_queue = []
        reserve = []
        results, shortlist_count = ranking.rank(
            target,
            rows,
            self.inventory.cards,
            RANKING,
            cache=None if fresh else self.cache,
            ttl=self.card_ttl,
            as_of=self.as_of,
            review_queue=review_queue,
            reserve=reserve,
            policy=self.version,
        )
        for row in results:
            if row["status"] == "verified":
                for workflow in {
                    p["workflow"]
                    for p in row["product_matches"]
                    if p["relationship"] == "direct"
                }:
                    cache_key = fingerprint([self.rules_key, workflow])
                    previous = set(self.cache.get("bucket", cache_key) or [])
                    if row["id"] not in previous:
                        self.cache.put(
                            "bucket",
                            cache_key,
                            sorted(previous | {row["id"]}),
                            self.card_ttl,
                        )
        evidence_count = len(results)
        fallback = leads.complete(
            target,
            results,
            pool,
            provisional,
            self.inventory,
            classify,
            RANKING["limit"],
            self.comparison_evidence,
            pages,
        )
        results.extend(fallback)
        displayed = {row["id"] for row in results}
        report = {
            "target": target["name"],
            "profile": comparison.profile(target),
            "segment_rankings": ranking.segment_rankings(
                [*results[:evidence_count], *reserve], RANKING["limit"]
            ),
            "scoring_version": ranking.COMPARISON["version"],
            "diagnostics": {
                **self.versions,
                "policy": self.version,
                "calculated_at": datetime.now(UTC).isoformat(),
                "latest_ranked_evidence": max(
                    (
                        source["observed_on"]
                        for row in results
                        for pair in row["product_matches"]
                        for source in [*pair["sources"], *pair["attribute_sources"]]
                        if source.get("observed_on")
                    ),
                    default=None,
                ),
                "fresh_requested": fresh,
            },
            "unverified_candidates": [
                row for row in review_queue if row["id"] not in displayed
            ],
            "direct_count": sum(row.get("relationship") == "direct" for row in results),
            "adjacent_count": sum(
                row.get("relationship") == "adjacent" for row in results
            ),
            "unclassified_count": sum(
                row.get("relationship") == "unclassified" for row in results
            ),
            "specialist_count": sum(
                row.get("relationship") == "specialist" for row in results
            ),
            "ecosystem_count": sum(
                row.get("relationship") == "ecosystem" for row in results
            ),
            "judge": judge_mode,
            "candidate_count": len(pool),
            "shortlist_count": shortlist_count,
            "results": results,
            "evidence_ranked_count": evidence_count,
            "fallback_count": len(fallback),
            "withheld": dict(reasons),
            "unresolved": unresolved,
            "calls": dict(self.calls),
            "errors": sorted(self.errors),
            "cache_hit": False,
            "verified_count": sum(row["status"] == "verified" for row in results),
            "comparison_pages": len({page["url"] for page in pages}),
            "indexed_comparison_pages": len(
                {page["url"] for page in pages if page.get("indexed")}
            ),
            "provisional_count": sum(row["status"] != "verified" for row in results),
            "elapsed_seconds": round(time.monotonic() - started, 3),
            "audit": {
                "local_pool": len(pool),
                "external_proposals": len(proposals),
                "identity_unresolved": len(unresolved),
                "excluded": len(excluded),
                "eligible": len(rows),
            },
            "candidate_pool": [
                {
                    "id": lead["company_id"],
                    "name": lead["name"],
                    "channels": lead["channels"],
                    "status": verdicts.get(lead["company_id"], {}).get(
                        "status", sieve.UNKNOWN
                    ),
                }
                for lead in pool
            ],
        }
        report["qualified_reserve"] = reserve
        report["bucket_candidates"] = len(bucket_seeds)
        report["bucket_candidates_in_pool"] = sum(
            lead["company_id"] in bucket_seeds for lead in pool
        )
        report["bucket_only_results"] = sum(
            bool(row.get("borrowed_from")) for row in results
        )
        buckets.share(self.cache.connection, target, report, self.card_ttl)
        self._fixture_check(report)
        self.cache.put(
            "result",
            self._result_key(key),
            report,
            CONFIG["error_result_seconds"] if self.errors else CONFIG["result_seconds"],
        )
        return report

    def _fixture_check(self, report):
        """Preserve the existing scoped regression counts on returned verified matches."""
        with self.references.open(encoding="utf-8", newline="") as handle:
            references = [
                row
                for row in csv.DictReader(handle)
                if row["target"] == report["target"]
            ]

        def returned(reference):
            return any(
                row["name"] == reference["candidate"]
                and row["status"] == "verified"
                and (
                    not reference["workflow"]
                    or any(
                        match["workflow"] == reference["workflow"]
                        and match["relationship"] == "direct"
                        for match in row["product_matches"]
                    )
                )
                for row in report["results"]
            )

        report["fixture_check"] = {
            "positive_pairs": sum(row["expected"] == "direct" for row in references),
            "positive_returned": sum(
                returned(row) for row in references if row["expected"] == "direct"
            ),
            "excluded_returned": sum(
                returned(row) for row in references if row["expected"] == "excluded"
            ),
        }

    def judge(self, direct, reasons, excluded=None):
        """Delegate model evidence review to the verification stage."""
        return verification.review(self, direct, reasons, CONFIG, excluded)
