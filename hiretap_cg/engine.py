"""Company lookup contract and separate direct/talent result lists."""
from contextlib import closing
from functools import lru_cache
import json
from pathlib import Path

from .catalog import Catalog
from .profiles import clean, market_key, role_key
from .ranking import Model, pick, status


def load_model(path=None):
    if path is None:
        return Model()
    body = json.loads(Path(path).read_text(encoding="utf-8"))
    return Model(body["weights"], body["version"])


def lookup(catalog, company, *, role="", market="", limit=20, model=None):
    name = clean(company)
    if not name or len(name) > 180 or not 1 <= limit <= 50:
        raise ValueError("A valid company name and limit from 1 to 50 are required")
    anchors = catalog.aliases(name)
    if not anchors:
        return {"error": "company_not_found"}
    if len(anchors) > 1:
        return {"error": "ambiguous_company",
                "choices": [{"company_id": row["id"], "name": row["name"], "domain": row["domain"]}
                            for row in anchors]}
    profile = anchors[0]
    role, market = role_key(role), market_key(market)
    model = model or Model()
    result = {
        "company": {"company_id": profile["id"], "name": profile["name"], "domain": profile["domain"]},
        "snapshot_version": catalog.metadata["version"], "as_of": catalog.metadata["as_of"],
        "model_version": model.version, "talent_scope": {"role": role, "market": market},
        "status": {}, "retrieval": {},
    }
    for relation, output in (("direct", "direct_competitors"), ("talent", "talent_peers")):
        identities, diagnostics = catalog.candidates(profile, relation, role, market)
        candidates = [catalog.get(identity) for identity in identities]
        matches = pick(profile, candidates, relation, model, limit, role, market)
        result[output] = matches
        result["status"][output] = status(profile, relation, matches, role, market)
        result["retrieval"][output] = diagnostics
    return result


class Engine:
    """Reads one immutable snapshot per process with a bounded result cache."""

    def __init__(self, path, model=None, cache_size=512):
        self.path = Path(path).resolve()
        with closing(Catalog(self.path)) as catalog:
            self.version = catalog.metadata["version"]
        self.model = model or Model()
        self.cached = lru_cache(maxsize=cache_size)(self._lookup)

    def _lookup(self, company, role, market, limit):
        with closing(Catalog(self.path)) as catalog:
            if catalog.metadata["version"] != self.version:
                raise ValueError("Reopen the engine to switch catalog versions")
            return json.dumps(lookup(catalog, company, role=role, market=market,
                                     limit=limit, model=self.model), ensure_ascii=False)

    def search(self, company, role="", market="", limit=20):
        # Cache serialized results so callers cannot mutate cached evidence.
        return json.loads(self.cached(company.strip(), role_key(role), market_key(market), limit))
