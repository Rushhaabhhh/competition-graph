"""Sparse TF-IDF vectors over company and offering text.

Boilerplate is removed statistically: terms present in more than `max_df_ratio` of the
corpus get no weight, so "solutions", "leading" or "services" stop mattering once the
corpus is large enough, in any industry, with no stop list to maintain. Terms seen in
only one company (brand and product names) can never match another company, so they are
dropped from vectors instead of diluting every similarity. A company's own name keeps a
reduced weight: it rarely helps, except when rivals advertise compatibility with it
("MongoDB-compatible", "Photoshop alternative"), which is a strong substitution signal.
"""

import math
from collections import Counter

from . import text

OWN_NAME_WEIGHT = 0.3


def company_terms(company, offerings, field_weights, bigram_weight, surface=None):
    """Weighted bag of terms for a company, offerings weighted highest, own name removed."""
    fields = company.get("fields") or {}
    bag = Counter()
    own = set(text.tokens(company.get("name", "")))

    def add(value, weight):
        for term in text.terms(value, surface=surface):
            factor = OWN_NAME_WEIGHT if own and own.intersection(term.split()) else 1.0
            bag[term] += factor * weight * (bigram_weight if " " in term else 1.0)

    add(fields.get("description"), field_weights["description"])
    add(fields.get("about"), field_weights["about"])
    add(fields.get("slogan"), field_weights["slogan"])
    add(fields.get("lead_note"), field_weights["description"] * 0.5)
    add("; ".join(fields.get("specialties") or []), field_weights["specialties"])
    add("; ".join(company.get("industries") or []), field_weights["industries"])
    for offering in offerings:
        add(offering_text(offering), field_weights["offerings"])
    return bag


def offering_text(offering):
    parts = [offering.get("name"), offering.get("description"), offering.get("outcome"), offering.get("buyer")]
    quote = offering.get("quote")
    if quote and text.comparable(quote) not in text.comparable(" ".join(p for p in parts if p)):
        parts.append(quote)
    return ". ".join(p for p in parts if p)


def offering_bag(offering, own_name=""):
    own = set(text.tokens(own_name))
    bag = Counter()
    for term in text.terms(offering_text(offering)):
        bag[term] += OWN_NAME_WEIGHT if own and own.intersection(term.split()) else 1.0
    return bag


class Vectorizer:
    def __init__(self, df, total, config):
        self.df = df
        self.total = max(1, total)
        self.config = config
        large = self.total >= 50
        self.max_df = config["max_df_ratio"] * self.total if large else float("inf")
        self.min_df = 2 if large else 1

    def idf(self, term):
        count = self.df.get(term, 0)
        if count > self.max_df or count < self.min_df:
            return 0.0
        return math.log((self.total + 1) / (count + 1)) + 1.0

    def vector(self, bag, limit=None):
        weights = {}
        for term, count in bag.items():
            idf = self.idf(term)
            if idf > 0 and count > 0:
                weights[term] = (1.0 + math.log(max(count, 1.0))) * idf
        if limit:
            weights = dict(sorted(weights.items(), key=lambda kv: (-kv[1], kv[0]))[:limit])
        return normalize(weights)


def normalize(weights):
    norm = math.sqrt(sum(w * w for w in weights.values()))
    return {t: round(w / norm, 5) for t, w in weights.items()} if norm else {}


def cosine(a, b):
    if not a or not b:
        return 0.0
    if len(a) > len(b):
        a, b = b, a
    return sum(w * b.get(t, 0.0) for t, w in a.items())


def support(a, b):
    """Cosine discounted when it rests on few distinct shared words (thin evidence).

    One shared word keeps half the similarity, two keep 75%, three 87.5%; a bigram counts
    as its own shared feature. This stops two tiny profiles that both say 'enterprise'
    from looking like perfect substitutes.
    """
    shared = a.keys() & b.keys() if a and b else set()
    if not shared:
        return 0.0
    words = {w for term in shared for w in term.split()}
    distinct = len(words) + sum(1 for term in shared if " " in term)
    return cosine(a, b) * (1.0 - 0.5 ** distinct)


def centroid(vectors, limit):
    total = Counter()
    for vector in vectors:
        total.update(vector)
    top = dict(sorted(total.items(), key=lambda kv: (-kv[1], kv[0]))[:limit])
    return normalize(top)


def shared_terms(a, b, limit=6, surface=None):
    common = [(a[t] * b[t], t) for t in a.keys() & b.keys()]
    terms = [t for _, t in sorted(common, reverse=True)[:limit]]
    return [display(t, surface) for t in terms] if surface else terms


def display(term, surface):
    return " ".join(surface.get(word, word) for word in term.split())
