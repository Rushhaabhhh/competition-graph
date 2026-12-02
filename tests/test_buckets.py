import sqlite3
import unittest
from types import SimpleNamespace

from direct_search import buckets


class BucketTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        buckets.initialize(self.db)
        self.origin = {
            "company_id": "tcs",
            "name": "TCS",
            "industries": ["IT Services and IT Consulting"],
            "claims": [],
            "context": "",
            "domain": "tcs.com",
            "group_id": None,
        }
        self.target = {
            **self.origin,
            "company_id": "peer",
            "name": "Peer",
            "domain": "peer.com",
        }
        self.vendor = {
            **self.origin,
            "company_id": "vendor",
            "name": "Vendor",
            "domain": "vendor.com",
        }

    def test_reuse_remains_provisional_and_rejected_candidate_is_removed(self):
        report = {
            "results": [
                {
                    "id": "vendor",
                    "name": "Vendor",
                    "status": "verified",
                    "matches": [{"workflow": "example"}],
                    "sources": [
                        {"url": "https://vendor.com/", "quote": "Example service"}
                    ],
                }
            ]
        }
        buckets.share(self.db, self.origin, report, 60)
        inventory = SimpleNamespace(
            cards={"tcs": self.origin, "peer": self.target, "vendor": self.vendor}
        )
        rows = buckets.candidates(
            self.db, self.target, inventory, lambda _: "unverified"
        )
        self.assertEqual(rows[0]["status"], "doubtful")
        self.assertEqual(rows[0]["matches"], [])
        self.assertEqual(rows[0]["borrowed_from"], ["tcs"])
        self.assertEqual(
            buckets.candidates(self.db, self.target, inventory, lambda _: "rejected"),
            [],
        )

    def test_prepared_result_requires_current_policy_and_target(self):
        report = {"results": [{"id": str(i)} for i in range(25)], "calls": {"web": 3}}
        buckets.save_prepared(self.db, self.target, "current", report, 60)
        warm = buckets.prepared(self.db, self.target, "current")
        self.assertTrue(warm["prepared"])
        self.assertEqual(warm["calls"], {})
        self.assertIsNone(buckets.prepared(self.db, self.target, "changed"))
        self.assertIsNone(
            buckets.prepared(self.db, {**self.target, "context": "new"}, "current")
        )

    def test_short_prepared_result_serves_offline_and_can_retry_online(self):
        report = {
            "results": [{"id": "vendor"}],
            "calls": {},
            "evidence_ranked_count": 0,
        }
        buckets.save_prepared(self.db, self.target, "current", report, 60)
        self.assertTrue(buckets.prepared(self.db, self.target, "current")["prepared"])
        self.assertIsNone(
            buckets.prepared(self.db, self.target, "current", online=True)
        )

    def test_banking_bucket_and_no_recursive_propagation(self):
        bank = {**self.target, "name": "HDFC Bank", "industries": ["Banking"]}
        self.assertIn("offering:banking", buckets.keys(bank))
        report = {
            "results": [
                {
                    "id": "vendor",
                    "name": "Vendor",
                    "status": "doubtful",
                    "borrowed_from": ["another-input"],
                    "sources": [{"url": "https://vendor.com/"}],
                }
            ]
        }
        buckets.share(self.db, self.origin, report, 60)
        self.assertEqual(
            self.db.execute("SELECT COUNT(*) FROM evaluated_bucket").fetchone()[0], 0
        )

    def test_broad_financial_industry_cannot_transfer_billing_to_bank(self):
        origin = {
            **self.origin,
            "industries": ["Financial Services"],
            "context": "Recurring subscription billing monetization software",
        }
        bank = {
            **self.target,
            "industries": ["Financial Services"],
            "context": "Investment banking wealth management financial services",
        }
        buckets.share(
            self.db,
            origin,
            {
                "results": [
                    {
                        "id": "vendor",
                        "name": "Vendor",
                        "status": "doubtful",
                        "sources": [{"url": "https://vendor.com/"}],
                    }
                ]
            },
            60,
        )
        inventory = SimpleNamespace(
            cards={"tcs": origin, "peer": bank, "vendor": self.vendor}
        )
        self.assertEqual(
            buckets.candidates(self.db, bank, inventory, lambda _: "unverified"), []
        )

    def test_workforce_and_customer_mentions_do_not_create_offering_buckets(self):
        insurer = {
            **self.target,
            "name": "An Insurer",
            "industries": ["Insurance"],
            "context": "We manage our workforce using human capital management, cloud infrastructure and IT services.",
        }
        actual = buckets.keys(insurer)
        self.assertEqual(actual, ["industry:insurance", "offering:insurance"])

    def test_reuse_category_requires_a_supported_product_pair(self):
        claim = {"workflow": "operational-document-database", "status": "evidence"}
        origin = {**self.origin, "claims": [claim]}
        target = {
            **self.target,
            "claims": [
                {"workflow": "self-managed-document-databases", "status": "evidence"}
            ],
        }
        row = {
            "id": "vendor",
            "name": "Vendor",
            "status": "doubtful",
            "sources": [{"url": "https://vendor.com"}],
            "product_matches": [
                {
                    "target_category_id": "data/document-database",
                    "category_gate": {"passed": True},
                }
            ],
        }
        buckets.share(self.db, origin, {"results": [row]}, 60)
        inventory = SimpleNamespace(
            cards={"tcs": origin, "peer": target, "vendor": self.vendor}
        )
        rows = buckets.candidates(self.db, target, inventory, lambda _: "unverified")
        self.assertEqual([r["id"] for r in rows], ["vendor"])
        row["product_matches"][0]["category_gate"]["passed"] = False
        buckets.share(self.db, origin, {"results": [row]}, 60)
        self.assertNotIn(
            "category:data/document-database",
            [r[0] for r in self.db.execute("select bucket from evaluated_bucket")],
        )

    def test_reserve_reuses_only_shared_market_and_discards_origin_verdict(self):
        claim = {
            "workflow": "operational-document-database",
            "status": "evidence",
            "countries": ["US", "CA"],
            "market_source_url": "https://tcs.com/markets",
        }
        origin = {**self.origin, "claims": [claim], "industries": []}
        target = {**self.target, "claims": [claim], "industries": []}
        row = {
            "id": "vendor",
            "name": "Vendor",
            "status": "verified",
            "score": 1,
            "rejected_pairs": ["origin-specific rejection"],
            "sources": [{"url": "https://vendor.com"}],
            "product_matches": [
                {
                    "target_category_id": "data/document-database",
                    "shared_countries": ["us"],
                    "category_gate": {"passed": True},
                }
            ],
        }
        buckets.share(self.db, origin, {"results": [], "qualified_reserve": [row]}, 60)
        keys = {
            key for (key,) in self.db.execute("SELECT bucket FROM evaluated_bucket")
        }
        self.assertEqual(
            keys,
            {"category:data/document-database", "market:data/document-database:us"},
        )
        (lead,) = buckets.candidates(
            self.db,
            target,
            SimpleNamespace(cards={"vendor": self.vendor}),
            lambda _: "unknown",
        )
        self.assertEqual(lead["borrowed_from"], ["tcs"])
        self.assertEqual(lead["status"], "doubtful")
        self.assertNotIn("score", lead)
        self.assertNotIn("rejected_pairs", lead)
