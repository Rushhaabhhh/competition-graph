"""Build and query an immutable, disk-backed sparse retrieval index."""
from collections import Counter, defaultdict
from contextlib import closing
import json
import math
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import zlib

from .profiles import domain, key, normalize, normalized_start, vocab

SCHEMA_VERSION = 2
MAX_POSTING = 256
HOT_SAMPLE = 32
MIN_SELECTIVE_CANDIDATES = 32
MAX_CANDIDATES = 160
MAX_QUERY_KEYS = 48
LEXICAL_KEYS = 32
STORED_TERMS = 96

SCHEMA = """
CREATE TABLE profile(id TEXT PRIMARY KEY, payload BLOB NOT NULL) WITHOUT ROWID;
CREATE TABLE alias(value TEXT, id TEXT, priority INTEGER, PRIMARY KEY(value,id)) WITHOUT ROWID;
CREATE INDEX lookup_alias ON alias(value,priority,id);
CREATE TABLE posting(feature TEXT, id TEXT, PRIMARY KEY(feature,id)) WITHOUT ROWID;
CREATE TABLE hot(feature TEXT PRIMARY KEY) WITHOUT ROWID;
CREATE TABLE metadata(name TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID;
"""


def encode(value):
    return zlib.compress(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode(), level=3)


def decode(value):
    return json.loads(zlib.decompress(value))


def block(lane, *values):
    return lane + "|" + json.dumps(values, ensure_ascii=False, separators=(",", ":"))


def write_aliases(db, profile):
    name = key(profile["name"])
    values = [(name, 0), (key(profile["slug"]), 1), (vocab.LEGAL_SUFFIX.sub("", name), 2)]
    if profile["domain"]:
        values.append(("domain:" + profile["domain"], 1))
    db.executemany("INSERT OR IGNORE INTO alias VALUES (?,?,?)",
                   ((value, profile["id"], priority) for value, priority in values if value))


def lexical_blocks(profile):
    return [(block("word", term), weight)
            for term, weight in list(profile["vector"].items())[:LEXICAL_KEYS]]


def direct_blocks(profile):
    items = lexical_blocks(profile)
    for category in sorted(profile["offerings"]):
        items.append((block("offering", category), 1.2))
    family = profile["industry_family"]
    for market in profile["metros"][:6]:
        if family:
            items.append((block("business-market", family, market), .35))
    return sorted(items, key=lambda item: (-item[1], item[0]))


def talent_blocks(profile, role="", market=""):
    items = {}
    for claim in profile["posts"] + profile["starts"]:
        if (not role or role == claim["role"]) and (not market or market == claim["market"]):
            strength = 3.0 if "feeders" in claim else 2.0
            feature = block("hiring", claim["role"], claim["market"])
            items[feature] = max(strength, items.get(feature, 0))
            for feeder in list(claim.get("feeders", {}))[:12]:
                items[block("feeder", claim["role"], claim["market"], feeder)] = 3.5
    for city in profile["metros"][:12]:
        if market and city != market:
            continue
        for family, capabilities in profile["capabilities"].items():
            if not role or role == family:
                for capability in capabilities:
                    items[block("capability", family, city, capability)] = 1.0
    return sorted(items.items(), key=lambda item: (-item[1], item[0]))


def fit_vector(terms, df, count):
    weights = {term: weight * (1 + math.log((count + 1) / (df[term] + 1)))
               for term, weight in terms.items() if 2 <= df[term] <= max(2, count * .25)}
    selected = sorted(weights.items(), key=lambda item: (-item[1], item[0]))[:STORED_TERMS]
    norm = math.sqrt(sum(weight * weight for _, weight in selected))
    return {term: round(weight / norm, 7) for term, weight in selected}


