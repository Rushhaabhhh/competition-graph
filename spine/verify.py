"""Verify direct business alternatives from the published evidence snapshot."""

from __future__ import annotations

import csv
from collections import Counter

from .build import rows
from .io import first_party


def resolve(connection, key):
    """Resolve a unique directory ID, LinkedIn slug, canonical ID, or company name."""
    choices = rows(connection, """SELECT r.* FROM readiness r JOIN company c USING(company_id)
        WHERE r.company_id=? OR CAST(r.directory_id AS VARCHAR)=?
           OR lower(r.name)=lower(?) OR c.resolved_linkedin_slug=?
        ORDER BY r.company_id""", [key] * 4)
    exact = next((row for row in choices if row["company_id"] == key), None)
    if exact:
        return exact
    if len(choices) != 1:
        raise ValueError(f"Unknown or ambiguous company: {key}. Use the canonical company ID.")
    return choices[0]


def _set(value):
    return {item.casefold().strip() for item in value or [] if item}


def _pair(left, right):
    if left["workflow"] != right["workflow"]:
        return False, "different_workflow"
    for field in ("entity_role", "delivery_mode"):
        if left[field] and right[field] and left[field] != right[field]:
            return False, f"different_{field}"
    buyers = left["buyer"], right["buyer"]
    if not all(buyers):
        return False, "missing_buyer_evidence"
    segments = _set(left["buyer_segments"]) & _set(right["buyer_segments"])
    if left["buyer_segments"] and right["buyer_segments"] and not segments:
        return False, "buyer_segments_do_not_overlap"
    if buyers[0] != buyers[1] and not ("B2B2C" in buyers and segments):
        return False, "buyer_types_do_not_overlap"
    if (left["category_level"] or right["category_level"]) and not (
        segments and _set(left["workloads"]) & _set(right["workloads"])
    ):
        return False, "category_overlap_only"
    required = "city" if "city" in (left["market_scope"], right["market_scope"]) else (
        "country" if "country" in (left["market_scope"], right["market_scope"]) else None
    )
    geography = "cities" if required == "city" else "countries"
    first, second = _set(left[geography]), _set(right[geography])
    if required and (not left["market_source_url"] or not right["market_source_url"] or not (first and second)):
        return False, "missing_market_evidence"
    if first and second and not first & second and "global" not in (first | second):
        return False, "market_overlap_unestablished"
    return True, "verified"


def _family(left, right):
    return (left["company_id"] == right["company_id"]
            or bool(left["group_id"] and left["group_id"] == right["group_id"])
            or first_party(left["domain"], right["domain"])
            or first_party(right["domain"], left["domain"]))


def _offerings(connection, company_id, scope=None):
    return rows(connection, """SELECT * FROM active_offering
        WHERE company_id=? AND (? IS NULL OR workflow=?)
        ORDER BY workflow,lower(product),source_url""", [company_id, scope, scope])


def match_proof(source, candidate):
    """Return the two source-backed claims for a verified workflow."""
    return {
        "workflow": source["workflow"], "target_product": source["product"], "candidate_product": candidate["product"],
        "target_source_url": source["source_url"], "candidate_source_url": candidate["source_url"],
        "target_quote": source["quote"], "candidate_quote": candidate["quote"],
        "target_observed_on": source["observed_on"], "candidate_observed_on": candidate["observed_on"],
        "buyer_types": [source["buyer"], candidate["buyer"]],
        "target_market_source_url": source["market_source_url"],
        "candidate_market_source_url": candidate["market_source_url"],
        "buyer_segments": sorted(_set(source["buyer_segments"]) & _set(candidate["buyer_segments"])),
        "markets": sorted((_set(source["cities"]) & _set(candidate["cities"]))
                          or (_set(source["countries"]) & _set(candidate["countries"]))),
    }


def verdict(target, candidate, scope=None):
    """Apply the same direct-competition sieve to every resolved company card."""
    if _family(target, candidate):
        return {"status": "rejected", "reason": "same_company_or_group", "matches": []}
    if candidate["liveness_status"] == "registered_inactive":
        return {"status": "rejected", "reason": "inactive_company", "matches": []}
    if target["identity_status"] != "evidence" or candidate["identity_status"] != "evidence":
        return {"status": "unverified", "reason": "missing_identity_evidence", "matches": []}
    queries = [claim for claim in target["claims"] if not scope or claim["workflow"] == scope]
    if not queries or not candidate["claims"]:
        reason = "missing_target_offering" if not queries else "missing_candidate_offering"
        return {"status": "unverified", "reason": reason, "matches": []}
    matches, reasons = {}, set()
    for source in queries:
        for offer in candidate["claims"]:
            if source["workflow"] != offer["workflow"]:
                continue
            passed, reason = _pair(source, offer)
            if passed:
                quote = match_proof(source, offer)
                previous = matches.get(source["workflow"])
                if not previous or (bool(quote["buyer_segments"]), bool(quote["markets"])) > (
                    bool(previous["buyer_segments"]), bool(previous["markets"])
                ):
                    matches[source["workflow"]] = quote
            else:
                reasons.add(reason)
    if matches:
        return {"status": "verified", "reason": "documented_offering_overlap", "matches": list(matches.values())}
    missing = not reasons or any(reason.startswith("missing") for reason in reasons)
    return {"status": "unverified" if missing else "rejected",
            "reason": ", ".join(sorted(reasons)) if reasons else "no_documented_shared_workflow", "matches": []}


