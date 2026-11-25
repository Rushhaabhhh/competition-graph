"""End-to-end run: enrich -> discover -> rank both tracks -> persist (spec item 7).

Shared company IDs, caches, and results across both ranking tracks. Progress is
tracked in the runs table so the UI can poll it.
"""
import json
import os
import time
import uuid

import src.storage.db as db
import src.profiling.evidence as evidence
import src.discovery.inventory as inventory
import src.discovery.providers as providers
import src.ranking.rank as rank
import src.profiling.seed as seed


def _set(con, run_id, **kw):
    cols = ", ".join(f"{k}=?" for k in kw)
    con.execute(f"UPDATE runs SET {cols} WHERE id=?", (*kw.values(), run_id))
    con.commit()


def _persist_profile(con, p):
    co = db.get_company(con, p["name"])
    if not co:  # discovered company outside the 500 -> add to directory
        cid = db.canonical(p["name"], p.get("website"))
        con.execute("""INSERT OR IGNORE INTO companies(name,canonical_id,website,
                       revenue_musd,headcount,source_meta,created_at)
                       VALUES(?,?,?,?,?,?,?)""",
                    (p["name"], cid, p.get("website"),
                     (p.get("scale") or {}).get("revenue_musd"),
                     (p.get("scale") or {}).get("headcount"),
                     json.dumps({"_all": p.get("provider")}), time.time()))
        con.commit()
        co = db.get_company(con, p["name"])
    cid_ = co["id"]
    details = p.get("company_details", {})
    con.execute("""INSERT OR REPLACE INTO profiles(company_id,sector,industry,offering,
                   taxonomy_version,offerings_json,features_json,evidence_json,confidence,created_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (cid_, p.get("sector"), p.get("industry"), p.get("offering"),
                 seed.TAXONOMY_VERSION, json.dumps(p.get("offerings")),
                 json.dumps({"capabilities": p.get("capabilities"),
                             "customer_type": p.get("customer_type"),
                             "business_model": p.get("business_model"),
                             "geography": p.get("geography"), "scale": p.get("scale"),
                             "company_details_source_id": details.get("id")}),
                 json.dumps(p.get("evidence")), p.get("confidence"), time.time()))
    con.execute("""INSERT OR REPLACE INTO talent_profiles(company_id,career_site,roles_json,
                   seniority_json,skills_json,requirements_json,geo_json,hiring_volume_json,created_at)
                   VALUES(?,?,?,?,?,?,?,?,?)""",
                (cid_, p.get("career_site"), json.dumps(p.get("roles")),
                 json.dumps(p.get("seniority")), json.dumps(p.get("skills")),
                 json.dumps({
                       "observed": p.get("skills") or [] if p.get("hiring_evidence") == "observed" else [],
                       "inferred": p.get("skills") or [] if p.get("hiring_evidence") != "observed" else [],
                       "source_url": p.get("hiring_source_url"),
                       "snapshot_date": p.get("hiring_snapshot_date"),
                   }),
                 json.dumps(p.get("hiring_geography") or p.get("geography")),
                   json.dumps({p["hiring_snapshot_date"]: p["posting_count"]} if p.get("hiring_snapshot_date") else {}),
                   time.time()))
    con.commit()
    return cid_


def _store_results(con, run_id, input_id, track, rows, blocker):
    con.execute("DELETE FROM results WHERE run_id=? AND track=?", (run_id, track))
    for r in rows:
        co = db.get_company(con, r["name"])
        con.execute("""INSERT INTO results(run_id,input_company_id,track,rank,candidate_name,
                       candidate_id,score,confidence,explanation,features_json,config_version,
                       incomplete,blocker,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (run_id, input_id, track, r["rank"], r["name"], co["id"] if co else None,
                     r["score"], r.get("confidence", "medium"), r["explanation"],
                     json.dumps(r["features"]), db.CONFIG_VERSION,
                     1 if blocker else 0, blocker, time.time()))


MAX_DISCOVERY_ROUNDS = 3


def run(con, input_name, run_id=None):
    """Run a search under a request budget shared by both tracks."""
    limit = int(os.environ.get("PEERFINDER_MAX_PROVIDER_REQUESTS", "32"))
    if not 0 <= limit <= 100:
        raise ValueError("PEERFINDER_MAX_PROVIDER_REQUESTS must be between 0 and 100")
    seconds = int(os.environ.get("PEERFINDER_LIVE_SEARCH_SECONDS", "35"))
    if not 1 <= seconds <= 300:
        raise ValueError("PEERFINDER_LIVE_SEARCH_SECONDS must be between 1 and 300")
    with providers.request_budget(limit, seconds):
        return _run(con, input_name, run_id)


def start_run(con, input_name, run_id):
    """Publish a run before the HTTP client starts polling."""
    company = db.get_company(con, input_name)
    with con:
        con.execute(
            """INSERT OR IGNORE INTO runs(id,input_company_id,status,progress,stage,
               config_version,created_at) VALUES(?,?,?,?,?,?,?)""",
            (run_id, company["id"] if company else None, "running", 0.05, "enriching input",
             db.CONFIG_VERSION, time.time()),
        )
    return company


def _run(con, input_name, run_id=None):
    run_id = run_id or uuid.uuid4().hex[:12]
    co = start_run(con, input_name, run_id)

    diagnostics = []
    ip, profiles = rank.build_pool(con, input_name, allow_web=False, diagnostics=diagnostics)
    def _rank():
        b, bbl = rank.finalize(rank.rank_business(ip, profiles), rank.CONFIG["target"])
        t, tbl = rank.finalize(rank.rank_talent(ip, profiles), rank.CONFIG["target"], track="talent")
        return b, bbl, t, tbl

    def _publish(business, business_block, talent, talent_block):
        with con:
            _store_results(con, run_id, co["id"] if co else None, "business", business, business_block)
            _store_results(con, run_id, co["id"] if co else None, "talent", talent, talent_block)

    _set(con, run_id, progress=0.5, stage="ranking local evidence")
    biz_top, biz_block, tal_top, tal_block = _rank()
    pool = {db.canonical(p["name"]): p for p in profiles}
    attempted = {"business": set(), "talent": set()}
    unavailable = set()
    if (biz_block or tal_block) and (providers.llm_available() or providers.websearch_available()):
        _publish(biz_top, biz_block, tal_top, tal_block)
    for round_number in range(MAX_DISCOVERY_ROUNDS):
        for track in ("business", "talent"):
            short = biz_block if track == "business" else tal_block
            if not short or track in unavailable or providers.budget_exhausted():
                continue
            if not (providers.llm_available() or providers.websearch_available()):
                continue
            _set(con, run_id, progress=0.6 + round_number * 0.075, stage=f"expanding {track} candidates")
            updated, more = rank.build_pool(
                con, input_name, allow_web=True, diagnostics=diagnostics, track=track,
                round_number=round_number, known_pool=pool, attempted=attempted[track], input_profile=ip,
            )
            ip = rank._extend_profile(ip, updated)
            if not ip.get("offerings" if track == "business" else "skills"):
                unavailable.add(track)
                continue
            for p in more:
                key = db.canonical(p["name"])
                pool[key] = rank._extend_profile(pool.get(key), p)
            profiles = rank.unique_candidates(ip, pool.values())
            biz_top, biz_block, tal_top, tal_block = _rank()
            _publish(biz_top, biz_block, tal_top, tal_block)
        if not (biz_block or tal_block) or providers.budget_exhausted():
            break

    if not ip.get("offerings"):
        biz_block = "Business competitors: no specific offering evidence in the input profile."
    if not tal_top and not ip.get("skills"):
        tal_block = "Talent peers: no hiring-skill evidence in the input profile."

    _set(con, run_id, progress=0.85, stage="persisting")
    _persist_profile(con, ip)
    result_names = {db.canonical(row["name"]) for row in [*biz_top, *tal_top]}
    for p in profiles:
        selected = db.canonical(p["name"]) in result_names
        verified_business = p.get("provider") == "websearch" and evidence.trusted_business(p)
        if selected or verified_business:
            candidate_id = _persist_profile(con, p)
            if verified_business:
                with con:
                    inventory.index_profile(con, candidate_id, "business", p)
    rank._persist_candidates(con, ip, [p for p in profiles if db.canonical(p["name"]) in result_names])
    _publish(biz_top, biz_block, tal_top, tal_block)

    messages = [item for item in (biz_block, tal_block) if item]
    if messages:
        messages.extend(dict.fromkeys(diagnostics))
        if providers.deadline_reached():
            messages.append("Live lookup time budget reached.")
        elif providers.budget_exhausted():
            messages.append("Provider request budget exhausted.")
        messages.append(providers.provider_status())
    blocker = " ".join(messages) or None
    status = "incomplete" if blocker else "done"
    _set(con, run_id, status=status, progress=1.0, stage=status, blocker=blocker)
    return run_id


def results(con, run_id):
    r = con.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
    if not r:
        return None
    out = {"run_id": run_id, "status": r["status"], "progress": r["progress"],
           "stage": r["stage"], "blocker": r["blocker"], "business": [], "talent": []}
    for track in ("business", "talent"):
        rows = con.execute(
            "SELECT rank,candidate_name,score,confidence,explanation,features_json,blocker "
            "FROM results WHERE run_id=? AND track=? ORDER BY rank", (run_id, track)).fetchall()
        out[track] = [{"rank": x["rank"], "name": x["candidate_name"], "score": x["score"],
                       "confidence": x["confidence"], "explanation": x["explanation"],
                       "features": json.loads(x["features_json"])} for x in rows]
    return out
