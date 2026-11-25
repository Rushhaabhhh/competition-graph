"""Verify company details are bound to the directory and used without providers."""

import json
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import src.profiling.catalog as catalog
import src.profiling.company_details as company_details
import src.storage.db as db
import src.discovery.providers as providers
import src.ranking.rank as rank
from src.storage.paths import COMPANY_DETAILS


class CompanyDetailsTests(TestCase):
    def test_local_profile_uses_imported_company_details(self):
        if not COMPANY_DETAILS.is_file():
            self.skipTest("Local company details snapshot is absent")
        with closing(db.connect(":memory:")) as con:
            self.assertEqual(db.load_directory(con), 500)
            self.assertEqual(company_details.load_details(con), 500)
            before = con.total_changes
            self.assertEqual(company_details.load_details(con), 500)
            self.assertEqual(con.total_changes, before)

            with (
                patch.object(providers, "_llm_json") as gateway,
                patch.object(providers, "_websearch_enrich") as web,
            ):
                profile, _ = rank.build_pool(con, "Tata Consultancy Services")
            gateway.assert_not_called()
            web.assert_not_called()
            self.assertEqual(profile["company_details"]["id"], 26)
            self.assertEqual(profile["website"], "https://www.tcs.com/")
            self.assertIn("IT Services and IT Consulting", profile["company_details"]["industries"])
            self.assertIn("consulting", rank._doc(profile, business=True))
            self.assertIn("Industry IT Services and IT Consulting", providers._discover_prompt(profile, "business", 0))

            co = db.get_company(con, "Snowflake")
            record = next(p for p in catalog.local_pool(con, "Snowflake") if p["name"] == "Snowflake")
            self.assertNotIn("company_details", record)
            self.assertIsNone(company_details.enrichment_website(con, co))

    def test_mismatched_names_fail_before_any_import(self):
        with TemporaryDirectory() as folder, closing(db.connect(":memory:")) as con:
            snapshot = Path(folder) / "details.json"
            snapshot.write_text(json.dumps([{"id": 1, "name": "Unrelated Company"}]), encoding="utf-8")
            db.load_directory(con)
            with self.assertRaisesRegex(ValueError, "mismatched"):
                company_details.load_details(con, snapshot)
            self.assertEqual(con.execute("SELECT COUNT(*) FROM company_details").fetchone()[0], 0)

    def test_catalog_profile_keeps_reviewed_identity_and_offering(self):
        reviewed = {
            "website": "https://reviewed.example/",
            "industry": "IT services",
            "offerings": [{"name": "example", "weight": 1.0}],
        }
        wrong = {"website": "https://wrong.example/", "description": "Unrelated company"}
        self.assertIs(company_details.merge_profile(reviewed, wrong), reviewed)
        correct = {"website": "https://www.reviewed.example/", "description": "Application maintenance"}
        merged = company_details.merge_profile(reviewed, correct)
        self.assertEqual(merged["description"], "Application maintenance")
        self.assertEqual(merged["offerings"], reviewed["offerings"])
