import unittest

from compete.indexing import enrich, ingest
from compete.search import rank, score
from compete.core import text
from compete.config import load
from compete.integrations.providers import Budget, BudgetExhausted, Breaker, parse_json
from compete.core.store import Store
from compete.core.vectors import Vectorizer, support
from tests.fixtures import ROWS


class TextTests(unittest.TestCase):
    def test_name_keys_strip_legal_suffixes(self):
        self.assertEqual(text.name_key("Acme Technologies Pvt. Ltd."), "acme technologies")
        self.assertEqual(text.name_key("AT&T Inc."), "at and t")

    def test_root_domain_handles_second_level_suffixes(self):
        self.assertEqual(text.root_domain("https://shop.example.co.uk/x"), "example.co.uk")
        self.assertEqual(text.root_domain("www.adobe.com"), "adobe.com")
        self.assertIsNone(text.root_domain("not a url"))

    def test_stemming_folds_word_families_consistently(self):
        self.assertEqual(len({text.stem(w) for w in ("edit", "edits", "edited", "editing")}), 1)
        self.assertEqual(len({text.stem(w) for w in ("manage", "managed", "managing")}), 1)

    def test_html_extraction_skips_scripts_and_keeps_links(self):
        page = text.html_to_page('<title>T</title><script>x=1</script><h2>Photo editor</h2><a href="/pricing">Pricing</a>', "https://a.com/")
        self.assertEqual(page["title"], "T")
        self.assertNotIn("x=1", page["text"])
        self.assertIn(("https://a.com/pricing", "Pricing"), page["links"])

    def test_parse_json_tolerates_fences(self):
        self.assertEqual(parse_json('```json\n{"a": 1}\n```'), {"a": 1})


class IngestTests(unittest.TestCase):
    def test_linkedin_row_mapping_drops_name_echo_description(self):
        item = ingest.normalize_linkedin(ROWS[0])
        self.assertEqual(item["id"], "li:pixelforge")
        self.assertEqual(item["domain"], "pixelforge.com")
        self.assertEqual(item["fields"]["description"], "")
        self.assertIn("photo editing", item["fields"]["specialties"])
        self.assertEqual(item["industries"], ["Software Development"])

    def test_similar_field_parses_slugs(self):
        item = ingest.normalize_linkedin(ROWS[1])
        self.assertEqual(item["similar"][0]["slug"], "pixelforge")


class EnrichTests(unittest.TestCase):
    def company(self, row):
        item = ingest.normalize_linkedin(row)
        item["name_key"] = text.name_key(item["name"])
        return item

    def test_role_is_inferred_from_text_not_from_a_category_list(self):
        self.assertEqual(enrich.classify_role(self.company(ROWS[5]))[0], "job_board")
        self.assertEqual(enrich.classify_role(self.company(ROWS[6]))[0], "publisher")
        self.assertEqual(enrich.classify_role(self.company(ROWS[0]))[0], "vendor")
        self.assertEqual(enrich.classify_role(self.company(ROWS[10]))[0], "services")

    def test_quotes_must_be_verbatim(self):
        source = "We make photo editing software for teams."
        self.assertTrue(enrich.verify_quote("photo  editing SOFTWARE", [source]))
        self.assertFalse(enrich.verify_quote("software for editing photos", [source]))

    def test_local_market_scope_from_text(self):
        scope, markets = enrich.market_profile(self.company(ROWS[11]), [], [])
        self.assertEqual(scope, "local")
        self.assertIn("pune", markets)


class VectorTests(unittest.TestCase):
    def test_boilerplate_and_unique_terms_get_no_weight(self):
        df = {"solution": 90, "photo": 5, "acmeonly": 1}
        vectorizer = Vectorizer(df, 100, load()["index"])
        vector = vectorizer.vector({"solution": 3, "photo": 2, "acmeonly": 2})
        self.assertEqual(set(vector), {"photo"})

    def test_single_shared_word_is_discounted(self):
        one = support({"enterprise": 1.0}, {"enterprise": 1.0})
        three = support({"photo": 0.6, "edit": 0.6, "layer": 0.5}, {"photo": 0.6, "edit": 0.6, "layer": 0.5})
        self.assertLess(one, 0.6)
        self.assertGreater(three, 0.8)


