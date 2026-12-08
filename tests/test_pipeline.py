import unittest

from compete.core import text
from compete.indexing import buckets
from compete.search import verify, web
from compete.search.pipeline import Engine
from compete.integrations.providers import ProviderError
from tests import fixtures


class OfflinePipelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = fixtures.tempdir()
        cls.store, cls.config = fixtures.build_store(cls.tmp.name)
        cls.engine = Engine(cls.store, cls.config, online=False)

    @classmethod
    def tearDownClass(cls):
        cls.store.close()
        cls.tmp.cleanup()

    def names(self, report):
        return [row["name"] for row in report["results"]]

    def test_clusters_are_induced_and_separate_industries(self):
        clusters = {}
        for company_id in ("li:pixelforge", "li:ledgerly", "li:zipride", "li:bakery0"):
            ids = sorted(m["bucket_id"] for m in buckets.memberships(self.store, company_id) if m["kind"] == "cluster")
            clusters[company_id] = ids[-1]  # finest cluster the company belongs to
        self.assertEqual(len(set(clusters.values())), 4)
        labels = [row[0] for row in self.store.db.execute("SELECT label FROM bucket WHERE kind='cluster'")]
        self.assertTrue(all(label and label != "unlabelled" for label in labels))

    def test_photo_editor_gets_photo_editors_not_the_design_job_board(self):
        report = self.engine.search("PixelForge", fresh=True)
        names = self.names(report)
        self.assertIn("RasterPro", names)
        self.assertIn("SnapEdit", names)
        self.assertNotIn("Design Jobs Hub", names)
        self.assertNotIn("Design Weekly", names)
        rejected = {row["name"]: row["reasons"] for row in report["rejected"]}
        self.assertIn("role_mismatch", rejected.get("Design Jobs Hub", []))
        self.assertFalse(any(name.startswith(("Crumb", "Haulage", "CarePoint")) for name in names))

    def test_accounting_software_matches_accounting_software(self):
        names = self.names(self.engine.search("Ledgerly", fresh=True))
        self.assertIn("BookSmart", names[:3])
        self.assertIn("TaxWise", names[:3])

    def test_local_service_needs_an_overlapping_city(self):
        report = self.engine.search("ZipRide", fresh=True)
        self.assertIn("MotoGo", self.names(report))
        self.assertNotIn("CityHop", self.names(report))
        self.assertIn("market_mismatch", {r for row in report["rejected"] for r in row["reasons"]})

    def test_similar_field_is_a_nomination_and_can_verify_with_content(self):
        report = self.engine.search("Canvasly", fresh=True)
        row = next(r for r in report["results"] if r["name"] == "PixelForge")
        self.assertEqual(row["status"], "verified")
        self.assertIn("similar", row["nominated_by"])

    def test_results_are_cached_and_learned_buckets_are_written(self):
        first = self.engine.search("RasterPro", fresh=True)
        second = self.engine.search("RasterPro")
        self.assertTrue(second["cache_hit"])
        self.assertEqual([r["id"] for r in first["results"]], [r["id"] for r in second["results"]])
        learned = self.store.count("bucket", "kind='learned'")
        self.assertGreater(learned, 0)

    def test_earlier_results_never_count_as_evidence(self):
        self.engine.search("SnapEdit", fresh=True)
        report = self.engine.search("SnapEdit", fresh=True)
        for row in report["results"]:
            self.assertFalse(any(n.startswith("learned") for n in row["nominated_by"]))

    def test_every_result_carries_evidence_and_a_reason(self):
        report = self.engine.search("TaxWise", fresh=True)
        for row in report["results"]:
            self.assertTrue(row["explanation"])
            if row["status"] == "verified":
                self.assertTrue(row["offering_matches"] or row["judge"])

    def test_multi_product_company_gets_rivals_for_each_line(self):
        report = self.engine.search("OmniWorks", fresh=True)
        names = self.names(report)
        self.assertTrue({"RasterPro", "SnapEdit", "PixelForge"} & set(names))
        self.assertTrue({"BookSmart", "TaxWise", "Ledgerly"} & set(names))
        self.assertGreaterEqual(report["results"][0]["lines_total"], 2)

    def test_brands_roll_up_under_their_parent(self):
        company = self.store.company("li:snapedit")
        self.store.update_company("li:snapedit", fields={**company["fields"], "parent": "PixelForge"})
        from compete.indexing.enrich import resolve_groups

        resolve_groups(self.store)
        self.assertEqual(self.store.company("li:snapedit")["group_id"], self.store.company("li:pixelforge")["group_id"])
        report = self.engine.search("RasterPro", fresh=True)
        row = next(r for r in report["results"] if r["name"] == "PixelForge")
        self.assertIn("SnapEdit", row["brands"])
        self.assertNotIn("SnapEdit", self.names(report))
        self.store.update_company("li:snapedit", fields=company["fields"], group_id="snapedit.com")

    def test_unknown_company_offline_is_a_clear_error(self):
        with self.assertRaises(LookupError):
            self.engine.search("Totally Unknown Widget Corp")


