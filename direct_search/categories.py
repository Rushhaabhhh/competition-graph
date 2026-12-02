"""Fail-closed product categories and product-scoped attribute provenance."""

import hashlib
import json
from copy import deepcopy
from pathlib import Path

from spine import io

FILE = Path(__file__).resolve().parents[1] / "config/product_taxonomy.json"
CONFIG = json.loads(FILE.read_text())


def validate(config):
    """Reject invalid IDs, parent cycles and unscoped comparison permissions."""
    nodes = config["categories"]
    for key, node in nodes.items():
        seen = {key}
        parent = node.get("parent")
        while parent:
            if parent not in nodes or parent in seen:
                raise ValueError(f"Invalid product taxonomy ancestry: {key}")
            seen.add(parent)
            parent = nodes[parent].get("parent")
        if "domain" in node and not (
            node.get("customer_problem") and node.get("core_facets")
        ):
            raise ValueError(
                f"A comparison category needs a problem and core facets: {key}"
            )
    for key in config["workflow_categories"].values():
        if key not in nodes or "domain" not in nodes[key]:
            raise ValueError(f"Unknown product category: {key}")
    for rule in config["cross_category_relationships"]:
        if any(
            k not in nodes or "domain" not in nodes[k]
            for k in (rule["target"], rule["candidate"])
        ) or not rule.get("reason"):
            raise ValueError(
                "Cross-category permissions need valid leaves and an explanation"
            )


validate(CONFIG)


def product_id(claim):
    """Keep a product identity stable across workflow and evidence observations."""
    publisher = io.root_domain(io.host(claim.get("source_url", ""))) or "unknown"
    key = publisher + ":" + io.name_key(claim.get("product", ""))
    return "product:" + hashlib.sha256(key.encode()).hexdigest()[:24]


def is_capability(claim):
    """Keep feature-only claims outside the comparable offering inventory."""
    return claim.get("offering_kind") == "capability" or (
        claim.get("workflow") == "vector-similarity-search"
        and claim.get("offering_role") == "secondary"
    )


def resolve(claim):
    """Resolve a registered leaf; unknown IDs and conflicting labels fail closed."""
    mapped = CONFIG["workflow_categories"].get(claim.get("workflow"))
    explicit = claim.get("category_id")
    key = explicit or mapped
    node = CONFIG["categories"].get(key, {})
    if "domain" not in node:
        return None, "unknown_category"
    if explicit and mapped and explicit != mapped:
        return None, "category_workflow_conflict"
    domain = claim.get("comparison_domain")
    if domain and domain != "generic" and domain != node["domain"]:
        return None, "category_domain_conflict"
    problem = claim.get("customer_problem")
    if problem and problem != node["customer_problem"]:
        return None, "category_problem_conflict"
    return key, None


def bind(claim):
    """Copy attributes and attach them to this product, never a company-wide blob."""
    result = deepcopy(claim)
    expected = product_id(claim)
    key, error = resolve(claim)
    error = claim.get("category_error") or error
    if claim.get("product_id") not in (None, expected):
        error = "product_identity_conflict"
    for observation in result.get("observations", []):
        if observation.get("product_id") not in (None, expected):
            error = "attribute_product_conflict"
        observation["product_id"] = expected
    result["product_id"] = expected
    result["category_id"] = key
    result["category_error"] = error
    if key:
        result["customer_problem"] = CONFIG["categories"][key]["customer_problem"]
    return result


def registry(cards):
    """Anchor known named products to their source-inspected category assignments."""
    result = {}
    for card in cards.values():
        for claim in [*card.get("claims", []), *card.get("context_claims", [])]:
            category, error = resolve(claim)
            if not error and claim.get("source") == "reviewed_catalog":
                result.setdefault(product_id(claim), set()).add(category)
    return result


def prepare(cards, anchors=None):
    """Normalize warehouse and cached claims alike, retaining invalid facts for audit."""
    anchors = registry(cards) if anchors is None else anchors
    for card in cards.values():
        rejected = list(card.get("quarantined_claims", []))
        for field in ("claims", "context_claims"):
            accepted = []
            for raw in card.get(field, []):
                claim = bind(raw)
                known = anchors.get(claim["product_id"])
                if known and claim["category_id"] not in known:
                    claim["category_error"] = "product_category_conflict"
                if claim["category_error"]:
                    rejected.append(claim)
                else:
                    accepted.append(claim)
            card[field] = accepted
        card["quarantined_claims"] = list(
            {json.dumps(c, sort_keys=True, default=str): c for c in rejected}.values()
        )


def gate(left, right, row):
    """Check category/problem before capability comparison or competitive scoring."""
    a, error_a = resolve(left)
    b, error_b = resolve(right)
    result = {
        "passed": False,
        "reason": error_a or error_b,
        "target_category_id": a,
        "candidate_category_id": b,
        "category_match": None,
        "cross_category": False,
    }
    if left.get("category_error") or right.get("category_error"):
        result["reason"] = left.get("category_error") or right.get("category_error")
        return result
    if error_a or error_b:
        return result
    first, second = CONFIG["categories"][a], CONFIG["categories"][b]
    if a == b:
        result.update(
            passed=True, reason="same_normalized_category", category_match=1.0
        )
        return result
    # Sharing a parent, generic words or an LLM approval never permits a pair.
    rule = next(
        (
            r
            for r in CONFIG["cross_category_relationships"]
            if r["target"] == a and r["candidate"] == b
        ),
        None,
    )
    if not rule:
        result["reason"] = "incompatible_categories"
        return result
    for evidence in row.get("cross_category_evidence", []):
        if not evidence.get("explanation"):
            continue
        supported = all(
            evidence.get(side + "_product_id") == product_id(claim)
            and evidence.get(side + "_source_url") == claim.get("source_url")
            and isinstance(evidence.get(side + "_quote"), str)
            and len(evidence[side + "_quote"].strip()) >= 8
            and io.text(evidence[side + "_quote"]) in io.text(claim.get("quote"))
            for side, claim in (("target", left), ("candidate", right))
        )
        if supported:
            result.update(
                passed=True,
                reason=rule["reason"],
                cross_category=True,
                explanation=evidence["explanation"],
                evidence=evidence,
                same_problem=first["customer_problem"] == second["customer_problem"],
            )
            return result
    result["reason"] = "cross_category_substitution_unproven"
    return result
