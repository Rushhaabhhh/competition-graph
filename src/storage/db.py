"""SQLite persistence: schema, company directory loader, cache, results.

One file, stdlib sqlite3. Shared across both ranking tracks (spec item 7).
"""
import hashlib
import json
import os
import sqlite3
import time
from pathlib import Path

from src.profiling.directory import read_json, read_workbook
from src.storage.paths import DATABASE, DIRECTORY, ROOT

def _load_env():
    """Load .env (KEY=VALUE lines) into os.environ without clobbering real env."""
    path = ROOT / ".env"
    if not os.path.exists(path):
        return
    with open(path) as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_env()
DB_PATH = os.environ.get("PEERFINDER_DB") or DATABASE
CONFIG_VERSION = "cfg-v4"

SCHEMA = """
CREATE TABLE IF NOT EXISTS companies (
    id INTEGER PRIMARY KEY,
    sno INTEGER,
    name TEXT NOT NULL,
    canonical_id TEXT UNIQUE,      -- verified identity key (website/wikidata/name)
    website TEXT,
    wikidata_id TEXT,
    country TEXT,
    revenue_musd REAL,
    headcount INTEGER,
    source_meta TEXT,              -- json: where each field came from
    raw_json TEXT,                 -- raw provider response(s)
    missing_json TEXT,             -- explicitly recorded missing fields
    created_at REAL
);
CREATE TABLE IF NOT EXISTS profiles (
    company_id INTEGER PRIMARY KEY REFERENCES companies(id),
    sector TEXT, industry TEXT, offering TEXT,
    taxonomy_version TEXT,
    offerings_json TEXT,           -- weighted core/adjacent offerings
    features_json TEXT,            -- capabilities, customer_type, business_model, geography, scale
    evidence_json TEXT,
    confidence REAL,
    created_at REAL
);
CREATE TABLE IF NOT EXISTS talent_profiles (
    company_id INTEGER PRIMARY KEY REFERENCES companies(id),
    career_site TEXT,
    roles_json TEXT, seniority_json TEXT,
    skills_json TEXT,              -- distinctive skill weights (idf-discounted)
    requirements_json TEXT,        -- observed vs inferred
    geo_json TEXT, hiring_volume_json TEXT,
    created_at REAL
);
CREATE TABLE IF NOT EXISTS catalog_profiles (
    company_id INTEGER PRIMARY KEY REFERENCES companies(id),
    record_json TEXT NOT NULL CHECK(json_valid(record_json))
);
CREATE TABLE IF NOT EXISTS company_details (
    company_id INTEGER PRIMARY KEY REFERENCES companies(id),
    record_json TEXT NOT NULL CHECK(json_valid(record_json))
);
CREATE TABLE IF NOT EXISTS job_snapshots (
    company_id INTEGER NOT NULL REFERENCES companies(id),
    snapshot_date TEXT NOT NULL,
    source_url TEXT NOT NULL,
    raw_json TEXT NOT NULL CHECK(json_valid(raw_json)),
    PRIMARY KEY(company_id, snapshot_date, source_url)
);
CREATE TABLE IF NOT EXISTS observed_talent (
    company_id INTEGER PRIMARY KEY REFERENCES companies(id),
    snapshot_date TEXT NOT NULL,
    record_json TEXT NOT NULL CHECK(json_valid(record_json))
);
CREATE TABLE IF NOT EXISTS peer_evidence (
    company_id INTEGER NOT NULL REFERENCES companies(id),
    track TEXT NOT NULL CHECK(track IN ('business','talent')),
    record_json TEXT NOT NULL CHECK(json_valid(record_json)),
    indexed_at TEXT NOT NULL,
    PRIMARY KEY(company_id,track)
);
CREATE TABLE IF NOT EXISTS peer_signals (
    company_id INTEGER NOT NULL,
    track TEXT NOT NULL,
    signal TEXT NOT NULL,
    PRIMARY KEY(company_id,track,signal),
    FOREIGN KEY(company_id,track) REFERENCES peer_evidence(company_id,track)
);
CREATE INDEX IF NOT EXISTS peer_signals_lookup ON peer_signals(track,signal,company_id);
CREATE TABLE IF NOT EXISTS cache (
    provider TEXT, query_hash TEXT, params_hash TEXT,
    query TEXT, params_json TEXT, response_json TEXT, created_at REAL,
    PRIMARY KEY (provider, query_hash, params_hash)
);
CREATE TABLE IF NOT EXISTS embedding_cache (
    model_key TEXT NOT NULL,
    text_hash TEXT NOT NULL,
    vector BLOB NOT NULL,
    PRIMARY KEY (model_key, text_hash)
);
CREATE TABLE IF NOT EXISTS candidates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    seed_company_id INTEGER,       -- discovery was triggered by this input
    name TEXT, canonical_id TEXT,
    bucket TEXT, market TEXT,
    evidence_json TEXT, verified INTEGER, source TEXT,
    created_at REAL
);
CREATE INDEX IF NOT EXISTS idx_cand_bucket ON candidates(bucket);
CREATE INDEX IF NOT EXISTS idx_cand_market ON candidates(market);
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    input_company_id INTEGER,
    status TEXT, progress REAL, stage TEXT, blocker TEXT,
    config_version TEXT, created_at REAL
);
CREATE TABLE IF NOT EXISTS business_search_summary (
    run_id TEXT PRIMARY KEY REFERENCES runs(id),
    proposed_count INTEGER NOT NULL,
    shortlist_count INTEGER NOT NULL,
    target INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT, input_company_id INTEGER,
    track TEXT,                    -- 'business' | 'talent'
    rank INTEGER, candidate_name TEXT, candidate_id INTEGER,
    score REAL, confidence TEXT, explanation TEXT,
    features_json TEXT, config_version TEXT,
    incomplete INTEGER, blocker TEXT, created_at REAL
);
CREATE TABLE IF NOT EXISTS gold_pairs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    a TEXT, b TEXT, track TEXT, label REAL, created_at REAL
);
"""