class OnlinePipelineTests(unittest.TestCase):
    """Online behaviour with scripted providers: no network is used."""

    def setUp(self):
        self.tmp = fixtures.tempdir()
        self.store, self.config = fixtures.build_store(self.tmp.name)

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def engine(self, llm=None, search=None):
        return Engine(self.store, self.config, online=True, providers=fixtures.providers(self.store, self.config, llm, search))

    def test_llm_proposals_create_new_entities_but_are_only_leads(self):
        def handler(system, request):
            if "market analyst" in system:
                return {"competitors": [{"name": "Lumina Photo", "website": "https://lumina.example", "competing_offering": "photo editing software with layers", "why": "photo editor"}]}
            if "substitutes" in system:
                return {"results": [{"pair_id": p["pair_id"], "verdict": "insufficient_evidence"} for p in request["pairs"]]}
            return {"offerings": []}

        report = self.engine(fixtures.FakeLLM(handler)).search("PixelForge", fresh=True)
        created = self.store.company("web:lumina.example")
        self.assertIsNotNone(created)
        self.assertEqual(created["status"], "discovered")
        row = next((r for r in report["results"] if r["id"] == "web:lumina.example"), None)
        if row:
            self.assertNotEqual(row["status"], "verified")

    def test_judge_with_fabricated_quotes_is_ignored(self):
        def handler(system, request):
            if "substitutes" in system:
                return {"results": [{"pair_id": p["pair_id"], "verdict": "substitute", "quotes_a": ["this text is not in the evidence"],
                                     "quotes_b": ["neither is this"], "shared_job": "edit photos"} for p in request["pairs"]]}
            return {"competitors": []}

        report = self.engine(fixtures.FakeLLM(handler)).search("Vectory", fresh=True)
        for row in report["results"]:
            if row["judge"]:
                self.assertEqual(row["judge"]["verdict"], "insufficient_evidence")

    def test_valid_judge_plus_content_verifies(self):
        def handler(system, request):
            if "substitutes" in system:
                return {"results": [{"pair_id": p["pair_id"], "verdict": "substitute", "quotes_a": [p["offering_a_evidence"][0][:40]],
                                     "quotes_b": [p["offering_b_evidence"][0][:40]], "shared_job": "edit photos with layers"}
                                    for p in request["pairs"]]}
            return {"competitors": []}

        report = self.engine(fixtures.FakeLLM(handler)).search("RasterPro", fresh=True)
        top = report["results"][0]
        self.assertEqual(top["status"], "verified")
        self.assertIn("judge", top["reasons"][0])

    def test_provider_outage_never_verifies_or_rejects(self):
        llm = fixtures.FakeLLM(lambda *_: ProviderError("fake", "outage", "HTTP 503"))
        report = self.engine(llm).search("SnapEdit", fresh=True)
        self.assertTrue(any(e.startswith("fake: outage") for e in report["diagnostics"]["provider_errors"]))
        self.assertFalse(any("judge_cited_mismatch" in row["reasons"] for row in report["rejected"]))
        for row in report["results"]:
            self.assertNotIn("judge", "".join(row["reasons"]).replace("judge_outage", "").replace("judge_circuit_open", "").replace("judge_unavailable", ""))

    def test_importance_ranking_reorders_but_never_admits(self):
        def handler(system, request):
            if "ranking competitors" in system:
                ids = [c["id"] for c in request["candidates"]]
                return {"ranking": [{"id": i, "employees": "10001-50000"} for i in reversed(ids)] + [{"id": "c999", "employees": "50001+"}]}
            return {"competitors": []}

        engine = self.engine(fixtures.FakeLLM(handler))
        self.store.update_company("li:rasterpro", employees=None)  # unknown size gets an estimate
        baseline = Engine(self.store, self.config, online=False).search("PixelForge", fresh=True)
        report = engine.search("PixelForge", fresh=True)
        self.assertEqual({r["id"] for r in report["results"]}, {r["id"] for r in baseline["results"]})
        self.assertTrue(any(r["features"]["importance"] not in (0.5,) for r in report["results"]))
        estimated = [r for r in report["results"] if r["size_estimated"]]
        self.assertTrue(estimated)
        self.assertEqual(self.store.company(estimated[0]["id"])["fields"]["size_source"], "llm_estimate")

    def test_web_comparison_pages_nominate_names(self):
        page = {"url": "https://reviews.example/pixelforge-alternatives", "title": "PixelForge alternatives",
                "text": "## 1. RasterPro\nGreat for RAW.\n## 2. SnapEdit\nOnline editor.\n## Conclusion\n"}
        report = self.engine(None, fixtures.FakeSearch([page])).search("PixelForge", fresh=True)
        row = next(r for r in report["results"] if r["name"] == "RasterPro")
        self.assertTrue(any(n.startswith("web") for n in row["nominated_by"]))
        self.assertEqual(row["status"], "verified")

    def test_repeated_feature_headings_do_not_become_competitors(self):
        pages = [
            {"url": f"https://{publisher}.example/alternatives", "title": "PixelForge alternatives",
             "text": "## Page-Level Tracking\nTrack online photo edits and reuse your image layers.\n"
                     "## RasterPro\nGreat for RAW.\n## SnapEdit\nOnline editor."}
            for publisher in ("reviewer", "roundup")
        ]
        engine = self.engine(search=fixtures.FakeSearch(pages))
        report = engine.search("PixelForge", fresh=True)
        self.assertNotIn("Page-Level Tracking", {r["name"] for r in report["pool"]})
        self.assertIn("RasterPro", {r["name"] for r in report["results"]})
        cached = self.store.get("nominations", text.name_key("PixelForge"))
        self.assertFalse(any("Page-Level Tracking" in page["names"] for page in cached))

    def test_cached_leads_need_company_identity_before_being_ranked(self):
        cases = (
            ("Page-Level Tracking", None, None),
            ("Technology", "technologyreview.example", "MIT Technology Review"),
            ("Lumina Photo", "luminaphoto.example", "Lumina Photo | Photo editing"),
        )
        description = "Online photo editing software with layers, masks, RAW retouching and image editing tools."
        for name, domain, title in cases:
            candidate_id = text.name_key(name)
            self.store.upsert_company({"id": candidate_id, "name": name, "domain": domain, "status": "discovered"})
            self.store.add_offering(candidate_id, {"name": name, "description": description, "source_tier": 3,
                                                  "source_url": "https://reviews.example/alternatives"})
            if title:
                self.store.save_page(f"https://{domain}/", candidate_id, 200, title, description, "test")
        self.store.put("nominations", "pixelforge", [
            {"url": f"https://{publisher}.example/alternatives", "names": [name for name, _, _ in cases]}
            for publisher in ("reviews", "guide")
        ])

        engine = Engine(self.store, self.config, online=False)
        report = engine.search("PixelForge", fresh=True)
        results = {row["name"] for row in report["results"]}
        self.assertNotIn("Page-Level Tracking", results)
        self.assertNotIn("Technology", results)
        self.assertIn("Lumina Photo", results)
        self.assertIn({"id": "technology", "name": "Technology", "reason": "identity_unresolved"}, report["dropped"])
        self.assertEqual(engine.peek("PixelForge")["results"], report["results"])


