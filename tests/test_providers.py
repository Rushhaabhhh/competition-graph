"""Regression coverage for provider expansion and retries."""

from contextlib import closing
from unittest import TestCase
from unittest.mock import patch
from urllib.error import HTTPError

import src.storage.db as db
import src.app.pipeline as pipeline
import src.discovery.providers as providers
import src.profiling.seed as seed


class ProviderExpansionTests(TestCase):
    def test_gateway_proposals_alone_do_not_become_ranked_evidence(self):
        with closing(db.connect(":memory:")) as con:
            db.load_directory(con)
            old_params = {"op": "discover", "sector": "Technology", "web": True}
            db.cache_put(con, "discover", "Stripe", old_params, ["Intuit", "Shopify"])

            def reply(prompt, _params):
                if "List up to" in prompt:
                    return {"candidates": [{"name": "Fixture Payments"}]}, "mock"
                return {**seed.SEED["stripe"], "name": "Fixture Payments"}, "mock"

            with (
                patch.object(providers, "llm_available", return_value=True),
                patch.object(providers, "websearch_available", return_value=False),
                patch.object(providers, "_llm_json", side_effect=reply) as gateway,
            ):
                first = pipeline.results(con, pipeline.run(con, "Stripe"))
                self.assertEqual(gateway.call_count, 3)
                second = pipeline.results(con, pipeline.run(con, "Stripe"))
                self.assertEqual(gateway.call_count, 3)
            self.assertNotIn("Fixture Payments", [row["name"] for row in first["business"]])
            self.assertEqual(first["business"], second["business"])
            self.assertIn("AI Gateway configured", first["blocker"])

    def test_failed_expansion_is_retried_and_reported(self):
        with closing(db.connect(":memory:")) as con:
            db.load_directory(con)
            with (
                patch.object(providers, "llm_available", return_value=True),
                patch.object(providers, "websearch_available", return_value=False),
                patch.object(providers, "_llm_json", side_effect=TimeoutError) as gateway,
            ):
                first = pipeline.results(con, pipeline.run(con, "Stripe"))
                pipeline.run(con, "Stripe")
            self.assertEqual(gateway.call_count, 6)
            self.assertIn("AI Gateway discovery failed (TimeoutError).", first["blocker"])
            self.assertIn("Business competitors: 2 of 25 qualified.", first["blocker"])
            self.assertEqual(first["status"], "incomplete")

    def test_gateway_model_lookup_rejection_disables_calls_for_process(self):
        error = HTTPError(providers.GATEWAY, 403, "denied", None, None)
        with patch.object(providers, "_LLM_DEAD", None), patch.object(providers, "_pick_model", side_effect=error):
            with self.assertRaises(HTTPError):
                providers._llm_json("test", {})
            self.assertIn("HTTP 403", providers.provider_status())


class OfficialEvidenceTests(TestCase):
    def test_comparison_article_cannot_turn_an_llm_name_into_a_company_profile(self):
        with closing(db.connect(":memory:")) as con:
            hits = [{
                "title": "Fixture Payments alternatives",
                "url": "https://g2.com/products/fixturepayments",
                "description": "payment processing payment processing", "markdown": "enterprise",
            }]
            with (
                patch.object(providers, "websearch_available", return_value=True),
                patch.object(providers, "web_search", return_value=hits),
            ):
                self.assertTrue(providers.enrich_company(con, "Fixture Payments")["unavailable"])

    def test_first_party_company_evidence_is_cached_with_its_url(self):
        with closing(db.connect(":memory:")) as con:
            hits = [{
                "title": "Fixture Payments | Payment Processing",
                "url": "https://fixturepayments.example/solutions",
                "description": "Payment processing for enterprise merchants",
                "markdown": "Our payment processing helps enterprise merchants accept money.",
            }]
            with (
                patch.object(providers, "websearch_available", return_value=True),
                patch.object(providers, "web_search", return_value=hits) as search,
            ):
                current = providers.enrich_company(con, "Fixture Payments")
                self.assertEqual(current, providers.enrich_company(con, "Fixture Payments"))
                self.assertEqual(search.call_count, 1)
            self.assertIn("payments", {item["name"] for item in current["offerings"]})
            self.assertEqual(current["evidence"]["official_urls"], [hits[0]["url"]])


