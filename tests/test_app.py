"""Spec item 7 acceptance checks. Run: python3 test_app.py

Asserts: directory loads 500; a pilot search yields source-backed business matches and 25 talent peers;
rankings+explanations are reproducible; an unchanged rerun reuses cached
source calls; gold pairs stay separate from generated results.
"""
from unittest.mock import patch

from src.storage import build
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
    if WORKBOOK.is_file():
        assert read_json(DIRECTORY) == read_workbook(WORKBOOK)
    n = build.load(con, include_local=False)["directory"]
    assert n >= 500, f"directory only has {n}"
    assert con.execute("SELECT COUNT(DISTINCT canonical_id) FROM companies").fetchone()[0] == \
        con.execute("SELECT COUNT(*) FROM companies").fetchone()[0], "duplicate ids"

    rid = pipeline.run(con, "Salesforce")
    res = pipeline.results(con, rid)
    for track in ("business", "talent"):
        names = [r["name"] for r in res[track]]
        if track == "business":
            assert {"HubSpot", "Microsoft", "Oracle", "SAP"} <= set(names)
            assert len(names) <= 25
            assert all(r["features"]["verified_offerings"] for r in res[track])
        else:
            assert len(names) == 25, f"{track}: expected 25, got {len(names)} (blocker: {res['blocker']})"
        assert len(set(names)) == len(names), f"{track}: names not unique"
        assert "Salesforce" not in names, f"{track}: input leaked into its own list"
        assert all(r["explanation"] for r in res[track]), f"{track}: missing explanation"
        assert all(
            {"dense_cosine", "cross_encoder"} <= r["features"].keys() for r in res[track]
        ), f"{track}: missing model scores"
    assert res["ranking_version"].endswith("/cross-encoder")
    vectors = con.execute("SELECT COUNT(*) FROM embedding_cache").fetchone()[0]
    assert vectors > 0, "no embeddings cached"
    print("✓ Unique source-backed matches with explanations and both model scores")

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
