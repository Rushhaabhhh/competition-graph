"""Category isolation and honest fixed-denominator product-score contracts."""

import unittest
from copy import deepcopy
from unittest.mock import patch

from direct_search import categories, comparison, domains
from direct_search.ranking import COMPARISON


def claim(name, workflow, quote, **extra):
    return {
        "product": name,
        "workflow": workflow,
        "quote": quote,
        "source_url": "https://vendor.example.com/products/"
        + name.lower().replace(" ", "-"),
        "source": "reviewed_catalog",
        "status": "evidence",
        **extra,
    }


class CategoryTests(unittest.TestCase):
    def test_local_products_require_documented_shared_market(self):
        fields = {
            "market_scope": "country",
            "countries": ["US"],
            "market_source_url": "https://vendor.example.com/checking",
        }
        left = claim(
            "First Checking",
            "us-personal-checking",
            "Personal checking account",
            **fields,
        )
        right = claim(
            "Second Checking",
            "us-personal-checking",
            "Personal checking account",
            **fields,
        )
        self.assertTrue(self.pair(left, right)["category_gate"]["passed"])
        self.assertEqual(
            self.pair(left, {**right, "countries": ["IN"]})["category_gate"]["reason"],
            "market_conflict",
        )
        self.assertEqual(
            self.pair(left, {**right, "market_source_url": None})["category_gate"][
                "reason"
            ],
            "market_evidence_unknown",
        )

    def pair(self, left, right, row=None):
        return comparison.product_pair(left, right, row or {}, COMPARISON)

    def test_cited_shared_editing_task_can_be_direct_with_partial_feature_evidence(
        self,
    ):
        left = claim("Target PDF Editor", "pdf-editing", "How to edit a PDF")
        right = claim("Candidate PDF Editor", "pdf-editing", "Edit PDF content")
        pair = self.pair(left, right, {"identity_verified": True})
        self.assertEqual(pair["relationship"], "direct")
        self.assertEqual(pair["shared_tasks"], ["edit_pdf_content"])
        self.assertLess(pair["functional_overlap"], 0.7)
        self.assertEqual(self.pair(left, right)["relationship"], "adjacent")

    def test_embedded_vector_search_cannot_rank_as_a_separate_product(self):
        left = claim(
            "Document database",
            "vector-similarity-search",
            "Vector similarity search",
            offering_kind="capability",
            parent_product="Document database",
        )
        right = claim(
            "Search service", "vector-similarity-search", "Vector similarity search"
        )
        pair = self.pair(left, right, {"identity_verified": True})
        self.assertEqual(pair["category_gate"]["reason"], "embedded_capability")
        self.assertIsNone(pair["score"])

    def test_service_management_requires_evidence_of_shared_it_workflows(self):
        service = claim(
            "IT service desk",
            "it-service-management",
            "Incident management and service requests",
        )
        comparison_product = claim(
            "Service manager", "it-service-management", "Resolve IT incidents"
        )
        self.assertTrue(
            self.pair(service, comparison_product)["category_gate"]["passed"]
        )
        unrelated = claim(
            "Issue manager", "agile-issue-tracking", "Incident management"
        )
        self.assertEqual(
            self.pair(service, unrelated)["category_gate"]["reason"],
            "incompatible_categories",
        )

    def test_unrelated_categories_stop_before_capability_comparison(self):
        database = claim(
            "Database",
            "operational-document-database",
            "Document database",
            facets={"data_model": ["document"]},
        )
        suite = claim(
            "Office suite",
            "business-productivity-suite",
            "Word processing and cloud storage",
        )
        with patch(
            "direct_search.comparison.domains.compare",
            side_effect=AssertionError("Category gate must run first"),
        ):
            pair = self.pair(database, suite)
        self.assertEqual(pair["relationship"], "not_competitor")
        self.assertEqual(pair["category_gate"]["reason"], "incompatible_categories")
        self.assertIsNone(pair["score"])
        self.assertIsNone(pair["functional_overlap"])
        self.assertNotIn("dimensions", pair)

    def test_every_unrelated_leaf_pair_is_blocked_even_with_identical_capabilities(
        self,
    ):
        # Exercise the taxonomy generally, not an Adobe/MongoDB name blacklist.
        leaves = [
            key
            for key, node in categories.CONFIG["categories"].items()
            if "domain" in node
        ]
        for a in leaves:
            for b in leaves:
                if a == b:
                    continue
                left = claim(
                    "First",
                    "unmapped",
                    "document storage",
                    category_id=a,
                    capabilities=["storage"],
                )
                right = claim(
                    "Second",
                    "unmapped",
                    "document storage",
                    category_id=b,
                    capabilities=["storage"],
                )
                with self.subTest(a=a, b=b):
                    pair = self.pair(
                        left, right, {"identity_verified": True, "status": "verified"}
                    )
                    self.assertFalse(pair["category_gate"]["passed"])
                    self.assertIsNone(pair["score"])

    def test_vector_search_cannot_borrow_productivity_capabilities(self):
        vector = claim(
            "Vector engine",
            "vector-similarity-search",
            "Word processing and cloud storage",
            capabilities=["word_processing", "file_storage"],
        )
        self.assertEqual(domains.describe(vector)["facets"].get("capabilities", []), [])
        self.assertFalse(self.pair(vector, vector)["category_gate"]["passed"])

    def test_same_category_without_core_features_is_not_scored(self):
        left = claim(
            "Database A",
            "operational-document-database",
            "Cloud software",
            delivery_mode="managed",
        )
        right = claim(
            "Database B",
            "operational-document-database",
            "Cloud software",
            delivery_mode="managed",
        )
        pair = self.pair(left, right)
        self.assertEqual(pair["category_gate"]["reason"], "core_capabilities_unknown")
        self.assertIsNone(pair["score"])

    def test_known_nonoverlapping_core_features_are_not_scored(self):
        left = claim(
            "Tool A",
            "photo-editing",
            "Photo editing",
            facets={"tools": ["photo_editing"]},
        )
        right = claim(
            "Tool B",
            "photo-editing",
            "Different supported tool",
            facets={"tools": ["unrelated_tool"]},
        )
        pair = self.pair(left, right)
        self.assertEqual(pair["category_gate"]["reason"], "no_shared_core_capabilities")
        self.assertIsNone(pair["score"])

    def test_same_creative_parent_does_not_make_different_problems_compatible(self):
        left = claim("Illustration", "vector-illustration", "Vector graphics")
        right = claim("PDF", "pdf-editing", "PDF editing")
        self.assertIsNone(self.pair(left, right)["score"])

    def test_unknown_and_parent_category_ids_fail_closed(self):
        for key in ["imaginary-category", "data"]:
            product = claim(
                "Unknown",
                "unmapped",
                "Something",
                category_id=key,
                capabilities=["anything"],
            )
            pair = self.pair(product, product)
            self.assertEqual(pair["relationship"], "unknown")
            self.assertIsNone(pair["score"])

    def test_category_workflow_and_fundamental_problem_conflicts_fail_closed(self):
        for extra in [
            {"category_id": "data/vector-search"},
            {"customer_problem": "operate_a_document_database"},
            {"comparison_domain": "databases"},
        ]:
            product = claim(
                "Office suite",
                "business-productivity-suite",
                "Word processing",
                **extra,
            )
            self.assertFalse(self.pair(product, product)["category_gate"]["passed"])

    def test_sparse_perfect_observations_do_not_display_perfect_overlap(self):
        for workflow, quote, expected in [
            ("pdf-editing", "PDF editing", 0.45),
            ("vector-illustration", "Vector graphics and illustration", 0.45),
            ("behavioral-analytics", "Behavioral analytics", 0.50),
        ]:
            left = claim("First", workflow, quote)
            right = claim("Second", workflow, quote)
            pair = self.pair(left, right)
            self.assertEqual(pair["category_match"], 1)
            self.assertAlmostEqual(pair["functional_overlap"], expected)
            self.assertAlmostEqual(pair["critical_capability_coverage"], expected)
            self.assertLess(pair["score"], 1)
            self.assertIsNone(pair["competitive_substitutability"])
            self.assertNotEqual(pair["relationship"], "direct")

    def test_product_ids_do_not_change_with_workflow_or_quotation(self):
        first = claim(
            "One product", "operational-document-database", "Document database"
        )
        second = {
            **first,
            "workflow": "vector-similarity-search",
            "quote": "Vector search",
        }
        third = {**first, "product": "Another product"}
        self.assertEqual(categories.product_id(first), categories.product_id(second))
        self.assertNotEqual(categories.product_id(first), categories.product_id(third))

    def test_attribute_product_mismatch_is_quarantined(self):
        first = claim("First", "business-productivity-suite", "Word processing")
        other = claim("Other", "vector-similarity-search", "Vector search")
        first["observations"] = [
            {
                "field": "capabilities",
                "value": ["vector_similarity_search"],
                "product_id": categories.product_id(other),
            }
        ]
        card = {"claims": [first]}
        categories.prepare({"one": card})
        self.assertEqual(card["claims"], [])
        self.assertEqual(
            card["quarantined_claims"][0]["category_error"],
            "attribute_product_conflict",
        )
        categories.prepare({"one": card})
        self.assertEqual(card["claims"], [])

    def test_binding_is_independent_for_shared_mutable_attributes(self):
        original = claim(
            "First",
            "operational-document-database",
            "Document database",
            facets={"data_model": ["document"]},
        )
        other = {**original, "product": "Second"}
        first, second = categories.bind(original), categories.bind(other)
        first["facets"]["data_model"].append("relational")
        self.assertEqual(second["facets"]["data_model"], ["document"])
        self.assertEqual(original["facets"]["data_model"], ["document"])

    def test_cached_wrong_category_cannot_override_known_named_product(self):
        original = claim(
            "Office suite", "business-productivity-suite", "Word processing"
        )
        anchor = categories.registry({"one": {"claims": [original]}})
        cached = {
            **original,
            "workflow": "vector-similarity-search",
            "quote": "Vector search",
        }
        card = {"claims": [cached]}
        categories.prepare({"one": card}, anchor)
        self.assertEqual(card["claims"], [])
        self.assertEqual(
            card["quarantined_claims"][0]["category_error"], "product_category_conflict"
        )

    def test_cross_category_requires_configuration_and_exact_product_scoped_evidence(
        self,
    ):
        first = claim(
            "First",
            "unmapped",
            "Common textile processing",
            category_id="manufacturing/textile-processing",
            capabilities=["process"],
        )
        second = claim(
            "Second",
            "business-productivity-suite",
            "Common textile processing",
            capabilities=["word_processing"],
        )
        rule = {
            "target": "manufacturing/textile-processing",
            "candidate": "business/productivity",
            "reason": "Test-only substitution contract",
        }
        with patch.dict(categories.CONFIG, {"cross_category_relationships": [rule]}):
            left, right = categories.bind(first), categories.bind(second)
            self.assertFalse(categories.gate(left, right, {})["passed"])
            evidence = {
                "target_product_id": left["product_id"],
                "candidate_product_id": right["product_id"],
                "target_source_url": left["source_url"],
                "candidate_source_url": right["source_url"],
                "target_quote": "Common textile processing",
                "candidate_quote": "Common textile processing",
                "explanation": "Test fixture explicitly identifies a bounded replacement workflow",
            }
            gate = categories.gate(left, right, {"cross_category_evidence": [evidence]})
            self.assertTrue(gate["passed"])
            self.assertTrue(gate["cross_category"])
            # Permission alone cannot bypass the third check (actual shared core).
            self.assertIsNone(
                self.pair(first, second, {"cross_category_evidence": [evidence]})[
                    "score"
                ]
            )
            evidence["candidate_product_id"] = left["product_id"]
            self.assertFalse(
                categories.gate(left, right, {"cross_category_evidence": [evidence]})[
                    "passed"
                ]
            )

    def test_taxonomy_validation_rejects_unknown_mappings_and_cycles(self):
        config = deepcopy(categories.CONFIG)
        config["workflow_categories"]["bad"] = "missing"
        with self.assertRaises(ValueError):
            categories.validate(config)

        config = deepcopy(categories.CONFIG)
        config["categories"]["product"]["parent"] = "data"
        with self.assertRaises(ValueError):
            categories.validate(config)

    def test_explicit_scoped_substitution_can_only_produce_an_adjacent_pair(self):
        left = claim(
            "Meeting tool", "video-meetings", "Video conferencing for business"
        )
        right = claim(
            "Office suite",
            "business-productivity-suite",
            "Includes online meetings and word processing",
        )
        left["use_cases"] = right["use_cases"] = ["meet_remotely"]
        left["buyer_segments"] = right["buyer_segments"] = ["business_teams"]
        a, b = categories.bind(left), categories.bind(right)
        rule = {
            "target": "business/meetings",
            "candidate": "business/productivity",
            "reason": "The suite's included meeting tool may replace a standalone meeting workflow",
        }
        evidence = {
            "target_product_id": a["product_id"],
            "candidate_product_id": b["product_id"],
            "target_source_url": left["source_url"],
            "candidate_source_url": right["source_url"],
            "target_quote": left["quote"],
            "candidate_quote": right["quote"],
            "explanation": "Only video meetings are substituted, not the suite's document applications",
        }
        with patch.dict(categories.CONFIG, {"cross_category_relationships": [rule]}):
            pair = self.pair(
                left,
                right,
                {"identity_verified": True, "cross_category_evidence": [evidence]},
            )
        self.assertTrue(pair["category_gate"]["passed"])
        self.assertEqual(pair["relationship"], "adjacent")
        self.assertIsNotNone(pair["functional_overlap"])
        self.assertIsNone(pair["category_match"])

    def test_ui_labels_separate_category_overlap_and_substitution(self):
        from direct_search.store import ROOT

        script = (ROOT / "web/app.js").read_text()
        for label in [
            "Category match",
            "Functional overlap",
            "Competitive substitutability",
        ]:
            self.assertIn(label, script)
        self.assertNotIn("· product match ", script)

    def test_verifier_gate_runs_before_judge_or_catalog_acceptance(self):
        from types import SimpleNamespace

        from direct_search import verification

        left = claim(
            "Database",
            "operational-document-database",
            "Document database",
            facets={"data_model": ["document"]},
        )
        right = claim("Office suite", "business-productivity-suite", "Word processing")
        # An upstream cached match lies about the category. It cannot bypass our gate.
        target = {"claims": [left]}
        candidate = {"company_id": "office", "claims": [right]}
        match = {
            "workflow": left["workflow"],
            "target_product": left["product"],
            "candidate_product": right["product"],
            "target_source_url": left["source_url"],
            "candidate_source_url": right["source_url"],
        }
        right["workflow"] = left["workflow"]
        right["category_id"] = "business/productivity"
        engine = SimpleNamespace(
            inventory=SimpleNamespace(cards={"office": candidate}),
            _verdict=lambda *args: {"matches": [match], "reason": "old_broad_match"},
        )
        verdicts, direct, reasons = verification.inspect(
            engine, target, [{"company_id": "office"}]
        )
        self.assertEqual(direct, [])
        self.assertEqual(verdicts["office"]["matches"], [])
        self.assertGreater(sum(reasons.values()), 0)

    def test_verifier_requires_exact_product_identity_even_on_shared_source_page(self):
        from types import SimpleNamespace

        from direct_search import verification

        wrong = claim(
            "Different product",
            "pdf-editing",
            "Unrelated feature",
            facets={"tools": ["unrelated"]},
        )
        left = claim("Expected product", "pdf-editing", "PDF editing")
        left["source_url"] = wrong["source_url"]
        right = claim("Alternative", "pdf-editing", "PDF editing")
        candidate = {"company_id": "vendor", "claims": [right]}
        match = {
            "workflow": left["workflow"],
            "target_product": left["product"],
            "candidate_product": right["product"],
            "target_source_url": left["source_url"],
            "candidate_source_url": right["source_url"],
        }
        engine = SimpleNamespace(
            inventory=SimpleNamespace(cards={"vendor": candidate}),
            _verdict=lambda *args: {"matches": [match], "reason": "same_category"},
        )
        _, direct, _ = verification.inspect(
            engine, {"claims": [wrong, left]}, [{"company_id": "vendor"}]
        )
        self.assertEqual(len(direct), 1)
        self.assertEqual(
            direct[0][1]["matches"][0]["target_product_id"], categories.product_id(left)
        )
