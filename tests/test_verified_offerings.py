import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from src.profiling import catalog, verified_offerings
from src.ranking import rank
from src.storage import db


class VerifiedOfferingsTest(TestCase):
    def test_uses_product_buyer_and_rejects_disjoint_product_markets(self):
        def profile(name, company_type, market):
            site = f"https://{name.lower().replace(' ', '-')}.example"
            return {"name": name, "website": site, "provider": "offline", "customer_type": company_type,
                    "offerings": [{"name": "checking", "weight": 1.0,
                                   "customer_type": "B2C", "markets": [market], "industry": "Banking",
                                   "title": "Checking account", "quote": "Personal checking account",
                                   "source_kind": "reviewed_public", "product_name": "Checking account",
                                   "product_owner": name, "offering_role": "primary", "source_url": site + "/checking"}]}
        results = rank.rank_business(profile("Input", "B2B", "US"), [
            profile("Same market", "B2C", "US"), profile("Other market", "B2B", "GB"),
        ])
        by_name = {result["name"]: result for result in results}
        self.assertTrue(by_name["Same market"]["qualifies"])
        self.assertEqual(by_name["Same market"]["features"]["market_overlap"], 1)
        self.assertNotIn("Other market", by_name)

    def test_import_preserves_eligibility_and_prefers_current_identity(self):
        con = db.connect(":memory:")
        self.addCleanup(con.close)
        db.load_directory(con)
        offer = {"name": "fixture-offering", "title": "Fixture", "industry": "Business",
                 "customer_type": "B2B", "quote": "Product feature", "source_url": "https://example.com/fixture"}
        with TemporaryDirectory() as directory:
            file = Path(directory) / "verified.json"
            item = {"name": "Example Provider", "directory_id": None,
                    "website": "https://example.com", "offerings": [offer]}
            file.write_text(json.dumps([item]))
            self.assertEqual(verified_offerings.load(con, file), 1)
            self.assertEqual(verified_offerings.load(con, file), 1)
            company = db.get_company(con, "Example Provider")
            self.assertIsNone(company["sno"])
            profile = next(row for row in catalog.local_pool(con, "Example Provider")
                           if row["name"] == "Example Provider")
            self.assertEqual(profile["offerings"][0]["source_url"], offer["source_url"])

            offer["source_url"] = "https://unrelated.example.org/fixture"
            file.write_text(json.dumps([item]))
            with self.assertRaises(ValueError):
                verified_offerings.load(con, file)
