"""Group verified offerings into reusable business lines."""

import re

# Specific tags still decide substitution. These groups organize discovery and results.
LINE_BY_OFFERING = {
    "cloud-iaas": ("cloud-infrastructure", "Cloud infrastructure"),
    "hosted-gpu-compute": ("cloud-infrastructure", "Cloud infrastructure"),
    "cloud-paas": ("cloud-infrastructure", "Cloud infrastructure"),
    "web-application-hosting": ("cloud-infrastructure", "Cloud infrastructure"),
    "self-managed-document-databases": ("operational-databases", "Operational databases"),
    "team-channel-messaging": ("collaboration", "Collaboration"),
    "business-productivity-suite": ("productivity-software", "Productivity software"),
    "erp-financial-close": ("enterprise-resource-planning", "Enterprise resource planning"),
    "agile-issue-tracking": ("developer-tools", "Developer tools"),
    "console-gaming": ("gaming-platforms", "Gaming platforms"),
    "desktop-operating-system": ("desktop-operating-systems", "Desktop operating systems"),
    "operational-document-database": ("operational-databases", "Operational databases"),
    "data-warehouse": ("data-and-analytics", "Data and analytics"),
    "vector-similarity-search": ("data-and-analytics", "Data and analytics"),
    "analytical-database": ("data-and-analytics", "Data and analytics"),
    "data-integration": ("data-and-analytics", "Data and analytics"),
    "data-streaming": ("data-and-analytics", "Data and analytics"),
    "distributed-sql-database": ("data-and-analytics", "Data and analytics"),
    "identity-access-management": ("security-and-identity", "Security and identity"),
    "endpoint-security": ("security-and-identity", "Security and identity"),
    "zero-trust-network-access": ("security-and-identity", "Security and identity"),
    "web-application-firewall": ("security-and-identity", "Security and identity"),
    "video-meetings": ("collaboration", "Collaboration"),
    "work-management": ("collaboration", "Collaboration"),
    "visual-collaboration": ("collaboration", "Collaboration"),
    "crm": ("sales-crm", "Sales CRM"),
    "sales-pipeline-crm": ("sales-crm", "Sales CRM"),
}


def line_for(offer):
    """Return a stable line ID and label for a specific verified offering."""
    key = offer.get("workflow") or offer["name"]
    known = LINE_BY_OFFERING.get(key) or LINE_BY_OFFERING.get(offer["name"])
    if known:
        return known
    label = key.rsplit("/", 1)[-1].replace("-", " ").replace("_", " ").capitalize()
    return key, label


def grouped_offerings(profile, *, scope=None):
    """Group input offerings, preferring reviewed core and higher-weight entries."""
    from src.discovery import verifier

    offers = sorted(verifier.public_offerings(profile, scope=scope, scoped=True), key=lambda item: (
        item.get("role") != "core", -item["weight"], item["name"],
    ))
    grouped = {}
    for offer in offers:
        line, label = line_for(offer)
        grouped.setdefault(line, (label, []))[1].append(offer)
    return grouped


def product_id(offer):
    """Use an explicit product identity for the scope; preserve punctuation distinctions."""
    name = offer.get("product_name")
    return re.sub(r"[^a-z0-9]+", "-", name.casefold()).strip("-") if name else None


def in_scope(profile, offer, scope=None):
    """Select the target claims that can support a match at the requested scope."""
    kind = (scope or {}).get("kind", "company")
    identifier = (scope or {}).get("id")
    if kind == "feature":
        return offer["name"] == identifier and offer.get("offering_role") == "secondary"
    if offer.get("offering_role") != "primary":
        return False
    if kind == "product":
        return product_id(offer) == identifier
    if kind == "business_unit":
        return line_for(offer)[0] == identifier
    if kind == "company":
        selected = profile.get("direct_competitor_scope")
        return selected is None or offer["name"] in selected
    return False


def search_scopes(claims):
    """Expose only scopes supported by current, owned product evidence."""
    scopes = {}
    for offer in claims:
        if offer.get("offering_role") == "primary" and product_id(offer):
            line, label = line_for(offer)
            scopes["business_unit", line] = label
            scopes["product", product_id(offer)] = offer["product_name"]
        if offer.get("offering_role") == "secondary" and product_id(offer):
            scopes["feature", offer["name"]] = f'{offer["product_name"]} · {offer["title"]}'
    return [{"kind": kind, "id": identifier, "label": label}
            for (kind, identifier), label in sorted(scopes.items())]
