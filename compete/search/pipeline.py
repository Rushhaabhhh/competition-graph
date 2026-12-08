"""End-to-end search: company name in, top-25 evidenced competitors out.

    resolve target (or cold-start it from the web)
      -> result cache
      -> ensure target enriched + indexed
      -> discovery pool (offline channels, then LLM/web if thin)
      -> evidence completion for the shortlist (crawl + extract, budgeted)
      -> verifier sieve
      -> scorer + ranker
      -> write-back: pair edges, learned buckets, result cache
"""

import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from ..indexing import buckets, enrich
from . import discovery, rank, score, verify, web
from ..integrations import semantic
from ..core import text
from ..config import fingerprint, load
from ..core.vectors import display
from ..integrations.providers import Budget, ProviderError, Providers, as_object
from ..core.store import Store

def _code_version():
    """Hash of the modules whose logic decides results (a code change invalidates results)."""
    from ..core import text as _text, vectors as _vectors
    from . import discovery as _discovery, rank as _rank, score as _score, verify as _verify, web as _web

    return fingerprint([Path(m.__file__).read_text() for m in (_verify, _score, _discovery, _rank, _web, _vectors, _text)])


_CODE = _code_version()


IMPORTANCE_SYSTEM = (
    "You are a market analyst ranking competitors. Judge real-world competitive importance to the "
    "target from general knowledge plus the lines each candidate contests. Big diversified rivals and "
    "category leaders rank above niche tools; customers, resellers and suppliers of the target rank last. "
    "Return JSON only."
)
BANDS = {"1-10": 5, "11-50": 30, "51-200": 120, "201-500": 350, "501-1000": 750, "1001-5000": 2500,
         "5001-10000": 7500, "10001-50000": 25000, "50001+": 100000}


class SearchContext:
    def __init__(self, store, config, providers, budget):
        self.store, self.config, self.providers, self.budget = store, config, providers, budget
        self.created = set()
        self.trace = {}
        self.notes = []
        self.target_vector = {}
        self.target_id = None
        self.lines = []
        self.reparented = set()
        self.dense = None
        self.line_vectors = {}
        self.line_sim = {}
        self.line_modes = {}

    def note(self, stage, kind):
        label = f"{stage}:{kind}"
        if label not in self.notes:
            self.notes.append(label)


