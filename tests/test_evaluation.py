"""Avoid overstating quality when labels are sparse or aliases repeat."""

import unittest

from direct_search.operations.evaluation import assess, matched
from direct_search.operations.review import measure


class EvaluationTests(unittest.TestCase):
    def test_release_metrics_keep_unjudged_results_and_retrieval_misses_distinct(self):
        pair = {
            "target_product_id": "left",
            "candidate_product_id": "right",
            "workflow": "edit",
            "relationship": "adjacent",
        }
        report = {
            "target": "Focal",
            "candidate_pool": [{"id": "a"}, {"id": "b"}],
            "results": [
                {
                    "id": "a",
                    "portfolio_overlap": 10,
                    "ranking_score": 51,
                    "product_matches": [pair],
                },
                {
                    "id": "b",
                    "portfolio_overlap": 0,
                    "ranking_score": 11,
                    "product_matches": [],
                },
            ],
        }
        output = measure(
            {"target": report},
            {("target", "a"): {"grade": 2}, ("target", "miss"): {"grade": 1}},
            {
                ("target", "a", "left", "right", "edit"): {
                    "grade": 2,
                    "relationship": "direct",
                }
            },
        )
        metrics = output["targets"]["target"]
        self.assertEqual(metrics["candidate_recall_at_50"], 0.5)
        self.assertEqual(metrics["direct_adjacent_accuracy"], 0)
        self.assertEqual(metrics["zero_overlap_leakage"], 1)
        self.assertIsNone(metrics["precision_at_25"])
        self.assertIsNone(metrics["ndcg_at_25"])

    def test_documented_corporate_aliases_preserve_evaluation_credit(self):
        self.assertTrue(
            matched({"name": "Google"}, {"candidate": "Google Cloud", "aliases": ""})
        )
        self.assertTrue(
            matched({"name": "Amazon"}, {"candidate": "AWS", "aliases": ""})
        )
        self.assertFalse(
            matched(
                {"name": "Google Jobs Board"},
                {"candidate": "Google Cloud", "aliases": ""},
            )
        )

    def test_repeated_product_aliases_receive_credit_once(self):
        report = {
            "verified_count": 0,
            "results": [
                {"rank": 1, "name": "Vendor", "status": "unverified"},
                {"rank": 2, "name": "Vendor Product", "status": "unverified"},
                {"rank": 3, "name": "Unjudged", "status": "unverified"},
                {"rank": 4, "name": "Wrong", "status": "unverified"},
            ],
        }
        refs = [
            {"candidate": "Vendor", "aliases": "Vendor Product", "grade": 2},
            {"candidate": "Wrong", "aliases": "", "grade": 0},
        ]
        result = assess(report, refs)
        self.assertEqual(result["pooled_ndcg_25"], 1)
        self.assertEqual(result["known_negatives_returned"], 1)
        self.assertEqual(result["unjudged_results"], 1)
        self.assertEqual(result["reference_recall"]["25"], 1)