def connect(path=None):
    con = sqlite3.connect(DB_PATH if path is None else path)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    return con


def h(s):
    return hashlib.sha256(json.dumps(s, sort_keys=True, default=str).encode()).hexdigest()[:16]


# ---------- company directory ----------

def canonical(name, website=None):
    """Stable identity key. Prefer verified website, else normalized name."""
    if website:
        return "web:" + website.lower().replace("https://", "").replace("http://", "").strip("/").split("/")[0]
    return "name:" + "".join(ch for ch in name.lower() if ch.isalnum())


def load_directory(con, source=DIRECTORY):
    """Seed the companies table from normalized JSON or the original workbook."""
    source = Path(source)
    rows = read_workbook(source) if source.suffix.lower() == ".xlsx" else read_json(source)
    with con:
        con.executemany(
            """INSERT INTO companies(sno,name,canonical_id,source_meta,missing_json,created_at)
               VALUES(?,?,?,?,?,?)
               ON CONFLICT(canonical_id) DO UPDATE SET name=excluded.name, sno=excluded.sno
               WHERE companies.name IS NOT excluded.name OR companies.sno IS NOT excluded.sno""",
            [
                (row["id"], row["name"], canonical(row["name"]), json.dumps({"name": "workbook"}),
                 json.dumps(["website", "revenue", "headcount", "country"]), time.time())
                for row in rows
            ],
        )
    return len(rows)


def get_company(con, name_or_id):
    if isinstance(name_or_id, int) or str(name_or_id).isdigit():
        r = con.execute("SELECT * FROM companies WHERE id=?", (int(name_or_id),)).fetchone()
        if r:
            return r
    return con.execute(
        "SELECT * FROM companies WHERE lower(name)=lower(?) OR canonical_id=?",
        (str(name_or_id), canonical(str(name_or_id)))).fetchone()


def search_companies(con, q, limit=20):
    rows = con.execute(
        "SELECT id,name FROM companies WHERE sno IS NOT NULL AND name LIKE ? ORDER BY length(name),name LIMIT ?",
        (f"%{q}%", limit)).fetchall()
    return [{"id": r["id"], "name": r["name"]} for r in rows]


# ---------- cache ----------

def cache_get(con, provider, query, params):
    r = con.execute(
        "SELECT response_json FROM cache WHERE provider=? AND query_hash=? AND params_hash=?",
        (provider, h(query), h(params))).fetchone()
    return json.loads(r["response_json"]) if r else None


def cache_put(con, provider, query, params, response):
    con.execute(
        """INSERT OR REPLACE INTO cache(provider,query_hash,params_hash,query,params_json,response_json,created_at)
           VALUES(?,?,?,?,?,?,?)""",
        (provider, h(query), h(params), query, json.dumps(params),
         json.dumps(response), time.time()))
    con.commit()


if __name__ == "__main__":
    from contextlib import closing

    with closing(connect()) as con:
        n = load_directory(con)
    print(f"Loaded {n} companies into {DB_PATH}")
