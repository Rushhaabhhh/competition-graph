"""Score verified business offerings and observed or curated hiring profiles.

Business orders verified business-line coverage before buyer, market and text signals. Talent uses
skill, role, and seniority overlap. Optional local models rerank each track.
"""
import math
import re
from collections import Counter
from itertools import chain

import src.profiling.catalog as catalog
import src.profiling.company_details as company_details
import src.storage.db as db
import src.profiling.evidence as evidence
import src.discovery.providers as providers
from src.discovery import verifier
from src.profiling import business_lines

CONFIG = {
    "talent": {"skills": 0.45, "roles": 0.20, "seniority": 0.15, "cosine": 0.20},
    "k1": 1.5, "b": 0.75,
    "target": 25,
}
_WORD = re.compile(r"[a-z0-9]+")


def _tok(text):
    return _WORD.findall(text.lower())


def _doc(p, *, business=False):
    parts = [p.get("industry") or "", p.get("sector") or "",
             " ".join(o["name"] for o in p.get("offerings", [])),
             " ".join(p.get("capabilities", [])),
             p.get("business_model") or ""]
    if business:
        parts.append(company_details.business_context(p))
    return _tok(" ".join(parts))


# ---------- vector-space helpers ----------

def _idf(corpus_tokens):
    N = len(corpus_tokens)
    df = Counter()
    for toks in corpus_tokens:
        for t in set(toks):
            df[t] += 1
    return {t: math.log(1 + N / (1 + c)) for t, c in df.items()}, df, N


def _tfidf_vec(toks, idf):
    tf = Counter(toks)
    return {t: (c / len(toks)) * idf.get(t, 0.0) for t, c in tf.items()} if toks else {}


def _cosine(a, b):
    if not a or not b:
        return 0.0
    common = set(a) & set(b)
    num = sum(a[t] * b[t] for t in common)
    na = math.sqrt(sum(v * v for v in a.values()))
    nb = math.sqrt(sum(v * v for v in b.values()))
    return num / (na * nb) if na and nb else 0.0


def _bm25(query_toks, doc_toks, idf, avgdl, k1, b):
    tf = Counter(doc_toks)
    dl = len(doc_toks) or 1
    s = 0.0
    for t in set(query_toks):
        if t not in tf:
            continue
        f = tf[t]
        s += idf.get(t, 0.0) * (f * (k1 + 1)) / (f + k1 * (1 - b + b * dl / avgdl))
    return s


def _set_jaccard(a, b):
    a, b = set(x.lower() for x in a or []), set(x.lower() for x in b or [])
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


# ---------- pool ----------

def _extend_profile(local, remote):
    if not local:
        return remote
    if not remote or remote.get("unavailable"):
        return local
    merged = {**local}
    same_identity = (
        not local.get("website") or not remote.get("website")
        or evidence.same_site(evidence.host(local["website"]), evidence.host(remote["website"]))
    )
    if same_identity and not local.get("offerings"):
        for key in ("offerings", "offering", "sector", "industry", "customer_type", "business_model", "capabilities", "evidence"):
            if remote.get(key):
                merged[key] = remote[key]
        for field in ("website", "provider"):
            if remote.get(field):
                merged[field] = remote[field]
        if remote.get("geography"):
            merged["geography"] = sorted(set(local.get("geography", [])) | set(remote["geography"]))
    if same_identity and remote.get("offerings"):
        verified = verifier.public_offerings(remote)
        if verified:
            if not merged.get("website"):
                merged["website"] = remote["website"]
            by_tag = {item["name"]: item for item in merged.get("offerings", [])}
            existing_verified = {item["name"] for item in verifier.public_offerings(merged)}
            for item in verified:
                if (item["name"] not in existing_verified
                        or (verifier.owned_product(remote, item)
                            and not verifier.owned_product(merged, by_tag[item["name"]]))):
                    by_tag[item["name"]] = {**by_tag.get(item["name"], {}), **item}
            merged["offerings"] = list(by_tag.values())
    if not local.get("skills") and remote.get("skills") and local.get("hiring_evidence") != "observed":
        for field in (
            "skills", "roles", "seniority", "hiring_evidence", "hiring_source_url",
            "hiring_snapshot_date", "posting_count", "career_site", "hiring_geography",
            "skill_counts", "role_seniority",
        ):
            if field in remote:
                merged[field] = remote[field]
    return merged