class Engine:
    def __init__(self, store=None, config=None, online=False, providers=None):
        self.config = config or load()
        self.store = store or Store()
        self.online = online
        self.providers = providers or Providers(self.store, self.config, online=online)
        self.semantic = semantic.Semantic() if self.config["semantic"]["enabled"] else None
        if self.semantic is not None and not self.semantic.available:
            self.semantic = None
        self._dense, self._dense_count = None, -1

    def dense(self):
        """Dense offering index, reloaded only when embeddings were added."""
        if self.semantic is None:
            return None
        count = self.store.count("embedding")
        if count != self._dense_count:
            self._dense, self._dense_count = semantic.DenseIndex(self.store), count
        return self._dense

    def close(self):
        self.store.close()

    def version(self):
        """What a result depends on. Operational settings (workers, timeouts, budgets, provider
        models, TTLs) are excluded, so tuning them never throws away cached results."""
        semantic = {k: v for k, v in self.config.items() if k not in ("providers", "budgets", "ttl_days")}
        semantic["discovery"] = {k: v for k, v in semantic["discovery"].items() if not k.endswith("_workers")}
        semantic["verify"] = {k: v for k, v in semantic["verify"].items() if k != "workers"}
        semantic["importance"] = {k: v for k, v in semantic["importance"].items() if k != "seconds"}
        return fingerprint([semantic, self.store.meta("index_version"), score.load_model(self.store, self.config), _CODE])

    # ---------------------------------------------------------------- target
    def find_target(self, query):
        query = (query or "").strip()
        if not query:
            return None
        if self.store.company(query):
            return query
        domain = text.root_domain(query) if "." in query and " " not in query else None
        if domain:
            found = self.store.by_alias("domain:" + domain)
            if found:
                return found[0]
        key = text.name_key(query)
        found = self.store.by_alias(key)
        if found:
            companies = self.store.companies(found)
            return max(companies.values(), key=lambda c: (c.get("selectable") or 0, c.get("quality") == "A", c.get("employees") or 0))["id"]
        matches = self.store.search_names(query, 5)
        if matches and text.similarity(text.name_key(matches[0]["name"]), key) >= 0.75:
            return matches[0]["id"]
        return None

    def cold_start(self, query, budget):
        """Create a target that is not in the data yet: find its site, crawl, enrich, index."""
        if not (self.online and self.providers.has_search):
            return None
        domain = text.root_domain(query) if "." in query and " " not in query else None
        if not domain:
            try:
                results = self.providers.search(f"{query} official website", budget, 6)
            except ProviderError:
                return None
            key = text.name_key(query)
            for row in results:
                candidate = text.root_domain(row["url"])
                if candidate and not web.is_publisher(candidate) and (key.split()[0] in candidate.replace("-", "") or text.similarity(key, text.name_key(row.get("title", ""))) > 0.3):
                    domain = candidate
                    break
        if not domain:
            return None
        company_id = (self.store.by_alias("domain:" + domain) or [None])[0] or "web:" + domain
        self.store.upsert_company({"id": company_id, "name": query if " " in query or "." not in query else domain.split(".")[0].title(),
                                   "domain": domain, "status": "discovered", "source": "cold_start", "selectable": 1,
                                   "fields": {"website": f"https://{domain}"}})
        enrich.enrich(self.store, company_id, self.providers, budget, crawl=True, use_llm=self.providers.has_llm)
        buckets.assign(self.store, self.config, company_id)
        self.store.commit()
        return company_id

    # ---------------------------------------------------------------- search
    def peek(self, query, limit=None):
        """The cached result for this query and mode, without computing anything."""
        target_id = self.find_target(query)
        if not target_id:
            return None
        cached = self.store.get("result", fingerprint([self.version(), target_id, self.online, limit or self.config["result_limit"]]))
        if cached:
            cached["cache_hit"] = True
        return cached

    def search(self, query, fresh=False, limit=None):
        started = time.monotonic()
        limit = limit or self.config["result_limit"]
        budget = Budget(self.config["budgets"])
        target_id = self.find_target(query) or self.cold_start(query, budget)
        if not target_id:
            raise LookupError(f"'{query}' is not in the data. Load it with `ingest`, or search online so it can be found on the web.")
        key = fingerprint([self.version(), target_id, self.online, limit])
        if not fresh:
            cached = self.store.get("result", key)
            if cached:
                cached["cache_hit"] = True
                return cached
        self.providers.calls, self.providers.errors = {}, []
        ctx = SearchContext(self.store, self.config, self.providers, budget)
        conf = self.config["verify"]
        target = self.store.company(target_id)
        if target.get("enriched_at") is None or (self.online and target.get("quality") == "C"):
            enrich.enrich(self.store, target_id, self.providers, budget, crawl=self.online, use_llm=self.providers.has_llm)
            buckets.assign(self.store, self.config, target_id)
        elif not buckets.vector(self.store, target_id)[0]:
            buckets.assign(self.store, self.config, target_id)
        if self.semantic is not None:
            semantic.embed_store(self.store, self.semantic, [target_id])
        target = self.store.company(target_id)
        target_offers = self.store.offerings(target_id)
        target_vecs = buckets.vector(self.store, target_id)
        ctx.target_vector = target_vecs[0]
        ctx.target_id = target_id
        ctx.lines = discovery.product_lines(target_vecs[1], target_vecs[0])
        ctx.dense = self.dense()
        ctx.line_vectors = self._line_vectors(ctx, target_id)

        pool = discovery.build_pool(ctx, target, target_offers)
        ctx.line_modes = self._line_modes(ctx, target_offers)
        if ctx.reparented:
            enrich.resolve_groups(self.store, sorted(ctx.reparented))
        shortlist = pool[: conf["shortlist"]]
        timings = {"discovery": round(time.monotonic() - started, 2)}

        # Evidence completion for thin or newly discovered candidates: crawling and LLM
        # extraction run in parallel; database writes run afterwards, in order.
        companies = self.store.companies([e["id"] for e in shortlist])
        jobs = []
        for entry in shortlist:
            company = companies[entry["id"]]
            needs_identity = self.online and self.providers.crawl and not verify.resolved_identity(self.store, company)
            thin = company.get("enriched_at") is None or company.get("quality") == "C" or needs_identity
            if thin or entry["id"] in ctx.created:
                crawl = self.online and len([j for j in jobs if j[1]]) < conf["evidence_fetch_limit"] and bool(company.get("domain"))
                jobs.append((entry["id"], crawl))

        def gather(job):
            company_id, crawl = job
            if budget.expired():
                crawl = False
            return enrich.gather(self.store, company_id, self.providers, budget, crawl=crawl, use_llm=crawl and self.providers.has_llm)

        with ThreadPoolExecutor(max_workers=conf["workers"] if self.online else 1) as executor:
            gathered = list(executor.map(gather, jobs))
        for (company_id, _), result in zip(jobs, gathered):
            enrich.apply(self.store, company_id, result)
            buckets.assign(self.store, self.config, company_id)
        if self.semantic is not None:
            semantic.embed_store(self.store, self.semantic, [e["id"] for e in shortlist])
            ctx.dense = self.dense()
        self.store.commit()
        timings["evidence"] = round(time.monotonic() - started, 2)

        companies = self.store.companies([e["id"] for e in shortlist])
        offerings = self.store.offerings_for([e["id"] for e in shortlist])
        vectors = buckets.vectors(self.store, [e["id"] for e in shortlist])
        model = score.load_model(self.store, self.config)
        self._surface = buckets.surface_map(self.store, [t for v in vectors.values() for t in v[0]] + list(target_vecs[0]))
        ctx.surface = self._surface
        members, rejected, dropped = [], [], []
        version = self.version()
        judge_ok = self.providers.has_llm
        work = []
        for position, entry in enumerate(shortlist):
            candidate = companies.get(entry["id"])
            if not candidate:
                continue
            if not verify.resolved_identity(self.store, candidate):
                dropped.append({"id": candidate["id"], "name": candidate["name"], "reason": "identity_unresolved"})
                continue
            cand_vecs = vectors.get(entry["id"], ({}, []))
            use_judge = judge_ok and position < conf["judge_limit"]
            cache_key = fingerprint([version, target_vecs, cand_vecs, sorted(entry["channels"]), use_judge, target.get("role"),
                                     candidate.get("role"), candidate.get("markets"), candidate.get("group_id")])
            work.append((entry, candidate, cand_vecs, use_judge, cache_key))

        def assess(item, verdicts):
            entry, candidate, cand_vecs, use_judge, _ = item
            return verify.assess(ctx, target, target_offers, target_vecs, candidate, offerings.get(entry["id"], []),
                                 cand_vecs, entry, use_judge and not budget.expired(), verdicts)

        # Pass 1: every gate (cheap), collecting the pairs that need the evidence-only judge.
        decisions = [None if fresh else self.store.get("verdict", item[4]) for item in work]
        collected = {i: assess(item, "collect") for i, item in enumerate(work) if decisions[i] is None}
        pairs = {work[i][1]["id"]: d["judge_input"] for i, d in collected.items() if d.get("judge_input")}
        # Judge: per-pair cache, then batches of several pairs per call, batches in parallel.
        verdicts = verify.judge_many(ctx, pairs) if pairs else {}
        for i, decision in collected.items():
            if work[i][1]["id"] in pairs:
                decision = assess(work[i], verdicts)  # pass 2 with the verdict
            decision.pop("judge_input", None)
            decisions[i] = decision
            if not any(r.startswith("judge_") and r != "judge_cited_mismatch" for r in decision["reasons"]):
                self.store.put("verdict", work[i][4], decision, self.config["ttl_days"]["verdict"] * 86400)
        for (entry, candidate, cand_vecs, _, _), decision in zip(work, decisions):
            if decision["status"] == verify.DROP:
                dropped.append({"id": candidate["id"], "name": candidate["name"], "reason": decision["reasons"][0]})
                continue
            member = self._member(target_offers, candidate, offerings.get(entry["id"], []), decision, entry)
            if decision["status"] == verify.REJECTED:
                rejected.append({k: member[k] for k in ("id", "name", "explanation", "reasons")})
                self._save_edge(target_id, member, {}, version)
            else:
                members.append(member)
        timings["verify"] = round(time.monotonic() - started, 2)
        self._line_sim = getattr(ctx, "line_sim", {})
        self._rerank(ctx, members)
        groups = self._groups(members)
        rows = [self._aggregate(group) for group in groups.values()]
        # Line crowding: with N rivals on a line each holds ~1/sqrt(N) of the pressure, so a
        # rival on a contested core line outweighs one of thirty hosts on a commodity line.
        crowd = {}
        for row in rows:
            for line in row["content"]["lines"]:
                crowd[line["line"]] = crowd.get(line["line"], 0) + 1
        for row in rows:
            row["exclusivity"] = max((1.0 / crowd[l["line"]] ** 0.5 for l in row["content"]["lines"]), default=0.0)

        def score_rows():
            for row in rows:
                values = score.features(target, row)
                row["score"] = round(100 * score.probability(values, model), 1)
                row["features"] = {k: round(v, 3) for k, v in values.items()}

        score_rows()
        if self._importance(ctx, target, rows):
            score_rows()
        for row, group in zip(rows, groups.values()):
            for member in group:
                self._save_edge(target_id, {**member, "score": row["score"], "status": member["status"]}, row["features"], version)
        # Unverified rows may fill open slots only when independently named or when they
        # contest one of the target's product lines; generic shared words never qualify.
        rows = [
            r for r in rows
            if r["status"] != "unverified" or r["nominated_by"]
            or (r["content"].get("lines") and "adjacent_business_role" not in r["reasons"])
        ]
        rconf = self.config["rank"]
        ranked = rank.rank(rows, ctx.lines, limit, rconf["diversity_decay"], self.config["fill_with_unverified"], rconf["per_line"], rconf["line_min_score"])
        ranked = [self._public(row) for row in ranked]
        buckets.learn(self.store, target_id, [(m["id"], m["status"], r["score"] / 100) for r in rows for m in r["_members"] if m["status"] in ("verified", "probable")], {"verified": 1.0, "probable": 0.6})
        tiers = {s: sum(r["status"] == s for r in ranked) for s in ("verified", "probable", "unverified")}
        name_of = {i: c["name"] for i, c in self.store.companies([e["id"] for e in pool]).items()}
        report = {
            "query": query,
            "target": {
                "id": target_id, "name": target["name"], "domain": target.get("domain"), "role": target.get("role"),
                "market_scope": target.get("market_scope"), "quality": target.get("quality"),
                "industries": target.get("industries"),
                "offerings": [{"name": o.get("name"), "quote": o.get("quote"), "url": o.get("source_url")} for o in target_offers[:12]],
                "buckets": [{"id": m["bucket_id"], "kind": m["kind"], "label": m["label"]} for m in buckets.memberships(self.store, target_id) if m["kind"] != "learned"],
            },
            "results": ranked,
            "counts": {**tiers, "returned": len(ranked), "pool": len(pool), "shortlist": len(shortlist),
                       "rejected": len(rejected), "dropped": len(dropped)},
            "complete": len(ranked) >= limit,
            "rejected": rejected[:60],
            "dropped": dropped[:40],
            "pool": [
                {"id": e["id"], "name": name_of.get(e["id"], e["id"]), "fused": e["fused"], "channels": sorted(e["channels"])}
                for e in pool
            ],
            "diagnostics": {
                "version": version, "online": self.online, "trace": ctx.trace, "notes": ctx.notes,
                "provider_calls": dict(self.providers.calls), "provider_errors": list(self.providers.errors),
                "budget": budget.report(), "new_entities": len(ctx.created),
                "seconds": round(time.monotonic() - started, 2), "timings": timings,
            },
            "cache_hit": False,
        }
        self.store.put("result", key, report, self.config["ttl_days"]["result"] * 86400)
        self.store.commit()
        return report

    @staticmethod
    def _line_modes(ctx, target_offers):
        """Delivery mode of each product line: the mode its offerings agree on, if any."""
        by_id = {o["id"]: verify.delivery_mode(o) for o in target_offers}
        modes = {}
        for line in ctx.lines:
            found = {by_id.get(o) for o in line["offerings"]} - {None}
            if len(found) == 1:
                modes[line["id"]] = found.pop()
        return modes

    def _line_vectors(self, ctx, target_id):
        """Mean embedding of each product line's offerings."""
        if ctx.dense is None:
            return {}
        import numpy as np

        vectors = {}
        for line in ctx.lines:
            found = [v for v in (ctx.dense.vector(target_id, o) for o in line["offerings"]) if v is not None]
            if found:
                mean = np.mean(found, axis=0)
                vectors[line["id"]] = mean / max(float(np.linalg.norm(mean)), 1e-9)
        return vectors

    def _importance(self, ctx, target, rows):
        """One cached LLM call: order the strongest candidates by competitive importance and
        estimate each one's size band. Used only as scoring features; the verifier alone
        decides who may appear, so a wrong guess can reorder but never admit or remove."""
        conf = self.config["importance"]
        if not (conf["enabled"] and self.providers.has_llm):
            return False
        top = sorted((r for r in rows if r["status"] != "unverified"), key=lambda r: -r["score"])[: conf["top"]]
        if len(top) < 3:
            return False
        request = {
            "target": target["name"],
            "target_product_lines": [line["label"] for line in ctx.lines][:20],
            "candidates": [
                {"id": f"c{i}", "name": row["name"], "website": row.get("domain"),
                 "contests": [line["line"] for line in row["content"]["lines"][:4]]}
                for i, row in enumerate(top)
            ],
            "task": (
                "Order ALL candidate ids from the most to the least important direct competitor of the target: "
                "how much each one threatens the target's revenue across its product lines (market share, "
                "mindshare, breadth of lines contested). Also estimate each company's global employee band. "
                "Use null for a band you do not know; never invent."
            ),
            "line_task": "Estimate each target product line's share of the target's revenue/strategic weight (0-100, summing to ~100), so rivals on its core business can be told apart from rivals on side lines.",
            "schema": {"line_shares": [{"line": "", "share": 0}],
                       "ranking": [{"id": "c0", "employees": "1-10|11-50|51-200|201-500|501-1000|1001-5000|5001-10000|10001-50000|50001+|null"}]},
        }
        try:
            # Its own budget: a slow discovery phase must never starve the final ranking.
            reserve = Budget({"llm_calls": 1, "seconds": conf["seconds"]})
            result = as_object(self.providers.llm_json(IMPORTANCE_SYSTEM, json.dumps(request, ensure_ascii=False), reserve, "importance"), "ranking")
        except ProviderError as error:
            ctx.note("importance", error.kind)
            return False
        shares = {}
        for item in result.get("line_shares") or []:
            if isinstance(item, dict) and item.get("line") in {l["label"] for l in ctx.lines}:
                try:
                    shares[item["line"]] = max(0.0, float(item.get("share") or 0))
                except (TypeError, ValueError):
                    continue
        total = sum(shares.values())
        if total > 0 and len(shares) >= max(1, len(ctx.lines) // 2):
            weights = {label: value / total for label, value in shares.items()}
            ctx.trace["line_shares"] = {k: round(v, 3) for k, v in weights.items()}
            for row in rows:
                row["core_share"] = round(sum(weights.get(l["line"], 0.0) for l in row["content"]["lines"]), 4)
        by_id = {f"c{i}": row for i, row in enumerate(top)}
        order = [item for item in result.get("ranking") or [] if isinstance(item, dict) and item.get("id") in by_id]
        seen = []
        for item in order:
            if item["id"] not in seen:
                seen.append(item["id"])
        if len(seen) < len(top) // 2:
            ctx.note("importance", "incomplete_ranking")
            return False
        for position, item_id in enumerate(seen):
            by_id[item_id]["importance"] = 1.0 - position / max(1, len(top) - 1)
        for item in order:
            band = BANDS.get(str(item.get("employees")))
            row = by_id[item["id"]]
            if band and not row.get("employees"):
                row["employees"] = band
                row["size_estimated"] = True
                self._remember_size(row, band)
        return True

    def _remember_size(self, row, band):
        """Store an estimated size once per company (query-independent), marked as estimate."""
        for member in row["_members"]:
            company = self.store.company(member["id"])
            if company and not company.get("employees"):
                fields = {**(company.get("fields") or {}), "size_source": "llm_estimate"}
                self.store.update_company(member["id"], employees=band, fields=fields)

    def _rerank(self, ctx, members):
        """Cross-encoder bonus for the strongest line match of the top candidates.
        Positive-only: a low score never counts against a candidate."""
        if self.semantic is None or not self.config["semantic"]["rerank"]:
            return
        ranked = sorted(members, key=lambda m: -m["content"].get("content", 0))[: self.semantic.limit]
        offers = self.store.offerings_for([m["id"] for m in ranked])
        for member in ranked:
            lines = member["content"].get("lines") or []
            if not lines:
                continue
            best = lines[0]
            offering = next((o for o in offers.get(member["id"], []) if o.get("name") == best.get("offering")), None)
            passage = semantic.offering_text(member["name"], offering) if offering else member["name"]
            member["rerank"] = round(self.semantic.rerank("software for " + best["line"], [passage])[0], 4)

    def _member(self, target_offers, candidate, cand_offers, decision, entry):
        """One verified company with its evidence, before corporate roll-up."""
        names = {o["id"]: o for o in target_offers}
        theirs = {o["id"]: o for o in cand_offers}
        matches = []
        for similarity, t_id, c_id in (decision.get("content") or {}).get("pairs", []):
            t, c = names.get(t_id, {}), theirs.get(c_id, {})
            matches.append({
                "target_offering": t.get("name"), "candidate_offering": c.get("name"), "similarity": similarity,
                "evidence": [
                    {"side": "target", "quote": t.get("quote"), "url": t.get("source_url")},
                    {"side": "candidate", "company": candidate["name"], "quote": c.get("quote"), "url": c.get("source_url")},
                ],
            })
        judge = decision.get("judge") or {}
        sources = sorted({u for info in entry["channels"].values() for u in info.get("sources") or []})
        return {
            "id": candidate["id"], "name": candidate["name"], "name_key": candidate["name_key"],
            "domain": candidate.get("domain"), "group_id": candidate.get("group_id") or candidate["id"],
            "parent": (candidate.get("fields") or {}).get("parent"),
            "status": decision["status"], "explanation": decision.get("explanation"), "reasons": decision["reasons"],
            "content": decision.get("content") or {}, "offering_matches": matches,
            "judge": {k: judge.get(k) for k in ("verdict", "shared_job", "quotes", "reasons")} if judge else None,
            "nominated_by": decision.get("nominated_by", []), "channels": entry["channels"], "sources": sources[:6],
            "role": decision.get("role"), "quality": candidate.get("quality"), "industries": candidate.get("industries") or [],
            "country": candidate.get("country"), "market_scope": candidate.get("market_scope"),
            "employees": candidate.get("employees"), "followers": candidate.get("followers"),
            "offering_count": len(cand_offers), "centrality": candidate.get("centrality") or 0,
        }

    @staticmethod
    def _groups(members):
        groups = {}
        for member in members:
            groups.setdefault(member["group_id"], []).append(member)
        return groups

    def _aggregate(self, group):
        """Roll brands and business units up to one competitor (e.g. Canva incl. Affinity):
        product lines contested, evidence, citations and nominations are combined."""
        order = {"verified": 0, "probable": 1, "unverified": 2}
        group = sorted(group, key=lambda m: (order[m["status"]], -m["content"].get("content", 0)))
        lead = group[0]
        lines = {}
        for member in group:
            for row in member["content"].get("lines", []):
                if row["line"] not in lines or row["score"] > lines[row["line"]]["score"]:
                    lines[row["line"]] = {**row, "company": member["name"]}
        total = max((m["content"].get("lines_total", 0) for m in group), default=0)
        content = {
            **lead["content"],
            "content": max(m["content"].get("content", 0) for m in group),
            "shared_words": max(m["content"].get("shared_words", 0) for m in group),
            "reverse": max(m["content"].get("reverse", 0) for m in group),
            "lines": sorted(lines.values(), key=lambda r: -r["score"]),
            "lines_covered": len(lines),
            "lines_total": total,
        }
        content["effective_lines"] = verify.effective_lines(content["lines"], getattr(self, "_line_sim", {}))
        content["effective_total"] = max((m["content"].get("effective_total", 0) for m in group), default=0)
        content["coverage"] = round(min(1.0, content["effective_lines"] / content["effective_total"]), 4) if content["effective_total"] else 0.0
        channels = {}
        for member in group:
            for name, info in member["channels"].items():
                if name not in channels or info.get("rank", 99) < channels[name].get("rank", 99):
                    channels[name] = info
        judges = [m["judge"]["verdict"] for m in group if m.get("judge")]
        judge = next((v for v in ("substitute", "partial_overlap") if v in judges), judges[0] if judges else None)
        name, brands = self._display_name(group)
        row = {
            "id": lead["id"], "name": name, "brands": brands, "domain": lead["domain"], "group_id": lead["group_id"],
            "status": lead["status"], "reasons": lead["reasons"], "content": content,
            "nominated_by": sorted({n for m in group for n in m["nominated_by"]}),
            "channels": channels, "judge": judge,
            "judge_detail": next((m["judge"] for m in group if m.get("judge")), None),
            "sources": sorted({u for m in group for u in m["sources"]})[:6],
            "offering_matches": sorted((x for m in group for x in m["offering_matches"]), key=lambda x: -x["similarity"])[:4],
            "role": lead["role"], "quality": min((m["quality"] or "C") for m in group),
            "industries": sorted({i for m in group for i in m["industries"]}),
            "country": lead["country"], "market_scope": lead["market_scope"],
            "employees": max((m["employees"] or 0) for m in group) or None,
            "followers": max((m["followers"] or 0) for m in group) or None,
            "offering_count": sum(m["offering_count"] for m in group),
            "rerank": max((m.get("rerank") or 0) for m in group),
            "importance": None,
            "exclusivity": 0.0,
            "core_share": None,
            "centrality": sum(m["centrality"] for m in group),
            "matched_offering": content["lines"][0]["line"] if content["lines"] else None,
            "_members": group,
        }
        row["explanation"] = verify.explain(None, None, content, {"verdict": judge, "shared_job": (row["judge_detail"] or {}).get("shared_job")} if judge else None,
                                            row["nominated_by"], [], self._surface)
        return row

    @staticmethod
    def _display_name(group):
        """Group label: a member whose name prefixes all others (Google > Google Cloud), else
        the parent named by the brands (Canva for Affinity), else the strongest member."""
        names = [m["name"] for m in group]
        keys = [m["name_key"] for m in group]
        if len(group) == 1:
            return names[0], []
        for name, key in zip(names, keys):
            if all(other == key or other.startswith(key + " ") for other in keys):
                return name, [n for n in names if n != name]
        parents = [m["parent"] for m in group if m.get("parent")]
        if parents:
            parent = parents[0]
            return parent, [n for n in names if text.name_key(n) != text.name_key(parent)]
        return names[0], names[1:]

    @staticmethod
    def _public(row):
        lines = row["content"]["lines"]
        return {
            "rank": row["rank"], "id": row["id"], "name": row["name"], "brands": row["brands"], "domain": row["domain"],
            "status": row["status"], "score": row["score"], "explanation": row["explanation"], "reasons": row["reasons"],
            "product_lines": [{"line": l["line"], "their_offering": l.get("offering"), "company": l.get("company"), "similarity": l["score"]} for l in lines[:8]],
            "lines_covered": row["content"]["lines_covered"], "lines_total": row["content"]["lines_total"],
            "offering_matches": row["offering_matches"], "judge": row["judge_detail"],
            "nominated_by": row["nominated_by"], "channels": sorted(row["channels"]), "sources": row["sources"],
            "role": row["role"], "quality": row["quality"], "features": row["features"],
            "size_estimated": bool(row.get("size_estimated")),
        }

    def _save_edge(self, target_id, row, values, version):
        import json

        self.store.db.execute(
            "INSERT OR REPLACE INTO edge VALUES (?,?,?,?,?,?,?,?)",
            (target_id, row["id"], row["status"], (row.get("score") or 0) / 100, json.dumps(row["reasons"]), json.dumps(values), version, time.time()),
        )