def find(connection, company, *, scope=None, limit=25):
    """Retrieve by indexed workflow and admit only evidence-qualified direct competitors."""
    if not 1 <= limit <= 25:
        raise ValueError("limit must be between 1 and 25")
    target = resolve(connection, company)
    input_claims = _offerings(connection, target["company_id"], scope)
    by_workflow = {}
    for claim in input_claims:
        by_workflow.setdefault(claim["workflow"], []).append(claim)
    if not by_workflow:
        return {"target": target, "scope": scope, "results": [], "reason": "insufficient_target_evidence"}
    candidates = rows(connection, """SELECT o.*,r.name,r.group_id,r.domain,r.liveness_status
        FROM active_offering o JOIN readiness r USING(company_id)
        WHERE o.workflow IN (SELECT unnest(?)) AND o.company_id<>?
        ORDER BY o.company_id,o.workflow,lower(o.product)""", [sorted(by_workflow), target["company_id"]])
    grouped = {}
    for candidate in candidates:
        if _family(target, candidate):
            continue
        for source in by_workflow[candidate["workflow"]]:
            verified, _ = _pair(source, candidate)
            if not verified:
                continue
            entity = grouped.setdefault(candidate["company_id"], {
                "id": candidate["company_id"], "name": candidate["name"], "group_id": candidate["group_id"],
                "liveness": candidate["liveness_status"], "matches": {},
            })
            key = candidate["workflow"]
            entity["matches"].setdefault(key, match_proof(source, candidate))
    ordered = sorted(grouped.values(), key=lambda row: (
        -len(row["matches"]), -sum(bool(match["buyer_segments"]) for match in row["matches"].values()),
        row["name"].casefold(), row["id"],
    ))
    unique, result = set(), []
    for entry in ordered:
        group = entry.pop("group_id") or entry["id"]
        if group in unique:
            continue
        unique.add(group)
        matches = entry["matches"]
        result.append({**entry, "rank": len(result) + 1, "matches": list(matches.values()),
                       "documented_workflow_coverage": round(len(matches) / len(by_workflow), 4)})
        if len(result) == limit:
            break
    return {"target": target, "scope": scope, "results": result,
            "reason": None if result else "no_verified_candidates"}


def audit(connection, file):
    """Assess independently labeled pairs for evidence decidability, before ranking."""
    outcomes, details = Counter(), []
    with open(file, newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            scope = row.get("workflow") or None
            expected = (row.get("expected") or "direct").strip()
            if expected not in ("direct", "excluded", "undecidable"):
                raise ValueError(f"Invalid reference verdict: {expected}")
            try:
                left = resolve(connection, row["target"])
                right = resolve(connection, row["candidate"])
            except ValueError:
                reason, status = "unresolved_company", "insufficient"
            else:
                if _family(left, right):
                    reason, status = "same_family", "excluded"
                else:
                    left_claims = _offerings(connection, left["company_id"], scope)
                    right_claims = _offerings(connection, right["company_id"], scope)
                    reasons = {(admitted, reason) for a in left_claims for b in right_claims
                               if a["workflow"] == b["workflow"] for admitted, reason in [_pair(a, b)]}
                    contradictions = {reason for ok, reason in reasons if not ok and reason in {
                        "different_entity_role", "different_delivery_mode", "buyer_types_do_not_overlap",
                    }}
                    if any(ok for ok, _ in reasons):
                        reason, status = "shared_documented_workflow", "direct"
                    elif contradictions and len(contradictions) == len(reasons) and scope:
                        reason, status = sorted(contradictions)[0], "excluded"
                    else:
                        reason, status = ";".join(sorted(reason for _, reason in reasons)) or "insufficient_shared_evidence", "insufficient"
            outcomes[expected + ":" + status] += 1
            details.append({**row, "expected": expected, "actual": status, "reason": reason})
    decidable = [r for r in details if r["expected"] != "undecidable"]
    return {"pairs": len(details), "reference_decidable": len(decidable),
            "resolved": sum(r["actual"] != "insufficient" for r in decidable),
            "correct": sum(r["actual"] == r["expected"] for r in decidable),
            "outcomes": dict(outcomes), "details": details}
