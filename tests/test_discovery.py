"""Exercise both sources through the same evidence gate and durable cache."""

from contextlib import closing
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from urllib.error import HTTPError

import duckdb

from spine import discovery, io, providers
from spine.build import build
from spine.search import Search
from spine.search_cache import Cache


class DiscoveryFixture:
    def __init__(self, *, fail=False):
        self.fail = fail
        self.calls = []

    def enabled(self, route):
        return True

    def version(self, route):
        return "fixture:" + route

    def llm(self, request, timeout):
        self.calls.append("llm")
        if self.fail:
            raise HTTPError("https://api.example.com/", 401, "unauthorized", {}, None)
        return [
            lead("Aardvark", "llm"), lead("Consumer CRM", "llm"),
            {"name": "Made Up Co", "route": "llm", "source_url": None},
        ]

    def web(self, request, timeout):
        self.calls.append("web")
        if request.get("purpose") == "evidence":
            return []
        return [lead("Aardvark", "web")]


def lead(name, route):
    domain = name.replace(" ", "").lower() + ".com"
    return {"name": name, "website": f"https://{domain}/", "product_url": f"https://{domain}/products/crm",
            "route": route, "workflow": "sales-pipeline-crm",
            "source_url": f"https://{domain}/products/crm" if route == "web" else None}


def page(name, url, *, buyer="enterprise teams"):
    org = {"@type": "Organization", "@id": "owner", "name": name, "url": url}
    data = [org, {"@type": "SoftwareApplication", "name": name + " CRM",
                  "description": f"We provide tools to manage sales pipelines for {buyer}.",
                  "provider": {"@id": "owner"}}]
    return {"url": url, "observed_on": "2026-12-02",
            "html": '<script type="application/ld+json">' + json.dumps(data) + '</script>'}


