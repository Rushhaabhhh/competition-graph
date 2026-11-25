"""Test shared profiles and observed posting evidence without providers."""

import json
from contextlib import closing
from unittest import TestCase

import src.profiling.catalog as catalog
import src.storage.db as db
import src.hiring.jobs as jobs
import src.discovery.inventory as inventory


class CoverageTests(TestCase):
    def test_observed_postings_deduplicate_and_override_curated_skills(self):
        with closing(db.connect(":memory:")) as con:
            db.load_directory(con)
            company_id = db.get_company(con, "Salesforce")["id"]
            raw = {"jobs": [
                {"id": 1, "requisition_id": "req-1", "title": "Senior Backend Engineer",
                 "content": "Python, SQL and Java experience."},
                {"id": 2, "requisition_id": "req-1", "title": "Senior Backend Engineer",
                 "content": "Python and SQL."},
                {"id": 3, "title": "Staff SRE", "content": "K8s and Terraform."},
            ]}
            record = jobs.save_snapshot(con, company_id, raw, "https://example.com/jobs", "custom", "2026-11-25")
            profile = next(p for p in catalog.local_pool(con, "Salesforce") if p["name"] == "Salesforce")
            self.assertEqual(record["posting_count"], 2)
            self.assertEqual(record["roles"], {"backend": 0.5, "sre": 0.5})
            self.assertEqual(record["skill_counts"]["python"], 1)
            self.assertEqual(record["role_seniority"], {"backend/senior": 1, "sre/staff": 1})
            self.assertEqual(profile["hiring_evidence"], "observed")
            self.assertIn("kubernetes", profile["skills"])
            self.assertTrue(profile["offerings"])

    def test_external_catalog_scope_and_original_picker_are_separate(self):
        with closing(db.connect(":memory:")) as con:
            db.load_directory(con)
            input_id = db.get_company(con, "Salesforce")["sno"]
            with con:
                candidate_id = con.execute(
                    "INSERT INTO companies(name,canonical_id) VALUES('Fixture Outside','name:fixtureoutside')"
                ).lastrowid
                profile = {
                    "name": "Fixture Outside", "market": "US", "customer_type": "B2B",
                    "offerings": [{"name": "payments", "weight": 1, "role": "core"}],
                    "input_scope": [input_id],
                }
                con.execute("INSERT INTO catalog_profiles VALUES(?,?)", (candidate_id, json.dumps(profile)))
            self.assertIn("Fixture Outside", {p["name"] for p in catalog.local_pool(con, "Salesforce")})
            self.assertNotIn("Fixture Outside", {p["name"] for p in catalog.local_pool(con, "Adobe")})
            self.assertEqual(db.search_companies(con, "Fixture Outside"), [])
            profile["provider"] = "profile_catalog"
            with con:
                inventory.index_profile(con, candidate_id, "business", profile)
            self.assertIn("Fixture Outside", {p["name"] for p in catalog.local_pool(con, "Stripe")})
            self.assertNotIn("Fixture Outside", {p["name"] for p in catalog.local_pool(con, "Adobe")})
