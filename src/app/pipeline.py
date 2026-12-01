"""End-to-end run: enrich -> discover -> rank both tracks -> persist (spec item 7).

Shared company IDs, caches, and results across both ranking tracks. Progress is
tracked in the runs table so the UI can poll it.
"""
import json
import os
import time
import uuid

import src.storage.db as db
from src.discovery import verifier
import src.discovery.inventory as inventory
import src.discovery.providers as providers
import src.ranking.rank as rank
from src.ranking import semantic
from src.profiling import business_lines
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


def _index_verified_business(con, company_id, profile, indexed):
    """Publish verified offerings for later searches, including shortlisted overflow."""
    approved = verifier.public_offerings(profile)
    previous = verifier.public_offerings(indexed.get(company_id, {}))
    if any(item not in previous for item in approved):
        inventory.index_profile(con, company_id, "business", {**profile, "offerings": approved})


def _store_verification(con, run_id, decisions, leads, attempted, scopes, target_evidence, sources):
    """Write final decisions and preserve discovery leads that never gained evidence."""
    company_scope = target_evidence["scope"]["kind"] == "company"
    rows = [decision.audit_row(company_scope=company_scope) for decision in decisions]
    seen = {db.canonical(row["name"]) for row in rows}
    for key, name in leads.items():
        if key in seen:
            continue
        reason = "lookup_unavailable" if key in attempted else "lookup_pending"
        rows.append(verifier.Decision({"name": name}, "unverified", reason).audit_row())
    for row in rows:
        row["discovery_sources"] = sources.get(db.canonical(row["name"]), [])
    rows.sort(key=lambda row: (row["name"].casefold(), row["name"]))
    counts = {status: sum(row["status"] == status for row in rows)
              for status in ("verified", "rejected", "unverified", "scoped_only")}
    con.execute(
        "INSERT OR REPLACE INTO business_verification(run_id,decisions_json) VALUES(?,?)",
        (run_id, json.dumps({"counts": counts, "candidates": rows, "scopes": scopes, "target_evidence": target_evidence}, ensure_ascii=False)),
    )


