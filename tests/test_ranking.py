"""Protect ranking mathematics, evidence tiers and deterministic ties."""

import unittest
from copy import deepcopy

from direct_search.engine import RANKING
from direct_search.ranking import TextIndex, jaccard, rank, rank_order


def card(name, workflows):
    return {
        "name": name,
        "context": "",
        "company_id": name,
        "group_id": None,
        "identity_status": "evidence",
        "liveness_status": "unknown",
        "domain": name + ".com",
        "claims": [
            {
                "comparison_domain": "generic",
                "category_id": "manufacturing/textile-processing",
                "capabilities": [wf],
                "use_cases": [wf],
                "buyer_segments": ["enterprise"],
                "delivery_mode": "software",
                "workflow": wf,
                "product": wf,
                "quote": wf.replace("-", " "),
                "source_url": "https://" + name + ".com/" + wf,
                "source": "reviewed_catalog",
                "status": "evidence",
                "observed_on": "2026-12-02",
            }
            for wf in workflows
        ],
    }


def result(name, workflow, *, status="verified"):
    return {
        "id": name,
        "name": name,
        "status": status,
        "matches": [
            {
                "workflow": workflow,
                "buyer_segments": [],
                "markets": [],
                "target_product": workflow,
                "candidate_product": workflow,
                "target_source_url": "https://target.com/" + workflow,
                "candidate_source_url": "https://" + name + ".com/" + workflow,
            }
        ],
        "sources": [{"url": "https://vendor.example.com/product", "quote": workflow}],
    }


class RankingTests(unittest.TestCase):
    def test_rank_uses_lower_bound_without_relationship_priority(
        self,
    ):
        base = {
            "ranking_scope": "segment",
            "documented_portfolio_overlap": 20,
            "portfolio_overlap": None,
            "evidence_coverage": 30,
        }
        rows = [
            {
                **base,
                "name": "high-coverage",
                "relationship": "specialist",
                "ranking_score": 15,
                "competitive_strength": 18.35,
                "evidence_coverage": 99,
            },
            {
                **base,
                "name": "high-strength",
                "relationship": "adjacent",
                "ranking_score": 8,
                "competitive_strength": 23.30,
            },
        ]
        self.assertEqual(min(rows, key=rank_order)["name"], "high-coverage")
        self.assertEqual(
            rank_order(rows[1]), rank_order({**rows[1], "relationship": "direct"})
        )

    def test_identical_assessments_share_rank_but_keep_distinct_positions(self):
        target = card("target", ["signing"])
        cards = {
            "target": target,
            "alpha": card("alpha", ["signing"]),
            "beta": card("beta", ["signing"]),
        }
        rows, _ = rank(
            target,
            [result("beta", "signing"), result("alpha", "signing")],
            cards,
            RANKING,
        )
        self.assertEqual(
            [(r["name"], r["rank"], r["position"]) for r in rows],
            [("alpha", 1, 1), ("beta", 1, 2)],
        )
        self.assertTrue(all(r["company_rank"] is None for r in rows))

    def test_weighted_intersection_union_and_empty(self):
        self.assertEqual(jaccard({"one": 2, "two": 1}, {"one": 1, "three": 1}), 0.25)
        self.assertEqual(jaccard({}, {}), 0)

    def test_rare_specific_query_beats_generic_company_copy(self):
        index = TextIndex(
            {
                "exact": "electronic signature documents",
                "generic": "business services company",
            },
            RANKING,
        )
        self.assertGreater(
            index.features("electronic signature documents", "exact")["text_cosine"],
            index.features("electronic signature documents", "generic")["text_cosine"],
        )
        self.assertGreater(
            index.features("electronic signature", "exact")["bm25"],
            index.features("electronic signature", "generic")["bm25"],
        )

    def test_unverified_labels_cannot_become_ranked_matches_and_ties_are_deterministic(
        self,
    ):
        target = card("target", ["signing"])
        cards = {
            "target": target,
            "verified": card("verified", ["signing"]),
            "unverified": card("unverified", ["signing"]),
        }
        for claim in cards["unverified"]["claims"]:
            for field in [
                "capabilities",
                "use_cases",
                "buyer_segments",
                "delivery_mode",
            ]:
                claim.pop(field, None)
        rows = [
            result("unverified", "signing", status="unverified"),
            result("verified", "signing"),
        ]
        first, _ = rank(target, deepcopy(rows), cards, RANKING)
        second, _ = rank(target, deepcopy(list(reversed(rows))), cards, RANKING)
        self.assertEqual([row["id"] for row in first], ["verified"])
        self.assertEqual(first, second)
        self.assertTrue(all(0 <= row["score"] <= 1 for row in first))

    def test_unsupported_claim_does_not_raise_admitted_offering_score(self):
        target = card("target", ["first", "second"])
        candidate = card("candidate", ["first", "second"])
        rows, _ = rank(
            target,
            [result("candidate", "first")],
            {"target": target, "candidate": candidate},
            RANKING,
        )
        self.assertEqual(len(rows[0]["product_matches"]), 1)
        self.assertIsNone(rows[0]["portfolio_overlap"])
        self.assertEqual(rows[0]["documented_portfolio_overlap"], 50)
