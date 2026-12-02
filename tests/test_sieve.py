"""Test direct admission and explicit exclusions at offering granularity."""

from unittest import TestCase

from spine import compare, sieve


def claim(host, **overrides):
    values = {
        "product": "Design Templates", "workflow": "design-templates", "status": "evidence",
        "offering_role": "primary", "source": "reviewed_catalog",
        "source_url": "https://" + host + "/products/templates",
        "quote": "Create on-brand materials from customizable templates.",
        "action": "create", "object": "branded content", "output": "customized design",
        "entity_role": "product_vendor", "delivery_mode": "software", "active_status": "active",
        "buyer": "B2B", "buyer_segments": [], "market_scope": None, "category_level": False,
        "countries": [], "cities": [], "market_source_url": None, "observed_on": "2026-12-02",
    }
    return {**values, **overrides}


def card(host, claims, *, context=()):
    return {"company_id": host, "name": host, "domain": host, "identity_status": "evidence", "group_id": None,
            "liveness_status": "unknown", "claims": list(claims), "context_claims": list(context)}


class SieveTest(TestCase):
    def setUp(self):
        self.target = card("designer.com", [claim("designer.com")])

    def test_sourced_role_mismatch_vs_untrusted_role(self):
        decoy = claim("vacancies.com", workflow="publish-jobs", entity_role="job_board", status="lead",
                      quote="Find and advertise new vacancies in the creative sector.")
        candidate = card("vacancies.com", [], context=[decoy])
        result = sieve.verdict(self.target, candidate)
        self.assertEqual(result["status"], sieve.REJECTED)
        self.assertEqual(result["pairs"][0]["candidate"]["quote"], decoy["quote"])
        decoy["source_url"] = "https://directory.com/vacancies"
        self.assertEqual(sieve.verdict(self.target, candidate)["status"], sieve.UNKNOWN)

    def test_outcome_equivalence_liveness_and_partial(self):
        equivalent = claim("alternative.com", workflow="branded-template-editor")
        candidate = card("alternative.com", [equivalent])
        result = compare.replay({"target": self.target, "candidates": [candidate], "scope": None,
                                 "as_of": "2026-12-02", "missing_candidate_ids": []})
        self.assertEqual(result["before"], {sieve.UNKNOWN: 1})
        self.assertEqual(result["after"], {sieve.DIRECT: 1})
        equivalent["active_status"] = None
        self.assertEqual(sieve.verdict(self.target, candidate)["status"], sieve.UNKNOWN)
        equivalent.update(workflow="design-templates", offering_role="secondary")
        candidate = card("alternative.com", [], context=[equivalent])
        partial = sieve.verdict(self.target, candidate)
        self.assertEqual(partial["status"], sieve.PARTIAL)
        self.assertEqual(partial["matches"], [])

    def test_city_comparison_rejects_global_wildcard_as_evidence(self):
        left = self.target["claims"][0]
        left.update(market_scope="city", cities=["Pune"], market_source_url="https://designer.com/cities")
        offer = claim("alternative.com", market_scope="city", cities=["global"],
                      market_source_url="https://alternative.com/cities")
        candidate = card("alternative.com", [offer])
        self.assertEqual(sieve.verdict(self.target, candidate)["reason"], "missing_market_evidence")
        offer["cities"] = ["Pune"]
        self.assertEqual(sieve.verdict(self.target, candidate)["status"], sieve.DIRECT)