def build_pool(con, input_name, allow_web=False, diagnostics=None, *, track="business", round_number=0,
               known_pool=None, attempted=None, input_profile=None, business_leads=None, enrich_limit=12,
               scope=None, target_lookup=None, discovery_sources=None):
    """Reuse the shared local pool and extend it with candidates for one track."""
    key = db.canonical(input_name)
    if known_pool is None:
        local = {db.canonical(p["name"]): p for p in catalog.local_pool(con, input_name)}
        ip = _extend_profile(local.pop(key, None), input_profile)
    else:
        local = known_pool.copy()
        ip = input_profile
    if ip is None:
        ip = {"name": input_name, "offerings": [], "skills": []}

    def has_evidence(profile):
        if track == "business":
            return bool(verifier.public_offerings(profile))
        return bool(profile.get("skills"))

    if allow_web:
        if attempted is None:
            attempted = set()
        needs_target_lookup = (
            verifier.profile_completeness(ip, scope=scope)["needs_enrichment"]
            if track == "business" else not has_evidence(ip)
        )
        if needs_target_lookup and key not in attempted and not providers.budget_exhausted():
            attempted.add(key)
            if track == "business":
                remote = providers.enrich_company(
                    con, input_name, diagnostics=diagnostics,
                    portfolio=verifier.profile_completeness(ip, scope=scope),
                )
                if target_lookup is not None:
                    target_lookup["status"] = remote.get("lookup_status", "unavailable" if remote.get("unavailable") else "retrieved")
            else:
                remote = providers.enrich_company(con, input_name, prefer_talent=True, diagnostics=diagnostics)
            ip = _extend_profile(ip, remote)
        if providers.budget_exhausted() or (track == "talent" and not has_evidence(ip)):
            return ip, unique_candidates(ip, local.values())
        def needs_enrichment(candidate_id):
            if candidate_id == key or candidate_id in attempted:
                return False
            profile = local.get(candidate_id, {})
            if track == "business":
                return not any(verifier.owned_product(profile, claim) for claim in verifier.public_offerings(profile))
            return not has_evidence(profile)

        pending = business_leads if track == "business" else None
        if pending is None or not any(needs_enrichment(candidate_id) for candidate_id in pending):
            limit = providers.BUSINESS_POOL_TARGET if track == "business" else 120
            candidates = providers.discover_candidates(
                con, ip, limit=limit, allow_web=True, diagnostics=diagnostics,
                track=track, round_number=round_number, scope=scope, provenance=discovery_sources,
            )
            if pending is not None:
                for name in candidates:
                    pending.setdefault(db.canonical(name), name)
        if pending is not None:
            candidates = pending.values()
        enriched = 0
        for name in candidates:
            candidate_id = db.canonical(name)
            if not needs_enrichment(candidate_id):
                continue
            if providers.budget_exhausted() or enriched >= enrich_limit:
                break
            attempted.add(candidate_id)
            enriched += 1
            fetched = providers.enrich_company(con, name, prefer_talent=track == "talent", diagnostics=diagnostics)
            if fetched.get("unavailable"):
                continue
            local[candidate_id] = _extend_profile(local.get(candidate_id), fetched)
    return ip, unique_candidates(ip, local.values())


def unique_candidates(ip, candidates):
    """Exclude the input and collapse matches on canonical name or website."""
    key = db.canonical(ip["name"])
    input_site = evidence.host(ip.get("website"))
    pool = []
    visited_domains = set()
    visited_names = set()
    for profile in candidates:
        candidate_id = db.canonical(profile["name"])
        site = evidence.host(profile.get("website"))
        if candidate_id == key or candidate_id in visited_names or evidence.same_site(input_site, site):
            continue
        if site and any(evidence.same_site(site, seen) for seen in visited_domains):
            continue
        if site:
            visited_domains.add(site)
        visited_names.add(candidate_id)
        pool.append(profile)
    return pool


# ---------- business ranking ----------

