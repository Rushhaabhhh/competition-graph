"""Checks for semantic score blending, eligibility and graded evaluation."""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from src.ranking.benchmark import graded_metrics
from src.ranking.semantic import SemanticRanker, _boost, selected_mode
from src.storage.db import canonical


def row(name, score, qualifies=True):
    return {"name": name, "score": score, "features": {}, "qualifies": qualifies}


class SemanticRankingTest(unittest.TestCase):
    def setUp(self):
        self.ranker = SemanticRanker.__new__(SemanticRanker)
        self.ranker.config = {"cross_encoder_limit": 2, "cross_encoder_weight": 0.25, "dense_weight": 0.2}
        self.profile = {"name": "Input", "skills": ["python"]}
        self.candidates = {
            name: {"name": name, "skills": ["python"]} for name in ("A", "B", "C")
        }

    def test_default_mode_includes_cross_encoder(self):
        with patch.dict("os.environ", clear=True):
            self.assertEqual(selected_mode(), "cross-encoder")

    def test_boost_preserves_other_features_and_bounds(self):
        original = {**row("A", 0.5), "features": {"cosine": 0.8}}
        boosted = _boost(original, 4, 0.2, "dense_cosine")
        self.assertEqual(boosted["score"], 0.6)
        self.assertEqual(boosted["features"], {"cosine": 0.8, "dense_cosine": 1.0})
        self.assertEqual(original["features"], {"cosine": 0.8})

    def test_dense_skips_ineligible_rows_before_embedding(self):
        self.ranker._vectors = lambda _con, texts: self.fail(f"Unexpected embedding for {texts}")
        self.assertEqual(
            self.ranker.dense(None, self.profile, {}, [row("Missing", 0.9, False)], "talent"), [],
        )

    def test_cross_can_change_order_but_leaves_tail_out_of_scoring(self):
        observed = []

        def pair_scores(pairs):
            observed.extend(pairs)
            return [-10.0, -9.5]

        self.ranker.reranker = SimpleNamespace(pair_scores=pair_scores)
        scored = [row("A", 0.6), row("B", 0.59), row("C", 0.58)]
        result = self.ranker.cross(self.profile, self.candidates, scored, "talent")
        self.assertEqual([item["name"] for item in result], ["B", "A", "C"])
        self.assertEqual(len(observed), 2)
        self.assertEqual(result[0]["features"]["cross_encoder"], 1.0)
        self.assertEqual(result[-1], scored[-1])

    def test_equal_cross_scores_have_no_effect(self):
        self.ranker.reranker = SimpleNamespace(pair_scores=lambda pairs: [-9.0] * len(pairs))
        result = self.ranker.cross(self.profile, self.candidates, [row("A", 0.6), row("B", 0.59)], "talent")
        self.assertEqual([item["score"] for item in result], [0.6, 0.59])

    def test_metric_penalizes_lower_rank_and_keeps_unjudged_results(self):
        grades = {canonical("A"): 3, canonical("B"): 2}
        self.assertEqual(graded_metrics(["A", "B"], grades)["ndcg_at_25"], 1.0)
        actual = graded_metrics(["Unjudged", "A"], grades)
        self.assertLess(actual["ndcg_at_25"], 1.0)
        self.assertEqual(actual["recall_at_25"], 0.5)
        self.assertEqual(actual["precision_at_25"], 1 / 25)
