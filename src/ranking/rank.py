"""Ranking engine (spec items 2, 4, 5, 6).

Business competitors: weighted offering overlap + customer/market overlap +
BM25 + local TF-IDF cosine, combined by a deterministic reranker. Requires
evidence of a substitutable offering for comparable customers.

Talent peers: role/skill fit (idf-discounted skills) + role/seniority mix
similarity. Directed mobility-flow graph + PageRank tier are used only where
authorized aggregate flow data exists; absent that, hiring-profile similarity
is used and confidence is reported lower (spec item 6).

Local models add dense similarity and cross-encoder scores to the same
eligible candidate lists.
"""
import json
import math
import re
import time
from collections import Counter

import src.profiling.catalog as catalog
import src.profiling.company_details as company_details
import src.storage.db as db
import src.profiling.evidence as evidence
import src.discovery.providers as providers

CONFIG = {
    "business": {"offering": 0.40, "customer": 0.12, "market": 0.10, "bm25": 0.18, "cosine": 0.20},
    "talent": {"skills": 0.45, "roles": 0.20, "seniority": 0.15, "cosine": 0.20},
    "min_offering_evidence": 0.15,   # weighted-overlap floor to qualify as substitutable
    "min_talent_evidence": 0.10,
    "k1": 1.5, "b": 0.75,
    "target": 25,
    "business_rerank_core_weight": 0.10,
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


def _wtags(p):
    """offering tag -> weight (max across entries)."""
    out = {}
    for o in p.get("offerings", []):
        out[o["name"]] = max(out.get(o["name"], 0), float(o.get("weight", 0.5)))
    return out


def _weighted_overlap(a, b):
    """Weighted Jaccard over offering tags."""
    if not a or not b:
        return 0.0
    keys = set(a) | set(b)
    inter = sum(min(a.get(k, 0), b.get(k, 0)) for k in keys)
    union = sum(max(a.get(k, 0), b.get(k, 0)) for k in keys)
    return inter / union if union else 0.0


def _set_jaccard(a, b):
    a, b = set(x.lower() for x in a or []), set(x.lower() for x in b or [])
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _customer_sim(a, b):
    if a not in {"B2B", "B2C", "B2B2C"} or b not in {"B2B", "B2C", "B2B2C"}:
        return 0.0
    return 1.0 if a == b else (0.5 if "B2B" in (a, b) and "B2B2C" in (a, b) else 0.0)


# ---------- pool ----------

def _extend_profile(local, remote):
    if not local:
        return remote
    if not remote or remote.get("unavailable"):
        return local
    merged = {**local}
    if not local.get("offerings"):
        for key in ("offerings", "offering", "sector", "industry", "customer_type", "business_model", "capabilities", "evidence"):
            if remote.get(key):
                merged[key] = remote[key]
        for field in ("website", "provider"):
            if remote.get(field):
                merged[field] = remote[field]
        if remote.get("geography"):
            merged["geography"] = sorted(set(local.get("geography", [])) | set(remote["geography"]))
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
               known_pool=None, attempted=None, input_profile=None, business_leads=None, enrich_limit=12):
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
    field = "offerings" if track == "business" else "skills"
    if allow_web:
        if attempted is None:
            attempted = set()
        if not ip.get(field) and key not in attempted:
            attempted.add(key)
            remote = providers.enrich_company(con, input_name, prefer_talent=track == "talent", diagnostics=diagnostics)
            ip = _extend_profile(ip, remote)
        if not ip.get(field) or providers.budget_exhausted():
            return ip, unique_candidates(ip, local.values())
        def needs_enrichment(candidate_id):
            return candidate_id != key and candidate_id not in attempted and not local.get(candidate_id, {}).get(field)

        pending = business_leads if track == "business" else None
        if pending is None or not any(needs_enrichment(candidate_id) for candidate_id in pending):
            limit = providers.BUSINESS_POOL_TARGET if track == "business" else 120
            candidates = providers.discover_candidates(
                con, ip, limit=limit, allow_web=True, diagnostics=diagnostics,
                track=track, round_number=round_number,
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


def _persist_candidates(con, ip, profiles):
    seed_co = db.get_company(con, ip["name"])
    sid = seed_co["id"] if seed_co else None
    for p in profiles:
        con.execute(
            """INSERT INTO candidates(seed_company_id,name,canonical_id,bucket,market,
               evidence_json,verified,source,created_at) VALUES(?,?,?,?,?,?,?,?,?)""",
            (sid, p["name"], db.canonical(p["name"]), p.get("industry"),
             (p.get("geography") or ["?"])[0], json.dumps(p.get("evidence")),
             1, p.get("provider", "?"), time.time()))
    con.commit()


# ---------- business ranking ----------

def _shared_offers(left, right):
    """Compare the buyer and known markets for each offering the companies share."""
    candidates = {offer["name"]: offer for offer in right.get("offerings", [])}
    matches = []
    for offer in left.get("offerings", []):
        if (peer := candidates.get(offer["name"])) is None:
            continue
        markets = set(offer.get("markets") or [])
        peer_markets = set(peer.get("markets") or [])
        if markets and peer_markets and not markets & peer_markets:
            continue
        left_buyer = offer.get("customer_type") or left.get("customer_type")
        right_buyer = peer.get("customer_type") or right.get("customer_type")
        if compatibility := _customer_sim(left_buyer, right_buyer):
            matches.append((offer["name"], compatibility, left_buyer, right_buyer, _set_jaccard(markets, peer_markets)))
    return matches


def rank_business(ip, profiles):
    corpus = [_doc(ip, business=True)] + [_doc(p, business=True) for p in profiles]
    idf, _, _ = _idf(corpus)
    avgdl = sum(len(d) for d in corpus) / len(corpus)
    qdoc = _doc(ip, business=True)
    qvec = _tfidf_vec(qdoc, idf)
    ia = _wtags(ip)
    w = CONFIG["business"]
    core = {item["name"]: ia[item["name"]] for item in ip.get("offerings", []) if item.get("role") == "core"}
    core_weight = sum(core.values())
    scored = []
    for p in profiles:
        d = _doc(p, business=True)
        off = _weighted_overlap(ia, _wtags(p))
        matches = _shared_offers(ip, p)
        best = max(matches, key=lambda row: (row[1], row[4]), default=None)
        cust = best[1] if best else _customer_sim(ip.get("customer_type"), p.get("customer_type"))
        mkt = max(_set_jaccard(ip.get("geography"), p.get("geography")), best[4] if best else 0.0)
        bm = _bm25(qdoc, d, idf, avgdl, CONFIG["k1"], CONFIG["b"])
        cos = _cosine(qvec, _tfidf_vec(d, idf))
        bm_n = bm / (bm + 3.0)  # squash to 0-1
        score = (w["offering"] * off + w["customer"] * cust + w["market"] * mkt +
                 w["bm25"] * bm_n + w["cosine"] * cos)
        shared = sorted((match[0] for match in matches), key=lambda t: (-(ia[t] + _wtags(p)[t]), t))
        core_coverage = sum(core.get(tag, 0) for tag in shared) / core_weight if core_weight else 0.0
        buyer_a, buyer_b = best[2:4] if best else (ip.get("customer_type"), p.get("customer_type"))
        # spec: require evidence of a substitutable offering for comparable customers
        qualifies = bool(shared) and cust > 0 and evidence.trusted_business(ip) and evidence.trusted_business(p)
        expl = (f"Shares {len(shared)} offering(s): {', '.join(shared[:4]) or '—'}; "
                f"{buyer_a or '?'}↔{buyer_b or '?'} customers; "
                f"offering-overlap {off:.2f}, text-cosine {cos:.2f}.")
        scored.append({"name": p["name"], "score": round(score, 4), "qualifies": qualifies,
                       "explanation": expl,
                       "features": {"offering_overlap": round(off, 3),
                                    "customer_sim": cust, "market_overlap": round(mkt, 3),
                                    "bm25": round(bm_n, 3), "cosine": round(cos, 3),
                                    "shared_offerings": shared[:6],
                                    "core_offering_coverage": round(core_coverage, 4)}})
    # deterministic reranker: score desc, then name for tie stability
    scored.sort(key=lambda x: (-x["score"], x["name"]))
    return scored


def rerank_business(scored, limit):
    """Rerank an eligible shortlist with a boost for matching core offerings."""
    shortlist = [row for row in scored if row["qualifies"]][:limit]
    weight = CONFIG["business_rerank_core_weight"]
    reranked = []
    for row in shortlist:
        base_score = row["score"]
        coverage = row["features"]["core_offering_coverage"]
        reranked.append({
            **row,
            "score": round((1 - weight) * base_score + weight * coverage, 4),
            "features": {**row["features"], "base_score": base_score},
            "explanation": f'{row["explanation"]} Matched {coverage:.0%} of the input’s core offering weight.',
        })
    return sorted(reranked, key=lambda row: (-row["score"], row["name"]))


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


def rank_tracks(con, profile, candidates, *, model=None):
    """Score both tracks using the same evidence gates for every ranking variant."""
    business = rank_business(profile, candidates)
    talent = rank_talent(profile, candidates)
    if model is not None:
        by_name = {row["name"]: row for row in candidates}
        business = model.dense(con, profile, by_name, business, "business")
        talent = model.dense(con, profile, by_name, talent, "talent")
    business = rerank_business(business, providers.BUSINESS_POOL_TARGET)
    if model is not None:
        business = model.cross(profile, by_name, business, "business")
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
