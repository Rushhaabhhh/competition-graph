import unittest
from types import SimpleNamespace

from spine import sieve

from direct_search import leads


def card(key, context="", **extra):
    return {
        "company_id": key,
        "name": key,
        "domain": key + ".test",
        "group_id": None,
        "context": context,
        "claims": [],
        **extra,
    }


class LeadCompletionTests(unittest.TestCase):
    def test_appends_scoped_overlap_and_excludes_rejection_and_corporate_alias(self):
        target = card("target", "warehouse inventory reconciliation")
        ranked = [{"id": "match", "name": "Match"}]
        cards = {key: card(key) for key in ("match", "research", "rejected", "generic")}
        cards["alias"] = card("alias", domain=cards["match"]["domain"])
        cards["local"] = card("local", "warehouse inventory reconciliation")
        cards["target"] = target
        citation = {
            "url": "https://publisher.example.com/comparison",
            "kind": "indexed_comparison",
            "scope": "Warehouse inventory reconciliation",
        }
        rows = leads.complete(
            target,
            ranked,
            [{"company_id": key, "channels": [{"route": "text"}]} for key in cards],
            [],
            SimpleNamespace(cards=cards, postings={}),
            lambda key: sieve.REJECTED if key == "rejected" else sieve.UNKNOWN,
            3,
            {key: [citation] for key in ("rejected", "alias", "research")},
        )
        self.assertEqual(
            [(row["position"], row["id"]) for row in rows],
            [(2, "research"), (3, "local")],
        )
        self.assertTrue(
            all(row["fallback"] and row["status"] == "unverified" for row in rows)
        )
        self.assertEqual(rows[0]["sources"], [citation])

    def test_scoped_page_collapses_product_aliases_and_blocks_off_topic_text(self):
        context = "warehouse inventory reconciliation reconciliation audits"
        target = card("target", context)
        ranked = [{"id": "match", "name": "Example Vendor"}]
        cards = {
            "target": target,
            "match": card("match"),
            "alias": card("alias", name="Example Scanner"),
            "project": card("project", name="Free Project"),
            "lookalike": card("lookalike", context),
        }
        comparison = {
            "indexed": True,
            "topic": "Barcode catalog scanning",
            "aliases": {"Example Scanner": "Example Vendor"},
            "excluded_names": ["Free Project"],
        }
        citation = {
            "url": "https://publisher.example.com/comparison",
            "kind": "indexed_comparison",
        }
        rows = leads.complete(
            target,
            ranked,
            [{"company_id": "lookalike", "channels": [{"route": "text"}]}],
            [],
            SimpleNamespace(cards=cards, postings={}),
            lambda _: sieve.UNKNOWN,
            25,
            {"alias": [citation], "project": [citation]},
            [comparison],
        )
        self.assertEqual(rows, [])