class LineTests(unittest.TestCase):
    def test_effective_lines_discount_duplicates(self):
        from compete.search.verify import effective_lines

        rows = [{"line": "photo", "score": 0.5}, {"line": "photoshop", "score": 0.4}, {"line": "esign", "score": 0.3}]
        similarity = {("photo", "photoshop"): 0.9, ("photoshop", "photo"): 0.9}
        self.assertAlmostEqual(effective_lines(rows, similarity), 2.1, places=3)

    def test_embedding_text_drops_the_brand(self):
        from compete.integrations.semantic import offering_text

        body = offering_text("Adobe", {"name": "Adobe Photoshop", "description": "photo editing", "quote": "Adobe Photoshop"})
        self.assertNotIn("Adobe", body)
        self.assertIn("photo editing", body)

    def test_reference_folder_loader(self):
        import json
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "reference"
            folder.mkdir()  # the reference folder holds the files directly
            (folder / "companies.json").write_text(json.dumps([{"id": 1, "name": "Acme"}]))
            (folder / "verified_offerings.json").write_text(json.dumps([
                {"name": "Acme Cloud", "website": "https://cloud.acme.com", "corporate_parent": "Acme",
                 "disclosed_competitors": [{"name": "Rival", "source_url": "https://sec.example/10k"}],
                 "offerings": [{"name": "1.0.0-pilot/cloud_iaas", "title": "Cloud virtual servers", "industry": "Cloud",
                                "customer_type": "B2B", "quote": "virtual servers", "source_url": "https://cloud.acme.com/vm", "markets": []}]}]))
            store = Store(Path(tmp) / "s.sqlite")
            counts = ingest.load_reference(store, folder)
            self.assertEqual(counts, {"directory": 1, "offerings": 1})
            cloud = store.company(store.by_alias("acme cloud")[0])
            self.assertEqual(cloud["fields"]["parent"], "Acme")
            self.assertIn("cloud iaas", cloud["industries"])
            self.assertEqual(store.get("nominations", "acme cloud")[0]["names"], ["Rival"])
            store.close()


class MarketDefinitionTests(unittest.TestCase):
    def test_resellers_of_the_target_are_complements(self):
        from compete.search.verify import complement_offerings

        offers = [{"id": 1, "name": "NVIDIA GPU Server Hosting"}, {"id": 2, "name": "Percona Server for MongoDB", "quote": "drop-in MongoDB server"}]
        self.assertEqual(complement_offerings({"name": "NVIDIA"}, offers), {1})
        self.assertEqual(complement_offerings({"name": "MongoDB"}, offers), set())

    def test_buying_hardware_and_renting_compute_are_different_modes(self):
        from compete.search.verify import delivery_mode

        self.assertEqual(delivery_mode({"name": "Data center AI accelerator hardware"}), "physical")
        self.assertEqual(delivery_mode({"name": "Hosted GPU compute for AI"}), "hosted")
        self.assertEqual(delivery_mode({"name": "GPU instances"}), "hosted")
        self.assertIsNone(delivery_mode({"name": "Photo editing software"}))

    def test_as_object_normalises_model_shapes(self):
        from compete.integrations.providers import as_object

        self.assertEqual(as_object([{"name": "a"}], "names"), {"names": [{"name": "a"}]})
        self.assertEqual(as_object("text"), {})


class ProviderTests(unittest.TestCase):
    def test_budget_exhaustion_is_an_explicit_error(self):
        budget = Budget({"llm_calls": 1, "seconds": 100})
        budget.take("llm_calls")
        with self.assertRaises(BudgetExhausted):
            budget.take("llm_calls")

    def test_breaker_opens_after_repeated_failures(self):
        store = Store(":memory:")
        breaker = Breaker(store, failures=2, cooldown=60)
        breaker.record("p", False, "outage")
        self.assertFalse(breaker.open("p"))
        breaker.record("p", False, "outage")
        self.assertTrue(breaker.open("p"))


class ScoreRankTests(unittest.TestCase):
    def test_fit_learns_to_separate_labels(self):
        prior = load()["score"]
        rows = [({**{k: 0.1 for k in score.FEATURES}, "content": 0.9, "nominations": 0.7}, 1) for _ in range(20)]
        rows += [({**{k: 0.1 for k in score.FEATURES}, "content": 0.05}, 0) for _ in range(20)]
        model, accuracy = score.fit(rows, prior, epochs=100)
        self.assertEqual(accuracy, 1.0)

    def test_rank_orders_by_score_leads_last_one_per_group(self):
        rows = [
            {"id": "a", "name": "A", "status": "probable", "score": 99, "group_id": "g1"},
            {"id": "b", "name": "B", "status": "verified", "score": 50, "group_id": "g2"},
            {"id": "c", "name": "C", "status": "verified", "score": 40, "group_id": "g2"},
            {"id": "d", "name": "D", "status": "unverified", "score": 90, "group_id": "g3"},
        ]
        ranked = rank.rank(rows, [], 25)
        self.assertEqual([r["id"] for r in ranked], ["a", "b", "d"])

    def test_each_product_line_gets_its_best_rival(self):
        def row(i, score, lines):
            return {"id": i, "name": i, "status": "probable", "score": score, "content": {"lines": [{"line": l} for l in lines]}}
        rows = [row("a", 90, ["photo"]), row("b", 88, ["photo"]), row("c", 86, ["photo"]), row("d", 40, ["esign"])]
        order = [r["id"] for r in rank.rank(rows, ["photo", "esign"], 3)]
        self.assertIn("d", order)
        self.assertEqual(order[0], "a")


if __name__ == "__main__":
    unittest.main()