def _group_candidates(decisions, *, include_substitutes):
    """Roll up branches that have a reviewed common owner."""
    groups = {}
    for decision in decisions:
        matches = tuple(pair for pair in decision.matches if include_substitutes or pair.company_eligible)
        if not matches:
            continue
        company = decision.candidate
        owner = company.get("corporate_group_id")
        key = ("owner", owner) if owner else ("company", company["name"])
        groups.setdefault(key, []).append((company, matches))
    for items in groups.values():
        representative, _ = min(items, key=lambda item: (
            -sum(match.query["weight"] for match in item[1]), item[0]["name"],
        ))
        yield representative, items


def _scope_weights(offers):
    """Count a reviewed workflow once within its business line."""
    weights = {}
    for offer in offers:
        key = offer.get("workflow") or offer["name"]
        weights[key] = max(weights.get(key, 0), offer["weight"])
    return weights


def _buyer_segments(pairs):
    overlaps = []
    for _, match in pairs:
        left = set(match.query.get("buyer_segments") or [])
        right = set(match.candidate.get("buyer_segments") or [])
        if left and right:
            overlaps.append(_set_jaccard(left, right))
    return max(overlaps, default=None)


def _scope_features(pairs):
    markets = [match.market_overlap for _, match in pairs if match.market_overlap is not None]
    return {
        "shared_offerings": sorted({match.query["name"] for _, match in pairs}),
        "market_status": "documented overlap" if markets else "unknown",
        "market_overlap": round(max(markets), 3) if markets else None,
        "customer_sim": max(match.buyer_compatibility for _, match in pairs),
        "buyer_segment_overlap": _buyer_segments(pairs),
        "verified_offerings": [dict(match.proof(), company=name) for name, match in pairs],
        "buyer_evidence": ("shared buyer segment" if any(match.buyer_segments for _, match in pairs)
                           else "compatible buyer types"),
    }


def _relationship(scopes, kind):
    """Describe the verified competitive relationship at the requested scope."""
    detailed = [line for line in scopes if any(
        pair["substitutability"] == "documented_product_overlap" for pair in line["verified_offerings"]
    )]
    if not detailed:
        cloud = any(line["id"] == "cloud-infrastructure" for line in scopes)
        return "infrastructure_substitute" if cloud else "functional_substitute"
    if kind == "company" and len(detailed) > 1:
        return "multi_line_competitor"
    return "feature_overlap" if kind == "feature" else "product_line_competitor"


def _relationship_evidence(profile, names, lines):
    names = {db.canonical(name) for name in names}
    disclosures = [
        lead["source_url"] for lead in profile.get("disclosed_competitors", [])
        if db.canonical(lead["name"]) in names
        and (not lead.get("business_lines") or set(lead["business_lines"]).intersection(lines))
    ]
    return {
        "basis": "product_evidence_and_competitor_disclosure" if disclosures else "first_party_product_evidence",
        "disclosure_urls": sorted(set(disclosures)),
    }


def business_order(row):
    """Use text as a tie-breaker after documented business signals."""
    detail = row["features"]
    market = detail["market_overlap"]
    return (
        detail.get("relationship") in ("infrastructure_substitute", "functional_substitute"),
        -row["score"], -len(detail.get("business_lines", [])),
        -(detail.get("buyer_segment_overlap") or 0.0), -detail["customer_sim"],
        market is None, -(market or 0.0),
        -(detail.get("cross_encoder") or 0.0), -(detail.get("dense_cosine") or 0.0),
        -(detail.get("bm25") or 0.0), -(detail.get("cosine") or 0.0), row["name"],
    )


