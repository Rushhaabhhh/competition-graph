from unittest import TestCase
from src.hiring import jobs


class PublicPostingIdentifierTest(TestCase):
    def test_posting_id_is_distinct_without_fabricating_requisition(self):
        sample = {'jobs': [
            {'requisition_id': None, 'posting_id': 'public-1', 'title': 'Engineer', 'description': 'Rust'},
            {'requisition_id': None, 'posting_id': 'public-1', 'title': 'Engineer', 'description': 'Rust'},
            {'requisition_id': None, 'posting_id': 'public-2', 'title': 'Engineer', 'description': 'Python'},
        ]}
        summary = jobs.summarize(sample)
        self.assertEqual(summary['posting_count'], 2)
        self.assertEqual(set(summary['skills']), {'python', 'rust'})
        self.assertIsNone(sample['jobs'][0]['requisition_id'])
