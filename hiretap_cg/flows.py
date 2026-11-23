"""Bounded sparse shared-source retrieval and evidence-backed bundle compilation."""
from collections import defaultdict
from functools import lru_cache
from math import log, log1p, sqrt
import json

from .catalog import encode
from .engine import lookup
from .scopes import backoff

MAX_SOURCE_KEYS = 24
MAX_POSTING = 128
MAX_CANDIDATES = 160
MAX_PEERS = 20
MIN_SUPPORT = 3
OUTPUT_WIDTH = 20
PRIOR_STRENGTH = 8


class Features:
    def __init__(self, db, catalog):
        self.db = db
        self.catalog = catalog
        self.profile = lru_cache(2048)(self.read_profile)
        self.market = lru_cache(256)(self.read_market)
        self.peers = lru_cache(512)(self.find_peers)
        self.business = lru_cache(256)(self.business_peers)

    def read_profile(self, identity, scope, kind):
        args = (identity, *scope, kind)
        support = self.db.execute("""SELECT n FROM support WHERE company=? AND role=? AND market=?
                                     AND band=? AND kind=?""", args).fetchone()
        if support is None:
            return 0, {}
        terms = self.db.execute("""SELECT value,n,weight FROM feature WHERE company=? AND role=? AND market=?
                                   AND band=? AND kind=? ORDER BY weight DESC,value LIMIT 128""", args)
        return support[0], {value: (n, weight) for value, n, weight in terms}

    def read_market(self, scope, kind):
        args = (*scope, kind)
        total = self.db.execute("""SELECT n FROM market_support WHERE role=? AND market=? AND band=? AND kind=?""", args).fetchone()
        return (total or (0,))[0]

    def find_peers(self, anchor, role, market, exhaustive=False):
        scope = (role, market, "")
        support, sources = self.profile(anchor, scope, "employer")
        if support < MIN_SUPPORT:
            return []
        total = self.db.execute("""SELECT count(*) FROM support WHERE role=? AND market=? AND band=''
                                   AND kind='employer' AND n>=?""", (role, market, MIN_SUPPORT)).fetchone()[0]
        weights = {}
        inverse = {}
        for source, (_, weight) in sources.items():
            row = self.db.execute("SELECT n FROM frequency WHERE role=? AND market=? AND value=?",
                                  (role, market, source)).fetchone()
            if row and row[0] > 1:
                inverse[source] = 1 + log((1 + total) / (1 + row[0]))
                weights[source] = (log1p(weight) * inverse[source], row[0])
        retrieved = defaultdict(float)
        keys = sorted(weights, key=lambda key: (weights[key][1], -weights[key][0], key))[:MAX_SOURCE_KEYS]
        for source in keys:
            postings = self.db.execute("""SELECT company FROM feature
                WHERE role=? AND market=? AND band='' AND kind='employer' AND value=?
                ORDER BY n DESC, company LIMIT ?""", (role, market, source, MAX_POSTING)).fetchall()
            for (company,) in postings:
                if company != anchor:
                    retrieved[company] += weights[source][0]
        shortlist = sorted(retrieved, key=lambda k: (-retrieved[k], k))[:MAX_CANDIDATES]
        if exhaustive:
            shortlist = [identity for (identity,) in self.db.execute("""SELECT company FROM support
                WHERE role=? AND market=? AND band='' AND kind='employer' AND n>=? AND company<>?""",
                (role, market, MIN_SUPPORT, anchor))]
        matches = []
        base = self.catalog.get(anchor)
        for identity in shortlist:
            profile = self.catalog.get(identity)
            if profile["slug"] in base["affiliated"] or base["slug"] in profile["affiliated"]:
                continue
            other_support, other = self.profile(identity, scope, "employer")
            common = sources.keys() & other.keys() & weights.keys()
            shared = sorted(key for key in common if min(sources[key][0], other[key][0]) >= 2)
            if other_support < MIN_SUPPORT or not shared:
                continue
            other_weights = {}
            for key, (_, weight) in other.items():
                if key not in inverse:
                    row = self.db.execute("SELECT n FROM frequency WHERE role=? AND market=? AND value=?",
                                          (role, market, key)).fetchone()
                    inverse[key] = 1 + log((1 + total) / (1 + (row or (1,))[0]))
                other_weights[key] = log1p(weight) * inverse[key]
            # Full selected-vector norms include unique sources, avoiding inflated cosine.
            base_norm = sum((log1p(weight) * inverse.get(key, 1 + log((1 + total) / 2))) ** 2
                            for key, (_, weight) in sources.items())
            other_norm = sum(weight ** 2 for weight in other_weights.values())
            similarity = sum(weights[k][0] * other_weights[k] for k in common) / sqrt(base_norm * other_norm)
            matches.append({"company_id": identity, "name": profile["name"],
                            "relevance": round(100 * similarity, 3), "evidence_type": "profile_shared_sources",
                            "support": {"company": support, "peer": other_support},
                            "scope": {"role": role, "market": market},
                            "reasons": {"shared_sources": [{"company_id": key, "own_hires": sources[key][0],
                                                             "peer_hires": other[key][0]} for key in shared[:8]]}})
        return sorted(matches, key=lambda row: (-row["relevance"], row["company_id"]))[:MAX_PEERS]

    def business_peers(self, company):
        result = lookup(self.catalog, company, limit=MAX_PEERS)
        return [(row["company_id"], row["relevance"] / 100) for row in result["direct_competitors"]]

    def blended(self, peers, candidate_scope, kind, anchor):
        eligible = []
        for company, affinity in peers:
            support, values = self.profile(company, candidate_scope, kind)
            if support < MIN_SUPPORT or affinity <= 0:
                continue
            counts = {key: value for key, value in values.items()
                      if kind != "employer" or key != anchor}
            total = support if kind == "skill_pair" and counts else sum(weight for _, weight in counts.values())
            if total:
                eligible.append((company, affinity * sqrt(min(support, 30)), support, counts, total))
        mass = sum(row[1] for row in eligible)
        distribution = defaultdict(float)
        contributing_mass = 0.
        observed = defaultdict(int)
        for _, weight, _, counts, total in eligible:
            # Absolute cap leaves unused mass with the market baseline instead of
            # letting one available peer dominate by renormalization.
            normalized = min(.4, weight / mass)
            contributing_mass += normalized
            for key, (count, weight) in counts.items():
                distribution[key] += normalized * (count if kind == "skill_pair" else weight) / total
                observed[key] += count
        return sum(row[2] for row in eligible), dict(distribution), [row[0] for row in eligible], contributing_mass, dict(observed)

    def family(self, company, requested, kind):
        business = self.business(company)
        coarse = self.peers(company, requested[0], requested[1]) or self.peers(company, requested[0], "") or self.peers(company, "", "")
        talent = [(row["company_id"], row["relevance"] / 100) for row in coarse]
        for candidate_scope in backoff(requested):
            own_n, own = self.profile(company, candidate_scope, kind)
            direct_n, direct, direct_ids, direct_mass, direct_observed = self.blended(business, candidate_scope, kind, company)
            flow_n, flow, flow_ids, flow_mass, flow_observed = self.blended(talent, candidate_scope, kind, company)
            if own_n < MIN_SUPPORT:
                own_n, own = 0, {}
            keys = own.keys() | direct.keys() | flow.keys()
            if not keys:
                continue
            market_n = self.market(candidate_scope, kind)
            own_mass = own_n if kind == "skill_pair" else sum(weight for _, weight in own.values())
            items = []
            for item in keys:
                row = self.db.execute("""SELECT n FROM market_feature WHERE role=? AND market=? AND band=?
                                         AND kind=? AND value=?""", (*candidate_scope, kind, item)).fetchone()
                market_count = (row or (0,))[0]
                baseline = (market_count + 1) / (market_n + 2)
                own_values = own.get(item, (0, 0))
                own_share = own_values[0 if kind == "skill_pair" else 1] / own_mass if own_mass else 0
                direct_p = direct.get(item, 0) + (1 - direct_mass) * baseline
                flow_p = flow.get(item, 0) + (1 - flow_mass) * baseline
                combined = (own_n * own_share + PRIOR_STRENGTH * direct_p) / (own_n + PRIOR_STRENGTH)
                items.append({"key": item, "market_prevalence": round(baseline, 6),
                              "own_prevalence": round(own_share, 6),
                              "evidence_counts": {"own": own_values[0],
                                                  "competitor": direct_observed.get(item, 0),
                                                  "talent": flow_observed.get(item, 0)},
                              "own_lift": lift((own_n * own_share + 4 * baseline) / (own_n + 4), baseline)
                                          if item in own else 0,
                              "competitor_lift": lift(direct_p, baseline) if item in direct else 0,
                              "talent_lift": lift(flow_p, baseline) if item in flow else 0,
                              "combined_lift": lift(combined, baseline) if item in own or item in direct else 0})
            items.sort(key=lambda row: (-max(row["own_lift"], row["competitor_lift"], row["talent_lift"]), row["key"]))
            return {"scope_used": dict(zip(("role", "market", "seniority"), candidate_scope)),
                    "support": {"own": own_n, "competitor": direct_n, "talent": flow_n, "market": market_n},
                    "reliability": {name: round(min(.95, n / (n + PRIOR_STRENGTH)), 4)
                                    for name, n in (("own", own_n), ("competitor", direct_n), ("talent", flow_n))},
                    "peer_company_ids": {"competitor": direct_ids, "talent": flow_ids}, "items": items[:OUTPUT_WIDTH]}
        return None

    def bundle(self, company, requested):
        families = {kind: family for kind in ("employer", "title", "skill_pair") if (family := self.family(company, requested, kind))}
        return {"status": "available" if families else "insufficient_evidence",
                "company_id": company, "scope_requested": dict(zip(("role", "market", "seniority"), requested)),
                "families": families}


def lift(value, baseline):
    return round(max(0., min(3., log(max(value, 1e-12) / baseline))), 5)
