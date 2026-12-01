import json
from contextlib import closing
from unittest import TestCase
from unittest.mock import patch

from src.app import pipeline
from src.discovery import providers, verifier
from src.profiling import verified_offerings
from src.ranking import rank
from src.storage import db


class BusinessVerifierTest(TestCase):
    def test_adobe_keeps_product_substitutes_and_rejects_unverified_leads(self):
        with closing(db.connect(":memory:")) as con:
            db.load_directory(con)
            verified_offerings.load(con)
            job_board = {
                "name": "Unsupported Studio", "website": "https://unsupportedstudio.example",
                "provider": "websearch", "customer_type": "B2B",
                "offerings": [{"name": "brand-template-design", "role": "core", "weight": 1}],
                "evidence": {"official_urls": ["https://unsupportedstudio.example/jobs"]},
            }
            with (patch.object(providers, "llm_available", return_value=True),
                  patch.object(providers, "websearch_available", return_value=False),
                  patch.object(providers, "discover_candidates", return_value=[job_board["name"]]),
                  patch.object(providers, "enrich_company", return_value=job_board)):
                result = pipeline.results(con, pipeline.run(con, "Adobe"))
            peers = {row["name"]: row for row in result["business"]}
            self.assertEqual(set(peers), {"Canva", "Figma", "Marq", "Visme"})
            self.assertIn("figma.com/buzz/", peers["Figma"]["features"]["verified_offerings"][0]["candidate_source_url"])
            self.assertIsNone(db.get_company(con, job_board["name"]))
            verdicts = {row["name"]: row for row in result["business_verification"]["candidates"]}
            self.assertEqual(verdicts["Design Jobs Board"]["reason"], "different_role")
            self.assertEqual(verdicts["Design Jobs Board"]["status"], "rejected")
            self.assertEqual(verdicts["ACDSee"]["reason"], "outside_scope")
            self.assertEqual(verdicts["Unsupported Studio"]["status"], "unverified")
            self.assertTrue(all(verdicts[name]["status"] == "verified" for name in peers))
            self.assertEqual(result["additional"]["business"], [])
            self.assertIn("4 of 25 qualified", result["blocker"])

    def test_company_site_and_keywords_alone_are_not_offering_evidence(self):
        hits = [
            {"url": "https://sample.example/careers", "title": "Brand Templates Developer",
             "description": "Brand templates engineer for teams."},
            {"url": "https://sample.example/products", "title": "CRM Payment Processing Integration",
             "description": "Payment processing for merchants."},
            {"url": "https://sample.example/products", "title": "A modern product for teams",
             "description": "Something for teams.", "markdown": "brand templates " * 50},
        ]
        with patch.object(providers, "web_search", return_value=hits):
            self.assertIsNone(providers._websearch_enrich(None, "Sample", "https://sample.example"))

    @staticmethod
    def offering_profile(name, domain, **changes):
        offer = {
            "name": "bike-taxi-booking", "workflow": "book-bike-taxi",
            "entity_role": "marketplace", "buyer_outcome": "booked-bike-ride",
            "product_name": f"{name} bike taxi", "product_owner": name, "offering_role": "primary",
            "delivery_mode": "marketplace", "customer_type": "B2C",
            "weight": 1, "industry": "Transport", "title": "Book a bike taxi",
            "quote": "Book a bike taxi in selected cities", "source_kind": "reviewed_public",
            "source_url": f"https://{domain}/rides", "markets": ["IN"], "cities": ["in:pune"],
            **changes,
        }
        return {"name": name, "website": f"https://{domain}", "offerings": [offer]}

    def test_requires_city_evidence_and_uses_workflow_across_specific_tags(self):
        query = self.offering_profile("Query", "query.example")
        profiles = [
            self.offering_profile("Shared city", "shared.example"),
            self.offering_profile("Other city", "other.example", cities=["in:chennai"]),
            self.offering_profile("No city", "missing.example", cities=[]),
            self.offering_profile("Different outcome", "otheroutcome.example", buyer_outcome="driver-job-listing"),
            self.offering_profile("Expired", "expired.example", evidence_expires_on="2000-01-01"),
        ]
        profiles[0]["offerings"][0]["name"] = "another-specific-tag"
        outcomes = {row.candidate["name"]: (row.status, row.reason) for row in verifier.decisions(query, profiles)}
        self.assertEqual(outcomes, {
            "Shared city": ("verified", "shared_public_offering"),
            "Other city": ("rejected", "different_market"),
            "No city": ("unverified", "missing_city_evidence"),
            "Different outcome": ("rejected", "different_outcome"),
            "Expired": ("unverified", "stale_evidence"),
        })

    def test_search_description_requires_support_in_saved_page(self):
        hit = {"title": "Payment Processing", "url": "https://sample.example/products",
               "description": "Payment processing for merchants.", "markdown": "Browse our company news."}
        self.assertEqual(providers._product_offerings([hit]), [])
        hit["markdown"] = "Our payment processing lets merchants accept online purchases."
        offers = providers._product_offerings([hit])
        self.assertEqual(offers[0]["quote"], hit["markdown"])
        self.assertEqual(len(offers[0]["source_snapshot_hash"]), 64)