def build_index(path, companies, as_of, version, events=()):
    destination = Path(path).resolve()
    if destination.exists():
        raise ValueError("Choose a new snapshot path and switch readers after validation")
    destination.parent.mkdir(parents=True, exist_ok=True)
    counters = Counter()
    with TemporaryDirectory(dir=destination.parent) as staging:
        temporary = Path(staging) / "catalog.sqlite3"
        with closing(sqlite3.connect(Path(staging) / "stage.sqlite3")) as stage, \
                closing(sqlite3.connect(temporary)) as output:
            stage.executescript("""
                CREATE TABLE source(id TEXT PRIMARY KEY, profile BLOB);
                CREATE TABLE word(term TEXT PRIMARY KEY, count INTEGER) WITHOUT ROWID;
                CREATE TABLE start(id TEXT PRIMARY KEY,destination TEXT,role TEXT,market TEXT,
                                   feeder TEXT,source TEXT,strength INTEGER) WITHOUT ROWID;
                CREATE INDEX start_company ON start(destination,role,market);
            """)
            for row in companies:
                profile = normalize(row, as_of)
                stage.execute("INSERT INTO source VALUES (?,?)", (profile["id"], encode(profile)))
                stage.executemany("""
                    INSERT INTO word VALUES (?,1)
                    ON CONFLICT(term) DO UPDATE SET count=count+1
                """, ((term,) for term in profile["terms"]))
                counters["companies"] += 1
                if counters["companies"] % 1_000 == 0:
                    stage.commit()
            if not counters["companies"]:
                raise ValueError("The catalog is empty")
            for event in events:
                claim = normalized_start(event, as_of)
                if claim is None:
                    counters["out_of_window_or_internal_events"] += 1
                    continue
                if not stage.execute("SELECT 1 FROM source WHERE id=?", (claim[1],)).fetchone():
                    counters["unmatched_employers"] += 1
                    continue
                previous = stage.execute("SELECT destination,role,market,feeder FROM start WHERE id=?", (claim[0],)).fetchone()
                if previous and (tuple(previous[:3]) != claim[1:4] or
                                 (previous[3] and claim[4] and previous[3] != claim[4])):
                    raise ValueError(f"Conflicting start evidence for canonical event {claim[0]}")
                stage.execute("""
                    INSERT INTO start VALUES (?,?,?,?,?,?,?)
                    ON CONFLICT(id) DO UPDATE SET source=excluded.source,strength=excluded.strength,
                        feeder=coalesce(nullif(excluded.feeder,''),start.feeder)
                    WHERE excluded.strength > start.strength
                        OR (excluded.strength = start.strength AND start.feeder='' AND excluded.feeder<>'')
                """, claim)
            stage.commit()
            counters["usable_starts"] = stage.execute("SELECT count(*) FROM start").fetchone()[0]
            output.executescript(SCHEMA)
            for number, (_, payload) in enumerate(stage.execute("SELECT id,profile FROM source ORDER BY id"), 1):
                profile = decode(payload)
                identity = profile["id"]
                terms = profile.pop("terms")
                df = {}
                if terms:
                    marks = ",".join("?" for _ in terms)
                    df = dict(stage.execute(f"SELECT term,count FROM word WHERE term IN ({marks})", tuple(terms)))
                profile["vector"] = fit_vector(terms, df, counters["companies"])
                profile["starts"] = load_start_scopes(stage, identity)
                output.execute("INSERT INTO profile VALUES (?,?)", (identity, encode(profile)))
                write_aliases(output, profile)
                features = {feature for feature, _ in direct_blocks(profile)[:MAX_QUERY_KEYS]}
                features.update(feature for feature, _ in talent_blocks(profile)[:MAX_QUERY_KEYS])
                if profile["slug"]:
                    features.add(block("slug", profile["slug"]))
                for related in profile["similar"][:24]:
                    features.add(block("mentions", related))
                output.executemany("INSERT INTO posting VALUES (?,?)",
                                   ((feature, identity) for feature in sorted(features)))
                if number % 1_000 == 0:
                    output.commit()
            output.execute("INSERT INTO hot SELECT feature FROM posting GROUP BY feature HAVING count(*) > ?",
                           (MAX_POSTING,))
            counters["hot_keys"] = output.execute("SELECT count(*) FROM hot").fetchone()[0]
            counters["postings"] = output.execute("SELECT count(*) FROM posting").fetchone()[0]
            output.executemany("INSERT INTO metadata VALUES (?,?)", (
                ("schema", str(SCHEMA_VERSION)), ("as_of", str(as_of)), ("version", version),
                ("build", json.dumps(dict(counters), sort_keys=True)),
            ))
            output.commit()
            if output.execute("PRAGMA quick_check").fetchone() != ("ok",):
                raise ValueError("Catalog integrity check failed")
        os.link(temporary, destination)
    return dict(counters)


