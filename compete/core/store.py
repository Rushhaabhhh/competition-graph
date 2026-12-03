"""SQLite storage: companies, offerings, evidence pages, buckets, postings, edges, caches.

The schema is the system of record for one machine. Every table is keyed so it can be
moved to a sharded store (Postgres/OpenSearch/a vector DB) without changing callers.
"""

import json
import sqlite3
import threading
import time
from pathlib import Path

from . import text
from ..config import DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS company (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    name_key TEXT NOT NULL,
    domain TEXT,
    group_id TEXT,
    country TEXT,
    employees INTEGER,
    followers INTEGER,
    industries TEXT DEFAULT '[]',
    fields TEXT DEFAULT '{}',
    similar TEXT DEFAULT '[]',
    locations TEXT DEFAULT '[]',
    role TEXT DEFAULT 'unknown',
    role_score REAL DEFAULT 0,
    role_quote TEXT,
    market_scope TEXT DEFAULT 'unknown',
    markets TEXT DEFAULT '[]',
    quality TEXT DEFAULT 'C',
    centrality INTEGER DEFAULT 0,
    status TEXT DEFAULT 'indexed',
    source TEXT,
    selectable INTEGER DEFAULT 1,
    enriched_at REAL,
    indexed_at REAL,
    updated_at REAL
);
CREATE INDEX IF NOT EXISTS company_name ON company(name_key);
CREATE INDEX IF NOT EXISTS company_domain ON company(domain);
CREATE INDEX IF NOT EXISTS company_group ON company(group_id);

CREATE TABLE IF NOT EXISTS offering (
    id TEXT PRIMARY KEY,
    company_id TEXT NOT NULL,
    name TEXT,
    description TEXT,
    buyer TEXT,
    outcome TEXT,
    delivery TEXT,
    quote TEXT,
    source_url TEXT,
    source_tier INTEGER DEFAULT 1,
    method TEXT,
    observed_at REAL
);
CREATE INDEX IF NOT EXISTS offering_company ON offering(company_id);

CREATE TABLE IF NOT EXISTS alias (
    key TEXT NOT NULL,
    company_id TEXT NOT NULL,
    kind TEXT,
    PRIMARY KEY (key, company_id)
);

CREATE TABLE IF NOT EXISTS page (
    url TEXT PRIMARY KEY,
    company_id TEXT,
    status INTEGER,
    title TEXT,
    text TEXT,
    content_hash TEXT,
    fetched_at REAL
);
CREATE INDEX IF NOT EXISTS page_company ON page(company_id);

CREATE TABLE IF NOT EXISTS vector (
    company_id TEXT PRIMARY KEY,
    terms TEXT NOT NULL,
    simhash INTEGER,
    offering_vectors TEXT DEFAULT '[]'
);

CREATE TABLE IF NOT EXISTS embedding (
    company_id TEXT NOT NULL,
    item TEXT NOT NULL,
    vec BLOB NOT NULL,
    text_hash TEXT,
    PRIMARY KEY (company_id, item)
);

CREATE TABLE IF NOT EXISTS term_df (term TEXT PRIMARY KEY, df INTEGER NOT NULL, surface TEXT);

CREATE TABLE IF NOT EXISTS posting (
    term TEXT NOT NULL,
    company_id TEXT NOT NULL,
    weight REAL NOT NULL,
    PRIMARY KEY (term, company_id)
);
CREATE INDEX IF NOT EXISTS posting_company ON posting(company_id);

CREATE TABLE IF NOT EXISTS bucket (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    label TEXT,
    parent TEXT,
    size INTEGER DEFAULT 0,
    centroid TEXT
);
CREATE INDEX IF NOT EXISTS bucket_kind ON bucket(kind);

CREATE TABLE IF NOT EXISTS bucket_member (
    bucket_id TEXT NOT NULL,
    company_id TEXT NOT NULL,
    weight REAL DEFAULT 1,
    source TEXT,
    updated_at REAL,
    PRIMARY KEY (bucket_id, company_id)
);
CREATE INDEX IF NOT EXISTS member_company ON bucket_member(company_id);

CREATE TABLE IF NOT EXISTS edge (
    a TEXT NOT NULL,
    b TEXT NOT NULL,
    status TEXT NOT NULL,
    score REAL,
    reasons TEXT,
    features TEXT,
    version TEXT,
    created_at REAL,
    PRIMARY KEY (a, b)
);
CREATE INDEX IF NOT EXISTS edge_b ON edge(b);

