"""Regression checks for evidence-first product lines and corporate rollups."""

from contextlib import closing
from unittest import TestCase

from src.profiling import verified_offerings
from src.ranking import rank, semantic
from src.storage import db


def company(name, tags, *, markets=None, owner=None, quote=None):
    site = f"https://{name.lower().replace(' ', '-')}.example"
    return {
        "name": name, "website": site, "geography": ["Global"], "corporate_group_id": owner,
        "offerings": [
            {"name": tag, "weight": 1, "role": "core", "source_kind": "reviewed_public",
             "title": tag, "product_name": f"{name} {tag}", "product_owner": name,
             "offering_role": "primary", "industry": "Technology", "quote": quote or f"Product for {tag} buyers",
             "source_url": f"{site}/{tag}", "customer_type": "B2B", "markets": markets or []}
            for tag in tags
        ],
    }


class BusinessLineTests(TestCase):
    def test_scopes_and_portfolio_merge_only_reviewed_sibling_brands(self):
        query = company("Query", ["cloud-iaas", "hosted-gpu-compute", "video-meetings"])
        candidates = [
            company("Cloud Brand", ["cloud-iaas", "hosted-gpu-compute"], owner="parent"),
            company("Meetings Brand", ["video-meetings"], owner="parent"),
            company("Cloud Specialist", ["cloud-iaas", "hosted-gpu-compute"]),
        ]
        for profile in [query, *candidates]:
            for offer in profile["offerings"]:
                if offer["name"] == "cloud-iaas":
                    offer.update(buyer_segments=["teams"], workloads=["accounting-platform"])
        rows = rank.rank_business(query, candidates)
        self.assertEqual([row["name"] for row in rows], ["Cloud Brand", "Cloud Specialist"])
        self.assertEqual([row["score"] for row in rows], [1.0, 0.5])
        self.assertEqual(rows[0]["features"]["verified_brands"], ["Cloud Brand", "Meetings Brand"])
        self.assertIsNone(rows[0]["features"]["market_overlap"])
        scopes = {line["id"]: line for line in rank.scope_results(query, rows, 25)}
        self.assertEqual([row["name"] for row in scopes["collaboration"]["results"]], ["Meetings Brand"])
        self.assertEqual([row["score"] for row in scopes["cloud-infrastructure"]["results"]], [1.0, 1.0])
        boosted = semantic._boost(rows[1], 1, 0.25, "cross_encoder", tiebreak_only=True)
        self.assertEqual(sorted([boosted, rows[0]], key=rank.business_order)[0]["name"], "Cloud Brand")

    def test_product_quotes_distinguish_same_tag_inputs(self):
        left = company("A", ["cloud-iaas"], quote="Hosted virtual machines with local SSD")
        right = company("B", ["cloud-iaas"], quote="Cloud servers available with managed Linux support")
        self.assertNotEqual(semantic._document(left, "business"), semantic._document(right, "business"))

    def test_reviewed_meetings_cloud_and_identity_are_distinct(self):
        with closing(db.connect(":memory:")) as con:
            db.load_directory(con)
            verified_offerings.load(con)
            query, candidates = rank.build_pool(con, "Microsoft")
            rows = rank.rank_business(query, candidates)
            scopes = {line["id"]: line["results"] for line in rank.scope_results(query, rows, 25)}
            cloud = {row["name"]: row for row in scopes["cloud-infrastructure"]}
            for name in ("Amazon Web Services", "Google Cloud"):
                self.assertEqual(cloud[name]["features"]["market_status"], "documented overlap")
            self.assertIn("Zoom", {row["name"] for row in scopes["collaboration"]})
            self.assertIn("Okta", {row["name"] for row in scopes["security-and-identity"]})
            self.assertNotIn("Design Jobs Board", {row["name"] for row in rows})


    def test_generic_cloud_offer_can_appear_only_as_scoped_substitute(self):
        query = company("Query", ["cloud-iaas"])
        generic = company("Cloud Host", ["cloud-iaas"])
        workload_match = company("Cloud Platform", ["cloud-iaas"])
        for profile in (query, workload_match):
            profile["offerings"][0].update(buyer_segments=["erp teams"], workloads=["production-erp"])
        company_rows = rank.rank_business(query, [generic, workload_match])
        self.assertEqual([row["name"] for row in company_rows], ["Cloud Platform"])
        scope = {"kind": "business_unit", "id": "cloud-infrastructure"}
        scoped = rank.rank_business(query, [generic, workload_match], scope=scope)
        self.assertEqual([row["features"]["relationship"] for row in scoped],
                         ["product_line_competitor", "infrastructure_substitute"])

    def test_full_target_portfolio_and_product_scopes(self):
        from src.app import pipeline
        from unittest.mock import patch

        with (closing(db.connect(":memory:")) as con,
              patch.dict("os.environ", {"PEERFINDER_MAX_PROVIDER_REQUESTS": "0", "PEERFINDER_RANKING_MODE": "baseline"})):
            db.load_directory(con)
            verified_offerings.load(con)
            run = pipeline.results(con, pipeline.run(con, "Microsoft"))
        top = run["business"]
        self.assertTrue({"Google Cloud", "Amazon Web Services", "Salesforce"} <= {r["name"] for r in top})
        self.assertNotIn("Rackspace Technology", {r["name"] for r in top})
        scopes = {item["id"]: item["results"] for item in run["business_scopes"]}
        self.assertIn("Rackspace Technology", {r["name"] for r in scopes["cloud-infrastructure"]})
        self.assertEqual({r["name"] for r in scopes["microsoft-teams"]},
                         {"Slack", "Zoom", "Cisco Webex", "Google Workspace"})
        self.assertEqual({r["name"] for r in scopes["microsoft-entra-id"]}, {"Okta", "Ping Identity"})
        rackspace = next(row for row in run["business_verification"]["candidates"]
                         if row["name"] == "Rackspace Technology")
        self.assertEqual(rackspace["status"], "scoped_only")
