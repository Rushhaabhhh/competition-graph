from collections import Counter
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from hiretap_cg.histories import canonical_role, normalized_title
from hiretap_cg.profiles import rows
from hiretap_cg.releases import Release, build
from hiretap_cg.replay import adjusted_order, candidate_adjustments, evaluate
from hiretap_cg.scopes import scope
from hiretap_cg.simulator import contextual_match, simulate
from tools.scenarios import CUTOFF, generate


class ExpansionRequirements(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.folder = Path(cls.temp.name)
        for name in ("planted", "null"):
            path = cls.folder / name
            generate(path, shuffle=name == "null")
            build(cls.folder / "releases", name, path/"companies.jsonl", path/"candidates.jsonl", CUTOFF, "synthetic")

    def release(self, version="planted"):
        return Release(self.folder / "releases", version)

    def test_R1_twelve_month_boundary_late_observations_and_imprecise_dates(self):
        with closing(self.release()) as r:
            support = r.db.execute("SELECT n FROM support WHERE company='s1' AND role='' AND market='' AND band='' AND kind='hire'").fetchone()
            self.assertEqual(support, (31,))
            self.assertEqual(r.manifest["quality"]["after_cutoff"], 1)
            self.assertEqual(r.manifest["quality"]["imprecise_starts"], 1)
        base = self.folder / "planted"
        build(self.folder/"releases", "later", base/"companies.jsonl", base/"candidates.jsonl",
              CUTOFF + timedelta(days=1), "synthetic")
        with closing(self.release("later")) as r:
            self.assertEqual(r.db.execute("SELECT n FROM support WHERE company='s10' AND role='' AND market='' AND band='' AND kind='hire'").fetchone(), (1,))

    def test_R2_R5_related_roles_and_aliases(self):
        titles = ("DevOps", "Sr DevOps Engr", "Site Reliability Engineer", "Platform Engineer", "Ingeniero DevOps")
        self.assertTrue(all(canonical_role(title) == "devops" for title in titles))
        self.assertNotEqual(canonical_role("Backend Engineer"), "devops")
        with closing(self.release()) as r:
            context = r.context("s6","SRE","Mumbai")
            self.assertEqual(context["status"], "available")
            self.assertEqual({row["key"] for row in context["families"]["title"]["items"]}, {"devops engineer"})
            self.assertEqual(r.context("s6","sales","Mumbai")["status"], "insufficient_evidence")

    def test_R3_bundle_has_separate_peer_sources_and_removes_anchor(self):
        with closing(self.release()) as r:
            bundle = r.context("s1", "devops", "Mumbai")
            family = bundle["families"]["employer"]
            self.assertEqual(set(family["peer_company_ids"]), {"competitor", "talent"})
            self.assertTrue(family["peer_company_ids"]["talent"])
            self.assertNotIn("s1", {item["key"] for item in family["items"]})

    def test_R4_R6_R8_reason_support_own_priority_and_unresolved_employer(self):
        with closing(self.release()) as r:
            bundle = r.context("s1", "devops", "Mumbai", "senior")
        candidate = {"candidate_id":"new", "title":"SRE", "base_score":80}
        employer = {"reliability":{"own":.5,"competitor":.5,"talent":.5}, "scope_used": {},
                    "items":[{"key":"source-a","own_lift":3,"own_prevalence":.5,"competitor_lift":3,
                              "talent_lift":0,"evidence_counts":{"own":5,"competitor":5}}]}
        bundle["families"]["employer"] = employer
        title = {"reliability":{"own":.5,"competitor":.5,"talent":.5}, "scope_used": {},
                 "items":[{"key":"devops engineer","own_lift":3,"own_prevalence":.5,"competitor_lift":0,
                           "talent_lift":0,"evidence_counts":{"own":5}}]}
        bundle["families"]["title"] = title
        unresolved, reasons = candidate_adjustments([candidate], bundle, "combined", explain=True)["new"]
        self.assertGreater(unresolved, 0)
        self.assertTrue(all(reason["family"]=="title" for reason in reasons))
        self.assertTrue(all(phrase not in reason["description"] for phrase in ("will accept","likely to join") for reason in reasons))
        employer["items"][0]["evidence_counts"]["own"] = 2
        with_id = candidate | {"current_company_id":"source-a"}
        delta, reasons = candidate_adjustments([with_id], bundle, "combined", explain=True)["new"]
        self.assertGreater(delta, unresolved)
        self.assertGreater(delta-unresolved, .65 * 4. * .5 * .3)
        self.assertFalse(any(reason["family"] == "employer" and reason["source"] == "own" for reason in reasons))

    def test_R7_R9_R10_simulator_constraints_and_exact_fallbacks(self):
        self.assertAlmostEqual(contextual_match(50,1,1),75,delta=1)
        with closing(self.release()) as r:
            args = (r, self.folder/"planted/candidates.jsonl", "S1 Fixture")
            normal = simulate(*args, role="SRE", market="Mumbai", skills="K8s")
            self.assertTrue(normal["baseline"])
            self.assertTrue(all("kubernetes" in row["skills"] for row in normal["context"]))
            self.assertTrue(all(abs(row["rank_movement"])<=5 and 0 <= row["boost"]<=4 for row in normal["context"]))
            for kwargs in ({"enabled":"false"}, {"expected_version":"stale"}, {"expected_taxonomy":"stale"},
                           {"hiring_company":"S3 Fixture"}, {"deadline_ms":0}):
                fallback = simulate(*args, **kwargs)
                self.assertEqual(fallback["baseline"],fallback["context"])
            empty = simulate(*args, skills="nonexistent certification")
            self.assertEqual(empty["candidate_window"], 0)
            union = simulate(*args, market="Mumbai, Mumbai, Pune")
            self.assertEqual(union["scope_requested"]["market"], "mumbai|pune")
            self.assertEqual(union["baseline"],union["context"])

    def test_S4_S7_S8_synthetic_burst_internal_starts_unresolved_sources(self):
        with closing(self.release()) as r:
            report = r.manifest["quality"]
            self.assertGreaterEqual(report["burst_starts_downweighted"],16)
            self.assertEqual(report["internal_starts"],6)
            unknown = r.db.execute("SELECT n FROM support WHERE company='s8' AND role='' AND market='' AND band='' AND kind='employer'").fetchone()
            self.assertEqual(unknown,(13,))
            self.assertEqual(r.context("s9","devops","Remote (India)")["scope_requested"]["market"], "remote india")

    def test_planted_lift_and_balanced_null(self):
        with closing(self.release()) as r:
            review = evaluate(r, rows(self.folder/"planted/windows.jsonl"))
            self.assertGreater(review["variants"]["combined"]["hit"], review["variants"]["baseline"]["hit"])
        with closing(self.release("null")) as r:
            review = evaluate(r, rows(self.folder/"null/windows.jsonl"))
            self.assertEqual(review["variants"]["combined"]["hit"], review["variants"]["baseline"]["hit"])
            self.assertEqual(review["variants"]["combined"]["ndcg"], review["variants"]["baseline"]["ndcg"])

    def test_determinism_with_reversed_input_and_immutable_release(self):
        base = self.folder / "planted"
        original = list(rows(base/"candidates.jsonl"))
        alternate = self.folder/"reversed.jsonl"
        from tools.scenarios import write
        write(alternate, reversed(original))
        build(self.folder/"releases", "reversed", base/"companies.jsonl", alternate, CUTOFF, "synthetic")
        with closing(self.release()) as a, closing(self.release("reversed")) as b:
            self.assertEqual(a.context("s1","devops","Mumbai")["families"],
                             b.context("s1","devops","Mumbai")["families"])
        with self.assertRaisesRegex(ValueError, "immutable release"):
            build(self.folder/"releases", "reversed", base/"companies.jsonl", alternate, CUTOFF, "synthetic")

    def test_stable_ties_unchanged_candidate_set_and_movement_bound(self):
        candidates = [{"candidate_id":str(i),"base_score":70} for i in range(40)]
        adjustments = {row["candidate_id"]:(0. if int(row["candidate_id"]) % 2 == 0 else 4.,[]) for row in candidates}
        ordered = adjusted_order(candidates, {}, "combined", adjustments=adjustments)
        self.assertEqual(Counter(row["candidate_id"] for row in ordered), Counter(row["candidate_id"] for row in candidates))
        self.assertTrue(all(abs(int(row["candidate_id"])-i)<=5 for i,row in enumerate(ordered)))
        for parity in (0,1):
            same = [int(row["candidate_id"]) for row in ordered if int(row["candidate_id"])%2==parity]
            self.assertEqual(same,sorted(same))


if __name__ == "__main__":
    unittest.main()
