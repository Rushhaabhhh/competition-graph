"""Build, validate, and publish one immutable CG release."""
from collections import Counter
from contextlib import closing
from datetime import date
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
from tempfile import TemporaryDirectory, NamedTemporaryFile
from time import perf_counter

from .catalog import Catalog, build_index, decode, encode
from .engine import lookup
from .flows import Features
from .histories import observations, events
from .profiles import rows
from .scopes import scope, backoff

VERSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}")
SCHEMA = """
CREATE TABLE release_identity(version TEXT PRIMARY KEY) WITHOUT ROWID;
CREATE TABLE feature(company TEXT,role TEXT,market TEXT,band TEXT,kind TEXT,value TEXT,n INTEGER,weight REAL,
                     PRIMARY KEY(company,role,market,band,kind,value)) WITHOUT ROWID;
CREATE INDEX feature_posting ON feature(role,market,band,kind,value,n DESC,company);
CREATE TABLE support(company TEXT,role TEXT,market TEXT,band TEXT,kind TEXT,n INTEGER,
                     PRIMARY KEY(company,role,market,band,kind)) WITHOUT ROWID;
CREATE INDEX support_scope ON support(role,market,band,kind,n);
CREATE TABLE market_support(role TEXT,market TEXT,band TEXT,kind TEXT,n INTEGER,
                            PRIMARY KEY(role,market,band,kind)) WITHOUT ROWID;
CREATE TABLE market_feature(role TEXT,market TEXT,band TEXT,kind TEXT,value TEXT,n INTEGER,
                            PRIMARY KEY(role,market,band,kind,value)) WITHOUT ROWID;
CREATE TABLE frequency(role TEXT,market TEXT,value TEXT,n INTEGER,
                       PRIMARY KEY(role,market,value)) WITHOUT ROWID;
CREATE TABLE peer(company TEXT,role TEXT,market TEXT,payload BLOB,
                  PRIMARY KEY(company,role,market)) WITHOUT ROWID;
CREATE TABLE bundle(company TEXT,role TEXT,market TEXT,band TEXT,payload BLOB,
                    PRIMARY KEY(company,role,market,band)) WITHOUT ROWID;
"""


def fact_rows(source):
    for person, destination, role, market, band, employer, title, skill_pairs, weight in source:
        # No exact claims for an unknown requested dimension.
        scopes = {(r, m, b) for r in (role, "") for m in (market, "") for b in (band, "")}
        for r, m, b in sorted(scopes):
            if r == "unknown" or m == "unknown" or b == "unknown":
                continue
            yield destination, r, m, b, "hire", "", person, weight
            if employer:
                yield destination, r, m, b, "employer", employer, person, weight
            if title:
                yield destination, r, m, b, "title", title, person, weight
            for pair in skill_pairs:
                yield destination, r, m, b, "skill_pair", pair, person, weight


