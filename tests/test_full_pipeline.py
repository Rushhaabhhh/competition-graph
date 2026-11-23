from contextlib import closing
from datetime import date
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from hiretap_cg.releases import Release, activate, build
from hiretap_cg.replay import adjusted_order, evaluate


def write(path, rows):
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))
    return path


def profile(i, company, feeder="source", observed="2026-11-20"):
    def job(n, employer, start, end, title):
        return {"job_id": f"{i}-{n}", "employer_ref": {"company_id": employer}, "title": title,
                "role_family": "software engineering", "start_date": start, "end_date": end,
                "work_market": "Mumbai", "seniority_band": "senior"}
    return {"candidate_id": str(i), "source": "synthetic", "schema_version": "candidate-input-v1",
            "source_snapshot_id": f"snapshot-{observed}", "observed_on": observed,
            "employment": [job(1, feeder, "2022-01-01", "2026-05-31", "Software Developer"),
                           job(2, company, "2026-06-01", None, "Senior Software Engineer")]}


class FullPipelineTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        company_rows = [{"company_id": identity, "name": name, "id": identity, "country_code": "IN",
                         "industries": industry, "headquarters": "Mumbai",
                         "about": "API design and software development"}
                        for identity, name, industry in [("anchor", "Anchor Labs", "Software"), ("peer", "Peer Services", "Computing"),
                                                          ("source", "Source Labs", "Engineering"), ("cold", "Cold Ltd", "Retail")]]
        self.companies = write(self.root / "companies.jsonl", company_rows)
        people = [profile(i, "anchor" if i < 5 else "peer") for i in range(10)]
        people += [profile(0, "anchor", observed="2026-11-21"), profile(20, "anchor", "anchor"),
                   profile(21, "peer", "unresolved")]
        self.candidates = write(self.root / "candidates.jsonl", people)

    def build(self, version="one", cutoff=date(2026, 11, 20)):
        return build(self.root / "releases", version, self.companies, self.candidates, cutoff, "synthetic")

    def test_build_publish_lookup_and_rollback(self):
        store = self.root / "releases"
        first = self.build()
        self.assertEqual(first["quality"]["unique_candidates"], 12)
        self.assertEqual(first["quality"]["after_cutoff"], 1)
        self.assertEqual(first["quality"]["internal_starts"], 1)
        self.assertEqual(first["quality"]["known_previous_employer"], 10)
        self.build("two", date(2026, 11, 21))
        activate(store, "two")
        activate(store, "one")
        with closing(Release(store)) as release:
            result = release.competitors("Anchor Labs", "software engineering", "Mumbai")
            self.assertEqual(result["snapshot_version"], "one")
            self.assertEqual(result["talent_peers"][0]["company_id"], "peer")
            self.assertEqual(result["talent_peers"][0]["evidence_type"], "profile_shared_sources")
            bundle = release.context("anchor", "software engineering", "Mumbai", "junior")
            self.assertEqual(bundle["status"], "available")
            self.assertEqual(bundle["scope_requested"]["seniority"], "junior")
            self.assertEqual(bundle["families"]["employer"]["scope_used"]["seniority"], "")
            self.assertEqual(release.context("cold")["status"], "insufficient_evidence")
            self.assertEqual(release.context("anchor", "dentistry", "Mumbai")["status"], "insufficient_evidence")
            self.assertEqual(release.context("missing")["error"], "company_not_found")
            tables = {name for (name,) in release.db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertFalse({"observation", "fact", "event"} & tables)

    def test_private_input_aborts_before_publish(self):
        write(self.candidates, [profile(0, "anchor") | {"tenant": "private"}])
        with self.assertRaisesRegex(ValueError, "tenant-private"):
            self.build()
        self.assertFalse((self.root / "releases/one").exists())

    def test_replay_guards_and_unavailable_context(self):
        self.build()
        query = {"company_id": "anchor", "searched_on": "2026-11-20", "positive_ids": ["b", "missing"],
                 "candidates": [{"candidate_id": "a", "base_score": 60, "current_company_id": "cold"},
                                {"candidate_id": "b", "base_score": 59.9, "current_company_id": "source"}]}
        with closing(Release(self.root / "releases", "one")) as release:
            self.assertEqual(evaluate(release, [query])["positives_missing_from_window"], 1)
            with self.assertRaisesRegex(ValueError, "after the search"):
                evaluate(release, [query | {"searched_on": "2026-11-19"}])
        ordered = adjusted_order(query["candidates"], {"status": "insufficient_evidence"}, "combined")
        self.assertEqual(ordered, query["candidates"])

    def test_skill_pairs_only_use_evidence_available_at_hire(self):
        records = [profile(i, "anchor") for i in range(4)]
        for index, record in enumerate(records):
            record["employment"][0].update(skills=["K8s", "Docker"],
                                          skills_observed_on="2026-05-01" if index < 3 else "2026-08-01")
        write(self.candidates, records)
        report = self.build()
        self.assertEqual(report["quality"]["starts_with_dated_skill_pairs"], 3)
        with closing(Release(self.root / "releases", "one")) as release:
            family = release.context("anchor")["families"]["skill_pair"]
            self.assertEqual(family["items"][0]["key"], "docker + kubernetes")
            self.assertEqual(family["support"]["own"], 3)

    def test_legacy_priority_group_is_preserved(self):
        bundle = {"status":"available", "families":{"employer":{"reliability":{"own":1.0},
                  "items":[{"key":"source", "own_lift":3.0, "own_prevalence":1.0}]}}}
        candidates = [{"candidate_id":"a","base_score":50, "sort_group":"first"},
                      {"candidate_id":"b","base_score":52, "sort_group":"second","current_company_id":"source"}]
        self.assertEqual(adjusted_order(candidates, bundle, "own_market"), candidates)


if __name__ == "__main__":
    unittest.main()
