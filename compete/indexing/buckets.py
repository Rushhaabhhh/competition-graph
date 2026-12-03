"""Dynamic bucketing: industry, keyphrase postings, hierarchical clusters, learned buckets.

No category is written by hand. Clusters are induced from offering text with spherical
k-means (two levels), and each cluster is labelled by its strongest centroid terms.
Learned buckets are written back by searches: verified competitors of one company become
candidates for every other company in the same cluster or industry.

The full rebuild is an offline batch job. New or discovered companies are placed into the
existing structure incrementally by `assign`, so the index never blocks a search.
"""

import json
import random
import time
from collections import Counter, defaultdict

from ..core import text
from ..core.vectors import Vectorizer, centroid, company_terms, cosine, display, offering_bag


def _vectorizer(store, config):
    df = {row[0]: row[1] for row in store.db.execute("SELECT term, df FROM term_df")}
    return Vectorizer(df, store.meta("doc_count", 0), config["index"])


def _documents(store, config, surface=None):
    conf = config["index"]
    ids = store.all_company_ids()
    for start in range(0, len(ids), 1000):
        chunk = ids[start : start + 1000]
        companies = store.companies(chunk)
        offerings = store.offerings_for(chunk)
        for company_id in chunk:
            company = companies[company_id]
            own = offerings.get(company_id, [])
            yield company, own, company_terms(company, own, conf["field_weights"], conf["bigram_weight"], surface)


def surface_map(store, terms):
    """Readable word for each stemmed word used in the given terms."""
    words = sorted({w for term in terms for w in term.split()})
    result = {}
    for start in range(0, len(words), 500):
        chunk = words[start : start + 500]
        marks = ",".join("?" * len(chunk))
        for term, surface in store.db.execute(f"SELECT term, surface FROM term_df WHERE term IN ({marks})", chunk):
            if surface:
                result[term] = surface
    return result


def kmeans(vectors, k, iterations, seed, centroid_terms):
    """Spherical k-means on sparse vectors with k-means++ seeding and an inverted index."""
    ids = sorted(vectors)
    if not ids:
        return {}, []
    k = max(1, min(k, len(ids)))
    rng = random.Random(seed)
    sample = ids if len(ids) <= 5000 else rng.sample(ids, 5000)
    centroids = [vectors[rng.choice(sample)]]
    best = {i: cosine(vectors[i], centroids[0]) for i in sample}
    while len(centroids) < k:
        weights = [max(1e-6, 1.0 - best[i]) ** 2 for i in sample]
        pick = rng.choices(sample, weights)[0]
        centroids.append(vectors[pick])
        for i in sample:
            best[i] = max(best[i], cosine(vectors[i], centroids[-1]))
    assignment = {}
    for _ in range(iterations):
        index = defaultdict(list)
        for c, vector in enumerate(centroids):
            for term, weight in vector.items():
                index[term].append((c, weight))
        changed = 0
        members = defaultdict(list)
        for i in ids:
            scores = Counter()
            for term, weight in vectors[i].items():
                for c, cw in index.get(term, ()):
                    scores[c] += weight * cw
            choice = max(scores.items(), key=lambda kv: (kv[1], -kv[0]))[0] if scores else rng.randrange(len(centroids))
            if assignment.get(i) != choice:
                changed += 1
            assignment[i] = choice
            members[choice].append(i)
        new = []
        for c in range(len(centroids)):
            if members[c]:
                new.append(centroid([vectors[i] for i in members[c]], centroid_terms))
            else:  # re-seed an empty cluster with the worst-fitting document
                worst = min(ids, key=lambda i: cosine(vectors[i], centroids[assignment[i]]))
                new.append(vectors[worst])
        centroids = new
        if changed == 0:
            break
    return assignment, centroids


def _label(vector, surface=None, count=3):
    words, used = [], set()
    for term, _ in sorted(vector.items(), key=lambda kv: -kv[1]):
        parts = set(term.split())
        if parts <= used:
            continue
        words.append(display(term, surface or {}))
        used |= parts
        if len(words) == count:
            break
    return " · ".join(words) or "unlabelled"


class _Centroids:
    """Nearest-centroid lookup through an inverted index over centroid terms."""

    def __init__(self, items):
        self.ids = [i for i, _ in items]
        self.vectors = [v for _, v in items]
        self.index = defaultdict(list)
        for position, vector in enumerate(self.vectors):
            for term, weight in vector.items():
                self.index[term].append((position, weight))

    def nearest(self, vector):
        scores = Counter()
        for term, weight in vector.items():
            for position, cw in self.index.get(term, ()):
                scores[position] += weight * cw
        if not scores:
            return None, 0.0
        position, score = max(scores.items(), key=lambda kv: (kv[1], -kv[0]))
        return self.ids[position], score


