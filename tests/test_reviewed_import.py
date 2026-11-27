import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from src.profiling import catalog
from src.storage import db


class ReviewedExternalImportTest(TestCase):
    def test_external_profiles_merge_idempotently_and_validate_domain(self):
        con = db.connect(':memory:')
        self.addCleanup(con.close)
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'profiles.json'
            row = {'name': 'Example Company', 'website': 'https://example.com/',
                   'sector': 'Technology', 'industry': 'Software', 'offering': 'Analytics',
                   'tag': 'analytics', 'customer_type': 'B2B',
                   'evidence_url': 'https://example.com/product'}
            path.write_text(json.dumps([row]))
            self.assertEqual(catalog.import_reviewed(con, path), 1)
            company = db.get_company(con, row['name'])
            self.assertIsNone(company['sno'])
            record = lambda: con.execute('select record_json from catalog_profiles where company_id=?',
                                         (company['id'],)).fetchone()[0]
            first = record()
            catalog.import_reviewed(con, path)
            self.assertEqual(record(), first)
            row['tag'] = 'reporting'
            path.write_text(json.dumps([row]))
            catalog.import_reviewed(con, path)
            self.assertEqual({item['name'] for item in json.loads(record())['offerings']},
                             {'analytics', 'reporting'})
            row['evidence_url'] = 'https://unrelated.example/product'
            path.write_text(json.dumps([row]))
            with self.assertRaises(ValueError):
                catalog.import_reviewed(con, path)
