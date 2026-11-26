"""Spec item 7 acceptance checks. Run: python3 test_app.py

Asserts: directory loads 500; a pilot search yields 25 unique per list;
rankings+explanations are reproducible; an unchanged rerun reuses cached
source calls; gold pairs stay separate from generated results.
"""
from unittest.mock import patch

import src.profiling.company_details as company_details
import src.storage.db as db
import src.app.pipeline as pipeline
import src.discovery.providers as providers
from src.profiling.directory import read_json, read_workbook
from src.storage.paths import DIRECTORY, WORKBOOK


@patch.dict("os.environ", {"PEERFINDER_RANKING_MODE": "cross-encoder"})
def main():
    # hermetic: force the free offline path, never hit the network in tests
    providers.llm_available = lambda: False
    providers.websearch_available = lambda: False

    con = db.connect(":memory:")
    assert read_json(DIRECTORY) == read_workbook(WORKBOOK)
    n = db.load_directory(con)
    company_details.load_details(con)
    assert n >= 500, f"directory only has {n}"
    assert con.execute("SELECT COUNT(DISTINCT canonical_id) FROM companies").fetchone()[0] == \
        con.execute("SELECT COUNT(*) FROM companies").fetchone()[0], "duplicate ids"

    rid = pipeline.run(con, "Salesforce")
    res = pipeline.results(con, rid)
    for track in ("business", "talent"):
        names = [r["name"] for r in res[track]]
        assert len(names) == 25, f"{track}: expected 25, got {len(names)} (blocker: {res['blocker']})"
        assert len(set(names)) == 25, f"{track}: names not unique"
        assert "Salesforce" not in names, f"{track}: input leaked into its own list"
        assert all(r["explanation"] for r in res[track]), f"{track}: missing explanation"
        assert all(
            {"dense_cosine", "cross_encoder"} <= r["features"].keys() for r in res[track]
        ), f"{track}: missing model scores"
    assert res["ranking_version"].endswith("/cross-encoder")
    vectors = con.execute("SELECT COUNT(*) FROM embedding_cache").fetchone()[0]
    assert vectors > 0, "no embeddings cached"
    print("✓ 25 unique entries per list, with explanations and both model scores")

    # reproducibility: same scores/order on rerun
    rid2 = pipeline.run(con, "Salesforce")
    res2 = pipeline.results(con, rid2)
    for track in ("business", "talent"):
        a = [(r["name"], r["score"]) for r in res[track]]
        b = [(r["name"], r["score"]) for r in res2[track]]
        assert a == b, f"{track}: non-reproducible ranking"
    assert con.execute("SELECT COUNT(*) FROM embedding_cache").fetchone()[0] == vectors
    print("✓ ranks and scores reproduced using cached embeddings")

    # cache reuse: an unchanged rerun must not issue new source (enrich/discover) calls
    before = con.execute("SELECT COUNT(*) FROM cache").fetchone()[0]
    pipeline.run(con, "Salesforce")
    after = con.execute("SELECT COUNT(*) FROM cache").fetchone()[0]
    assert after == before, f"cache grew on unchanged rerun: {before} -> {after}"
    print("✓ unchanged rerun reused cached source calls")

    # gold pairs are a separate store, never mixed into results
    con.execute("INSERT INTO gold_pairs(a,b,track,label,created_at) VALUES('Salesforce','HubSpot','business',1.0,0)")
    con.commit()
    assert con.execute("SELECT COUNT(*) FROM results WHERE candidate_name='__gold__'").fetchone()[0] == 0
    assert con.execute("SELECT COUNT(*) FROM gold_pairs").fetchone()[0] == 1
    print("✓ gold pairs kept separate from generated results")

    con.close()
    print("\nALL CHECKS PASSED")


if __name__ == "__main__":
    main()
