from contextlib import closing
from unittest import TestCase
from unittest.mock import patch

from src.app import pipeline
from src.discovery import providers
from src.profiling import verified_offerings
from src.storage import db


class BusinessVerifierTest(TestCase):
    def test_adobe_keeps_product_substitutes_and_rejects_unverified_leads(self):
        with closing(db.connect(":memory:")) as con:
            db.load_directory(con)
            verified_offerings.load(con)
            job_board = {
                "name": "Design Jobs Board", "website": "https://designjobsboard.example",
                "provider": "websearch", "customer_type": "B2B",
                "offerings": [{"name": "brand-template-design", "role": "core", "weight": 1}],
                "evidence": {"official_urls": ["https://designjobsboard.example/jobs"]},
            }
            with (patch.object(providers, "llm_available", return_value=True),
                  patch.object(providers, "websearch_available", return_value=False),
                  patch.object(providers, "discover_candidates", return_value=[job_board["name"]]),
                  patch.object(providers, "enrich_company", return_value=job_board)):
                result = pipeline.results(con, pipeline.run(con, "Adobe"))
            peers = {row["name"]: row for row in result["business"]}
            self.assertEqual(set(peers), {"Canva", "Figma", "Marq", "Visme"})
            self.assertIn("figma.com/buzz/", peers["Figma"]["features"]["verified_offerings"][0]["candidate_source_url"])
            self.assertIsNone(db.get_company(con, job_board["name"]))
            self.assertIn("4 of 25 qualified", result["blocker"])

    def test_company_site_and_keywords_alone_are_not_offering_evidence(self):
        hits = [
            {"url": "https://sample.example/careers", "title": "Brand Templates Developer",
             "description": "Brand templates engineer for teams."},
            {"url": "https://sample.example/products", "title": "CRM Payment Processing Integration",
             "description": "Payment processing for merchants."},
            {"url": "https://sample.example/products", "title": "A modern product for teams",
             "description": "Something for teams.", "markdown": "brand templates " * 50},
        ]
        with patch.object(providers, "web_search", return_value=hits):
            self.assertIsNone(providers._websearch_enrich(None, "Sample", "https://sample.example"))
