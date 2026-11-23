"""Point-in-time import for the candidate-input-v1 contract."""
from contextlib import closing
from datetime import date, timedelta
from functools import lru_cache
import hashlib
from itertools import combinations
import json
import sqlite3
from collections import Counter

from .profiles import company_id, key, market_key, role_key, rows

BANDS = {"junior", "mid", "senior", "lead", "unknown"}
TITLES = {
    "devops engineer": "devops engineer",
    "sr devops engr": "devops engineer",
    "senior devops engineer": "devops engineer",
    "sre": "devops engineer",
    "site reliability engineer": "devops engineer",
    "platform engineer": "devops engineer",
    "ingeniero devops": "devops engineer",
    "senior software engineer": "software engineer",
    "lead software engineer": "software engineer",
    "software developer": "software engineer",
    "digital marketing specialist": "marketing specialist",
    "marketing executive": "marketing specialist",
    "senior marketing specialist": "marketing specialist",
    "sales executive": "sales representative",
    "sales associate": "sales representative",
    "senior sales executive": "sales representative",
}


def canonical_role(value):
    return "devops" if normalized_title(value) == "devops engineer" or key(value) == "devops" else role_key(value)


def canonical_market(value):
    normalized = market_key(value)
    return {"delhi ncr": "delhi", "new delhi": "delhi"}.get(normalized, normalized)


def normalized_title(value):
    value = key(value)
    return TITLES.get(value, value)


def band_for(title, prior_years):
    words = set(key(title).split())
    if words & {"lead", "principal", "staff", "director", "head"}:
        return "lead"
    if words & {"senior", "sr"}:
        return "senior"
    if words & {"junior", "jr", "intern", "associate"}:
        return "junior"
    if not words or not prior_years:
        return "unknown"
    return "junior" if prior_years < 2 else "mid" if prior_years < 6 else "senior"


def employer_resolver(catalog):
    @lru_cache(maxsize=32768)
    def resolve(identity, slug, name):
        if identity:
            profile = catalog.get(identity)
            return profile["id"] if profile else ""
        for alias in (slug, name):
            if alias:
                candidates = catalog.aliases(alias)
                if len(candidates) > 1:
                    return ""
                if candidates:
                    return candidates[0]["id"]
        return ""
    return resolve


def job_day(value):
    if not isinstance(value, str):
        raise ValueError("Employment date must be a string")
    return date.fromisoformat(value + "-01" if len(value) == 7 else value)


def validate_profile(row, kind):
    if row["schema_version"] != "candidate-input-v1" or row["source"] != kind:
        raise ValueError("Unexpected candidate schema or source; synthetic and real inputs require separate releases")
    if row.get("tenant"):
        raise ValueError("Shared CG cannot ingest tenant-private observations")
    for field in ("candidate_id", "source_snapshot_id"):
        if not isinstance(row[field], str):
            raise ValueError(f"{field} must be a string")
        company_id(row[field])
    observed = date.fromisoformat(row["observed_on"])
    jobs = row["employment"]
    if not isinstance(jobs, list):
        raise ValueError("employment must be a list")
    seen = set()
    for job in jobs:
        identity = company_id(job["job_id"])
        start = job_day(job["start_date"])
        end = job_day(job["end_date"]) if job.get("end_date") else None
        if identity in seen or start > observed or end and (end < start or end > observed):
            raise ValueError("Invalid job dates or duplicate spell ID")
        if not isinstance(job["employer_ref"], dict):
            raise ValueError("employer_ref must be an object")
        seen.add(identity)
    first = row.get("latest_start_first_observed_on")
    if first and (not jobs or not max(j["start_date"] for j in jobs) <= first <= row["observed_on"]):
        raise ValueError("Invalid first-observed date for the latest job")
    return observed


def observations(path, branch, cutoff, kind, counts):
    """Disk-backed latest-as-of observation selection, independent of input order."""
    with closing(sqlite3.connect(branch)) as db:
        db.execute("""CREATE TABLE observation(person TEXT PRIMARY KEY, observed TEXT, snapshot TEXT, payload TEXT)
                      WITHOUT ROWID""")
        for row in rows(path):
            counts["observations"] += 1
            try:
                observed = validate_profile(row, kind)
            except (ValueError, KeyError, TypeError) as error:
                raise ValueError(f"Candidate observation {counts['observations']}: {error}") from error
            if observed > cutoff:
                counts["after_cutoff"] += 1
                continue
            person, snapshot = row["candidate_id"], row["source_snapshot_id"]
            payload = json.dumps(row, sort_keys=True, ensure_ascii=False)
            previous = db.execute("SELECT observed,snapshot,payload FROM observation WHERE person=?", (person,)).fetchone()
            if previous:
                counts["repeat_observations"] += 1
                if previous[:2] == (str(observed), snapshot) and previous[2] != payload:
                    raise ValueError("Conflicting candidate observations at the same observation and snapshot")
            db.execute("""INSERT INTO observation VALUES (?,?,?,?)
                          ON CONFLICT(person) DO UPDATE SET observed=excluded.observed,snapshot=excluded.snapshot,payload=excluded.payload
                          WHERE (excluded.observed,excluded.snapshot) > (observation.observed,observation.snapshot)""",
                       (person, str(observed), snapshot, payload))
            if counts["observations"] % 10000 == 0:
                db.commit()
        db.commit()
        for (payload,) in db.execute("SELECT payload FROM observation ORDER BY person"):
            yield json.loads(payload)


