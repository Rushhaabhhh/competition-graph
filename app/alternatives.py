"""Find product alternatives on web comparison pages and rank provisional leads."""

import re
from urllib.parse import urlsplit

from spine import discovery, io, providers, sieve, verify

_COMPARISON = re.compile(r"\b(?:alternatives?|competitors?)\b", re.IGNORECASE)
_SECTION = re.compile(r"^#{2,5}\s+(.+)$")
_NUMBERED = re.compile(r"^\d{1,2}\\?[.)]\s+")
_LINK = re.compile(r"\[([^\]]+)\]\((https?://[^ )]+)\)")
_GENERIC = re.compile(
    r"^(?:what|why|how|when|which|who|add|see|read|learn|try|get|book|start|top|best|"
    r"key|additional|the|our|your|final|other|choose|looking|related|compare|my|yes|no|tl[;:]?dr)\b|"
    r"\b(?:features?|pros|cons|pricing|conclusion|summary|faq|alternatives?|competitors?|comparison|"
    r"overview|recommendations|takeaways|examples|references|considerations|limitations|resources|"
    r"introduction|reviews|differences|performance|use cases|frequently|comments|sponsored|"
    r"description|transcript|history|enquiries|latest commit|lower.cost options|final thoughts)\b",
    re.IGNORECASE,
)
_NOISE = re.compile(
    r"\b(?:job board|job listings?|recruitment agency|buying guide|write for us|"
    r"companies\s*run on|trusted by|growing companies|customer stories|"
    r"heading link|welcome to|post by|contenders|challengers)\b|[™®]",
    re.IGNORECASE,
)


def identity(value):
    """Normalize display names and product aliases for deduplication."""
    label = io.text(value)
    label = re.split(
        r"\s+\+\s+|\s+api\s+for\s+", label, maxsplit=1, flags=re.IGNORECASE
    )[0]
    label = re.sub(
        r"\s+(?:enterprise server|community edition)\s*$",
        "",
        label,
        flags=re.IGNORECASE,
    )
    return io.name_key(label)


def owner_candidates(name, cards):
    """Recognize an explicitly named known vendor at the start of a product label."""
    matches = [
        (len(card["name"]), key)
        for key, card in cards.items()
        if card.get("directory_source") != "discovered"
        and name.casefold().startswith(card["name"].casefold() + " ")
    ]
    longest = max((size for size, _ in matches), default=0)
    return {key for size, key in matches if size == longest}