class SearchTest(TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        raw = self.root / "raw.ndjson"
        assets = self.root / "pages.ndjson"
        io.jsonl(raw, [
            {"company_id": number, "id": name.lower(), "name": name, "website": f"https://{name.lower()}.com/",
             "about": "CRM for enterprise teams to manage sales pipelines.",
             "similar": [{"name": "RawLead", "url": "https://www.linkedin.com/company/rawlead/"}] if name == "Target" else []}
            for number, name in [(1, "Target"), (2, "Zeta"), (3, "RawLead")]
        ])
        snapshots = []
        for name in ("Target", "Zeta"):
            item = page(name, f"https://{name.lower()}.com/")
            node = json.loads(item["html"].split(">", 1)[1].split("</script>")[0])
            node[0]["sameAs"] = "https://www.linkedin.com/company/" + name.lower()
            item["html"] = '<script type="application/ld+json">' + json.dumps(node) + '</script>'
            snapshots.append(item)
        io.jsonl(assets, snapshots)
        build(self.root / "data", {"raw": [raw], "pages": [assets]}, as_of="2026-12-02")
        self.connection = duckdb.connect(str(self.root / "data/current/spine.duckdb"), read_only=True)
        self.addCleanup(self.connection.close)

    def test_external_lead_wins_without_origin_preference_and_cache_reuses_negative_verdict(self):
        fixture = DiscoveryFixture()

        def capture(domain, url, *, timeout):
            if domain.startswith("aardvark"):
                return page("Aardvark", url)
            if domain.startswith("consumercrm"):
                return page("Consumer CRM", url, buyer="consumers")
            raise OSError("unavailable")

        with closing(Cache(self.root / "search.db")) as cache:
            result = Search(self.connection, cache, fixture, fetch=capture).run("Target")
            self.assertEqual([row["name"] for row in result["results"]], ["Aardvark", "Zeta"])
            self.assertIn("RawLead", {row["name"] for row in result["candidate_pool"]})
            self.assertIn("Made Up Co", {row["name"] for row in result["unresolved_leads"]})
            self.assertEqual(next(row for row in result["verdicts"] if row["name"] == "Consumer CRM")["status"], "rejected")
            self.assertTrue(fixture.calls)
            next_run = Search(self.connection, cache, fixture, fetch=capture).run("Target")
            self.assertEqual(next_run["discovery"]["calls"], {})
            self.assertGreaterEqual(next_run["discovery"]["cache_hits"]["verdict"], 4)
            self.assertEqual(result["results"], next_run["results"])

    def test_provider_failure_falls_back_to_web(self):
        fixture = DiscoveryFixture(fail=True)
        with closing(Cache(self.root / "search.db")) as cache:
            result = Search(self.connection, cache, fixture, fetch=lambda domain, url, timeout: page("Aardvark", url)).run("Target")
        self.assertEqual(result["results"][0]["id"], "external:aardvark.com")
        self.assertIn("llm: HTTP 401", result["discovery"]["errors"])
        self.assertIn("web", fixture.calls)

    def test_targeted_recovery_finds_a_product_missing_from_the_homepage(self):
        class RecoveryFixture(DiscoveryFixture):
            def llm(self, request, timeout):
                self.calls.append("llm")
                return [{"name": "RawLead", "route": "llm", "website": "https://rawlead.com/",
                         "workflow": "sales-pipeline-crm"}]

            def web(self, request, timeout):
                self.calls.append("web")
                if request.get("purpose") == "evidence" and "site:rawlead.com" in request["query"]:
                    return [{"product_url": "https://rawlead.com/products/crm"}]
                return []

        def capture(domain, url, *, timeout):
            if url.endswith("/products/crm"):
                return page("RawLead", url)
            # A public homepage can establish publisher identity while leaving product evidence empty.
            first = page("RawLead", url)
            first["html"] = first["html"].replace("manage sales pipelines", "improve efficiency")
            return first

        with closing(Cache(self.root / "recovery.db")) as cache:
            search = Search(self.connection, cache, RecoveryFixture(), fetch=capture)
            self.assertEqual([row["name"] for row in search.run("Target")["results"]], ["RawLead", "Zeta"])
            offline = Search(self.connection, cache, RecoveryFixture(), fetch=capture, offline=True)
            result = offline.run("Target")
            self.assertEqual([row["name"] for row in result["results"]], ["RawLead", "Zeta"])
            self.assertEqual(result["discovery"]["calls"], {})

    def test_no_live_calls_for_offline_lead_pool(self):
        fixture = DiscoveryFixture()
        with closing(Cache(self.root / "search.db")) as cache:
            result = Search(self.connection, cache, fixture, offline=True).run("Target", pool_only=True)
        self.assertEqual({row["name"] for row in result["candidate_pool"]}, {"RawLead", "Zeta"})
        raw_lead = next(row for row in result["candidate_pool"] if row["name"] == "RawLead")
        self.assertIn("similar", {channel["route"] for channel in raw_lead["channels"]})
        self.assertFalse(fixture.calls)
        self.assertIn("few_plausible_after_screening", result["detector"]["reasons"])

    def test_many_noisy_candidates_trigger_discovery_but_smaller_corroborated_pool_does_not(self):
        with closing(Cache(self.root / "search.db")) as cache:
            search = Search(self.connection, cache, DiscoveryFixture(), offline=True)
        target, competitor = (search.local[f"linkedin:{number}"] for number in (1, 2))
        test_settings = {"min_plausible": 4, "min_corroborated": 2, "min_offering_alternatives": 2}
        for size, claims in [(62, []), (6, competitor["claims"])]:
            cards = {target["company_id"]: target}
            candidates = []
            for index in range(size):
                key = f"test:{index}"
                cards[key] = {**competitor, "company_id": key, "claims": claims}
                candidates.append({"company_id": key, "channels": [
                    {"route": "workflow", "source_url": None},
                    {"route": "web", "source_url": "https://documents.com/analysis"},
                ]})
            index = discovery.Inventory(cards, search.rules)
            outcome = discovery.thin_pool(target, None, candidates, index, test_settings)
            self.assertEqual(bool(outcome["reasons"]), size == 62)


class ProviderTest(TestCase):
    def test_gemini_key_uses_google_endpoint_and_header(self):
        result = {"candidates": [{"content": {"parts": [
            {"thought": True, "text": "ignore"},
            {"text": '{"companies":[{"name":"Example Co"}]}'},
        ]}}]}
        instance = providers.Providers({"GEMINI_API_KEY": "fixture-google", "AI_GATEWAY_API_KEY": "fixture-vercel",
                                        "AI_GATEWAY_MODEL": "vendor/model"})
        self.assertTrue(instance.enabled("llm"))
        self.assertEqual(instance.version("llm"), "gemini:gemini-3.1-flash-lite")
        with patch.object(providers, "_post", return_value=result) as post:
            self.assertEqual(instance.llm({"target": "Example"}, 8)[0]["name"], "Example Co")
        url, payload, timeout = post.call_args.args
        self.assertEqual(url, "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.1-flash-lite:generateContent")
        self.assertEqual(post.call_args.kwargs, {"gemini_key": "fixture-google"})
        self.assertEqual(payload["generationConfig"]["responseMimeType"], "application/json")