class VerifierUnitTests(unittest.TestCase):
    def test_identity_gate(self):
        a = {"id": "a", "name_key": "acme", "group_id": "acme.com", "domain": "acme.com", "fields": {}}
        self.assertEqual(verify.identity_gate(a, {"id": "b", "name_key": "acme cloud", "group_id": "acme.com", "domain": "acme.com", "fields": {}}), "same_group")
        self.assertIsNone(verify.identity_gate(a, {"id": "c", "name_key": "other", "group_id": "o.com", "domain": "o.com", "fields": {}}))

    def test_first_party_homepage_brand(self):
        self.assertFalse(web.homepage_names_entity("Technology", "https://technologyreview.example/", "MIT Technology Review"))
        self.assertFalse(web.homepage_names_entity("Page-Level Tracking", "https://metrics.example/tracking", "Page-Level Tracking"))
        self.assertFalse(web.homepage_names_entity("Lumina Photo", "https://quora.com/", "Lumina Photo"))
        self.assertTrue(web.homepage_names_entity("Lumina Photo", "https://luminaphoto.example/", "LuminaPhoto | Photo editing"))
        self.assertTrue(web.homepage_names_entity("Lumina Photo", "https://lumina.example/", "Photo editing | Lumina Photo"))


if __name__ == "__main__":
    unittest.main()
