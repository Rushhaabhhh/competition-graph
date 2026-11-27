import json
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from src.hiring import snapshots
from src.storage import db


class SnapshotReplayTests(TestCase):
    def test_sparse_new_sample_preserves_broader_profile(self):
        with TemporaryDirectory() as directory, closing(db.connect(":memory:")) as con:
            db.load_directory(con)
            path = Path(directory) / "snapshots.json"
            url = "https://example.com/jobs"
            first = [{"posting_id": f"job-{number}", "title": "Python Developer"} for number in range(3)]
            batches = [
                {"snapshot_date": "2026-11-25", "companies": {"Adobe": {"source_url": url, "jobs": first}}},
                {"snapshot_date": "2026-11-26", "companies": {"Adobe": {"source_url": url, "jobs": first[:2]}}},
            ]
            path.write_text(json.dumps({"snapshots": batches}), encoding="utf-8")
            self.assertEqual(snapshots.load(con, path), {"archived": 2, "published": 1, "unmatched": 0})
            row = con.execute("SELECT snapshot_date,record_json FROM observed_talent").fetchone()
            self.assertEqual((row["snapshot_date"], json.loads(row["record_json"])["posting_count"]), ("2026-11-25", 3))
            self.assertEqual(snapshots.load(con, path), {"archived": 0, "published": 0, "unmatched": 0})