CREATE TABLE IF NOT EXISTS label (
    target TEXT NOT NULL,
    candidate TEXT NOT NULL,
    grade INTEGER NOT NULL,
    source TEXT,
    PRIMARY KEY (target, candidate)
);

CREATE TABLE IF NOT EXISTS cache (
    ns TEXT NOT NULL,
    key TEXT NOT NULL,
    value TEXT NOT NULL,
    expires REAL,
    PRIMARY KEY (ns, key)
);

CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""

JSON_FIELDS = ("industries", "fields", "similar", "locations", "markets")


class Store:
    def __init__(self, path=None):
        self.path = Path(path or DB_PATH)
        if str(self.path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(self.path), timeout=60, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.RLock()  # provider threads share this connection
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.executescript(SCHEMA)
        self._migrate()

    def _migrate(self):
        """Add columns introduced after a database was created (additive only)."""
        wanted = {"term_df": {"surface": "TEXT"}, "company": {"centrality": "INTEGER DEFAULT 0"}}
        for table, columns in wanted.items():
            present = {row[1] for row in self.db.execute(f"PRAGMA table_info({table})")}
            for column, kind in columns.items():
                if column not in present:
                    self.db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")

    def close(self):
        self.db.commit()
        self.db.close()

    def commit(self):
        self.db.commit()

    # ---------- companies ----------
    @staticmethod
    def _company(row):
        if row is None:
            return None
        item = dict(row)
        for field in JSON_FIELDS:
            item[field] = json.loads(item[field] or ("{}" if field == "fields" else "[]"))
        return item

    def company(self, company_id):
        with self.lock:
            return self._company(self.db.execute("SELECT * FROM company WHERE id=?", (company_id,)).fetchone())

    def companies(self, ids):
        ids = list(dict.fromkeys(ids))
        result = {}
        for start in range(0, len(ids), 500):
            chunk = ids[start : start + 500]
            marks = ",".join("?" * len(chunk))
            for row in self.db.execute(f"SELECT * FROM company WHERE id IN ({marks})", chunk):
                result[row["id"]] = self._company(row)
        return result

    def all_company_ids(self, where="1=1", params=()):
        return [row[0] for row in self.db.execute(f"SELECT id FROM company WHERE {where}", params)]

    def upsert_company(self, item):
        """Insert or merge a company; non-empty incoming values win, text fields merge."""
        now = time.time()
        existing = self.company(item["id"])
        merged = dict(existing or {})
        for key, value in item.items():
            if key == "fields" and existing:
                fields = dict(existing.get("fields") or {})
                fields.update({k: v for k, v in (value or {}).items() if v})
                merged["fields"] = fields
            elif key in ("industries", "similar", "locations", "markets") and existing:
                merged[key] = list(dict.fromkeys([*(existing.get(key) or []), *(value or [])]))
            elif value not in (None, "", [], {}):
                merged[key] = value
        merged.setdefault("name", item["id"])
        merged["name_key"] = text.name_key(merged["name"])
        merged["updated_at"] = now
        columns = [c[1] for c in self.db.execute("PRAGMA table_info(company)")]
        values = {c: merged.get(c) for c in columns if c in merged}
        for field in JSON_FIELDS:
            if field in values:
                values[field] = json.dumps(values[field], ensure_ascii=False)
        names = ",".join(values)
        marks = ",".join("?" * len(values))
        updates = ",".join(f"{c}=excluded.{c}" for c in values if c != "id")
        self.db.execute(
            f"INSERT INTO company ({names}) VALUES ({marks}) ON CONFLICT(id) DO UPDATE SET {updates}",
            list(values.values()),
        )
        self.add_alias(merged["name_key"], item["id"], "name")
        if merged.get("domain"):
            self.add_alias("domain:" + merged["domain"], item["id"], "domain")
        return merged

    def update_company(self, company_id, **fields):
        for field in JSON_FIELDS:
            if field in fields:
                fields[field] = json.dumps(fields[field], ensure_ascii=False)
        fields["updated_at"] = time.time()
        assignments = ",".join(f"{k}=?" for k in fields)
        self.db.execute(f"UPDATE company SET {assignments} WHERE id=?", [*fields.values(), company_id])

    def add_alias(self, key, company_id, kind):
        if key:
            self.db.execute("INSERT OR IGNORE INTO alias VALUES (?,?,?)", (key, company_id, kind))

    def by_alias(self, key):
        return [row[0] for row in self.db.execute("SELECT company_id FROM alias WHERE key=?", (key,))]

    def by_name_prefix(self, first_token, limit=200):
        return [
            (row[0], row[1])
            for row in self.db.execute(
                "SELECT key, company_id FROM alias WHERE kind='name' AND key>=? AND key<? LIMIT ?",
                (first_token, first_token + "￿", limit),
            )
        ]

    def search_names(self, query, limit=20):
        key = text.name_key(query)
        rows = self.db.execute(
            "SELECT id,name,domain FROM company WHERE selectable=1 AND name_key LIKE ? ORDER BY length(name_key) LIMIT ?",
            (key + "%", limit),
        ).fetchall()
        return [dict(row) for row in rows]

    # ---------- offerings ----------
    def offerings(self, company_id):
        return [dict(r) for r in self.db.execute("SELECT * FROM offering WHERE company_id=? ORDER BY id", (company_id,))]

    def offerings_for(self, ids):
        result = {i: [] for i in ids}
        ids = list(ids)
        for start in range(0, len(ids), 500):
            chunk = ids[start : start + 500]
            marks = ",".join("?" * len(chunk))
            for row in self.db.execute(f"SELECT * FROM offering WHERE company_id IN ({marks}) ORDER BY id", chunk):
                result.setdefault(row["company_id"], []).append(dict(row))
        return result

    def replace_offerings(self, company_id, offerings, method=None):
        if method:
            self.db.execute("DELETE FROM offering WHERE company_id=? AND method=?", (company_id, method))
        else:
            self.db.execute("DELETE FROM offering WHERE company_id=?", (company_id,))
        for item in offerings:
            self.add_offering(company_id, item)

    def add_offering(self, company_id, item):
        from ..config import fingerprint

        key = item.get("id") or "off:" + fingerprint([company_id, text.name_key(item.get("name") or item.get("quote", ""))])
        self.db.execute(
            """INSERT OR REPLACE INTO offering
               (id, company_id, name, description, buyer, outcome, delivery, quote, source_url, source_tier, method, observed_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                key, company_id, item.get("name"), item.get("description"), item.get("buyer"),
                item.get("outcome"), item.get("delivery"), item.get("quote"), item.get("source_url"),
                item.get("source_tier", 1), item.get("method"), item.get("observed_at") or time.time(),
            ),
        )

    # ---------- pages ----------
    def page(self, url):
        with self.lock:
            return self._page(url)

    def _page(self, url):
        row = self.db.execute("SELECT * FROM page WHERE url=?", (url,)).fetchone()
        return dict(row) if row else None

    def pages_for(self, company_id):
        with self.lock:
            return self._pages_for(company_id)

    def _pages_for(self, company_id):
        return [dict(r) for r in self.db.execute("SELECT * FROM page WHERE company_id=? AND status=200", (company_id,))]

    def save_page(self, url, company_id, status, title, body, content_hash):
        with self.lock:
            return self._save_page(url, company_id, status, title, body, content_hash)

    def _save_page(self, url, company_id, status, title, body, content_hash):
        self.db.execute(
            "INSERT OR REPLACE INTO page VALUES (?,?,?,?,?,?,?)",
            (url, company_id, status, title, body, content_hash, time.time()),
        )

    # ---------- generic cache ----------
    def get(self, ns, key):
        with self.lock:
            return self._get(ns, key)

    def _get(self, ns, key):
        row = self.db.execute("SELECT value, expires FROM cache WHERE ns=? AND key=?", (ns, key)).fetchone()
        if not row or (row["expires"] and row["expires"] < time.time()):
            return None
        return json.loads(row["value"])

    def put(self, ns, key, value, ttl_seconds=None):
        with self.lock:
            return self._put(ns, key, value, ttl_seconds)

    def _put(self, ns, key, value, ttl_seconds=None):
        expires = time.time() + ttl_seconds if ttl_seconds else None
        self.db.execute(
            "INSERT OR REPLACE INTO cache VALUES (?,?,?,?)",
            (ns, key, json.dumps(value, ensure_ascii=False, default=str), expires),
        )
        return value

    def meta(self, key, default=None):
        row = self.db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def set_meta(self, key, value):
        self.db.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", (key, json.dumps(value)))

    def count(self, table, where="1=1", params=()):
        return self.db.execute(f"SELECT COUNT(*) FROM {table} WHERE {where}", params).fetchone()[0]