class SearchLatencyTests(TestCase):
    def test_time_budget_shortens_outbound_timeout(self):
        with (
            patch.object(providers.time, "monotonic", side_effect=[100, 102, 102, 106]),
            patch.object(providers.urllib.request, "urlopen") as open_url,
            providers.request_budget(8, seconds=5),
        ):
            providers._open("https://example.test", timeout=10)
            open_url.assert_called_once_with("https://example.test", timeout=3)
            with self.assertRaises(providers.ProviderBudgetExhausted):
                providers._open("https://example.test", timeout=10)

    def test_firecrawl_rate_limit_uses_cooldown_and_keeps_cache_reads(self):
        error = HTTPError(providers.FIRECRAWL, 429, "limited", {"Retry-After": "90"}, None)
        with (
            closing(db.connect(":memory:")) as con,
            patch.object(providers, "_web_retry_at", 0),
            patch.object(providers, "_web_error", None),
            patch.object(providers, "_search_key", return_value="fixture"),
            patch.object(providers, "_open", side_effect=error) as open_url,
        ):
            cached = [{"title": "Fixture", "url": "https://fixture.example"}]
            db.cache_put(con, "websearch", "cached", {"limit": 5, "scrape": False}, cached)
            with self.assertRaises(HTTPError):
                providers.web_search(con, "first")
            with self.assertRaises(providers.WebSearchPaused):
                providers.web_search(con, "second")
            self.assertEqual(providers.web_search(con, "cached"), cached)
            self.assertIn("temporarily paused (HTTP 429)", providers.provider_status())
            self.assertEqual(open_url.call_count, 1)

    def test_search_extracts_identifiable_names_and_drops_snippet_fragments(self):
        hits = [
            {"title": "Official Job Notification", "url": "https://news.example",
             "description": "News Today. Official Job Notification."},
            {"title": "Fixture competitors: Acme Networks, Frost Fiber and Pine Telecom",
             "url": "https://comparisons.example"},
            {"title": "Lumen | Business Internet", "url": "https://www.lumen.com/products"},
        ]
        with patch.object(providers, "web_search", return_value=hits):
            names = providers._websearch_discover(None, "Fixture")
        self.assertEqual(names, ["Lumen", "Acme Networks", "Frost Fiber", "Pine Telecom"])

    def test_missing_input_skills_skip_talent_candidates_and_publish_local_results(self):
        with closing(db.connect(":memory:")) as con:
            db.load_directory(con)
            import src.profiling.catalog as catalog
            from src.storage.paths import ROOT

            catalog.import_reviewed(con, ROOT / "config/reviewed_company_profiles.json")

            def discover(_con, _profile, **kwargs):
                provisional = pipeline.results(con, "fixture")
                self.assertEqual(provisional["status"], "running")
                self.assertEqual(len(provisional["business"]), 3)
                self.assertEqual(kwargs["track"], "business")
                return []

            with (
                patch.object(providers, "llm_available", return_value=True),
                patch.object(providers, "websearch_available", return_value=False),
                patch.object(providers, "discover_candidates", side_effect=discover) as find,
                patch.object(providers, "enrich_company", wraps=providers.enrich_company) as enrich,
            ):
                result = pipeline.results(con, pipeline.run(con, "BSNL", "fixture"))
            self.assertEqual({row["name"] for row in result["business"]},
                             {"Bharti Airtel", "Reliance Jio", "Vodafone Idea"})
            self.assertFalse(result["talent"])
            self.assertEqual(find.call_count, 3)
            self.assertEqual(enrich.call_count, 1)
            self.assertTrue(enrich.call_args.kwargs["prefer_talent"])