def queries(target, limit):
    """Search the company and each of its distinct active product workflows."""
    queries = [f'"{target["name"]}" best alternatives competitors']
    workflows = set()
    for claim in target["claims"]:
        workflow = claim["workflow"]
        if workflow in workflows or claim.get("portfolio_scope") == "legacy":
            continue
        workflows.add(workflow)
        category = workflow.replace("-", " ")
        queries.append(f'"{claim["product"]}" {category} alternatives comparison')
    if len(queries) == 1:
        queries.append(f'"{target["name"]}" top 20 product alternatives')
    queries = list(dict.fromkeys(queries))
    if len(queries) <= limit:
        return queries
    if limit <= 2:
        return queries[:limit]
    # Sample across the portfolio when the provider budget cannot cover every workflow.
    return [
        queries[0],
        *(
            queries[1 + offset * (len(queries) - 2) // (limit - 2)]
            for offset in range(limit - 1)
        ),
    ]


def web_pages(token, query, timeout, limit):
    """Retrieve ranked Firecrawl web results with bounded comparison-page text."""
    response = providers._post(
        providers._FIRECRAWL,
        {
            "query": query,
            "limit": limit,
            "timeout": int(timeout * 900),
            "scrapeOptions": {"formats": ["markdown"], "onlyMainContent": True},
        },
        timeout,
        token,
    )
    if not isinstance(response, dict) or not response.get("success"):
        raise ValueError("Firecrawl comparison search failed")
    data = response.get("data")
    pages = data.get("web") if isinstance(data, dict) else None
    if not isinstance(pages, list):
        raise TypeError("Firecrawl comparison search lacked web results")
    return [
        {
            "title": row.get("title"),
            "url": row.get("url"),
            "markdown": row["markdown"][:42000],
        }
        for row in pages
        if isinstance(row, dict) and isinstance(row.get("markdown"), str)
    ]


def extract(page, target_name, *, offering_terms=(), target_aliases=()):
    """Yield named entries with nearby text from a target-specific comparison."""
    url = page.get("url")
    if (
        not isinstance(url, str)
        or not url.startswith(("https://", "http://"))
        or not io.host(url)
    ):
        return
    hostname = io.host(url)
    if isinstance(page.get("catalog_entries"), list):
        # These records are projections of inspected directory headings, carrying only
        # the source's named candidates. They remain unverified leads.
        for order, name in enumerate(page["catalog_entries"], start=1):
            if (
                isinstance(name, str)
                and identity(name) != identity(target_name)
                and not _NOISE.search(name)
            ):
                yield {
                    "name": name,
                    "domain": None,
                    "source_url": url,
                    "quote": name,
                    "order": order,
                    "workflow": page.get("workflow"),
                }
        return
    if io.root_domain(hostname) in {
        "youtube.com",
        "quora.com",
        "github.com",
        "reddit.com",
    } or hostname.startswith(("community.", "forum.", "forums.")):
        return
    markdown = page["markdown"]
    lines = markdown.splitlines()
    path = urlsplit(url).path
    titles = [io.text(page.get("title")), path.replace("-", " ")]
    titles.extend(line for line in lines[:50] if line.startswith("# "))
    names = [target_name, *target_aliases]
    if not any(
        _COMPARISON.search(title)
        and any(
            len(identity(name)) >= 4 and identity(name) in identity(title)
            for name in names
        )
        for title in titles
    ):
        return
    # A review category can list vendors from an unrelated line of a diversified company.
    if "/vendor/" in path and offering_terms:
        title_words = set(discovery.tokens(" ".join(titles)))
        if not title_words.intersection(offering_terms):
            return
    entries = []
    for pos, line in enumerate(lines):
        heading = _SECTION.match(line.strip())
        if not heading:
            continue
        label = heading[1].strip("*_` ")
        numbered = _NUMBERED.match(label)
        label = _NUMBERED.sub("", label)
        links = _LINK.findall(label)
        label = _LINK.sub(r"\1", label).strip("*_` ")
        label = re.split(
            r"\s+[–—|:-]\s+|:\s+|\s+\((?:best|ideal)\b",
            label,
            maxsplit=1,
            flags=re.IGNORECASE,
        )[0].strip()
        label = re.split(
            r"\s+\((?:formerly|previously)\b", label, maxsplit=1, flags=re.IGNORECASE
        )[0]
        label = re.sub(
            r"\s*opens in a new tab(?: or window)?$", "", label, flags=re.IGNORECASE
        )
        key = identity(label)
        if (
            len(key) < 3
            or len(label.split()) > 7
            or len(label) > 75
            or _GENERIC.search(label)
            or _NOISE.search(label)
            or identity(target_name) in key
            or "?" in label
            or (not numbered and not links and not re.search(r"[A-Z]", label))
        ):
            continue
        paragraph = []
        for context in lines[pos + 1 : pos + 30]:
            context = context.strip()
            if context.startswith("#"):
                break
            if len(context) < 35 or context.startswith(("![", "|", "[![", "<")):
                continue
            context = io.text(_LINK.sub(r"\1", context)).strip("* ")
            if len(context) >= 32 and not _NOISE.search(context):
                paragraph.append(context[:290])
        if not paragraph or (
            not numbered
            and not links
            and not any(identity(label) in identity(context) for context in paragraph)
        ):
            continue
        # Numbered siblings identify list entries on pages that also contain nested commentary.
        depth = line.strip().index(" ")
        domain = io.host(links[0][1]) if links else None
        if domain and io.root_domain(domain) == io.root_domain(io.host(url)):
            domain = None

        def support_score(context, name=label):
            return (
                len(set(discovery.tokens(context)).intersection(offering_terms)),
                identity(name) in identity(context),
            )

        entries.append(
            (depth, bool(numbered), label, domain, max(paragraph, key=support_score))
        )

    numbered_depths = [depth for depth, numbered, *_ in entries if numbered]
    if numbered_depths:
        depth = min(numbered_depths)
        entries = [entry for entry in entries if entry[0] == depth and entry[1]]
    else:
        common_depth = min((entry[0] for entry in entries), default=0)
        entries = [entry for entry in entries if entry[0] == common_depth]
    if len(entries) < 2:
        return
    for order, (_, _, label, domain, quote) in enumerate(entries, start=1):
        for name in re.split(r"\s+/\s+", label):
            yield {
                "name": name,
                "domain": domain,
                "source_url": url,
                "quote": quote,
                "order": order,
                "workflow": page.get("workflow"),
            }


def fallback_rows(target, pool, pages, inventory, excluded, shown, limit, classify):
    """Return evidence-ranked alternatives from explicit comparison or relevant local leads."""
    if limit <= 0:
        return []
    target_key = identity(target["name"])
    aliases = {}
    for card in inventory.cards.values():
        for name in [card["name"], *(claim["product"] for claim in card["claims"])]:
            key = identity(name)
            if key:
                aliases.setdefault(key, set()).add(card["company_id"])

    used = {target_key}
    for row in shown:
        used.add(identity(row["name"]))
        used.update(
            identity(match.get("candidate_product")) for match in row["matches"]
        )
    blocked = {target["company_id"], *excluded}
    for company_id in blocked:
        card = inventory.cards[company_id]
        used.add(identity(card["name"]))
        used.update(identity(claim.get("product")) for claim in card["claims"])
    blocked_groups = {inventory.cards[key].get("group_id") for key in blocked} - {None}
    blocked_domains = {inventory.cards[key].get("domain") for key in blocked} - {None}
    blocked_names = [
        inventory.cards[key]["name"].casefold() + " "
        for key in blocked
        if len(identity(inventory.cards[key]["name"])) >= 5
    ]
    workflows = {
        entry["workflow"] for entry in inventory.labels[target["company_id"]]["product"]
    }
    target_terms = set(
        discovery.tokens(
            " ".join(
                f"{claim['workflow']} {claim['quote']}" for claim in target["claims"]
            )
            or target["context"]
        )
    ) - set(discovery.tokens(target["name"]))
    comparison = {}
    for page in pages:
        for item in extract(
            page,
            target["name"],
            offering_terms=target_terms if target["claims"] else (),
            target_aliases=[claim["product"] for claim in target["claims"]],
        ):
            key = identity(item["name"])
            if (
                key in used
                or item["domain"] in blocked_domains
                or any(
                    item["name"].casefold().startswith(name) for name in blocked_names
                )
            ):
                continue
            row = comparison.setdefault(key, {**item, "sources": {}})
            publisher = io.root_domain(io.host(item["source_url"]))
            if publisher not in row["sources"]:
                row["sources"][publisher] = item

    eligible = []
    shown_ids = {row.get("id") for row in shown}
    for key, row in comparison.items():
        if any(
            len(existing) >= 7
            and min(len(key), len(existing)) >= 7
            and (key.endswith(existing) or existing.endswith(key))
            for existing in used
        ):
            continue
        company_ids = aliases.get(key, set()) | inventory.lookups["domain"].get(
            row["domain"], set()
        )
        owners = owner_candidates(row["name"], inventory.cards)
        if owners:
            company_ids = owners
        if not company_ids:
            # A comparison may shorten an existing product name or add a vendor prefix.
            company_ids = {
                cid
                for alias, ids in aliases.items()
                if len(alias) >= 7
                and min(len(alias), len(key)) >= 7
                and (alias.endswith(key) or key.endswith(alias))
                for cid in ids
            }
        if any(
            cid in blocked
            or inventory.cards[cid].get("group_id") in blocked_groups
            or inventory.cards[cid].get("liveness_status") == "registered_inactive"
            or verify._family(target, inventory.cards[cid])
            or classify(cid) == sieve.REJECTED
            for cid in company_ids
        ):
            used.add(key)
            continue
        canonical = (
            inventory.cards[next(iter(company_ids))] if len(company_ids) == 1 else None
        )
        if canonical and canonical["company_id"] in shown_ids:
            continue
        sources = list(row["sources"].values())
        overlap = len(
            target_terms
            & set(discovery.tokens(" ".join(item["quote"] for item in sources)))
        )
        rank_score = sum(1 / (12 + item["order"]) for item in sources)
        eligible.append(
            (
                len(sources),
                overlap,
                rank_score,
                key,
                {
                    "id": canonical["company_id"] if canonical else f"discovered:{key}",
                    "name": canonical["name"] if canonical else row["name"],
                    "status": "unverified",
                    "product_alias": row["name"] if canonical else None,
                    "reason": "Listed as an alternative in a web comparison. Product fit still needs verification.",
                    "workflows": sorted(
                        {item["workflow"] for item in sources if item.get("workflow")}
                    ),
                    "sources": [
                        {"url": item["source_url"], "quote": item["quote"]}
                        for item in sources
                    ],
                },
            )
        )
    eligible.sort(key=lambda row: (not row[1], -row[0], -row[1], -row[2], row[3]))
    result = []
    by_id = {}
    for _, _, _, key, row in eligible:
        if key not in used:
            if row["id"] in by_id:
                previous = by_id[row["id"]]
                previous["sources"].extend(
                    source
                    for source in row["sources"]
                    if source not in previous["sources"]
                )
                previous["workflows"] = sorted(
                    set(previous["workflows"]) | set(row["workflows"])
                )
            else:
                result.append(row)
                by_id[row["id"]] = row
            used.add(key)
    for lead in pool:
        company_id = lead["company_id"]
        card = inventory.cards[company_id]
        key = identity(card["name"])
        if (
            key in used
            or company_id in blocked
            or company_id in by_id
            or company_id in shown_ids
            or card.get("group_id") in blocked_groups
        ):
            continue
        if (
            _NOISE.search(card["name"])
            or card.get("liveness_status") == "registered_inactive"
        ):
            continue
        if card.get("domain") in blocked_domains or verify._family(target, card):
            continue
        status = classify(company_id)
        if status not in (sieve.UNKNOWN, sieve.PARTIAL):
            continue
        routes = {signal["route"] for signal in lead["channels"]}
        shared = workflows & {label["workflow"] for label in lead["labels"]["product"]}
        if not (
            routes
            & {
                "web",
                "comparison",
                "disclosed_competitors",
                "product_alternative_leads",
            }
            or (shared and card["identity_status"] == "evidence")
        ):
            continue
        result.append(
            {
                "id": company_id,
                "name": card["name"],
                "status": "doubtful",
                "workflows": sorted(shared),
                "reason": (
                    "Related offering: "
                    + ", ".join(sorted(shared)).replace("-", " ")
                    + "."
                    if shared
                    else "Related discovery lead with incomplete product evidence."
                ),
                "sources": [
                    {"url": url, "quote": ""}
                    for url in dict.fromkeys(
                        signal["source_url"]
                        for signal in lead["channels"]
                        if signal.get("source_url")
                    )
                ],
            }
        )
        used.add(key)
    return result[:limit]
