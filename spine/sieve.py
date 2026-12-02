"""Verify independently sourced offering pairs and roll up their decisions."""

from __future__ import annotations

import re

from . import io, verify
from .search_cache import fingerprint

DIRECT = "verified_direct"
PARTIAL = "partial_overlap"
UNKNOWN = "unverified"
REJECTED = "rejected"
_INACTIVE = {"discontinued", "inactive", "conflicting"}
_ROLE_SIGNALS = {
    "job_board": re.compile(r"\b(?:vacanc(?:y|ies)|post (?:a |your )?jobs?|job listings?)\b", re.I),
}
_MISMATCHES = {
    "different_entity_role", "different_delivery_mode", "buyer_types_do_not_overlap",
    "buyer_segments_do_not_overlap",
}


def _proof(card, claim):
    """Return provenance only for a vetted catalog entry or captured source."""
    quote = io.text(claim.get("quote"))
    url = claim.get("source_url")
    day = io.day(claim.get("observed_on"))
    source = claim.get("source")
    if (not quote or not io.first_party(card["domain"], url)
            or not isinstance(url, str) or not url.startswith(("https://", "http://"))
            or (source != "reviewed_catalog" and not day)):
        return None
    identity = [card["company_id"], claim.get("product"), claim["workflow"]]
    return {"offering_id": fingerprint(identity), "product": claim.get("product"), "workflow": claim["workflow"],
            "url": url, "quote": quote, "observed_on": day, "source": source,
            "action": claim.get("action"), "object": claim.get("object"), "outcome": claim.get("output"),
            "role": claim.get("entity_role"),
            "buyer": claim.get("buyer"), "delivery": claim.get("delivery_mode"),
            "market_scope": claim.get("market_scope"), "market_url": claim.get("market_source_url"),
            "market_quote": claim.get("market_quote"),
            "active_status": claim.get("active_status")}


def _workflow_signature(claim):
    return tuple(io.text(claim.get(field)).casefold() for field in ("action", "object", "output"))


def _decide(left, right):
    signature = _workflow_signature(left)
    candidate_signature = _workflow_signature(right)
    same_outcome = all(signature) and signature == candidate_signature
    same_workflow = left["workflow"] == right["workflow"]
    category = left.get("category_level") or right.get("category_level")
    if right.get("active_status") in _INACTIVE or left.get("active_status") in _INACTIVE:
        if "conflicting" in (left.get("active_status"), right.get("active_status")):
            return UNKNOWN, "conflicting_offering_evidence"
        return REJECTED, "inactive_offering"
    if same_workflow and all(signature) and all(candidate_signature) and not same_outcome:
        return UNKNOWN, "conflicting_buyer_outcome"
    if not same_workflow and (not same_outcome or category):
        return UNKNOWN, "no_documented_shared_workflow"
    if not same_workflow and not all((
        left.get("entity_role"), right.get("entity_role"), left.get("delivery_mode"), right.get("delivery_mode"),
        left.get("active_status") == "active", right.get("active_status") == "active",
    )):
        return UNKNOWN, "missing_context_for_workflow_equivalence"
    scope = "city" if "city" in (left["market_scope"], right["market_scope"]) else (
        "country" if "country" in (left["market_scope"], right["market_scope"]) else None)
    if scope:
        field = {"city": "cities", "country": "countries"}[scope]
        first, second = (verify._set(claim[field]) - {"global"} for claim in (left, right))
        if not first or not second:
            return UNKNOWN, "missing_market_evidence"
        if not first & second:
            return UNKNOWN, "market_overlap_unestablished"
    # A different label can refer to the same complete, controlled outcome.
    comparable = {**right, "workflow": left["workflow"]}
    ok, reason = verify._pair(left, comparable)
    if ok and right.get("offering_role") == "secondary":
        return PARTIAL, "secondary_offering_overlap"
    if ok:
        return DIRECT, "documented_offering_overlap" if same_workflow else "same_documented_buyer_outcome"
    if reason in _MISMATCHES:
        return REJECTED, reason
    return UNKNOWN, reason


def _pairs(target, candidate, queries):
    decisions, matches = [], []
    for left in queries:
        first = _proof(target, left)
        if not first:
            continue
        for right in [*candidate["claims"], *candidate.get("context_claims", [])]:
            second = _proof(candidate, right)
            if not second:
                continue
            role_signal = _ROLE_SIGNALS.get(right.get("entity_role"))
            role_mismatch = bool(
                role_signal and left.get("entity_role") and left["entity_role"] != right["entity_role"]
                and role_signal.search(second["quote"])
            )
            exact = left["workflow"] == right["workflow"]
            signature = _workflow_signature(left)
            equivalent = all(signature) and signature == _workflow_signature(right)
            if role_mismatch:
                status, reason = REJECTED, "different_entity_role"
            elif right.get("status") == "evidence" and (exact or equivalent):
                status, reason = _decide(left, right)
            else:
                continue
            proof = {"pair_id": fingerprint([first["offering_id"], second["offering_id"]]),
                     "status": status, "reason": reason, "target": first, "candidate": second}
            decisions.append(proof)
            if status == DIRECT:
                matches.append({**verify.match_proof(left, right), "pair_id": proof["pair_id"]})
    return decisions, matches


def verdict(target, candidate, scope=None):
    """Use the same source and outcome checks for local and external companies."""
    def result(status, reason, pairs=(), matches=()):
        return {"status": status, "reason": reason, "pairs": list(pairs), "matches": list(matches)}

    if (target["identity_status"] == candidate["identity_status"] == "evidence"
            and verify._family(target, candidate)):
        return result(REJECTED, "same_company_or_group")
    if "registered_inactive" in (target["liveness_status"], candidate["liveness_status"]):
        return result(REJECTED, "inactive_company")
    if target["identity_status"] != "evidence" or candidate["identity_status"] != "evidence":
        return result(UNKNOWN, "missing_identity_evidence")
    queries = [claim for claim in target["claims"] if not scope or claim["workflow"] == scope]
    if not queries:
        return result(UNKNOWN, "missing_target_offering")

    pairs, matches = _pairs(target, candidate, queries)
    if matches:
        best = {}
        for match in matches:
            key = match["workflow"]
            quality = lambda row: (bool(row["buyer_segments"]), bool(row["markets"]))
            if key not in best or quality(match) > quality(best[key]):
                best[key] = match
        return result(DIRECT, "documented_offering_overlap", pairs, best.values())
    for status in (PARTIAL, UNKNOWN, REJECTED):
        entry = next((pair for pair in pairs if pair["status"] == status), None)
        if entry:
            if (status == REJECTED and candidate["claims"]
                    and all(pair["candidate"]["workflow"] != pair["target"]["workflow"] for pair in pairs)):
                return result(UNKNOWN, "no_documented_shared_workflow", pairs)
            return result(status, entry["reason"], pairs)
    reason = "no_documented_shared_workflow" if candidate["claims"] else "missing_candidate_offering"
    return result(UNKNOWN, reason)
