import json
import unittest
from collections import Counter
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from direct_search import verification
from direct_search.engine import Engine


class JudgeTests(unittest.TestCase):
    def test_offline_review_replays_rejection_and_never_calls_provider(self):
        self.engine.cache.get.return_value = "different"
        excluded = set()
        survivors = verification.review(
            self.engine,
            [({"company_id": "vendor"}, {"matches": [self.match()]})],
            Counter(),
            {"judge_pair_budget": 150, "judge_seconds": 18, "judge_batch": 5},
            excluded,
            allow_calls=False,
        )
        self.assertEqual(survivors, [])
        self.assertEqual(excluded, {"vendor"})
        self.engine.providers._gemini.assert_not_called()

    def setUp(self):
        self.engine = Engine.__new__(Engine)
        self.engine.version = "fixture"
        self.engine.providers = Mock()
        self.engine.providers.version.return_value = "mock"
        self.engine.cache = Mock()
        self.engine.cache.get.return_value = None
        self.engine.cache.put.side_effect = lambda kind, key, val, ttl: val
        self.engine.calls = {"judge": 0}
        self.engine.errors = set()
        self.engine.settings = {"fresh_card_days": 1}

    def match(self, workflow="design"):
        return {
            "workflow": workflow,
            "target_quote": "Create a brand template",
            "candidate_quote": "Publish a job listing",
            "markets": [],
            "buyer_types": ["B2B", "B2B"],
        }

    def judge(self, decision):
        def reply(messages, timeout):
            key = next(iter(json.loads(messages[1]["content"])))
            return json.dumps(
                {
                    "pairs": [
                        {
                            "id": key,
                            "left": "Create a brand template",
                            "right": "Publish a job listing",
                            **decision,
                        }
                    ]
                }
            )

        self.engine.providers._gemini.side_effect = reply
        return self.engine.judge(
            [({"company_id": "vendor"}, {"matches": [self.match()]})], Counter()
        )

    def test_wrong_side_quote_cannot_pass(self):
        self.assertFalse(
            self.judge(
                {
                    "decision": "direct",
                    "left": "Publish a job listing",
                    "right": "Publish a job listing",
                }
            )
        )

    def test_judge_can_withhold_candidate(self):
        self.assertFalse(self.judge({"decision": "different"}))
        self.assertFalse(self.judge({"decision": "unknown"}))

    def test_timeout_keeps_evidence_qualified_matches_without_caching_approval(self):
        match = self.match()
        self.engine.providers._gemini.side_effect = TimeoutError()
        results = self.engine.judge(
            [({"company_id": "vendor"}, {"matches": [match]})], Counter()
        )
        self.assertEqual(
            results[0][1]["matches"], [{**match, "verification": "evidence_fallback"}]
        )
        self.assertNotIn("verification", match)
        self.assertEqual(self.engine.errors, {"judge: TimeoutError"})
        self.engine.cache.put.assert_not_called()

    @patch.dict("direct_search.engine.CONFIG", {"judge_batch": 2})
    def test_rate_limit_preserves_earlier_rejection_and_confirmation(self):
        def reply(messages, timeout):
            batch = json.loads(messages[1]["content"])
            if any(pair["workflow"] == "third" for pair in batch.values()):
                raise HTTPError("https://example.com", 429, "Rate limited", {}, None)
            return json.dumps(
                {
                    "pairs": [
                        {
                            "id": key,
                            "decision": "direct"
                            if pair["workflow"] == "second"
                            else "different",
                            "left": pair["target_quote"],
                            "right": pair["candidate_quote"],
                        }
                        for key, pair in batch.items()
                    ]
                }
            )

        self.engine.unavailable = set()
        self.engine.providers._gemini.side_effect = reply
        candidates = [
            ({"name": name, "company_id": name}, {"matches": [self.match(name)]})
            for name in ("first", "second", "third")
        ]
        reasons = Counter()
        excluded = set()
        results = self.engine.judge(candidates, reasons, excluded)
        self.assertEqual(
            [
                (card["name"], verdict["matches"][0]["verification"])
                for card, verdict in results
            ],
            [("second", "gemini"), ("third", "evidence_fallback")],
        )
        self.assertEqual(reasons["judge_withheld_or_unavailable"], 1)
        self.assertEqual(excluded, {"first"})

    def test_one_rejected_product_does_not_exclude_other_supported_products(self):
        def reply(messages, timeout):
            batch = json.loads(messages[1]["content"])
            return json.dumps(
                {
                    "pairs": [
                        {
                            "id": key,
                            "decision": "different"
                            if item["workflow"] == "first"
                            else "direct",
                            "left": item["target_quote"],
                            "right": item["candidate_quote"],
                        }
                        for key, item in batch.items()
                    ]
                }
            )

        self.engine.providers._gemini.side_effect = reply
        excluded = set()
        results = self.engine.judge(
            [
                (
                    {"company_id": "vendor"},
                    {"matches": [self.match("first"), self.match("second")]},
                )
            ],
            Counter(),
            excluded,
        )
        self.assertFalse(excluded)
        self.assertEqual(
            [match["workflow"] for match in results[0][1]["matches"]], ["second"]
        )

    def test_uncited_negative_decision_cannot_become_a_rejection(self):
        self.engine.providers._gemini.return_value = json.dumps(
            {"pairs": [{"id": "unrecognized", "decision": "different"}]}
        )
        excluded = set()
        self.engine.judge(
            [({"company_id": "vendor"}, {"matches": [self.match()]})],
            Counter(),
            excluded,
        )
        self.assertFalse(excluded)

    @patch.dict("direct_search.engine.CONFIG", {"judge_pair_budget": 0})
    def test_pair_budget_uses_evidence_without_calling_gemini(self):
        results = self.engine.judge(
            [({"company_id": "vendor"}, {"matches": [self.match()]})], Counter()
        )
        self.assertEqual(
            results[0][1]["matches"][0]["verification"], "evidence_fallback"
        )
        self.engine.providers._gemini.assert_not_called()

    def test_cached_rejection_survives_timeout_for_another_pair(self):
        self.engine.cache.get.side_effect = [False, None]
        self.engine.providers._gemini.side_effect = TimeoutError()
        results = self.engine.judge(
            [
                (
                    {"name": "rejected", "company_id": "rejected"},
                    {"matches": [self.match()]},
                ),
                (
                    {"name": "fallback", "company_id": "fallback"},
                    {"matches": [self.match("other")]},
                ),
            ],
            Counter(),
        )
        self.assertEqual([card["name"] for card, _ in results], ["fallback"])
