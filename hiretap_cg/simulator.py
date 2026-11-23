"""Local candidate demo. The baseline approximates retrieval and uses the documented score."""
from collections import Counter
from datetime import date
from functools import lru_cache
from math import log, sqrt
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from .histories import canonical_market, canonical_role, employer_resolver, observations
from .profiles import key
from .releases import digest
from .replay import adjusted_order, candidate_adjustments
from .scopes import scope

MAX_WINDOW = 3000
PAGE_SIZE = 15
MAX_MOVEMENT = 5
MAX_BOOST = 4.0


def contextual_match(place, role_factor, seniority_factor):
    if place < 1 or not 0 < role_factor <= 1 or not 0 < seniority_factor <= 1:
        raise ValueError("Contextual Match inputs must be positive")
    return 100 * (61 / (60 + place)) ** .5 * role_factor ** .25 * seniority_factor ** .25


def canonical_skill(value):
    normalized = key(value)
    return {"k8s": "kubernetes", "js": "javascript"}.get(normalized, normalized)


@lru_cache(maxsize=4)
def load_candidate_pool(path, checksum, cutoff):
    path = Path(path)
    if path.stat().st_size > 64 * 1024**2 or digest(path) != checksum:
        raise ValueError("Demo candidates must match the synthetic release input")
    found = []
    with TemporaryDirectory() as folder:
        for profile in observations(path, Path(folder) / "observations.sqlite", date.fromisoformat(cutoff),
                                    "synthetic", Counter()):
            jobs = [job for job in profile["employment"] if job["start_date"] <= cutoff
                    and (not job.get("end_date") or job["end_date"] >= cutoff)]
            if len(jobs) != 1:
                continue
            job = jobs[0]
            skills = sorted({canonical_skill(skill) for skill in profile.get("profile_skills", []) if key(skill)})
            terms = set(key(job.get("title")).split()) | set(" ".join(skills).split())
            found.append((profile["candidate_id"], job, skills, terms))
    df = Counter(term for _, _, _, terms in found for term in terms)
    return found, {term: 1 + log((len(found) + 1) / (count + 1)) for term, count in df.items()}


def simulate(release, candidates_path, company, role="", market="", seniority="", skills="",
             hiring_company="", enabled="true", expected_version="", expected_taxonomy="", window_months="12", *, deadline_ms=30.):
    if release.manifest["evidence_source"] != "synthetic" or candidates_path is None:
        return {"error": "simulator_unavailable"}
    if enabled not in ("true", "false") or window_months != "12" or len(skills) > 400:
        raise ValueError("Invalid simulator settings")
    if not company or max(len(company), len(hiring_company)) > 180:
        raise ValueError("Company is required")
    role, market, band = scope(role, market, seniority)
    target = release.competitors(hiring_company or company, limit=1)
    if "error" in target:
        return target
    identity = target["company"]["company_id"]
    requested_markets = set(market.split("|")) if market else set()
    required = {canonical_skill(token) for token in skills.split(",") if key(token)}
    tokens = set(key(role).split()) | set(" ".join(required).split())
    pool, idf = load_candidate_pool(str(candidates_path), release.manifest["inputs"]["candidates_sha256"],
                                   release.manifest["as_of"])
    q_norm = sqrt(sum(idf.get(token, 1) ** 2 for token in tokens)) or 1.
    eligible = []
    resolve = employer_resolver(release.catalog)
    for candidate_id, job, known, terms in pool:
        if not required.issubset(known) or requested_markets and canonical_market(job.get("work_market")) not in requested_markets:
            continue
        square = sum(idf[term] ** 2 for term in terms)
        text = sum(idf[token] ** 2 for token in tokens & terms) / (q_norm * sqrt(square)) if square else 0.
        role_factor = 1. if not role or canonical_role(job.get("role_family") or job.get("title")) == role else .55
        current_band = job.get("seniority_band")
        seniority_factor = 1. if not band or band == current_band else .75 if current_band in (None, "unknown") else .65
        ref = job["employer_ref"]
        current = resolve(ref.get("company_id"), ref.get("slug"), ref.get("name"))
        profile = release.catalog.get(current) if current else None
        candidate = {"candidate_id": candidate_id, "current_company_id": current,
                     "employer": profile["name"] if profile else "", "title": job.get("title", ""),
                     "skills": known, "role_factor": role_factor, "seniority_factor": seniority_factor}
        eligible.append((-text, -role_factor, candidate_id, candidate))
    candidates = []
    for place, (_, _, _, item) in enumerate(sorted(eligible)[:MAX_WINDOW], 1):
        item["retrieval_place"] = place
        item["base_score"] = contextual_match(place, item["role_factor"], item["seniority_factor"])
        candidates.append(item)
    baseline = sorted(candidates, key=lambda item: (-item["base_score"], item["retrieval_place"]))
    started = perf_counter()
    bundle = release.context(identity, role, market, band)
    elapsed_ms = 1000 * (perf_counter() - started)
    if (expected_version and expected_version != release.manifest["snapshot_version"]
        or expected_taxonomy and expected_taxonomy != release.manifest["taxonomy_version"]):
        reason = "incompatible"
    elif enabled == "false":
        reason = "disabled"
    elif elapsed_ms >= deadline_ms:
        reason = "timeout"
    elif bundle["status"] != "available":
        reason = bundle["status"]
    else:
        reason = ""
    adjustment = {item["candidate_id"]: (0., []) for item in baseline} if reason else candidate_adjustments(
        baseline, bundle, "combined", MAX_BOOST, explain=True)
    ordered = (list(baseline) if reason else adjusted_order(baseline, bundle, "combined", max_boost=MAX_BOOST,
                                                          adjustments=adjustment, max_movement=MAX_MOVEMENT))
    ranks = {item["candidate_id"]: pos for pos, item in enumerate(baseline, 1)}

    def public(item, rank, context):
        boost, reasons = adjustment[item["candidate_id"]] if context else (0., [])
        return item | {"rank": rank, "rank_movement": ranks[item["candidate_id"]] - rank,
                       "boost": round(boost, 4), "reasons": reasons}

    return release.metadata() | {"company": target["company"], "scope_requested": bundle["scope_requested"],
                                 "status": reason or bundle["status"], "context_enabled": enabled == "true",
                                 "eligible_count": len(eligible), "candidate_window": len(baseline),
                                 "max_boost": MAX_BOOST, "max_rank_movement": MAX_MOVEMENT,
                                 "baseline": [public(row, i, False) for i, row in enumerate(baseline[:PAGE_SIZE], 1)],
                                 "context": [public(row, i, True) for i, row in enumerate(ordered[:PAGE_SIZE], 1)]}