def aggregate(db, source):
    db.executescript(SCHEMA)
    db.execute("""CREATE TEMP TABLE imported(person,destination,role,market,band,employer,title,skills,week,weight)""")
    db.executemany("INSERT INTO imported VALUES (?,?,?,?,?,?,?,?,?,?)",
                   ((person, destination, role, market, band, employer, title, json.dumps(skill_pairs),
                     date.fromisoformat(start).toordinal() // 7, weight)
                    for person, destination, role, market, band, employer, title, skill_pairs, start, weight in source))
    db.execute("""CREATE TEMP TABLE burst AS SELECT destination,role,market,week FROM imported
                   GROUP BY destination,role,market,week HAVING count(DISTINCT person)>=12""")
    db.execute("CREATE INDEX burst_scope ON burst(destination,role,market,week)")
    inputs = db.execute("""SELECT i.person,i.destination,i.role,i.market,i.band,i.employer,i.title,i.skills,i.weight,
                           b.week IS NOT NULL FROM imported i
                           LEFT JOIN burst b USING(destination,role,market,week)""")
    burst_count = 0

    def weighted():
        nonlocal burst_count
        for person, destination, role, market, band, employer, title, skills, weight, burst in inputs:
            burst_count += burst
            yield person, destination, role, market, band, employer, title, json.loads(skills), weight * (.35 if burst else 1.)

    db.execute("""CREATE TEMP TABLE fact(company TEXT,role TEXT,market TEXT,band TEXT,kind TEXT,value TEXT,
                person TEXT,weight REAL,PRIMARY KEY(company,role,market,band,kind,value,person)) WITHOUT ROWID""")
    db.executemany("""INSERT INTO fact VALUES (?,?,?,?,?,?,?,?)
        ON CONFLICT DO UPDATE SET weight=max(excluded.weight,fact.weight)""", fact_rows(weighted()))
    db.executescript("""
      INSERT INTO feature SELECT company,role,market,band,kind,value,count(*),sum(weight)
        FROM fact WHERE kind<>'hire' GROUP BY company,role,market,band,kind,value;
      INSERT INTO support SELECT company,role,market,band,kind,count(DISTINCT person)
        FROM fact GROUP BY company,role,market,band,kind;
      INSERT INTO market_support SELECT role,market,band,kind,count(DISTINCT person)
        FROM fact GROUP BY role,market,band,kind;
      INSERT INTO market_feature SELECT role,market,band,kind,value,count(DISTINCT person)
        FROM fact WHERE kind<>'hire' GROUP BY role,market,band,kind,value;
      INSERT INTO frequency SELECT role,market,value,count(*) FROM feature
        WHERE band='' AND kind='employer' GROUP BY role,market,value;
      DROP TABLE fact;
      DROP TABLE imported;
      DROP TABLE burst;
    """)
    return burst_count


def materialize(db, catalog, active_path):
    features = Features(db, catalog)
    db.execute("CREATE TEMP TABLE active(company TEXT, role TEXT, market TEXT, band TEXT, PRIMARY KEY(company,role,market,band)) WITHOUT ROWID")
    if active_path:
        for row in rows(active_path):
            identity = str(row["company_id"])
            if catalog.get(identity) is None:
                raise ValueError("Unknown company in active scopes")
            db.executemany("INSERT OR IGNORE INTO active VALUES (?,?,?,?)",
                           ((identity, *key) for key in backoff(scope(row.get("role", ""), row.get("market", ""), row.get("seniority", "")))))
    else:
        db.execute("INSERT INTO active SELECT company,role,market,band FROM support WHERE kind='hire'")
    for identity, role, market in db.execute("""SELECT company,role,market FROM support
        WHERE band='' AND kind='employer' AND n>=3 ORDER BY company,role,market"""):
        peers = features.peers(identity, role, market)
        if peers:
            db.execute("INSERT INTO peer VALUES (?,?,?,?)", (identity, role, market, encode(peers)))
    for identity, role, market, band in db.execute("SELECT * FROM active ORDER BY company,role,market,band"):
        bundle = features.bundle(identity, (role, market, band))
        if bundle["families"]:
            db.execute("INSERT INTO bundle VALUES (?,?,?,?,?)", (identity, role, market, band, encode(bundle)))
    db.commit()


def digest(path):
    with path.open("rb") as stream:
        result = hashlib.sha256()
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(block)
    return result.hexdigest()


def build(root, version, company_path, candidate_path, cutoff, kind, active_path=None):
    if not VERSION.fullmatch(version):
        raise ValueError("Invalid release version")
    root = Path(root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    target = root / version
    if target.exists():
        raise ValueError("An immutable release already exists")
    counts = Counter()
    start = perf_counter()
    with TemporaryDirectory(dir=root) as temporary:
        work = Path(temporary)
        payload = work / "publish"
        payload.mkdir(mode=0o700)
        catalog_path = payload / "catalog.sqlite3"
        graph_path = payload / "hiring.sqlite3"
        catalog_stats = build_index(catalog_path, rows(company_path), cutoff, version)
        with closing(Catalog(catalog_path)) as catalog, closing(sqlite3.connect(graph_path)) as db:
            db.execute("PRAGMA temp_store=FILE")
            source = observations(candidate_path, work / "observations.sqlite3", cutoff, kind, counts)
            with closing(source), closing(events(source, catalog, cutoff, counts)) as transitions:
                counts["burst_starts_downweighted"] = aggregate(db, transitions)
            db.execute("INSERT INTO release_identity VALUES (?)", (version,))
            if not counts["unique_candidates"]:
                raise ValueError("No candidate observations are available at the cutoff")
            materialize(db, catalog, active_path)
            for table in ("feature", "support", "peer", "bundle"):
                counts[table + "_rows"] = db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
            counts["companies_with_hiring"] = db.execute("""SELECT count(*) FROM support
                WHERE role='' AND market='' AND band='' AND kind='hire'""").fetchone()[0]
            counts["companies_with_flow_peers"] = db.execute("SELECT count(DISTINCT company) FROM peer").fetchone()[0]
            counts["companies_with_bundles"] = db.execute("SELECT count(DISTINCT company) FROM bundle").fetchone()[0]
            counts["coarse_role_market_scopes_with_support"] = db.execute("""SELECT count(*) FROM support
                WHERE role<>'' AND market<>'' AND band='' AND kind='employer' AND n>=3""").fetchone()[0]
            counts["fine_scopes_with_support"] = db.execute("""SELECT count(*) FROM support
                WHERE role<>'' AND market<>'' AND band<>'' AND kind='employer' AND n>=3""").fetchone()[0]
            if db.execute("PRAGMA quick_check").fetchone() != ("ok",):
                raise ValueError("Hiring snapshot integrity check failed")
        report = {"snapshot_version": version, "as_of": str(cutoff), "evidence_source": kind,
                  "registry_version": digest(company_path), "taxonomy_version": "local-role-market-title-v2",
                  "scope_policy_version": "role-market-band-v2", "schema_version": 1,
                  "inputs": {"companies_sha256": digest(company_path), "candidates_sha256": digest(candidate_path),
                             **({"active_scopes_sha256": digest(active_path)} if active_path else {})},
                  "quality": dict(counts), "catalog": catalog_stats,
                  "build_seconds": round(perf_counter() - start, 3),
                  "files": {item.name: {"bytes": item.stat().st_size, "sha256": digest(item)}
                            for item in (catalog_path, graph_path)}}
        (payload / "manifest.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
        payload.rename(target)
    return report


def activate(root, version):
    root = Path(root).resolve()
    with closing(Release(root, version)) as release:
        for name, file in release.manifest["files"].items():
            if digest(release.path / name) != file["sha256"]:
                raise ValueError(f"Checksum mismatch for {name}")
    with NamedTemporaryFile(mode="w", dir=root, prefix=".CURRENT-", delete=False) as record:
        record.write(version + "\n")
        record.flush()
        os.fsync(record.fileno())
    os.replace(record.name, root / "CURRENT")
    return {"active_version": version}


class Release:
    def __init__(self, root, version=None):
        root = Path(root).resolve()
        version = version or (root / "CURRENT").read_text().strip()
        if not VERSION.fullmatch(version):
            raise ValueError("Invalid release version")
        self.path = root / version
        self.manifest = json.loads((self.path / "manifest.json").read_text())
        if self.manifest["snapshot_version"] != version or self.manifest["schema_version"] != 1:
            raise ValueError("Incompatible release manifest")
        self.catalog = Catalog(self.path / "catalog.sqlite3")
        try:
            if self.catalog.metadata["version"] != version:
                raise ValueError("Incompatible catalog version")
            self.db = sqlite3.connect((self.path / "hiring.sqlite3").as_uri() + "?mode=ro", uri=True)
            if self.db.execute("SELECT version FROM release_identity").fetchone() != (version,):
                raise ValueError("Incompatible hiring snapshot version")
        except BaseException:
            if hasattr(self, "db"):
                self.db.close()
            self.catalog.close()
            raise

    def close(self):
        self.db.close()
        self.catalog.close()

    def metadata(self):
        return {key: self.manifest[key] for key in ("snapshot_version", "as_of", "evidence_source", "registry_version",
                                                    "taxonomy_version", "scope_policy_version")}

    def competitors(self, company, role="", market="", limit=20):
        role, market, _ = scope(role, market)
        result = lookup(self.catalog, company, role=role, market=market, limit=limit)
        if "error" in result:
            return result
        identity = result["company"]["company_id"]
        keys = ((role, market), (role, "")) if role else ((role, market),)
        for used in dict.fromkeys(keys):
            row = self.db.execute("SELECT payload FROM peer WHERE company=? AND role=? AND market=?", (identity, *used)).fetchone()
            if row:
                observed = decode(row[0])
                names = {peer["company_id"] for peer in observed}
                result["talent_peers"] = (observed + [peer for peer in result["talent_peers"]
                                                       if peer["company_id"] not in names])[:limit]
                result["status"]["talent_peers"] = "available"
                result["talent_scope_used"] = dict(zip(("role", "market"), used))
                break
        return result | self.metadata()

    def market_prevalence(self, employers, role="", market="", seniority=""):
        for used in backoff(scope(role, market, seniority)):
            row = self.db.execute("""SELECT n FROM market_support WHERE role=? AND market=? AND band=?
                                     AND kind='employer'""", used).fetchone()
            if not row:
                continue
            values = sorted(employers)
            counts = {}
            for offset in range(0, len(values), 200):
                chunk = values[offset:offset + 200]
                marks = ",".join("?" for _ in chunk)
                observed = self.db.execute(f"""SELECT value,n FROM market_feature WHERE role=?
                   AND market=? AND band=? AND kind='employer' AND value IN ({marks})""", (*used, *chunk))
                counts.update((company, n / row[0]) for company, n in observed)
            return counts
        return {}

    def context(self, company, role="", market="", seniority="", window_months="12"):
        requested = scope(role, market, seniority)
        if self.catalog.get(company) is None:
            return {"error": "company_not_found"}
        response = {"company_id": company, "scope_requested": dict(zip(("role", "market", "seniority"), requested)),
                    "status": "insufficient_evidence", "families": {}, "scope_used": {},
                    "fallback_reason": "no_supported_scope", "window_months": 12, **self.metadata()}
        if "|" in requested[1]:
            response["fallback_reason"] = "combined_market_not_materialized"
            return response
        for used in backoff(requested):
            row = self.db.execute("SELECT payload FROM bundle WHERE company=? AND role=? AND market=? AND band=?",
                                  (company, *used)).fetchone()
            if row:
                result = decode(row[0])
                response["families"] = result["families"]
                for item in response["families"].get("employer", {}).get("items", []):
                    profile = self.catalog.get(item["key"])
                    if profile:
                        item["name"] = profile["name"]
                response["status"] = "available"
                response["scope_used"] = {kind: family["scope_used"] for kind, family in result["families"].items()}
                response["fallback_reason"] = (None if all(used == response["scope_requested"]
                                               for used in response["scope_used"].values()) else "widened_scope")
                break
        return response