def build_index(store, config, log=None):
    """Full rebuild in two streaming passes; memory does not grow with company count.

    Pass 1 counts document frequencies. Pass 2 writes vectors, postings and industry/label
    buckets, and keeps a reservoir sample. Clusters are fitted on the sample (k-means plus
    a bisecting second level) and then every company is assigned by nearest centroid.
    """
    from .enrich import merge_duplicates, resolve_groups, split_shared_domains

    conf = config["index"]
    started = time.time()
    duplicates = merge_duplicates(store)
    platforms = split_shared_domains(store, conf["shared_domain_min"])
    groups = resolve_groups(store)
    surface = text.surface_counter()
    df, total = Counter(), 0
    for _, _, bag in _documents(store, config, surface):
        df.update(bag.keys())
        total += 1
    readable = {stem: forms.most_common(1)[0][0] for stem, forms in surface.items()}
    store.db.execute("DELETE FROM term_df")
    store.db.executemany("INSERT INTO term_df VALUES (?,?,?)", ((t, n, readable.get(t)) for t, n in df.items()))
    store.set_meta("doc_count", total)
    vectorizer = Vectorizer(df, total, conf)
    store.db.execute("DELETE FROM vector")
    store.db.execute("DELETE FROM posting")
    store.db.execute("DELETE FROM bucket_member WHERE bucket_id IN (SELECT id FROM bucket WHERE kind IN ('industry','cluster'))")
    store.db.execute("DELETE FROM bucket WHERE kind IN ('industry','cluster')")
    rng = random.Random(conf["seed"])
    sample, seen = {}, 0
    labels = {}
    with_vectors = 0
    for index, (company, offerings, bag) in enumerate(_documents(store, config)):
        vector = vectorizer.vector(bag, conf["vector_terms"])
        offering_vectors = [{"id": o["id"], "name": o.get("name"), "terms": vectorizer.vector(offering_bag(o, company["name"]), 40)} for o in offerings]
        _save_vector(store, company["id"], vector, offering_vectors, conf["posting_terms"])
        if vector:
            with_vectors += 1
            seen += 1
            if len(sample) < conf["kmeans_sample"]:
                sample[company["id"]] = vector
            else:
                slot = rng.randrange(seen)
                if slot < conf["kmeans_sample"]:
                    sample.pop(next(iter(sample)))
                    sample[company["id"]] = vector
        for label in company.get("industries") or []:
            key = text.name_key(label)
            if key:
                labels.setdefault(key, label)
                store.db.execute("INSERT OR REPLACE INTO bucket_member VALUES (?,?,?,?,?)", ("industry:" + key, company["id"], 1.0, "label", started))
        if index % 2000 == 1999:
            store.commit()
    store.db.executemany("INSERT OR REPLACE INTO bucket (id, kind, label, size) VALUES (?,?,?,0)", (("industry:" + k, "industry", v) for k, v in labels.items()))
    clusters = _fit_clusters(store, sample, conf, readable)
    _assign_all(store, conf)
    store.db.execute("UPDATE bucket SET size=(SELECT COUNT(*) FROM bucket_member m WHERE m.bucket_id=bucket.id) WHERE kind IN ('industry','cluster')")
    cited = compute_centrality(store)
    store.set_meta("index_built_at", started)
    store.set_meta("index_version", config["version"] + ":" + str(int(started)))
    store.db.execute("UPDATE company SET indexed_at=?", (started,))
    store.commit()
    summary = {
        "companies": total, "with_vectors": with_vectors, "terms": len(df), "label_buckets": len(labels),
        "clusters": clusters, "ownership_groups": groups, "platform_hosted": platforms, "merged_duplicates": duplicates, "cited_companies": cited,
        "seconds": round(time.time() - started, 2),
    }
    if log:
        log(json.dumps(summary))
    return summary


