"""Regression coverage for provider expansion and retries."""

import json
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
            self.assertIn("Business competitors: no qualified product evidence", first["blocker"])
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

            # The latency test uses fixed product claims rather than the growing catalog.
            for name in ("BSNL", "Bharti Airtel", "Reliance Jio", "Vodafone Idea"):
                company_id = db.get_company(con, name)["id"]
                profile = BusinessShortlistTests.profile(name)
                con.execute("INSERT INTO catalog_profiles VALUES(?,?)", (company_id, json.dumps(profile)))
            con.commit()

            def discover(_con, _profile, **kwargs):
                provisional = pipeline.results(con, "fixture")
                self.assertEqual(provisional["status"], "running")
                self.assertEqual(len(provisional["business"]), 3)
                self.assertNotIn("additional", provisional)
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


class BusinessShortlistTests(TestCase):
    @staticmethod
    def profile(name):
        site = "https://" + name.lower().replace(" ", "") + ".example"
        return {
            "name": name, "website": site, "provider": "websearch",
            "industry": "Fixture industry", "customer_type": "B2B",
            "portfolio_review": {"business_lines": ["fixture-core"], "source_url": site + "/products"},
            "offerings": [
                {"name": "fixture-adjacent", "title": "Adjacent products", "weight": 0.2, "role": "adjacent"},
                {"name": "fixture-core", "title": "Specific product", "weight": 1, "role": "core",
                 "customer_type": "B2B", "markets": ["IN"], "industry": "Fixture industry",
                 "source_kind": "reviewed_public", "source_url": site + "/products",
                 "quote": "Specific product for businesses", "product_name": f"{name} Product",
                 "product_owner": name, "offering_role": "primary"},
            ],
            "evidence": {"official_urls": [site + "/products"]},
        }

    def test_expands_a_full_top_25_then_reuses_verified_bucket_for_another_input(self):
        with closing(db.connect(":memory:")) as con:
            originals = ["Fixture Query", "Fixture Neighbor"] + [f"Stored Peer {i}" for i in range(26)]
            for number, name in enumerate(originals, 1):
                profile = self.profile(name)
                company_id = con.execute(
                    "INSERT INTO companies(sno,name,canonical_id,website) VALUES(?,?,?,?)",
                    (number, name, db.canonical(name), profile["website"]),
                ).lastrowid
                con.execute("INSERT INTO catalog_profiles VALUES(?,?)", (company_id, json.dumps(profile)))
                talent = {"skills": ["fixture skill"], "hiring_evidence": "observed"}
                con.execute(
                    "INSERT INTO observed_talent VALUES(?,?,?)", (company_id, "2026-11-25", json.dumps(talent)),
                )
            gateway_names = [{"name": f"Gateway Peer {i}"} for i in range(75)]
            web_names = [f"Web Peer {i}" for i in range(20)]
            by_name = {name: self.profile(name) for name in [*web_names, *(item["name"] for item in gateway_names)]}
            by_name["Web Peer 0"] = {"name": "Web Peer 0", "unavailable": True}
            with (
                patch.object(providers, "llm_available", return_value=True),
                patch.object(providers, "websearch_available", return_value=True),
                patch.object(providers, "_llm_json", return_value=({"candidates": gateway_names}, "mock")) as llm,
                patch.object(providers, "_websearch_discover", return_value=web_names) as web,
                patch.object(providers, "enrich_company", side_effect=lambda _con, name, **_: by_name[name]),
            ):
                first = pipeline.results(con, pipeline.run(con, "Fixture Query"))
                self.assertEqual(first["business_pool"], {
                    "proposed_count": 75, "shortlist_count": 75, "target": 75,
                })
                self.assertEqual(len(first["business"]), 25)
                self.assertEqual(len(first["talent"]), 25)
                self.assertEqual([row["rank"] for row in first["additional"]["business"]], list(range(26, 76)))
                self.assertEqual([row["rank"] for row in first["additional"]["talent"]], [26, 27])
                stored = con.execute(
                    "SELECT COUNT(*), COUNT(candidate_id) FROM results WHERE run_id=? AND track='business'",
                    (first["run_id"],),
                ).fetchone()
                self.assertEqual(tuple(stored), (75, 75))
                self.assertIn("base_score", first["business"][0]["features"])
                self.assertEqual(first["business"][0]["features"]["core_offering_coverage"], 1)
                cached_count = con.execute(
                    """SELECT count(*) FROM peer_signals s JOIN companies c ON c.id=s.company_id
                       WHERE s.track='business' AND s.signal='fixture-core'
                         AND (c.name LIKE 'Gateway Peer %' OR c.name LIKE 'Web Peer %')"""
                ).fetchone()[0]
                self.assertEqual(cached_count, 49)
                second = pipeline.results(con, pipeline.run(con, "Fixture Neighbor"))
                self.assertEqual(second["business_pool"]["shortlist_count"], 75)
                self.assertEqual(second["business_pool"]["proposed_count"], 0)
                llm.assert_called_once()
                web.assert_called_once()

    def test_business_discovery_prioritizes_the_higher_weight_specific_offering(self):
        profile = self.profile("Fixture Query")
        self.assertIn("List up to 75", providers._discover_prompt(profile, "business", 0))
        with patch.object(providers, "web_search", return_value=[]) as web:
            providers._websearch_discover(None, profile["name"], profile=profile)
        first_query = web.call_args_list[0].args[1]
        self.assertIn("Specific product", first_query)
        self.assertNotIn("Adjacent products", first_query)
