"""Probe Common Crawl index shards and read selected archive captures."""

from __future__ import annotations

import io
import json
import re
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from warcio.archiveiterator import ArchiveIterator
from warcio.exceptions import ArchiveLoadFailed

from . import io as source

ARCHIVE = "https://data.commoncrawl.org/"
MAX_RECORD = 4 * 1024 * 1024
PAGE_TYPES = {
    "product": r"/(products?|services?|platform|solutions?|software)(/|$)",
    "pricing": r"/(pricing|plans?)(/|$)",
    "market": r"/(cities|locations?|countries|availability|coverage)(/|$)",
    "docs": r"/(docs?|documentation)(/|$)",
    "about": r"/(about|company)(/|$)",
}


def page_type(path):
    """Identify useful commercial and availability pages by URL path."""
    for kind, pattern in PAGE_TYPES.items():
        if re.search(pattern, path.casefold()):
            return kind
    return "home" if path.strip("/") == "" else "other"


def probe(con, index_paths, *, per_kind=2):
    """Join local Common Crawl URL Index Parquet shards to the resolved company hosts."""
    if not 1 <= per_kind <= 25:
        raise ValueError("per-kind must be between 1 and 25")
    buckets = " ".join(f"WHEN regexp_matches(lower(c.url_path), '{pattern}') THEN '{key}'"
                       for key, pattern in PAGE_TYPES.items())
    return con.execute(f"""
        WITH wanted AS (SELECT DISTINCT domain, registered_domain FROM identity WHERE domain IS NOT NULL),
        matched AS (
            SELECT d.domain, c.url, CAST(c.fetch_time AS VARCHAR) AS observed_on,
                   CAST(c.warc_filename AS VARCHAR) AS filename, c.warc_record_offset AS "offset",
                   c.warc_record_length AS length, c.content_digest AS digest,
                   CASE {buckets} WHEN coalesce(c.url_path, '') IN ('', '/') THEN 'home' ELSE 'other' END AS page_type
            FROM read_parquet(?, union_by_name=true, hive_partitioning=true) c
            JOIN wanted d ON c.url_host_registered_domain = d.registered_domain
                AND (regexp_replace(lower(c.url_host_name), '^www\\.', '') = d.domain
                     OR ends_with(lower(c.url_host_name), '.' || d.domain))
            WHERE c.fetch_status = 200 AND c.warc_record_length BETWEEN 1 AND {MAX_RECORD}
                  AND lower(coalesce(c.content_mime_detected, c.content_mime_type, '')) LIKE '%html%'
            QUALIFY row_number() OVER (PARTITION BY d.domain, c.url ORDER BY c.fetch_time DESC, c.content_digest)=1
        )
        SELECT * FROM matched WHERE page_type <> 'other'
        QUALIFY row_number() OVER (PARTITION BY domain,page_type ORDER BY observed_on DESC,url) <= ?
        ORDER BY domain,page_type,url
    """, [index_paths, per_kind])


def _read_capture(item, warc_root, allow_network):
    filename = item["filename"]
    if not re.fullmatch(r"crawl-data/CC-MAIN-\d{4}-\d{2}/[\w./-]+\.warc\.gz", filename) or ".." in Path(filename).parts:
        raise ValueError("invalid Common Crawl archive path")
    offset, size = int(item["offset"]), int(item["length"])
    if offset < 0 or not 0 < size <= MAX_RECORD:
        raise ValueError("capture exceeds the record budget")
    if warc_root:
        with (Path(warc_root) / filename).open("rb") as handle:
            handle.seek(offset)
            payload = handle.read(size)
    elif allow_network:
        request = Request(ARCHIVE + filename, headers={"Range": f"bytes={offset}-{offset + size - 1}"})
        with urlopen(request, timeout=12) as response:
            if (source.host(response.geturl()) != "data.commoncrawl.org" or response.status != 206
                    or not response.headers.get("Content-Range", "").startswith(
                f"bytes {offset}-{offset + size - 1}/"
            )):
                raise ValueError("archive did not honor the requested byte range")
            payload = response.read(size)
    else:
        raise ValueError("provide --warc-root or explicitly enable the public archive range reads")
    if len(payload) != size:
        raise ValueError("truncated compressed archive record")
    for record in ArchiveIterator(io.BytesIO(payload)):
        if record.rec_type != "response":
            continue
        url = record.rec_headers.get_header("WARC-Target-URI")
        if url != item["url"] or not record.http_headers or record.http_headers.get_statuscode() != "200":
            raise ValueError("archive record URL or status differs from the index row")
        html = record.content_stream().read(MAX_RECORD + 1)
        if len(html) > MAX_RECORD:
            raise ValueError("decompressed record exceeds budget")
        return {
            "url": url, "observed_on": source.day(record.rec_headers.get_header("WARC-Date") or item.get("observed_on")),
            "source": "common_crawl", "version": filename.split("/")[1],
            "html": html.decode("utf-8", errors="replace"),
            "archive": {field: item[field] for field in ("filename", "offset", "length")},
        }
    raise ValueError("archive contains no HTTP response record")


def capture(manifest, output, errors, *, limit, warc_root=None, allow_network=False):
    """Materialize a bounded selection of existing archive captures."""
    with Path(output).open("w", encoding="utf-8") as pages, Path(errors).open("w", encoding="utf-8") as log:
        saved, failed = 0, 0
        for item in source.records(manifest):
            if saved + failed >= limit:
                break
            try:
                page = _read_capture(item, warc_root, allow_network)
            except (OSError, ArchiveLoadFailed, ValueError, KeyError) as exc:
                log.write(json.dumps({"url": item.get("url"), "error": str(exc)}) + "\n")
                failed += 1
            else:
                pages.write(json.dumps(page, ensure_ascii=False) + "\n")
                saved += 1
    return {"saved": saved, "failed": failed}


def wat_links(path, version, wanted_slugs=None):
    """Stream LinkedIn backlinks from Common Crawl WAT metadata as identity leads."""
    with Path(path).open("rb") as handle:
        for record in ArchiveIterator(handle):
            if record.rec_type != "metadata":
                continue
            body = record.content_stream().read(MAX_RECORD + 1)
            if len(body) > MAX_RECORD:
                continue
            try:
                envelope = json.loads(body)["Envelope"]
                headers = envelope["WARC-Header-Metadata"]
                metadata = envelope["Payload-Metadata"]["HTTP-Response-Metadata"]["HTML-Metadata"]
            except (ValueError, KeyError, TypeError):
                continue
            url = headers.get("WARC-Target-URI")
            domain = source.host(url)
            if not domain or source.first_party("linkedin.com", url):
                continue
            for link in metadata.get("Links", []):
                destination = link.get("url") or ""
                if not destination.startswith(("http://", "https://", "//")):
                    continue
                slug = source.linkedin_slug(destination.removeprefix("//"))
                if slug and (wanted_slugs is None or slug in wanted_slugs):
                    yield {
                        "linkedin_slug": slug, "domain": domain, "status": "inferred", "source": "common_crawl_wat",
                        "version": version, "source_url": url, "quote": destination,
                        "observed_on": source.day(headers.get("WARC-Date")),
                    }