def _fit_clusters(store, sample, conf, surface):
    """Fit level-1 and level-2 centroids on the sample and save the bucket rows."""
    if not sample:
        return {"level1": 0, "level2": 0}
    if len(sample) < conf["kmeans_min_docs"]:
        level1, centroids = {i: 0 for i in sample}, [centroid(sample.values(), conf["centroid_terms"])]
    else:
        k = min(conf["kmeans_max_k"], max(2, round((len(sample) / 2) ** 0.5)))
        level1, centroids = kmeans(sample, k, conf["kmeans_iterations"], conf["seed"], conf["centroid_terms"])
    groups = defaultdict(list)
    for company_id, c in level1.items():
        groups[c].append(company_id)
    count2 = 0
    for c, members in groups.items():
        parent = f"cluster:{c}"
        _save_cluster(store, parent, None, centroids[c], surface)
        children = None
        sub = {i: sample[i] for i in members}
        if len(members) >= conf["kmeans_level2_min"]:
            k2 = max(2, round((len(members) / 3) ** 0.5))
            children = kmeans(sub, k2, conf["kmeans_iterations"], conf["seed"] + c + 1, conf["centroid_terms"])
        elif len(members) >= 4:
            split = kmeans(sub, 2, conf["kmeans_iterations"], conf["seed"] + c + 1, conf["centroid_terms"])
            before = sum(cosine(sample[m], centroids[c]) for m in members) / len(members)
            after = sum(cosine(sample[m], split[1][split[0][m]]) for m in members) / len(members)
            if after - before >= conf["split_gain"] and len(set(split[0].values())) == 2:
                children = split
        if children:
            for s2 in sorted(set(children[0].values())):
                _save_cluster(store, f"{parent}.{s2}", parent, children[1][s2], surface)
                count2 += 1
    return {"level1": len(groups), "level2": count2}


def _assign_all(store, conf):
    """Stream every stored vector to its nearest level-1 and level-2 centroid."""
    top = _Centroids([(r[0], json.loads(r[1])) for r in store.db.execute("SELECT id, centroid FROM bucket WHERE kind='cluster' AND parent IS NULL")])
    children = defaultdict(list)
    for r in store.db.execute("SELECT id, parent, centroid FROM bucket WHERE kind='cluster' AND parent IS NOT NULL"):
        children[r[1]].append((r[0], json.loads(r[2])))
    lookups = {parent: _Centroids(items) for parent, items in children.items()}
    now = time.time()
    last = ""
    while True:
        rows = store.db.execute("SELECT company_id, terms FROM vector WHERE company_id > ? ORDER BY company_id LIMIT 2000", (last,)).fetchall()
        if not rows:
            break
        batch = []
        for company_id, terms in rows:
            vector = json.loads(terms)
            if not vector:
                continue
            bucket_id, score = top.nearest(vector)
            if bucket_id is None:
                continue
            batch.append((bucket_id, company_id, round(score, 4), "kmeans", now))
            if bucket_id in lookups:
                child, child_score = lookups[bucket_id].nearest(vector)
                if child:
                    batch.append((child, company_id, round(child_score, 4), "kmeans", now))
        store.db.executemany("INSERT OR REPLACE INTO bucket_member VALUES (?,?,?,?,?)", batch)
        last = rows[-1][0]
        store.commit()


def compute_centrality(store):
    """In-degree from external citations: how many distinct companies' 'similar' lists or
    comparison/disclosure sources name a company. Earlier outputs of this system are not
    counted, so popularity cannot feed on itself."""
    cited = defaultdict(set)
    for row in store.db.execute("SELECT id, similar FROM company WHERE similar != '[]'"):
        for item in json.loads(row[1] or "[]"):
            found = (["li:" + item["slug"]] if item.get("slug") and store.company("li:" + item["slug"]) else []) or store.by_alias(text.name_key(item.get("name", "")))
            for company_id in found[:1]:
                if company_id != row[0]:
                    cited[company_id].add("similar:" + row[0])
    for key, value in store.db.execute("SELECT key, value FROM cache WHERE ns='nominations'"):
        for page in json.loads(value):
            for name in page.get("names") or []:
                for company_id in store.by_alias(text.name_key(name))[:1]:
                    cited[company_id].add("named:" + key)
    store.db.execute("UPDATE company SET centrality=0")
    store.db.executemany("UPDATE company SET centrality=? WHERE id=?", ((len(v), k) for k, v in cited.items()))
    return len(cited)


def _save_cluster(store, bucket_id, parent, vector, surface):
    store.db.execute(
        "INSERT OR REPLACE INTO bucket (id, kind, label, parent, size, centroid) VALUES (?,?,?,?,0,?)",
        (bucket_id, "cluster", _label(vector, surface), parent, json.dumps(vector)),
    )


def _save_vector(store, company_id, vector, offering_vectors, posting_terms):
    store.db.execute(
        "INSERT OR REPLACE INTO vector (company_id, terms, simhash, offering_vectors) VALUES (?,?,?,?)",
        (company_id, json.dumps(vector), None, json.dumps(offering_vectors)),
    )
    store.db.execute("DELETE FROM posting WHERE company_id=?", (company_id,))
    top = sorted(vector.items(), key=lambda kv: -kv[1])[:posting_terms]
    store.db.executemany("INSERT OR REPLACE INTO posting VALUES (?,?,?)", [(t, company_id, w) for t, w in top])