class ScopeAdmissionTest(TestCase):
    def setUp(self):
        self.con = db.connect(":memory:")
        self.addCleanup(self.con.close)
        db.load_directory(self.con)
        verified_offerings.load(self.con)

    def test_mongodb_company_and_atlas_vector_search_have_distinct_pools(self):
        with patch.dict("os.environ", {"PEERFINDER_MAX_PROVIDER_REQUESTS": "0", "PEERFINDER_RANKING_MODE": "baseline"}):
            overall = pipeline.results(self.con, pipeline.run(self.con, "MongoDB"))
            scope = next(s for s in overall["business_scopes"] if s["kind"] == "feature")
            feature = pipeline.results(self.con, pipeline.run(self.con, "MongoDB", scope=scope))
        primary = {row["name"] for row in overall["business"]}
        self.assertTrue({"IBM", "Microsoft", "Oracle", "Couchbase"} <= primary)
        self.assertTrue(primary.isdisjoint({"Pinecone", "Qdrant", "Weaviate"}))
        self.assertTrue({"Pinecone", "Qdrant", "Weaviate"} <= {row["name"] for row in feature["business"]})
        self.assertEqual(overall["target_evidence"]["portfolio_status"], "documented")
        self.assertEqual(overall["target_evidence"]["missing_business_lines"], [])
        self.assertEqual(overall["business"][0]["name"], "Couchbase")
        first = overall["business"][0]["features"]
        self.assertEqual(first["relationship"], "product_line_competitor")
        self.assertEqual(len(first["verified_offerings"]), 2)
        self.assertTrue(all(row["score"] < 1 for row in overall["business"][1:]))
        ibm = next(row for row in overall["business_verification"]["candidates"] if row["name"] == "IBM")
        self.assertIn("official_disclosure", {lead["route"] for lead in ibm["discovery_sources"]})
        self.assertEqual(feature["target_evidence"]["scope"]["kind"], "feature")

    def test_microsoft_crm_matches_actual_product_and_excludes_feature_only(self):
        query, candidates = rank.build_pool(self.con, "Microsoft")
        scope = {"kind": "product", "id": "dynamics-365-sales"}
        monday = next(p for p in candidates if p["name"] == "Monday.com")
        crm = next(offer for offer in monday["offerings"] if offer["name"] == "sales-pipeline-crm")
        mock_workflow = {
            "name": "Workflow Fixture", "website": "https://workflow.example",
            "offerings": [{**crm, "offering_role": "secondary", "product_owner": "Workflow Fixture",
                           "source_url": "https://workflow.example/docs/sales"}],
        }
        wrong_owner = {
            **mock_workflow, "offerings": [{**crm, "source_url": "https://workflow.example/docs/sales"}],
        }
        rows = list(verifier.decisions(query, [monday, mock_workflow, wrong_owner], scope=scope))
        self.assertEqual([row.status for row in rows], ["verified", "rejected", "unverified"])
        self.assertEqual(rows[1].reason, "secondary_capability")
        self.assertEqual(rows[0].matches[0].proof()["candidate_product"], "monday CRM")

    def test_feature_only_profile_and_timeout_never_create_company_matches(self):
        # Keep the timeout regression on a snapshot whose target still lacks self-managed evidence.
        company_id = db.get_company(self.con, "MongoDB")["id"]
        row = self.con.execute("SELECT record_json FROM catalog_profiles WHERE company_id=?", (company_id,)).fetchone()
        profile = json.loads(row[0])
        profile["offerings"] = [o for o in profile["offerings"] if o["name"] != "self-managed-document-databases"]
        self.con.execute("UPDATE catalog_profiles SET record_json=? WHERE company_id=?", (json.dumps(profile), company_id))
        self.con.execute("DELETE FROM peer_evidence WHERE company_id=? AND track='business'", (company_id,))
        self.con.commit()
        query, candidates = rank.build_pool(self.con, "MongoDB")
        query["offerings"] = [o for o in query["offerings"] if o.get("offering_role") == "secondary"]
        self.assertEqual(verifier.profile_completeness(query)["scope_claims"], 0)
        result = list(verifier.decisions(query, candidates))
        self.assertFalse(any(row.status == "verified" for row in result))

        with (patch.object(providers, "llm_available", return_value=False),
              patch.object(providers, "websearch_available", return_value=True),
              patch.object(providers, "_websearch_enrich", side_effect=TimeoutError) as enrich,
              patch.object(providers, "_websearch_discover", return_value=["Unavailable Candidate"]),
              patch.dict("os.environ", {"PEERFINDER_MAX_PROVIDER_REQUESTS": "32", "PEERFINDER_RANKING_MODE": "baseline"})):
            rerun = pipeline.results(self.con, pipeline.run(self.con, "MongoDB"))
        target_calls = [c for c in enrich.call_args_list if c.args[1] == "MongoDB" and c.kwargs.get("portfolio")]
        self.assertEqual(len(target_calls), 1)
        self.assertEqual(rerun["target_evidence"]["lookup_status"], "unavailable")
        self.assertEqual(rerun["target_evidence"]["portfolio_status"], "partial")
        self.assertIn("IBM", {row["name"] for row in rerun["business"]})
        unavailable = next(row for row in rerun["business_verification"]["candidates"]
                           if row["name"] == "Unavailable Candidate")
        self.assertEqual(unavailable["status"], "unverified")
        self.assertEqual(unavailable["reason"], "lookup_unavailable")
