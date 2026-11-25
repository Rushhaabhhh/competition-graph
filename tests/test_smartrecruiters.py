"""Verify the public employer feed and shared job normalizer."""

import io
import json
import unittest

from src.hiring import jobs, smartrecruiters


class SmartRecruitersTest(unittest.TestCase):
    def test_reads_public_job_description_and_skills(self):
        company = {"name": "Example Bank"}
        def opening(request, timeout):
            if "?" in request.full_url:
                self.assertIn("destination=PUBLIC", request.full_url)
                value = {"totalFound": 1, "content": [{"id": "42", "company": company}]}
            else:
                value = {"id": "42", "company": company, "name": "Senior Backend Engineer",
                         "jobAd": {"sections": {
                             "qualifications": {"text": "<p>Python and SQL</p>"},
                             "companyDescription": {"text": "Kubernetes is our partner's product"},
                         }}}
            return io.BytesIO(json.dumps(value).encode())

        raw = smartrecruiters.snapshot("https://careers.smartrecruiters.com/example", "Example Bank", opening)
        self.assertEqual(jobs.summarize(raw)["skills"], ["backend", "python", "sql"])

    def test_rejects_another_employers_board(self):
        def opening(request, timeout):
            return io.BytesIO(b'{"content":[{"id":"42","company":{"name":"Unrelated LLC"}}]}')

        with self.assertRaisesRegex(ValueError, "reviewed board"):
            smartrecruiters.snapshot("https://careers.smartrecruiters.com/example", "Example Bank", opening)
