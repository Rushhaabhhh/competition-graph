import unittest
from types import SimpleNamespace

from spine import sieve

from direct_search.alternatives import extract, fallback_rows, queries


def card(company_id, name, claims=()):
    return {
        "company_id": company_id,
        "name": name,
        "claims": claims,
        "domain": None,
        "group_id": None,
        "context": "Visual brand template editor for enterprise teams",
    }


def page(*sections, host="guides.example.com", title="Best Design Lab alternatives"):
    return {
        "title": title,
        "url": f"https://{host}/design-lab-alternatives",
        "markdown": "\n".join(sections),
    }


class AlternativesTests(unittest.TestCase):
    def setUp(self):
        self.target = card("target", "Design Lab")
        self.rejected = card(
            "rejected", "Recruiter Inc", [{"product": "Creative Listings"}]
        )
        self.inventory = SimpleNamespace(
            cards={"target": self.target, "rejected": self.rejected},
            lookups={"domain": {}},
            labels={"target": {"product": []}},
        )
        self.comparison = page(
            "## Best alternatives to Design Lab",
            r"### **1\. Brand Studio — Best for marketing teams**",
            "Manage and edit visual brand templates across workspaces.",
            "#### How to use Brand Studio",
            "This heading provides instructions rather than an alternative.",
            r"### **2\. Creative Listings**",
            "A service once used by teams to organize their creative campaigns.",
            "### 3. Poster Studio",
            "Enterprise visual editing workspace with reusable brand layouts.",
        )

    def test_extracts_product_names_without_numbering_or_nested_headings(self):
        self.assertEqual(
            [row["name"] for row in extract(self.comparison, "Design Lab")],
            ["Brand Studio", "Creative Listings", "Poster Studio"],
        )
        self.assertEqual(list(extract(self.comparison, "Another Company")), [])

    def test_fallback_excludes_rejected_product_alias_and_prior_results(self):
        rows = fallback_rows(
            self.target,
            [],
            [self.comparison],
            self.inventory,
            {"rejected"},
            [{"name": "Brand Studio", "matches": []}],
            24,
            lambda _: sieve.UNKNOWN,
        )
        self.assertEqual(
            [(row["name"], row["status"]) for row in rows],
            [("Poster Studio", "unverified")],
        )
        self.assertEqual(rows[0]["sources"][0]["url"], self.comparison["url"])

    def test_external_comparison_cannot_override_current_verifier_rejection(self):
        rows = fallback_rows(
            self.target,
            [],
            [self.comparison],
            self.inventory,
            set(),
            [],
            25,
            lambda _: sieve.REJECTED,
        )
        self.assertEqual(
            {row["name"] for row in rows}, {"Brand Studio", "Poster Studio"}
        )

    def test_query_budget_reaches_later_products_even_without_company_name(self):
        target = card(
            "target",
            "Design Lab",
            [
                {"product": "Drawing", "workflow": "graphics"},
                {"product": "Signing", "workflow": "signatures"},
                {"product": "Tracking", "workflow": "analytics"},
                {"product": "Charts", "workflow": "analytics"},
                {
                    "product": "Old Tool",
                    "workflow": "legacy",
                    "portfolio_scope": "legacy",
                },
            ],
        )
        self.assertEqual(
            queries(target, 3),
            [
                '"Design Lab" best alternatives competitors',
                '"Drawing" graphics alternatives comparison',
                '"Tracking" analytics alternatives comparison',
            ],
        )