def events(profiles, catalog, cutoff, counts):
    """Yield private event material for aggregation; never publish this table."""
    resolve = employer_resolver(catalog)
    first_day = cutoff - timedelta(days=365)
    for row in profiles:
        counts["unique_candidates"] += 1
        person = hashlib.sha256(str(row["candidate_id"]).encode()).hexdigest()
        jobs = sorted(row["employment"], key=lambda value: (value["start_date"], value["job_id"]))
        counts["job_spells"] += len(jobs)
        if jobs:
            ref = jobs[-1]["employer_ref"]
            counts["latest_employer_resolved"] += bool(resolve(ref.get("company_id"), ref.get("slug"), ref.get("name")))
        elapsed = 0
        latest_end = None
        for i, job in enumerate(jobs):
            start = job_day(job["start_date"])
            ref = job["employer_ref"]
            destination = resolve(ref.get("company_id"), ref.get("slug"), ref.get("name"))
            counts["employer_spells_resolved"] += bool(destination)
            if len(job["start_date"]) == 7:
                counts["imprecise_starts"] += 1
            if len(job["start_date"]) != 7 and first_day <= start <= cutoff:
                counts["starts_in_window"] += 1
                if not destination:
                    counts["unresolved_destination"] += 1
                else:
                    earlier = jobs[i - 1] if i else None
                    prior_id, title = "", ""
                    skill_pairs = ()
                    if earlier:
                        prior_end = earlier.get("end_date")
                        overlap = sum(not old.get("end_date") or old["end_date"] > job["start_date"]
                                      for old in jobs[:i])
                        if overlap:
                            counts["uncertain_previous_job"] += 1
                        elif len(prior_end) != 7 and (start - job_day(prior_end)).days <= 365:
                            previous = earlier["employer_ref"]
                            prior_id = resolve(previous.get("company_id"), previous.get("slug"), previous.get("name"))
                            title = normalized_title(earlier.get("title"))
                            skill_date = earlier.get("skills_observed_on")
                            dated_skills = earlier.get("skills", [])
                            if skill_date and date.fromisoformat(skill_date) <= start:
                                if not isinstance(dated_skills, list) or any(not isinstance(v, str) for v in dated_skills):
                                    raise ValueError("Job skills must be an array of strings")
                                normalized = {{"k8s": "kubernetes"}.get(key(value), key(value))
                                              for value in dated_skills if key(value)}
                                skill_pairs = tuple(" + ".join(pair) for pair in combinations(sorted(normalized)[:8], 2))
                    if prior_id == destination:
                        counts["internal_starts"] += 1
                    else:
                        role = canonical_role(job.get("role_family") or job.get("title"))
                        if role in {"engineer", "manager", "consultant", "unknown"}:
                            role = ""
                        market = canonical_market(job.get("work_market"))
                        role = role or "unknown"
                        market = market or "unknown"
                        counts["usable_starts"] += 1
                        counts["known_previous_employer"] += bool(prior_id)
                        counts["known_previous_title"] += bool(title)
                        counts["known_market"] += market != "unknown"
                        counts["starts_with_dated_skill_pairs"] += bool(skill_pairs)
                        band = job.get("seniority_band")
                        if band not in BANDS:
                            band = band_for(job.get("title"), elapsed / 365)
                        reported = row.get("latest_start_first_observed_on") if i == len(jobs)-1 else None
                        counts["late_starts_60d"] += (date.fromisoformat(reported or row["observed_on"]) - start).days >= 60
                        yield (person, destination, role, market, band, prior_id, title, skill_pairs, str(start),
                               2 ** (-(cutoff - start).days / 180))
            if job.get("end_date"):
                end = job_day(job["end_date"])
                effective_start = max(start, latest_end) if latest_end else start
                elapsed += max((end - effective_start).days, 0)
                latest_end = max(latest_end, end) if latest_end else end
