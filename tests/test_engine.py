from contextlib import closing
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from hiretap_cg.catalog import Catalog, HOT_SAMPLE, MAX_POSTING, block, build_index
from hiretap_cg.engine import Engine
from hiretap_cg.evaluation import audit, fit
from hiretap_cg.ranking import Model


AS_OF = date(2026, 11, 18)


def company(identity, name, text="", industry="Marketing Services", city="Mumbai", **extra):
    return {"company_id": identity, "name": name, "country_code": "IN", "id": identity.lower(),
            "about": text, "headquarters": city, "industries": industry, **extra}


def start(identity, company_id, **extra):
    return {"event_id": identity, "destination": company_id, "previous_employer": "Feeder",
            "role": "Digital Marketing Specialist", "market": "Bombay", "source": "profile_reported_start",
            "started_on": "2026-04-14", "observed_on": "2026-05-15"} | extra


def posting(post_id):
    return {
        "date": "2026-05-15", "post_id": post_id,
        "text": "We're hiring. Position: Digital Marketing Specialist\nLocation: Mumbai",
    }


class CompetitionGraphTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "test.sqlite"
        shared = "Digital marketing agency and search engine optimization. Social media marketing campaigns."
        self.companies = [
            company("A1", "Anchor Pvt. Ltd.", shared, updates=[posting("1")], website="https://anchor.example"),
            company("B1", "Peer", shared.replace("search engine optimization", "SEO"), updates=[posting("2")]),
            company("C1", "Other Sector", "Digital marketing capabilities.", "Financial Services"),
            company("D1", "Distant", shared, city="Pune"),
            company("E1", "Affiliate", shared, affiliated=[{"Links": "https://www.linkedin.com/company/a1/"}]),
            company("F1", "Same Name"), company("G1", "Same Name"),
            company("H1", "Recruiter", shared.replace("agency", "support") + " Staffing services."),
            company("I1", "Only Dated", updates=[posting("3")]),
            *(company(str(i), f"Company {i}", industry="Industrial Equipment") for i in range(20)),
        ]

    def build(self, events=()):
        counts = build_index(self.path, self.companies, AS_OF, "test", events)
        return Engine(self.path), counts

    def test_business_identity_and_separate_lists(self):
        engine, _ = self.build()
        data = engine.search("ANCHOR")
        self.assertEqual(data["company"]["company_id"], "A1")
        self.assertEqual(engine.search("anchor.example")["company"], engine.search("A1")["company"])
        self.assertEqual(engine.search("Peer Limited")["company"]["company_id"], "B1")
        self.assertEqual(engine.search("Same Name")["error"], "ambiguous_company")
        self.assertEqual(engine.search("Missing")["error"], "company_not_found")
        business = {row["company_id"]: row for row in data["direct_competitors"]}
        self.assertEqual(set(business), {"B1", "D1"})
        offering = business["B1"]["reasons"]["offering_sources"]["B1"]["search engine optimization"]
        self.assertEqual(offering["phrase"], "seo")
        talent = {row["company_id"]: row["evidence_type"] for row in data["talent_peers"]}
        self.assertEqual(talent, {"B1": "shared_job_demand", "I1": "shared_job_demand",
                                  "C1": "inferred_talent_overlap", "H1": "inferred_talent_overlap"})
        self.assertFalse(engine.search("A1", market="Pune")["talent_peers"])
        self.assertFalse(engine.search("A1", role="Mechanical Engineer")["talent_peers"])
        data["direct_competitors"].clear()
        self.assertTrue(engine.search("ANCHOR")["direct_competitors"])

    def test_verified_starts_require_support_and_are_deduplicated(self):
        events = [start("1", "A1"), start("1", "A1", source="confirmed_start"), start("2", "A1"),
                  start("3", "B1"), start("4", "B1"), start("5", "C1"),
                  start("6", "A1", started_on="2025-03-01"), start("7", "A1", previous_employer="A1"),
                  start("8", "A1", observed_on="2026-12-01"), start("9", "unknown")]
        engine, counts = self.build(events)
        self.assertEqual(counts["usable_starts"], 5)
        rows = engine.search("A1", role="Digital Marketing Specialist", market="Bombay")["talent_peers"]
        self.assertEqual(rows[0]["evidence_type"], "shared_feeders")
        evidence = rows[0]["reasons"]["shared_feeders"][0]
        self.assertEqual((evidence["left_count"], evidence["right_count"]), (2, 2))
        self.assertEqual(rows[0]["reasons"]["start_scopes"][0]["source_counts"]["A1"],
                         {"confirmed_start": 1, "profile_reported_start": 1})
        self.assertEqual(next(row for row in rows if row["company_id"] == "C1")["evidence_type"],
                         "inferred_talent_overlap")

    def test_private_starts_do_not_create_a_public_snapshot(self):
        with self.assertRaisesRegex(ValueError, "shared, authorized"):
            self.build([start("1", "A1", tenant="one-customer")])
        self.assertFalse(self.path.exists())

    def test_hot_postings_are_bounded_and_exact_audit_agrees(self):
        _, _ = self.build()
        with closing(Catalog(self.path)) as catalog:
            report = audit(catalog, Model(), exact_anchors=len(self.companies))
            for row in report["exact_reference"]["retrieval"].values():
                self.assertEqual(row["recall_at_20"], 1)
        hot_catalog = Path(self.temp.name) / "hot.sqlite"
        population = [
            company(f"hot-{i:03d}", f"Load {i}", "Digital marketing.", "Financial Services", city="Surat")
            for i in range(300)
        ]
        build_index(hot_catalog, self.companies + population, AS_OF, "hot")
        data = Engine(hot_catalog).search("A1")
        stats = data["retrieval"]["direct_competitors"]
        self.assertGreater(stats["common_keys_sampled"], 0)
        self.assertLessEqual(stats["postings_read"], stats["keys"] * MAX_POSTING)
        with closing(Catalog(hot_catalog)) as catalog:
            feature = block("offering", "digital marketing")
            first = catalog.sample_hot(feature, "z-final")
            second = catalog.sample_hot(feature, "hot-100")
            self.assertEqual(len(first), HOT_SAMPLE)
            self.assertEqual(len(second), HOT_SAMPLE)
            self.assertNotEqual(first, second)
        self.assertTrue(data["direct_competitors"])

    def test_ranker_needs_judgments_and_fits_signal_weights(self):
        for number in range(8):
            extra = "We also offer web development and graphic design." if number >= 6 else ""
            self.companies.append(company(f"Train{number}", f"Example {number}", "Digital marketing. " + extra))
        self.build()
        with closing(Catalog(self.path)) as catalog:
            with self.assertRaisesRegex(ValueError, "judged anchors"):
                fit(catalog, [], "fit")
            examples = [
                {"company_id": f"Train{left}", "candidate_id": f"Train{right}", "relation": "talent",
                 "relevance": 2 if right < 6 else 0}
                for left in range(6) for right in range(8) if left != right
            ]
            candidate = fit(catalog, examples, "fit")
            self.assertEqual(candidate["trained_relationships"], ["talent"])
            self.assertEqual(candidate["weights"]["direct"], Model().weights["direct"])
            self.assertGreater(candidate["weights"]["talent"]["capability"], Model().weights["talent"]["capability"])
            Model(candidate["weights"], candidate["version"])


if __name__ == "__main__":
    unittest.main()
