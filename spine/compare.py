"""Freeze candidate evidence and compare both verifier implementations on it."""

from __future__ import annotations

import csv
from collections import Counter
from itertools import groupby

from . import sieve, verify
from .search_cache import fingerprint


def freeze(search, company, *, scope=None, pool_ids=None):
    """Capture a fixed candidate pool and the evidence available for each entity."""
    report = search.run(company, scope=scope, pool_only=True)
    target_id = report["target"]["company_id"]
    keys = pool_ids if pool_ids is not None else [row["company_id"] for row in report["candidate_pool"]]
    return {"target": search.inventory.cards[target_id], "scope": scope, "as_of": search.as_of,
            "candidates": [search.inventory.cards[key] for key in keys if key in search.inventory.cards],
            "missing_candidate_ids": [key for key in keys if key not in search.inventory.cards]}


def replay(frozen):
    """Apply the old and new verifier to the exact same in-memory cards."""
    target, scope = frozen["target"], frozen["scope"]
    entries = []
    for card in frozen["candidates"]:
        old, new = verify.verdict(target, card, scope), sieve.verdict(target, card, scope)
        entries.append({"company_id": card["company_id"], "name": card["name"],
                        "before": sieve.DIRECT if old["status"] == "verified" else old["status"],
                        "before_reason": old["reason"], "after": new["status"], "after_reason": new["reason"],
                        "offering_pairs": new["pairs"]})
    return {"target": target["name"], "scope": scope, "as_of": frozen["as_of"],
            "evidence_hash": fingerprint(frozen), "candidate_count": len(entries),
            "missing_candidate_ids": frozen["missing_candidate_ids"],
            "before": dict(Counter(row["before"] for row in entries)),
            "after": dict(Counter(row["after"] for row in entries)),
            "withheld_reasons": dict(Counter(row["after_reason"] for row in entries if row["after"] != sieve.DIRECT)),
            "changes": [row for row in entries if row["before"] != row["after"]
                        or row["before_reason"] != row["after_reason"]]}


def references(search, path):
    """Check reviewed pairs independently of the candidate retriever."""
    with path.open(encoding="utf-8", newline="") as handle:
        reference = sorted(csv.DictReader(handle), key=lambda row: (row["target"], row["workflow"]))
    calls = []
    seen = set()
    for (target, scope), group in groupby(reference, key=lambda row: (row["target"], row["workflow"])):
        left = search.inventory.cards[verify.resolve(search.connection, target)["company_id"]]
        for row in group:
            expected = row["expected"]
            if expected not in {"direct", "excluded", "undecidable"}:
                raise ValueError(f"Invalid reference verdict: {expected}")
            try:
                right_id = verify.resolve(search.connection, row["candidate"])["company_id"]
            except ValueError:
                calls.append({**row, "status": sieve.UNKNOWN, "reason": "missing_identity_evidence", "pairs": []})
                continue
            key = (left["company_id"], scope, right_id)
            if key in seen:
                raise ValueError("Duplicate reviewed pair for the same target and scope")
            seen.add(key)
            right = search.inventory.cards[right_id]
            result = sieve.verdict(left, right, scope or None)
            calls.append({**row, "status": result["status"], "reason": result["reason"], "pairs": result["pairs"]})
    return {"pairs": len(calls), "outcomes": dict(Counter(f"{r['expected']}:{r['status']}" for r in calls)),
            "details": calls}
