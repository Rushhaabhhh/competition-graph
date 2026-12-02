"""Source-scoped industry feature adapters; categories are retrieval hints, not scores."""

import json
import re
from pathlib import Path

from spine import io

from . import categories

CONFIG = json.loads(
    (Path(__file__).resolve().parents[1] / "config/domains.json").read_text()
)
for _category in categories.CONFIG["categories"].values():
    if "domain" in _category:
        _domain = CONFIG["domains"].get(_category["domain"])
        if _domain is None or not set(_category["core_facets"]) <= set(
            _domain["critical"]
        ):
            raise ValueError(
                "Product taxonomy refers to an unknown domain or critical facet"
            )


def normalized(values):
    if isinstance(values, str):
        values = [values]
    return {io.text(v).casefold() for v in values or [] if io.text(v)}


def substitution_tasks(claim):
    """Read leaf-specific buying tasks from the cited product passage."""
    rules = CONFIG.get("substitution_tasks", {}).get(claim.get("category_id"), {})
    return {
        task
        for task, pattern in rules.items()
        if re.search(pattern, claim.get("quote", ""), re.IGNORECASE)
    }


def describe(claim):
    """Extract lifecycle features only from a cited offering title and excerpt."""
    text = " ".join([claim.get("product", ""), claim.get("quote", "")])
    category, _ = categories.resolve(claim)
    domain = (
        categories.CONFIG["categories"][category]["domain"]
        if category
        else claim.get("comparison_domain")
    )
    if domain not in CONFIG["domains"]:
        domain = CONFIG.get("workflow_domains", {}).get(claim.get("workflow")) or next(
            (
                key
                for key, pattern in CONFIG["domain_patterns"].items()
                if re.search(pattern, text, re.IGNORECASE)
            ),
            "generic",
        )
    facets = {k: sorted(normalized(v)) for k, v in claim.get("facets", {}).items() if v}
    for facet, rules in CONFIG.get("category_facets", {}).get(category, {}).items():
        values = [
            value
            for value, pattern in rules.items()
            if re.search(pattern, text, re.IGNORECASE)
        ]
        if values:
            facets.setdefault(facet, values)
    stages = list(facets.get("lifecycle", []))
    if domain == "it_services":
        stages = stages or sorted(
            set(stages)
            | {
                key
                for key, rule in CONFIG["service_stages"].items()
                if re.search(rule["pattern"], text, re.IGNORECASE)
            }
        )
        if stages:
            facets.setdefault("lifecycle", stages)
        if re.search(r"applications?|software", text, re.IGNORECASE):
            facets.setdefault("service_scope", ["business_applications"])
    if domain == "creative":
        scoped_tools = {
            "raster_layers": "creative/photo-editing",
            "raster_masks": "creative/photo-editing",
            "geometry_modeling": "creative/3d-content",
            "color_grading": "creative/video-editing",
            "audio_post": "creative/video-editing",
            "pdf_ocr": "creative/pdf-editing",
            "pdf_redaction": "creative/pdf-editing",
            "pdf_forms": "creative/pdf-editing",
        }
        tools = [
            key
            for key, pattern in CONFIG["tool_patterns"].items()
            if scoped_tools.get(key, category) == category
            if re.search(pattern, text, re.IGNORECASE)
        ]
        if tools:
            facets.setdefault("tools", tools)
    if claim.get("capabilities"):
        facets.setdefault("capabilities", sorted(normalized(claim["capabilities"])))
    # Only literal actions in a cited product excerpt may supply sparse features.
    # The workflow/category identifier itself is deliberately not inspected.
    extracted = [
        key
        for key, pattern in CONFIG.get("capability_patterns", {}).items()
        if key in CONFIG.get("category_capabilities", {}).get(category, [])
        if re.search(pattern, claim.get("quote", ""), re.IGNORECASE)
    ]
    if extracted:
        facets["capabilities"] = sorted(
            set(facets.get("capabilities", [])) | set(extracted)
        )
    allowed = CONFIG.get("category_capabilities", {}).get(category)
    if allowed is not None and "capabilities" in facets:
        facets["capabilities"] = sorted(set(facets["capabilities"]) & set(allowed))
    if claim.get("use_cases"):
        facets.setdefault("use_cases", sorted(normalized(claim["use_cases"])))
    if claim.get("delivery_mode"):
        facets.setdefault(
            "deployment" if domain == "databases" else "delivery",
            [claim["delivery_mode"]],
        )
    if claim.get("technologies"):
        facets.setdefault("technology", sorted(normalized(claim["technologies"])))
    segments = claim.get("segments") or (
        ["it-services/" + stage for stage in stages] if stages else [claim["workflow"]]
    )
    return {
        "domain": domain,
        "facets": facets,
        "segments": segments,
        "stages": stages,
        "critical": CONFIG["domains"][domain]["critical"],
    }


def label(key):
    """Render business labels without leaking internal taxonomy version identifiers."""
    if key.startswith("it-services/"):
        return (
            CONFIG["service_stages"]
            .get(key.split("/")[-1], {})
            .get("label", "IT services")
        )
    if key in CONFIG["category_labels"]:
        return CONFIG["category_labels"][key]
    tail = key.rsplit("/", 1)[-1]
    if tail == "it_services_delivery":
        return "IT services — scope not yet specified"
    return tail.replace("_", " ").replace("-", " ").capitalize()


def compare(left, right):
    """Compare critical facets with a fixed denominator and explicit unknowns."""
    a, b = describe(left), describe(right)
    if a["domain"] != b["domain"]:
        return {
            "value": None,
            "coverage": 0,
            "matched_weight": 0,
            "related": False,
            "facets": [],
            "left": a,
            "right": b,
        }
    measured = matched = 0.0
    details = []
    for name, weight in a["critical"].items():
        first, second = (
            normalized(a["facets"].get(name)),
            normalized(b["facets"].get(name)),
        )
        expanded = set(second)
        for token in second:
            expanded.update(
                CONFIG.get("facet_subsumption", {}).get(name, {}).get(token, [])
            )
        value = len(first & expanded) / len(first) if first and second else None
        if value is not None:
            measured += weight
            matched += weight * value
        details.append(
            {
                "name": name,
                "value": value,
                "weight": weight,
                "target": sorted(first),
                "candidate": sorted(second),
            }
        )
    related = bool(set(a["stages"]) & set(b["stages"])) or any(
        x in a["stages"] and y in b["stages"] or y in a["stages"] and x in b["stages"]
        for x, y in CONFIG["service_related"]
    )
    return {
        "value": matched / measured if measured else None,
        "coverage": measured,
        "matched_weight": matched,
        "related": related,
        "facets": details,
        "left": a,
        "right": b,
    }
