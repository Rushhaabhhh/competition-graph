"""Keep repeatable discovery and verification state beside the evidence snapshot."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import time


def fingerprint(value):
    """Stable key across process restarts and dictionary ordering."""
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


class Cache:
    """A local SQLite cache for cards, pages, discovery, and pair verdicts."""

    def __init__(self, path, *, now=None):
        self.connection = sqlite3.connect(path, timeout=10)
        self.now = time.time if now is None else now
        self.hits = {}
        self.connection.executescript("""
            CREATE TABLE IF NOT EXISTS search_cache (
                kind TEXT NOT NULL, key TEXT NOT NULL, payload TEXT NOT NULL,
                expires REAL NOT NULL, PRIMARY KEY(kind,key)
            );
        """)

    def close(self):
        self.connection.close()

    def get(self, kind, key):
        row = self.connection.execute(
            "SELECT payload FROM search_cache WHERE kind=? AND key=? AND expires>?",
            (kind, key, self.now()),
        ).fetchone()
        if row is None:
            return None
        self.hits[kind] = self.hits.get(kind, 0) + 1
        return json.loads(row[0])

    def put(self, kind, key, value, ttl):
        payload = json.dumps(value, default=str)
        with self.connection:
            self.connection.execute("""
                INSERT INTO search_cache VALUES(?,?,?,?)
                ON CONFLICT(kind,key) DO UPDATE SET payload=excluded.payload, expires=excluded.expires
            """, (kind, key, payload, self.now() + ttl))
        return json.loads(payload)

    def current(self, kind):
        """Read current records in stable order for the reusable company inventory."""
        return [json.loads(row[0]) for row in self.connection.execute(
            "SELECT payload FROM search_cache WHERE kind=? AND expires>? ORDER BY key", (kind, self.now())
        )]
