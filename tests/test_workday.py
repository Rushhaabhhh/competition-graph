"""Exercise the public careers adapter and the shared profile normalizer."""

import io
import json
import unittest

from src.hiring import jobs, workday


class WorkdayTest(unittest.TestCase):
    site = "https://example.wd5.myworkdayjobs.com/External"

    def test_normalizes_observed_description_and_deduplicates_requisitions(self):
        def opener(request, timeout):
            url = request.full_url
            if url.endswith("/robots.txt"):
                return io.BytesIO(b"User-agent: *\nDisallow: /private\n")
            if url.endswith("/jobs"):
                self.assertEqual(json.loads(request.data)["offset"], 0)
                payload = {"total": 5, "jobPostings": [
                    {"externalPath": "/job/City/Design_1"},
                    {"externalPath": "/job/City/Design_1-2"},
                    {"externalPath": "/job/City/Developer_2"},
                ]}
            else:
                req = "2" if url.endswith("Developer_2") else "1"
                payload = {"jobPostingInfo": {
                    "jobReqId": req,
                    "jobDescription": "<p>Verilog and Python experience</p>",
                    "title": "Senior Chip Design Engineer",
                }}
            return io.BytesIO(json.dumps(payload).encode())

        snapshot = workday.snapshot(self.site, opener)
        profile = jobs.summarize(snapshot)
        self.assertEqual(snapshot["listing"]["total"], 5)
        self.assertEqual(profile["posting_count"], 2)
        self.assertEqual(profile["skill_counts"]["verilog"], 2)
        self.assertEqual(profile["roles"], {"semiconductor": 1.0})

    def test_respects_robots_before_fetching_public_list(self):
        def opener(request, timeout):
            self.assertTrue(request.full_url.endswith("/robots.txt"))
            return io.BytesIO(b"User-agent: *\nDisallow: /wday/cxs/\n")

        with self.assertRaises(PermissionError):
            workday.snapshot(self.site, opener)


if __name__ == "__main__":
    unittest.main()
