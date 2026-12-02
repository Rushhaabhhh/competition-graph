"""Regression checks for company-agnostic, evidence-backed product comparisons."""

import unittest
from copy import deepcopy
from unittest.mock import patch

from test_ranking import card, result

from direct_search import portfolio, research
from direct_search.comparison import (
    aggregate_offerings,
    compare,
    offerings,
    product_pair,
    score_bounds,
)
from direct_search.engine import RANKING
from direct_search.ranking import COMPARISON, rank
from direct_search.research import check_observation
from direct_search.store import BRANDS, OFFERINGS


class CatalogRegressionTests(unittest.TestCase):
    def test_documented_product_and_service_regressions(self):
        cards = {}
        portfolio.load(cards, OFFERINGS, BRANDS, "2026-12-02")
        research.load(cards)
        research.load(cards, research.IMPORTED, supplement=True)

        def claims(company, product):
            return [
                claim
                for item in cards.values()
                if item["name"] == company
                for claim in offerings(item)
                if claim["product"] == product
            ]

        cases = (
            ("Adobe", "Adobe Acrobat", "Foxit", "Foxit PDF Editor", "direct"),
            ("Adobe", "Adobe Premiere", "Avid", "Media Composer", "adjacent"),
            ("Adobe", "Adobe Premiere", "Wondershare", "Filmora Desktop", "adjacent"),
            ("Microsoft", "Microsoft Teams", "Zoom", "Zoom Meetings", "direct"),
            ("MongoDB", "MongoDB Atlas", "Couchbase", "Couchbase Capella", "direct"),
            (
                "MongoDB",
                "MongoDB Atlas",
                "Microsoft",
                "Microsoft 365 Business Standard",
                "not_competitor",
            ),
            (
                "Tata Consultancy Services",
                "Custom Application Development Services",
                "HCLTech",
                "Application Development Services",
                "direct",
            ),
        )
        for focal, left, rival, right, expected in cases:
            with self.subTest(focal=focal, rival=rival):
                actual = {
                    product_pair(a, b, {"identity_verified": True}, COMPARISON)[
                        "relationship"
                    ]
                    for a in claims(focal, left)
                    for b in claims(rival, right)
                }
                self.assertIn(expected, actual)
                if expected == "not_competitor":
                    self.assertEqual(actual, {expected})


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        self.target = card("target", ["weaving", "dyeing", "cutting"])
        self.candidate = card("candidate", ["weaving"])
        self.row = result("candidate", "weaving")

    def compare(self, candidate=None, row=None):
        return compare(
            self.target,
            candidate or self.candidate,
            row or self.row,
            COMPARISON,
            "2026-12-02",
        )

    def test_missing_data_is_unknown_and_confidence_is_independent(self):
        outcome = self.compare()
        self.assertIsNone(outcome["product_matches"][0]["geography"])
        self.assertIsNone(outcome["portfolio_overlap"])
        self.assertIsNone(outcome["portfolio_completeness"])
        self.assertEqual(outcome["product_relationships"], ["direct"])
        self.assertEqual(outcome["relationship"], "unclassified")
        captured = deepcopy(self.candidate)
        captured["claims"][0]["source"] = "live_first_party"
        changed = self.compare(captured)
        self.assertEqual(
            changed["competitive_strength"], outcome["competitive_strength"]
        )
        self.assertNotEqual(
            changed["evidence_confidence"], outcome["evidence_confidence"]
        )
        self.assertLess(outcome["evidence_coverage"], 100)
        self.assertLessEqual(
            outcome["strength_bounds"]["lower"], outcome["competitive_strength"]
        )
        self.assertGreaterEqual(
            outcome["strength_bounds"]["upper"], outcome["competitive_strength"]
        )

    def test_more_supported_offering_coverage_beats_single_category(self):
        broad = card("candidate", ["weaving", "dyeing"])
        row = result("candidate", "weaving")
        row["matches"].extend(result("candidate", "dyeing")["matches"])
        self.assertGreater(
            self.compare(broad, row)["ranking_score"],
            self.compare()["ranking_score"],
        )

    def test_weighted_portfolio_adds_zero_support_for_uncovered_offerings(self):
        weights = {"known": 20, "uncovered": 80}
        matches = {"known": {"supported_score": 0.4, "assessed_weight": 0.5}}
        self.assertEqual(
            score_bounds(aggregate_offerings(weights, matches)),
            {"lower": 8.0, "observed": 80.0, "upper": 98.0},
        )

    def test_unknown_buyer_preserves_supported_substitution_and_lowers_coverage(self):
        candidate = deepcopy(self.candidate)
        candidate["claims"][0].pop("buyer_segments")
        baseline = self.compare()
        output = self.compare(candidate)
        self.assertEqual(output["product_relationships"], ["direct"])
        self.assertLess(output["evidence_coverage"], baseline["evidence_coverage"])
        self.assertIsNone(output["metric_details"]["buyer"]["value"])

    def test_external_claims_are_product_bound_and_authorized_by_field(self):
        observation = {
            "field": "countries",
            "url": "https://www.sec.gov/Archives/example",
            "quote": "Test filing excerpt",
            "source_type": "company_filing",
            "subject_product": "Product A",
            "observed_on": "2026-12-02",
        }
        self.assertEqual(
            check_observation("vendor.example", "Product A", observation),
            "company_filing",
        )
        with self.assertRaises(ValueError):
            check_observation("vendor.example", "Product B", observation)
        with self.assertRaises(ValueError):
            check_observation(
                "vendor.example",
                "Product A",
                {**observation, "field": "facets.indexing"},
            )
        with self.assertRaises(ValueError):
            check_observation(
                "vendor.example",
                "Product A",
                {**observation, "url": "https://sec.gov.example/Archives/example"},
            )

    def test_duplicate_products_cannot_increase_strength_or_portfolio(self):
        duplicate = deepcopy(self.candidate)
        duplicate["claims"] *= 4
        self.assertEqual(len(offerings(duplicate)), 1)
        self.assertEqual(
            self.compare(duplicate)["competitive_strength"],
            self.compare()["competitive_strength"],
        )
        self.assertIsNone(self.compare()["portfolio_overlap"])
        self.assertLess(self.compare()["documented_portfolio_overlap"], 33.34)

    def test_industry_keyword_and_company_size_cannot_establish_competition(self):
        target = {
            **self.target,
            "industries": ["Manufacturing"],
            "employees_linkedin": 1,
        }
        noise = card("job-board", [])
        noise.update(
            industries=["Manufacturing"],
            context="weaving dyeing cutting enterprise",
            employees_linkedin=1000000,
        )
        leads = [
            {
                "id": "job-board",
                "name": "Job Board",
                "status": "unverified",
                "matches": [],
                "sources": [],
            }
        ]
        review = []
        rows, _ = rank(
            target,
            leads,
            {"target": target, "job-board": noise},
            RANKING,
            review_queue=review,
        )
        self.assertEqual(rows, [])
        self.assertIsNone(review[0]["competitive_strength"])

    def test_rejected_pair_is_never_restored_by_scoring(self):
        rows, _ = rank(
            self.target,
            [{**self.row, "status": "rejected"}],
            {"target": self.target, "candidate": self.candidate},
            RANKING,
        )
        self.assertEqual(rows, [])

    def test_missing_target_products_stops_before_lexical_scoring(self):
        target = card("target", [])
        review = []
        with patch(
            "direct_search.ranking.TextIndex",
            side_effect=AssertionError("No lexical fallback without products"),
        ):
            rows, _ = rank(
                target,
                [self.row],
                {"target": target, "candidate": self.candidate},
                RANKING,
                review_queue=review,
            )
        self.assertEqual(rows, [])
        self.assertIsNone(review[0]["competitive_strength"])

    def test_market_and_buyer_conflicts_are_not_direct(self):
        left, right = (
            deepcopy(self.target["claims"][0]),
            deepcopy(self.candidate["claims"][0]),
        )
        left.update(buyer_segments=["consumers"], countries=["IN"])
        right.update(buyer_segments=["enterprises"], countries=["US"])
        pair = product_pair(left, right, self.row, COMPARISON)
        self.assertEqual(pair["relationship"], "not_competitor")

    def test_parent_and_brand_return_one_corporate_competitor(self):
        parent = card("parent", ["weaving"])
        child = card("child", ["cutting"])
        parent["group_id"] = child["group_id"] = "same-owner"
        child["portfolio_owner"] = "parent"
        rows, _ = rank(
            self.target,
            [result("parent", "weaving"), result("child", "cutting")],
            {"target": self.target, "parent": parent, "child": child},
            RANKING,
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["name"], "parent")
        self.assertEqual(len(rows[0]["product_matches"]), 2)

    def test_internal_segments_feed_one_overall_list(self):
        cards = {"target": self.target, "candidate": self.candidate}
        rows, _ = rank(self.target, [self.row], cards, RANKING)
        self.assertTrue(rows[0]["segments"])
        self.assertNotIn("segment_rankings", rows[0])

    def test_shared_category_alone_cannot_establish_functionality(self):
        for claim in [*self.target["claims"], *self.candidate["claims"]]:
            for field in [
                "capabilities",
                "use_cases",
                "buyer_segments",
                "delivery_mode",
            ]:
                claim.pop(field, None)
        outcome = self.compare()
        self.assertEqual(outcome["relationship"], "unknown")
        self.assertIsNone(outcome["competitive_strength"])

    def test_service_lifecycle_management_is_not_development(self):
        a = {
            **self.target["claims"][0],
            "product": "Custom Application Development",
            "category_id": "services/application-lifecycle",
            "comparison_domain": "it_services",
        }
        b = {
            **self.candidate["claims"][0],
            "product": "Enterprise Application Management",
            "category_id": "services/application-lifecycle",
            "comparison_domain": "it_services",
        }
        pair = product_pair(a, b, {"identity_verified": True}, COMPARISON)
        self.assertEqual(pair["relationship"], "adjacent")
        self.assertIsNone(pair["dimensions"]["substitution"]["value"])
        self.assertLess(pair["critical_capability_match"], 0.7)

    def test_json_storage_alone_does_not_make_a_direct_database_substitute(self):
        a = {
            **self.target["claims"][0],
            "comparison_domain": "databases",
            "category_id": "data/document-database",
            "facets": {"data_model": ["document"]},
        }
        b = {
            **self.candidate["claims"][0],
            "comparison_domain": "databases",
            "category_id": "data/document-database",
            "facets": {"data_model": ["document"]},
        }
        pair = product_pair(a, b, {"identity_verified": True}, COMPARISON)
        self.assertNotEqual(pair["relationship"], "direct")
        self.assertLess(pair["critical_capability_coverage"], 0.7)

    def test_explicit_lifecycle_scope_is_not_broadened_by_parent_catalog_quote(self):
        from direct_search.domains import describe

        claim = {
            **self.target["claims"][0],
            "comparison_domain": "it_services",
            "category_id": "services/application-lifecycle",
            "product": "Application management",
            "quote": "application development and management",
            "facets": {"lifecycle": ["management"]},
        }
        self.assertEqual(describe(claim)["stages"], ["management"])

    def test_api_compatibility_does_not_override_missing_database_capabilities(self):
        left = {
            **self.target["claims"][0],
            "comparison_domain": "databases",
            "category_id": "data/document-database",
            "api_families": ["mongodb-wire"],
            "facets": {"data_model": ["document"]},
        }
        right = {**left, "source_url": "https://candidate.com/database"}
        pair = product_pair(left, right, {"identity_verified": True}, COMPARISON)
        self.assertEqual(pair["relationship"], "adjacent")
        self.assertLess(pair["dimensions"]["substitution"]["value"], 1)

    def test_rejected_relations_are_not_relabelled_as_unknown_review_leads(self):
        self.target["claims"] = self.target["claims"][:1]
        self.target["claims"][0]["buyer_segments"] = ["consumer"]
        self.candidate["claims"][0]["buyer_segments"] = ["enterprise"]
        review = []
        rows, _ = rank(
            self.target,
            [self.row],
            {"target": self.target, "candidate": self.candidate},
            RANKING,
            review_queue=review,
        )
        self.assertEqual(rows, [])
        self.assertEqual(review, [])

    def test_legacy_taxonomy_ids_are_not_business_labels(self):
        from direct_search.domains import label

        self.assertNotIn("pilot", label("1.0.0-pilot/it_services_delivery"))

    def test_pair_rejection_wins_over_supported_capabilities(self):
        left = self.target["claims"][0]
        right = self.candidate["claims"][0]
        blocked = {
            "target_product": left["product"],
            "candidate_product": right["product"],
            "target_source_url": left["source_url"],
            "candidate_source_url": right["source_url"],
        }
        pair = product_pair(
            left,
            right,
            {**self.row, "identity_verified": True, "rejected_pairs": [blocked]},
            COMPARISON,
        )
        self.assertEqual(pair["relationship"], "not_competitor")

    def test_research_ownership_unifies_google_units_but_not_unrelated_names(self):
        from direct_search import research

        workspace = card("Google Workspace", [])
        workspace["domain"] = "workspace.google.com"
        unrelated = card("Google", [])
        unrelated["domain"] = "unrelated.example"
        cards = {"workspace": workspace, "unrelated": unrelated}
        research.load(cards)
        self.assertEqual(workspace["canonical_company"], "Google")
        self.assertEqual(workspace["parent_company"], "Alphabet")
        self.assertNotIn("canonical_company", unrelated)

    def test_ui_has_one_overall_list_without_comparison_filters(self):
        from direct_search.store import ROOT

        html = (ROOT / "web/index.html").read_text()
        script = (ROOT / "web/app.js").read_text()
        self.assertNotIn("<select", html)
        self.assertIn("segment_rankings", script)
        self.assertIn("Documented lower-bound score", script)

    def test_one_researched_offering_does_not_cover_entire_reference(self):
        self.target["claims"] = self.target["claims"][:1]
        self.target["portfolio_reference"] = {
            "segments": [
                {"id": k, "name": k, "weight": 1}
                for k in ["weaving", "dyeing", "cutting"]
            ]
        }
        outcome = self.compare()
        self.assertAlmostEqual(outcome["portfolio_completeness"], 33.33)
        self.assertLess(outcome["portfolio_overlap"], 33.34)
        self.assertNotEqual(outcome["relationship"], "direct")

    def test_zero_reference_overlap_remains_a_lead_even_with_a_direct_product(self):
        self.target["portfolio_reference"] = {
            "segments": [{"id": "dry-cleaning", "name": "Dry cleaning"}]
        }
        outcome = self.compare()
        self.assertEqual(outcome["portfolio_overlap"], 0)
        self.assertEqual(outcome["product_relationships"], ["direct"])
        self.assertIsNone(outcome["competitive_strength"])
        self.assertIsNone(outcome["overall_competitive_strength"])
        review = []
        rows, _ = rank(
            self.target,
            [self.row],
            {"target": self.target, "candidate": self.candidate},
            RANKING,
            review_queue=review,
        )
        self.assertEqual(rows, [])
        self.assertEqual(review[0]["id"], "candidate")

    def test_financial_segment_does_not_replace_the_product_market(self):
        self.target["portfolio_reference"] = {
            "segments": [{"id": "segment-a", "name": "Financial Segment A"}],
            "workflow_segments": {"weaving": ["segment-a"]},
        }
        outcome = self.compare()
        self.assertEqual(outcome["reference_segments"], ["Financial Segment A"])
        self.assertEqual(outcome["categories"], ["Textile processing"])
        self.assertEqual(
            outcome["segments"]["Textile processing"]["relationship"], "direct"
        )

    def test_non_first_party_or_discontinued_claims_are_not_product_evidence(self):
        c = deepcopy(self.candidate)
        c["claims"][0]["source_url"] = "https://unrelated.example/promotion"
        self.assertEqual(offerings(c), [])
        c = deepcopy(self.candidate)
        c["claims"][0]["active_status"] = "discontinued"
        self.assertEqual(offerings(c), [])
