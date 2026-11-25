"""Reusable company–offering and employer–skill index."""

import argparse
import json
from contextlib import closing

import src.storage.db as db
import src.profiling.evidence as evidence


def signals(profile, track):
    """Return offering tags or hiring skills without inferring missing values."""
    if track == "business":
        values = [row["name"] for row in profile.get("offerings") or [] if row.get("weight", 0) > 0]
    else:
        values = profile.get("skills") or []
    return sorted({str(value).casefold() for value in values if value})


def index_profile(con, company_id, track, profile):
    """Record reusable evidence and replace its signal index atomically."""
    con.execute("DELETE FROM peer_signals WHERE company_id=? AND track=?", (company_id, track))
    if track == "business":
        allowed = evidence.trusted_business(profile)
    else:
        allowed = profile.get("hiring_evidence") == "observed"
    keys = signals(profile, track) if allowed else []
    if not keys:
        con.execute("DELETE FROM peer_evidence WHERE company_id=? AND track=?", (company_id, track))
        return False
    con.execute(
        """INSERT INTO peer_evidence VALUES(?,?,?,CURRENT_TIMESTAMP)
           ON CONFLICT(company_id,track) DO UPDATE SET record_json=excluded.record_json,indexed_at=excluded.indexed_at
           WHERE peer_evidence.record_json!=excluded.record_json""",
        (company_id, track, json.dumps(profile, ensure_ascii=False, sort_keys=True)),
    )
    con.executemany(
        "INSERT INTO peer_signals VALUES(?,?,?)",
        [(company_id, track, value) for value in keys],
    )
    return True


def retrieve(con, query):
    """Read reusable matches by offering or observed skill."""
    clauses, params = [], []
    for track in ("business", "talent"):
        keys = signals(query, track)
        if keys:
            clauses.append(f"(s.track=? AND s.signal IN ({','.join('?' for _ in keys)}))")
            params.extend([track, *keys])
    if not clauses:
        return []
    rows = con.execute(
        """SELECT DISTINCT p.* FROM peer_signals s JOIN peer_evidence p
           ON p.company_id=s.company_id AND p.track=s.track
           WHERE """ + " OR ".join(clauses) + " ORDER BY p.company_id,p.track",
        params,
    )
    return [(row["company_id"], row["track"], json.loads(row["record_json"])) for row in rows]


def rebuild(con):
    """Index the trusted catalog and the observed hiring snapshots."""
    counts = {}
    for track, table in (("business", "catalog_profiles"), ("talent", "observed_talent")):
        rows = con.execute(f"SELECT company_id,record_json FROM {table}").fetchall()
        with con:
            counts[track] = sum(index_profile(con, row[0], track, json.loads(row[1])) for row in rows)
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    with closing(db.connect()) as con:
        print(json.dumps(rebuild(con), indent=2))


if __name__ == "__main__":
    main()