def load_start_scopes(db, identity):
    # Retain the largest scopes and feeders. Count evidence in the warehouse
    # before truncating the serving representation.
    result = []
    for role, market, count in db.execute("""
        SELECT role,market,count(*) AS support FROM start WHERE destination=?
        GROUP BY role,market ORDER BY support DESC,role,market LIMIT 16
    """, (identity,)):
        feeders = dict(db.execute("""
            SELECT feeder,count(*) AS support FROM start
            WHERE destination=? AND role=? AND market=? AND feeder<>''
            GROUP BY feeder ORDER BY support DESC,feeder LIMIT 12
        """, (identity, role, market)))
        sources = dict(db.execute("""
            SELECT source,count(*) FROM start WHERE destination=? AND role=? AND market=? GROUP BY source
        """, (identity, role, market)))
        result.append({"role": role, "market": market, "count": count, "feeders": feeders, "sources": sources})
    return result


class Catalog:
    def __init__(self, path):
        self.db = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
        try:
            self.metadata = dict(self.db.execute("SELECT name,value FROM metadata"))
            if int(self.metadata["schema"]) != SCHEMA_VERSION:
                raise ValueError("Unsupported catalog schema")
        except (ValueError, KeyError, sqlite3.Error):
            self.close()
            raise

    def close(self):
        self.db.close()

    def get(self, identity):
        row = self.db.execute("SELECT payload FROM profile WHERE id=?", (str(identity),)).fetchone()
        return decode(row[0]) if row else None

    def aliases(self, name):
        direct = self.get(name.strip())
        if direct:
            return [direct]
        name_key = key(name)
        keys = list(dict.fromkeys([name_key, vocab.LEGAL_SUFFIX.sub("", name_key)]))
        if "." in name:
            keys.insert(0, "domain:" + domain(name))
        for value in keys:
            results = self.db.execute("""
                SELECT id,priority FROM alias WHERE value=? ORDER BY priority,id LIMIT 21
            """, (value,)).fetchall()
            if results:
                return [self.get(identity) for identity, priority in results if priority == results[0][1]]
        return []

    def candidates(self, profile, relation, role="", market=""):
        blocks = direct_blocks(profile) if relation == "direct" else talent_blocks(profile, role, market)
        if relation == "direct":
            if profile["slug"]:
                blocks.insert(0, (block("mentions", profile["slug"]), 2))
            blocks[:0] = [(block("slug", name), 2) for name in profile["similar"][:12]]
        scores = defaultdict(float)
        scans = 0
        blocks = blocks[:MAX_QUERY_KEYS]
        hot = []
        for feature, weight in blocks:
            if self.db.execute("SELECT 1 FROM hot WHERE feature=?", (feature,)).fetchone():
                hot.append((feature, weight))
                continue
            matches = self.db.execute("SELECT id FROM posting WHERE feature=? LIMIT ?",
                                      (feature, MAX_POSTING)).fetchall()
            scans += len(matches)
            for (identity,) in matches:
                if identity != profile["id"]:
                    scores[identity] += weight / math.sqrt(max(1, len(matches)))
        sampled = 0
        if len(scores) < MIN_SELECTIVE_CANDIDATES:
            for feature, weight in hot:
                matches = self.sample_hot(feature, profile["id"])
                sampled += 1
                scans += len(matches)
                for (identity,) in matches:
                    scores[identity] += weight / math.sqrt(MAX_POSTING + 1)
        ids = sorted(scores, key=lambda identity: (-scores[identity], identity))[:MAX_CANDIDATES]
        return ids, {"keys": len(blocks), "postings_read": scans,
                     "common_keys_skipped": len(hot) - sampled, "common_keys_sampled": sampled,
                     "candidate_count": len(ids)}

    def sample_hot(self, feature, anchor_id):
        # Start at the anchor and wrap in ID order. Every query has a fixed
        # posting budget and popular keys do not always return the same IDs.
        ahead = self.db.execute("""
            SELECT id FROM posting WHERE feature=? AND id>? ORDER BY id LIMIT ?
        """, (feature, anchor_id, HOT_SAMPLE)).fetchall()
        if len(ahead) < HOT_SAMPLE:
            ahead.extend(self.db.execute("""
                SELECT id FROM posting WHERE feature=? AND id<? ORDER BY id LIMIT ?
            """, (feature, anchor_id, HOT_SAMPLE - len(ahead))).fetchall())
        return ahead

    def all_profiles(self):
        for (payload,) in self.db.execute("SELECT payload FROM profile ORDER BY id"):
            yield decode(payload)
