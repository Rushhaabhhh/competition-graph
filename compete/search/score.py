"""Relevance scoring: a logistic model over evidence features, with learnable weights.

Default weights are priors in config/pipeline.json. `fit` re-learns them from graded
pairs (benchmarks, reviewer labels or audited results) so the scorer improves from data
instead of hand tuning. The score orders members; it never admits a rejected candidate.
"""

import json
import math
import random

FEATURES = ("depth", "breadth", "share", "reverse", "prominence", "nominations", "proposal", "judge",
            "dense", "rerank", "exclusivity", "importance", "core_share", "industry", "geo", "role", "evidence")


def _log(value):
    return math.log10(value) if value and value > 0 else None


def _clip(value):
    return max(0.0, min(1.0, value))


def prominence(profile):
    """Market weight of a competitor from whatever the data offers: headcount, followers,
    breadth of its own portfolio and how many independent sources cite it."""
    parts = []
    employees, followers = _log(profile.get("employees")), _log(profile.get("followers"))
    if employees is not None:
        parts.append(_clip((employees - 1) / 4))
    if followers is not None:
        parts.append(_clip((followers - 2) / 5))
    parts.append(1 - math.exp(-(profile.get("offering_count") or 0) / 4))
    parts.append(1 - math.exp(-(profile.get("centrality") or 0) / 3))
    return sum(parts) / len(parts)


def features(target, profile):
    """Features of one candidate (or a corporate group rolled up into one profile)."""
    content = profile["content"]
    covered = content.get("effective_lines", content.get("lines_covered", 0))
    t_ind = {i.lower() for i in target.get("industries") or []}
    c_ind = {i.lower() for i in profile.get("industries") or []}
    if target.get("country") and profile.get("country"):
        geo = 1.0 if target["country"] == profile["country"] or "global" in (target.get("market_scope"), profile.get("market_scope")) else 0.3
    else:
        geo = 0.5
    proposal = 0.0
    for channel in ("llm",):
        info = (profile.get("channels") or {}).get(channel)
        if info:
            proposal = max(proposal, 1.0 / (1 + 0.08 * (info.get("rank", 1) - 1)))
    return {
        "depth": min(1.0, (content.get("content") or 0) / 0.5) * min(1.0, (content.get("shared_words") or 0) / 3),
        "breadth": 1 - math.exp(-covered / 1.5),
        "share": content.get("coverage") or 0.0,
        "reverse": content.get("reverse") or 0.0,
        "prominence": prominence(profile),
        "nominations": min(1.0, len(profile.get("nominated_by") or []) / 3),
        "proposal": proposal,
        "judge": {"substitute": 1.0, "partial_overlap": 0.5}.get(profile.get("judge"), 0.0),
        "dense": _clip(((content.get("dense") or 0) - 0.3) / 0.4),
        "rerank": profile.get("rerank") or 0.0,
        "exclusivity": profile.get("exclusivity") or 0.0,
        # Missing importance (no LLM, or outside the ranked top) is neutral, not negative.
        "importance": 0.5 if profile.get("importance") is None else profile["importance"],
        # Share of the target's business the candidate contests (line weights from the
        # importance step); without weights every line counts equally.
        "core_share": profile["core_share"] if profile.get("core_share") is not None else (content.get("coverage") or 0.0),
        "industry": len(t_ind & c_ind) / len(t_ind | c_ind) if t_ind and c_ind else 0.0,
        "geo": geo,
        "role": {"same": 1.0, "compatible": 0.7, "partial": 0.4}.get(profile.get("role"), 0.3),
        "evidence": {"A": 1.0, "B": 0.6}.get(profile.get("quality"), 0.2),
    }


def probability(values, model):
    z = model["bias"] + sum(model["weights"].get(k, 0.0) * v for k, v in values.items())
    return 1.0 / (1.0 + math.exp(-max(-30, min(30, z))))


def fit(rows, prior, epochs=400, rate=0.1, l2=0.01, seed=7):
    """Logistic regression (gradient descent, L2 towards the prior) on (features, label) rows."""
    if len({label for _, label in rows}) < 2:
        raise ValueError("Need both positive and negative labelled pairs to fit the scorer.")
    weights = dict(prior["weights"])
    bias = prior["bias"]
    rng = random.Random(seed)
    data = list(rows)
    for _ in range(epochs):
        rng.shuffle(data)
        for values, label in data:
            p = probability(values, {"bias": bias, "weights": weights})
            error = p - label
            bias -= rate * error
            for key in FEATURES:
                weights[key] -= rate * (error * values.get(key, 0.0) + l2 * (weights[key] - prior["weights"].get(key, 0.0)))
    model = {"bias": round(bias, 4), "weights": {k: round(v, 4) for k, v in weights.items()}}
    correct = sum((probability(v, model) >= 0.5) == bool(label) for v, label in rows)
    return model, round(correct / len(rows), 4)


def load_model(store, config):
    return store.meta("score_model") or config["score"]


def training_rows(store):
    """Join graded labels with the feature snapshots stored on edges."""
    rows = []
    for target, candidate, grade in store.db.execute("SELECT target, candidate, grade FROM label"):
        row = store.db.execute("SELECT features FROM edge WHERE a=? AND b=?", (target, candidate)).fetchone()
        if row and row[0]:
            rows.append((json.loads(row[0]), 1 if grade >= 1 else 0))
    return rows