def _store_results(con, run_id, input_id, track, rows, blocker, version):
    con.execute("DELETE FROM results WHERE run_id=? AND track=?", (run_id, track))
    for r in rows:
        co = db.get_company(con, r["name"])
        con.execute("""INSERT INTO results(run_id,input_company_id,track,rank,candidate_name,
                       candidate_id,score,confidence,explanation,features_json,config_version,
                       incomplete,blocker,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (run_id, input_id, track, r["rank"], r["name"], co["id"] if co else None,
                     r["score"], r.get("confidence", "medium"), r["explanation"],
                     json.dumps(r["features"]), version,
                     1 if blocker else 0, blocker, time.time()))


MAX_DISCOVERY_ROUNDS = 3


def run(con, input_name, run_id=None, *, scope=None):
    """Run a search under a request budget shared by both tracks."""
    limit = int(os.environ.get("PEERFINDER_MAX_PROVIDER_REQUESTS", "32"))
    if not 0 <= limit <= 100:
        raise ValueError("PEERFINDER_MAX_PROVIDER_REQUESTS must be between 0 and 100")
    seconds = int(os.environ.get("PEERFINDER_LIVE_SEARCH_SECONDS", "35"))
    if not 1 <= seconds <= 300:
        raise ValueError("PEERFINDER_LIVE_SEARCH_SECONDS must be between 1 and 300")
    mode = semantic.selected_mode()
    model = semantic.load_ranker(mode, semantic.model_dir()) if mode != "baseline" else None
    with providers.request_budget(limit, seconds):
        return _run(con, input_name, run_id, mode=mode, model=model, scope=scope)


def _ranking_version(mode):
    return db.CONFIG_VERSION if mode == "baseline" else f"{db.CONFIG_VERSION}/{mode}"


def start_run(con, input_name, run_id, *, mode=None):
    """Publish a run before the HTTP client starts polling."""
    company = db.get_company(con, input_name)
    version = _ranking_version(mode or semantic.selected_mode())
    with con:
        con.execute(
            """INSERT OR IGNORE INTO runs(id,input_company_id,status,progress,stage,
               config_version,created_at) VALUES(?,?,?,?,?,?,?)""",
            (run_id, company["id"] if company else None, "running", 0.05, "enriching input",
             version, time.time()),
        )
    return company


def available_scopes(profile):
    """List the non-company scopes supported by current target evidence."""
    claims = [offer for offer in verifier.public_offerings(profile) if verifier.owned_product(profile, offer)]
    return business_lines.search_scopes(claims)


def business_discovery_sources(query, profiles, *, scope=None):
    """Combine stored disclosure and product leads with scoped offering retrieval."""
    leads, sources = {}, {}
    claims = verifier.public_offerings(query, scoped=True, scope=scope)
    lines = {business_lines.line_for(claim)[0] for claim in claims}
    for field, route in (("disclosed_competitors", "official_disclosure"),
                         ("product_alternative_leads", "product_alternative")):
        for lead in query.get(field, []):
            if scope and lead.get("business_lines") and not lines.intersection(lead["business_lines"]):
                continue
            key = db.canonical(lead["name"])
            leads[key] = lead["name"]
            sources.setdefault(key, []).append({"route": route, "source_url": lead["source_url"]})
    target_signals = {claim["name"] for claim in claims}
    for profile in profiles:
        if target_signals.intersection(inventory.signals(profile, "business")):
            sources.setdefault(db.canonical(profile["name"]), []).append(
                {"route": "offering_similarity", "source_url": None}
            )
    return leads, sources


def _run(con, input_name, run_id=None, *, mode, model, scope=None):
    run_id = run_id or uuid.uuid4().hex[:12]
    co = start_run(con, input_name, run_id, mode=mode)
    version = _ranking_version(mode)

    diagnostics = []
    ip, profiles = rank.build_pool(con, input_name, allow_web=False, diagnostics=diagnostics)
    business_leads, discovery_sources = business_discovery_sources(ip, profiles, scope=scope)
    target_lookup = {"status": "not_attempted"}
    business_target = providers.BUSINESS_POOL_TARGET
    initial_limit = rank.CONFIG["target"]

    decisions = []

    def _rank():
        nonlocal decisions
        decisions = list(verifier.decisions(ip, profiles, scope=scope))
        scored_business, scored_talent = rank.rank_tracks(
            con, ip, profiles, model=model, business_decisions=decisions, scope=scope,
        )
        business, business_block = rank.finalize(scored_business, initial_limit, include_additional=True)
        talent, talent_block = rank.finalize(scored_talent, initial_limit, track="talent", include_additional=True)
        return business, business_block, talent, talent_block

    def _publish(business, business_block, talent, talent_block, *, final=False):
        input_company_id = co["id"] if co else None
        business_rows = business if final else business[:initial_limit]
        talent_rows = talent if final else talent[:initial_limit]
        with con:
            _store_results(con, run_id, input_company_id, "business", business_rows, business_block, version)
            _store_results(con, run_id, input_company_id, "talent", talent_rows, talent_block, version)
            con.execute(
                """INSERT INTO business_search_summary(run_id,proposed_count,shortlist_count,target)
                   VALUES (?,?,?,?)
                   ON CONFLICT(run_id) DO UPDATE SET proposed_count=excluded.proposed_count,
                   shortlist_count=excluded.shortlist_count""",
                (run_id, len(business_leads), len(business), business_target),
            )

    def business_needs_expansion():
        if (target_lookup["status"] == "not_attempted"
                and verifier.profile_completeness(ip, scope=scope)["needs_enrichment"]):
            return True
        if len(biz_ranked) < business_target:
            return True
        covered = {business_lines.line_for(match.query)[0]
                   for decision in decisions for match in decision.matches
                   if scope is not None or match.company_eligible}
        return bool(business_lines.grouped_offerings(ip, scope=scope).keys() - covered)

    _set(con, run_id, progress=0.5, stage="ranking local evidence")
    biz_ranked, biz_block, tal_ranked, tal_block = _rank()
    pool = {db.canonical(p["name"]): p for p in profiles}
    attempted = {"business": set(), "talent": set()}
    unavailable = set()
    if (business_needs_expansion() or tal_block) and (
        providers.llm_available() or providers.websearch_available()
    ):
        _publish(biz_ranked, biz_block, tal_ranked, tal_block)
    for round_number in range(MAX_DISCOVERY_ROUNDS):
        for track in ("business", "talent"):
            short = business_needs_expansion() if track == "business" else tal_block
            if not short or track in unavailable or providers.budget_exhausted():
                continue
            if not (providers.llm_available() or providers.websearch_available()):
                continue
            stage = f"expanding {track} candidates"
            if track == "business":
                stage += f" ({len(biz_ranked)}/{business_target} verified)"
            _set(con, run_id, progress=0.6 + round_number * 0.075, stage=stage)
            enrich_limit = business_target // MAX_DISCOVERY_ROUNDS if track == "business" and not tal_block else 12
            updated, more = rank.build_pool(
                con, input_name, allow_web=True, diagnostics=diagnostics, track=track,
                round_number=round_number, known_pool=pool, attempted=attempted[track],
                input_profile=ip, business_leads=business_leads, enrich_limit=enrich_limit, scope=scope,
                target_lookup=target_lookup,
                discovery_sources=discovery_sources if track == "business" else None,
            )
            ip = rank._extend_profile(ip, updated)
            if not ip.get("offerings" if track == "business" else "skills"):
                unavailable.add(track)
                continue
            for p in more:
                key = db.canonical(p["name"])
                pool[key] = rank._extend_profile(pool.get(key), p)
            profiles = rank.unique_candidates(ip, pool.values())
            biz_ranked, biz_block, tal_ranked, tal_block = _rank()
            _publish(biz_ranked, biz_block, tal_ranked, tal_block)
        if (not business_needs_expansion() and not tal_block) or providers.budget_exhausted():
            break

    if not verifier.public_offerings(ip, scoped=True, scope=scope):
        biz_block = "Business competitors: no qualified product evidence in the selected scope."
    if not tal_ranked and not ip.get("skills"):
        tal_block = "Talent peers: no hiring-skill evidence in the input profile."

    _set(con, run_id, progress=0.85, stage="persisting")
    input_id = _persist_profile(con, ip)
    verified_business_names = {
        db.canonical(decision.candidate["name"]) for decision in decisions if decision.status == "verified"
    }
    indexed_business = {
        row["company_id"]: json.loads(row["record_json"])
        for row in con.execute("SELECT company_id,record_json FROM peer_evidence WHERE track='business'")
    }

    if verifier.public_offerings(ip, scoped=True):
        with con:
            _index_verified_business(con, input_id, ip, indexed_business)

    result_names = {db.canonical(row["name"]) for row in [*biz_ranked, *tal_ranked]}
    for p in profiles:
        key = db.canonical(p["name"])
        if key in result_names or key in verified_business_names:
            candidate_id = _persist_profile(con, p)
            if key in verified_business_names:
                with con:
                    _index_verified_business(con, candidate_id, p, indexed_business)
    _publish(biz_ranked, biz_block, tal_ranked, tal_block, final=True)

    messages = [item for item in (biz_block, tal_block) if item]
    if messages or diagnostics:
        messages.extend(dict.fromkeys(diagnostics))
        if providers.deadline_reached():
            messages.append("Live lookup time budget reached.")
        elif providers.budget_exhausted():
            messages.append("Provider request budget exhausted.")
        messages.append(providers.provider_status())
    blocker = " ".join(messages) or None
    status = "incomplete" if blocker else "done"
    if scope is None:
        all_business = rank.rank_business(ip, profiles, decisions=decisions, include_substitutes=True)
        scopes = rank.scope_results(ip, all_business, initial_limit)
        known_line_ids = {item["id"] for item in scopes}
        scopes = [{**item, "kind": "business_unit"} for item in scopes]
        for item in available_scopes(ip):
            if item["kind"] == "business_unit" and item["id"] in known_line_ids:
                continue
            scoped = rank.rank_business(ip, profiles, scope=item)
            scopes.append({**item, "count": len(scoped), "results": [
                dict(row, rank=index) for index, row in enumerate(scoped[:initial_limit], 1)
            ]})
    else:
        scopes = []
    target_evidence = verifier.profile_completeness(ip, scope=scope, lookup_status=target_lookup["status"])
    with con:
        leads = {key: name for key, name in business_leads.items() if key != db.canonical(ip["name"])}
        _store_verification(con, run_id, decisions, leads, attempted["business"], scopes, target_evidence, discovery_sources)
    _set(con, run_id, status=status, progress=1.0, stage=status, blocker=blocker)
    return run_id


def results(con, run_id):
    """Return the initial lists and the remaining ranks once the run finishes."""
    r = con.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
    if not r:
        return None
    out = {"run_id": run_id, "status": r["status"], "progress": r["progress"],
           "stage": r["stage"], "blocker": r["blocker"], "ranking_version": r["config_version"],
           "business": [], "talent": []}
    summary = con.execute(
        "SELECT proposed_count,shortlist_count,target FROM business_search_summary WHERE run_id=?", (run_id,),
    ).fetchone()
    if summary:
        out["business_pool"] = dict(summary)
    initial_limit = rank.CONFIG["target"]
    additional = {} if r["status"] in ("done", "incomplete") else None
    for track in ("business", "talent"):
        rows = con.execute(
            "SELECT rank,candidate_name,score,confidence,explanation,features_json "
            "FROM results WHERE run_id=? AND track=? ORDER BY rank", (run_id, track),
        )
        ranked = [{"rank": x["rank"], "name": x["candidate_name"], "score": x["score"],
                   "confidence": x["confidence"], "explanation": x["explanation"],
                   "features": json.loads(x["features_json"])} for x in rows]
        out[track] = ranked[:initial_limit]
        if additional is not None:
            additional[track] = ranked[initial_limit:]
    if additional is not None:
        out["additional"] = additional
        audit = con.execute(
            "SELECT decisions_json FROM business_verification WHERE run_id=?", (run_id,),
        ).fetchone()
        if audit:
            verification = json.loads(audit[0])
            out["business_scopes"] = verification.pop("scopes", [])
            out["target_evidence"] = verification.pop("target_evidence", None)
            out["business_verification"] = verification
    return out
