"""Regression coverage for provider expansion and retries."""

from contextlib import closing
from unittest import TestCase
from unittest.mock import patch
from urllib.error import HTTPError

from peerfinder import db, pipeline, providers, seed


class ProviderExpansionTests(TestCase):
    def test_gateway_alone_expands_a_seed_only_stripe_result(self):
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
            self.assertIn("Fixture Payments", [row["name"] for row in first["business"]])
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
            self.assertEqual(gateway.call_count, 4)
            self.assertIn("AI Gateway discovery failed (TimeoutError).", first["blocker"])
            self.assertIn("Business competitors: 2 of 25 qualified.", first["blocker"])
            self.assertEqual(first["status"], "incomplete")

    def test_gateway_model_lookup_rejection_disables_calls_for_process(self):
        error = HTTPError(providers.GATEWAY, 403, "denied", None, None)
        with patch.object(providers, "_LLM_DEAD", None), patch.object(providers, "_pick_model", side_effect=error):
            with self.assertRaises(HTTPError):
                providers._llm_json("test", {})
            self.assertIn("HTTP 403", providers.provider_status())
