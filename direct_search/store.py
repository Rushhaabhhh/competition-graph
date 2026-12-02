"""Materialize the upstream evidence snapshot into the SQLite serving database."""

import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path

import duckdb
from spine import discovery
from spine.search_cache import fingerprint

from . import categories, portfolio, research

ROOT = Path(__file__).resolve().parents[1]
SPINE = Path(os.environ.get("SPINE_HOME", ROOT.parents[1] / "Data-Spine")).resolve()
DB = ROOT / "data" / "dataset" / "companies.sqlite"
CONFIG = json.loads((ROOT / "config/search.json").read_text())
OFFERINGS = ROOT / "catalog/offerings.tsv"
BRANDS = ROOT / "catalog/brands.tsv"


def connect() -> sqlite3.Connection:
    """Open the serving database with foreign key enforcement."""
    db = sqlite3.connect(DB, timeout=30)
    db.execute("PRAGMA foreign_keys=ON")
    return db


def companies(db: sqlite3.Connection) -> list[dict[str, str]]:
    """Return selectable inputs in the order used by the web directory."""
    return [
        {"id": k, "name": n}
        for k, n in db.execute(
            "SELECT id,name FROM company WHERE source IN ('raw','directory') ORDER BY name COLLATE NOCASE,id"
        )
    ]


def build() -> str:
    """Materialize a changed upstream snapshot and return its identifier."""
    DB.parent.mkdir(parents=True, exist_ok=True)
    snapshot = (SPINE / "data/current").resolve()
    rules = json.loads((SPINE / "config/workflows.json").read_text())
    version = fingerprint(
        [
            snapshot.name,
            rules,
            *(
                path.read_text()
                for path in (
                    Path(discovery.__file__),
                    Path(portfolio.__file__),
                    OFFERINGS,
                    BRANDS,
                    Path(research.__file__),
                    research.FILE,
                    research.IMPORTED,
                    research.SOURCE_POLICY,
                    Path(categories.__file__),
                    categories.FILE,
                )
            ),
        ]
    )
    with closing(connect()) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript("""
        CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS company(id TEXT PRIMARY KEY,name TEXT NOT NULL,source TEXT NOT NULL,card TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS directory ON company(source,name COLLATE NOCASE);
        """)
        if db.execute("SELECT value FROM meta WHERE key='version'").fetchone() == (
            version,
        ):
            return snapshot.name
        with closing(
            duckdb.connect(str(snapshot / "spine.duckdb"), read_only=True)
        ) as upstream:
            cards = discovery.local_cards(upstream)
            as_of = str(upstream.execute("SELECT as_of FROM metadata").fetchone()[0])
        portfolio.load(cards, OFFERINGS, BRANDS, "2026-12-02")
        research.load(cards)
        research.load(cards, research.IMPORTED, supplement=True)
        categories.prepare(cards)
        with db:
            db.execute("DELETE FROM company")
            db.executemany(
                "INSERT INTO company VALUES(?,?,?,?)",
                [
                    (k, c["name"], c["directory_source"], json.dumps(c, default=str))
                    for k, c in cards.items()
                ],
            )
            db.executemany(
                "INSERT OR REPLACE INTO meta VALUES(?,?)",
                [("version", version), ("snapshot", snapshot.name), ("as_of", as_of)],
            )
    return snapshot.name