def rank_business(ip, profiles, *, decisions=None, scope=None, include_substitutes=False):
    if decisions is None:
        decisions = verifier.decisions(ip, profiles, scope=scope)
    kind = (scope or {}).get("kind", "company")
    eligible = list(_group_candidates(decisions, include_substitutes=include_substitutes or kind != "company"))
    if not eligible:
        return []
    groups = business_lines.grouped_offerings(ip, scope=scope)
    line_weights = {line: _scope_weights(offers) for line, (_, offers) in groups.items()}
    portfolio_weight = sum(max(weights.values()) for weights in line_weights.values())
    qdoc = _doc(ip, business=True)
    corpus = [qdoc, *(_doc(company, business=True) for company, _ in eligible)]
    idf, _, _ = _idf(corpus)
    avgdl = sum(len(doc) for doc in corpus) / len(corpus)
    qvec = _tfidf_vec(qdoc, idf)
    verified_offers = list(chain.from_iterable(offers for _, offers in groups.values()))
    core = _scope_weights(offer for offer in verified_offers if offer.get("role") == "core")
    scored = []
    for (company, items), doc in zip(eligible, corpus[1:], strict=True):
        pairs = [(candidate["name"], match) for candidate, matches in items for match in matches]
        per_line = {}
        for name, match in pairs:
            line, _ = business_lines.line_for(match.query)
            per_line.setdefault(line, []).append((name, match))
        scopes = []
        for line, (label, _) in groups.items():
            if line not in per_line:
                continue
            matched = _scope_weights(match.query for _, match in per_line[line])
            total = line_weights[line]
            coverage = sum(matched.values()) / sum(total.values())
            scopes.append({"id": line, "label": label, "coverage": round(coverage, 4),
                           **_scope_features(per_line[line])})
        portfolio_coverage = sum(max(line_weights[scope["id"]].values()) * scope["coverage"]
                                 for scope in scopes) / portfolio_weight
        matched_core = {match.query.get("workflow") or match.query["name"] for _, match in pairs}
        core_coverage = (sum(weight for key, weight in core.items() if key in matched_core) / sum(core.values())
                         if core else 0.0)
        bm = _bm25(qdoc, doc, idf, avgdl, CONFIG["k1"], CONFIG["b"])
        score = round(portfolio_coverage, 4)
        labels = [scope["label"] for scope in scopes]
        scored.append({
            "name": company["name"], "score": score, "qualifies": True,
            "explanation": f"Documented overlap in {', '.join(labels)}. "
                           f"{len({match.query['name'] for _, match in pairs})} shared offering workflow(s).",
            "features": {
                **_scope_features(pairs), "business_lines": scopes, "portfolio_coverage": score,
                "target_scope": scope or {"kind": "company"},
                "relationship": _relationship(scopes, kind),
                "relationship_evidence": _relationship_evidence(
                    ip, [candidate["name"] for candidate, _ in items], {line["id"] for line in scopes},
                ),
                "core_offering_coverage": round(core_coverage, 4), "base_score": score,
                "bm25": round(bm / (bm + 3.0), 3),
                "cosine": round(_cosine(qvec, _tfidf_vec(doc, idf)), 3),
                "parent_company": company.get("corporate_parent"),
                "verified_brands": sorted(candidate["name"] for candidate, _ in items),
            },
        })
    return sorted(scored, key=business_order)


def rerank_business(scored, limit):
    """Keep the strongest eligible companies before expensive semantic checks."""
    return sorted((row for row in scored if row["qualifies"]), key=business_order)[:limit]


def scope_results(profile, scored, target):
    """Build separate views of verified candidates before any overall shortlist cap."""
    scopes = []
    for line, (label, _) in business_lines.grouped_offerings(profile).items():
        rows = []
        for row in scored:
            match = next((item for item in row["features"]["business_lines"] if item["id"] == line), None)
            if match is None:
                continue
            brands = sorted({claim["company"] for claim in match["verified_offerings"]})
            features = {**match, "business_lines": [match], "portfolio_coverage": match["coverage"],
                        "verified_brands": brands, "parent_company": row["features"]["parent_company"],
                        "relationship": _relationship([match], "business_unit"),
                        "relationship_evidence": _relationship_evidence(profile, brands, {line}),
                        "target_scope": {"kind": "business_unit", "id": line}}
            rows.append({**row, "name": brands[0], "score": match["coverage"], "features": features,
                         "explanation": f"Documented overlap in {label} through "
                                        f"{', '.join(match['shared_offerings'])}."})
        ordered = sorted(rows, key=business_order)
        scopes.append({
            "id": line, "label": label, "count": len(ordered),
            "results": [dict(row, rank=index) for index, row in enumerate(ordered[:target], 1)],
        })
    return scopes


# ---------- talent ranking ----------

