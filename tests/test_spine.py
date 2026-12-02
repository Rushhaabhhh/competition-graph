"""Regression checks for identity, archive provenance and direct-only retrieval."""

from contextlib import closing
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import duckdb
from warcio.statusandheaders import StatusAndHeaders
from warcio.warcwriter import WARCWriter

from spine import archive, io, verify
from spine.build import build, rows


def structured_page(name, *, country="US", linked=True):
    host = name.lower() + ".com"
    company = {"@type": "Organization", "@id": "owner", "name": name, "url": f"https://{host}"}
    if linked:
        company["sameAs"] = f"https://www.linkedin.com/company/{name.lower()}/"
    data = [company, {
        "@type": "Service", "name": name + " Checking",
        "description": "We provide personal checking accounts for individuals.",
        "provider": {"@id": "owner"},
        "areaServed": {"@type": "Country", "identifier": country},
    }]
    return {"url": f"https://{host}/", "source": "common_crawl", "version": "fixture",
            "observed_on": "2026-11-18",
            "html": '<script type="application/ld+json">' + json.dumps(data) + "</script>"}


class SpineTest(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.store = self.root / "data"
        self.raw = self.root / "raw.jsonl"
        self.sources = self.root / "pages.jsonl"
        self.claims = self.root / "registry.jsonl"
        entries = [{
            "id": name.lower(), "company_id": str(index), "name": name, "description": f"{name} |",
            "country_code": "US", "employees_in_linkedin": 0,
        } for index, name in enumerate(("Abank", "Bbank", "Cbank", "Dbank", "Ghost"), 1)]
        io.jsonl(self.raw, entries)
        docs = [structured_page(name) for name in ("Abank", "Bbank", "Cbank", "Dbank")]
        docs[-1] = structured_page("Dbank", country="CA")
        io.jsonl(self.sources, docs)
        io.jsonl(self.claims, [
            {"linkedin_id": index, "domain": name + ".com", "status": "evidence",
             "group_id": "bank-group", "source_url": "https://registry.example.com/corporate"}
            for index, name in [(1, "abank"), (3, "cbank")]
        ])

    def test_end_to_end_ready_market_evidence_and_atomic_refresh(self):
        inputs = {"raw": [self.raw], "pages": [self.sources], "identity": [self.claims]}
        report = build(self.store, inputs, as_of="2026-12-02")
        self.assertEqual(report["raw"]["with_domain"], 0)
        self.assertEqual(report["raw"]["with_clean_description"], 0)
        self.assertEqual(report["raw"]["zero_employees_linkedin"], 5)
        self.assertEqual(report["totals"]["class_a"], 4)
        self.assertEqual(report["totals"]["class_c"], 1)
        self.assertEqual(build(self.store, inputs, as_of="2026-12-02")["snapshot"], report["snapshot"])
        current = self.store / "current"
        self.assertTrue((current / "profiles.parquet").is_file())
        self.assertTrue(list((current / "evidence").rglob("*.parquet")))
        with closing(duckdb.connect(str(current / "spine.duckdb"), read_only=True)) as connection:
            ranked = verify.find(connection, "Abank")
            self.assertEqual([row["name"] for row in ranked["results"]], ["Bbank"])
            self.assertEqual(ranked["results"][0]["matches"][0]["markets"], ["us"])
            self.assertEqual(verify.find(connection, "Ghost")["reason"], "insufficient_target_evidence")
            self.assertEqual(connection.execute("SELECT count(*) FROM page_cache").fetchone()[0], 4)
        report2 = build(self.store, inputs, as_of="2027-03-01")
        self.assertEqual(report2["totals"]["class_a"], 0)
        self.assertEqual(report2["totals"]["class_c"], 5)
        with closing(duckdb.connect(str(current / "spine.duckdb"), read_only=True)) as connection:
            self.assertEqual(verify.find(connection, "Abank")["results"], [])
            self.assertEqual(connection.execute("SELECT count(*) FROM page_cache").fetchone()[0], 4)
        broken = self.root / "broken.jsonl"
        broken.write_text("{malformed", encoding="utf-8")
        with self.assertRaises(ValueError):
            build(self.store, {"raw": [broken]}, as_of="2027-03-01")
        self.assertEqual(json.loads((current / "report.json").read_text())["snapshot"], report2["snapshot"])

    def test_newer_partial_capture_preserves_comparable_product_evidence(self):
        partial = structured_page("Bbank")
        partial["observed_on"] = "2026-11-26"
        partial["html"] = partial["html"].replace("personal checking accounts for individuals", "checking accounts with digital statements")
        with self.sources.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(partial) + "\n")
        build(self.store, {"raw": [self.raw], "pages": [self.sources], "identity": [self.claims]}, as_of="2026-12-02")
        with closing(duckdb.connect(str(self.store / "current/spine.duckdb"), read_only=True)) as connection:
            actual = verify.find(connection, "Abank")
            self.assertEqual([row["name"] for row in actual["results"]], ["Bbank"])
            self.assertEqual(actual["results"][0]["matches"][0]["candidate_observed_on"].isoformat(), "2026-11-18")
            self.assertEqual(connection.execute("SELECT count(*) FROM offering WHERE company_id='linkedin:2'").fetchone()[0], 2)

    def test_conflicting_identity_and_third_party_mentions_abstain(self):
        io.jsonl(self.claims, [
            {"linkedin_id": "1", "domain": "different.com", "status": "evidence",
             "source_url": "https://registry.example.com/corporate"},
            {"linkedin_id": "5", "domain": "ghost.com", "status": "inferred",
             "source_url": "https://ghost.com"},
        ])
        ghost = structured_page("Ghost", linked=False)
        ghost["html"] = ghost["html"].replace('"@id": "owner"}}', '"name": "Bbank"}}')
        io.jsonl(self.sources, [structured_page("Abank"), ghost])
        build(self.store, {"raw": [self.raw], "pages": [self.sources], "identity": [self.claims]}, as_of="2026-12-02")
        with closing(duckdb.connect(str(self.store / "current/spine.duckdb"), read_only=True)) as connection:
            self.assertEqual(verify.resolve(connection, "Abank")["identity_status"], "conflict")
            self.assertEqual(verify.resolve(connection, "Ghost")["identity_status"], "inferred")
            self.assertEqual(verify.find(connection, "Ghost")["results"], [])

    def test_bulk_probe_and_matching_warc_bytes(self):
        build(self.store, {"raw": [self.raw], "pages": [self.sources]}, as_of="2026-12-02")
        filename = "crawl-data/CC-MAIN-2026-47/segments/fixture/warc/fixture.warc.gz"
        archive_file = self.root / filename
        archive_file.parent.mkdir(parents=True)
        url = "https://abank.com/products/checking"
        with archive_file.open("wb") as out:
            writer = WARCWriter(out, gzip=True)
            headers = StatusAndHeaders("200 OK", [("Content-Type", "text/html")], protocol="HTTP/1.1")
            record = writer.create_warc_record(url, "response", payload=BytesIO(b"<h1>Checking</h1>"),
                                              http_headers=headers, warc_headers_dict={"WARC-Date": "2026-11-18T00:00:00Z"})
            writer.write_record(record)
            record.raw_stream.close()
        database = self.store / "current/spine.duckdb"
        index = self.root / "index.parquet"
        with closing(duckdb.connect(str(database))) as connection:
            connection.execute("""CREATE TEMP TABLE mock_index AS SELECT
                ? AS url,'abank.com' AS url_host_registered_domain,'abank.com' AS url_host_name,
                '/products/checking' AS url_path,200 AS fetch_status,'2026-11-18' AS fetch_time,
                ? AS warc_filename,0 AS warc_record_offset,? AS warc_record_length,
                'text/html' AS content_mime_detected,'text/html' AS content_mime_type,'fixture' AS content_digest
                """, [url, filename, archive_file.stat().st_size])
            connection.execute(f"COPY mock_index TO '{index}' (FORMAT PARQUET)")
            cursor = archive.probe(connection, [str(index)])
            names = [column[0] for column in cursor.description]
            captures = [dict(zip(names, row, strict=True)) for row in cursor.fetchall()]
        self.assertEqual(len(captures), 1)
        manifest, output, errors = (self.root / name for name in ("manifest.ndjson", "captured.ndjson", "errors.ndjson"))
        io.jsonl(manifest, captures)
        self.assertEqual(archive.capture(manifest, output, errors, limit=1, warc_root=self.root), {"saved": 1, "failed": 0})
        self.assertEqual(next(io.records(output))["html"], "<h1>Checking</h1>")