def vector(store, company_id):
    row = store.db.execute("SELECT terms, offering_vectors FROM vector WHERE company_id=?", (company_id,)).fetchone()
    if not row:
        return {}, []
    return json.loads(row[0]), json.loads(row[1] or "[]")


def vectors(store, ids):
    result = {}
    ids = list(ids)
    for start in range(0, len(ids), 500):
        chunk = ids[start : start + 500]
        marks = ",".join("?" * len(chunk))
        for row in store.db.execute(f"SELECT company_id, terms, offering_vectors FROM vector WHERE company_id IN ({marks})", chunk):
            result[row[0]] = (json.loads(row[1]), json.loads(row[2] or "[]"))
    return result


def assign(store, config, company_id):
    """Incrementally index one new or refreshed company against the current structure."""
    conf = config["index"]
    company = store.company(company_id)
    if company is None:
        return None
    offerings = store.offerings(company_id)
    vectorizer = _vectorizer(store, config)
    bag = company_terms(company, offerings, conf["field_weights"], conf["bigram_weight"])
    vector = vectorizer.vector(bag, conf["vector_terms"])
    offering_vectors = [{"id": o["id"], "name": o.get("name"), "terms": vectorizer.vector(offering_bag(o, company["name"]), 40)} for o in offerings]
    _save_vector(store, company_id, vector, offering_vectors, conf["posting_terms"])
    now = time.time()
    store.db.execute(
        "DELETE FROM bucket_member WHERE company_id=? AND bucket_id IN (SELECT id FROM bucket WHERE kind IN ('cluster','industry'))",
        (company_id,),
    )
    for label in company.get("industries") or []:
        key = text.name_key(label)
        if key:
            store.db.execute("INSERT OR IGNORE INTO bucket (id, kind, label, size) VALUES (?,?,?,0)", ("industry:" + key, "industry", label))
            store.db.execute("INSERT OR REPLACE INTO bucket_member VALUES (?,?,?,?,?)", ("industry:" + key, company_id, 1.0, "industry", now))
    if vector:
        # Nearest top-level centroid, then nearest child centroid inside it.
        query, params = "SELECT id, centroid FROM bucket WHERE kind='cluster' AND parent IS NULL", ()
        for _ in range(2):
            rows = store.db.execute(query, params).fetchall()
            scored = [(cosine(vector, json.loads(r[1] or "{}")), r[0]) for r in rows]
            if not scored:
                break
            score, chosen = max(scored)
            store.db.execute("INSERT OR REPLACE INTO bucket_member VALUES (?,?,?,?,?)", (chosen, company_id, round(score, 4), "assigned", now))
            query, params = "SELECT id, centroid FROM bucket WHERE kind='cluster' AND parent=?", (chosen,)
    store.update_company(company_id, indexed_at=now)
    return vector


def memberships(store, company_id):
    return [
        dict(row)
        for row in store.db.execute(
            """SELECT m.bucket_id, b.kind, b.label, b.parent, b.size, m.weight
               FROM bucket_member m JOIN bucket b ON b.id=m.bucket_id WHERE m.company_id=?""",
            (company_id,),
        )
    ]


def members(store, bucket_id, limit=500):
    return [
        (row[0], row[1], row[2])
        for row in store.db.execute(
            "SELECT company_id, weight, source FROM bucket_member WHERE bucket_id=? ORDER BY weight DESC LIMIT ?",
            (bucket_id, limit),
        )
    ]


def learn(store, target_id, competitors, status_weight):
    """Write verified/probable competitors back into the target's cluster and industry buckets."""
    now = time.time()
    scopes = [m for m in memberships(store, target_id) if m["kind"] in ("cluster", "industry")]
    for scope in scopes:
        bucket_id = "learned:" + scope["bucket_id"]
        store.db.execute(
            "INSERT OR IGNORE INTO bucket (id, kind, label, parent, size) VALUES (?,?,?,?,0)",
            (bucket_id, "learned", scope["label"], scope["bucket_id"]),
        )
        for company_id, status, score in competitors:
            weight = round(status_weight.get(status, 0) * (score or 0.5), 4)
            if weight <= 0:
                continue
            store.db.execute(
                """INSERT INTO bucket_member VALUES (?,?,?,?,?)
                   ON CONFLICT(bucket_id, company_id) DO UPDATE SET
                   weight=MAX(weight, excluded.weight), updated_at=excluded.updated_at""",
                (bucket_id, company_id, weight, "learned:" + target_id, now),
            )
        store.db.execute("UPDATE bucket SET size=(SELECT COUNT(*) FROM bucket_member WHERE bucket_id=?) WHERE id=?", (bucket_id, bucket_id))