def _skill_idf(profiles):
    corpus = [[s.lower() for s in p.get("skills", [])] for p in profiles]
    idf, _, _ = _idf(corpus)
    return idf


def rank_talent(ip, profiles):
    sidf = _skill_idf([ip] + profiles)
    corpus = [_doc(ip)] + [_doc(p) for p in profiles]
    tidf, _, _ = _idf(corpus)
    qvec = _tfidf_vec(_doc(ip), tidf)
    w = CONFIG["talent"]
    iskills = {s.lower() for s in ip.get("skills", [])}
    scored = []
    for p in profiles:
        pskills = {s.lower() for s in p.get("skills", [])}
        shared = iskills & pskills
        # idf-weighted skill overlap (discount ubiquitous skills)
        num = sum(sidf.get(s, 0) for s in shared)
        den = sum(sidf.get(s, 0) for s in (iskills | pskills)) or 1
        skill = num / den
        role_a = ip.get("roles") or {}
        role_b = p.get("roles") or {}
        roles = 1 - _dist(role_a, role_b) if role_a and role_b else 0.0
        level_a = ip.get("seniority") or {}
        level_b = p.get("seniority") or {}
        sen = 1 - _dist(level_a, level_b) if level_a and level_b else 0.0
        cos = _cosine(qvec, _tfidf_vec(_doc(p), tidf))
        score = w["skills"] * skill + w["roles"] * roles + w["seniority"] * sen + w["cosine"] * cos
        # spec: talent competition evidence = overlapping distinctive hiring skills
        qualifies = bool(shared) and all(
            item.get("provider") == "offline" or item.get("hiring_evidence") == "observed"
            for item in (ip, p)
        )
        observed = ip.get("hiring_evidence") == p.get("hiring_evidence") == "observed"
        evidence = "observed job postings" if observed else "inferred or curated hiring profiles"
        expl = (f"Competes for {len(shared)} skill(s): {', '.join(sorted(shared)[:4]) or '—'}; "
                f"role-mix sim {roles:.2f}, seniority sim {sen:.2f}. "
                f"Hiring evidence: {evidence}.")
        scored.append({"name": p["name"], "score": round(score, 4), "qualifies": qualifies,
                       "explanation": expl, "confidence": "medium" if observed else "low",
                       "features": {"skill_overlap": round(skill, 3),
                                    "role_sim": round(roles, 3), "seniority_sim": round(sen, 3),
                                    "cosine": round(cos, 3), "shared_skills": sorted(shared)[:6]}})
    scored.sort(key=lambda x: (-x["score"], x["name"]))
    return scored


def _dist(a, b):
    """Normalized L1 distance between two fraction dicts, in 0-1."""
    keys = set(a) | set(b)
    if not keys:
        return 1.0
    return min(1.0, sum(abs(a.get(k, 0) - b.get(k, 0)) for k in keys) / 2)


def rank_tracks(con, profile, candidates, *, model=None, business_decisions=None, scope=None):
    """Score both tracks using the same evidence gates for every ranking variant."""
    business = rank_business(profile, candidates, decisions=business_decisions, scope=scope)
    talent = rank_talent(profile, candidates)
    if model is not None:
        by_name = {row["name"]: row for row in candidates}
        business = model.dense(con, profile, by_name, business, "business", scope=scope)
        talent = model.dense(con, profile, by_name, talent, "talent")
    business = rerank_business(business, providers.BUSINESS_POOL_TARGET)
    if model is not None:
        business = model.cross(profile, by_name, business, "business", scope=scope)
        talent = model.cross(profile, by_name, talent, "talent")
    return business, talent


# ---------- order eligible results and report the initial-list shortfall ----------

def finalize(scored, target, *, track="business", include_additional=False):
    """Assign contiguous ranks and check the initial display target."""
    qualified = [row for row in scored if row["qualifies"]]
    blocker = None
    if len(qualified) < target:
        label = "Business competitors" if track == "business" else "Talent peers"
        blocker = f"{label}: {len(qualified)} of {target} qualified."

    rows = qualified if include_additional else qualified[:target]
    for i, row in enumerate(rows, 1):
        row["rank"] = i
    return rows, blocker
