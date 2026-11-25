"""Read a bounded sample from the documented public posting API."""

import json
import re
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request

from src.profiling import evidence

SAMPLE_SIZE = 15


def snapshot(url, expected_name, opener):
    """Fetch public posting details and verify the named employer."""
    parsed = urlsplit(url)
    if (parsed.scheme != "https"
        or parsed.netloc not in {"careers.smartrecruiters.com", "jobs.smartrecruiters.com"}
        or not (match := re.fullmatch(r"/([a-zA-Z0-9_-]+)/?", parsed.path))):
        raise ValueError("Expected a public SmartRecruiters company board URL")
    endpoint = f"https://api.smartrecruiters.com/v1/companies/{match[1]}/postings"

    def get(path):
        with opener(Request(endpoint + path, headers={"User-Agent": "CompFinder"}), timeout=12) as response:
            return json.load(response)

    listing = get(f"?destination=PUBLIC&limit={SAMPLE_SIZE}")
    postings = []
    seen = set()
    brand = evidence.brand_key(expected_name)
    for item in listing["content"]:
        if evidence.brand_key(item.get("company", {}).get("name", "")) != brand:
            raise ValueError("Public posting employer does not match the reviewed board")
        identifier = str(item.get("id", ""))
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", identifier) or identifier in seen:
            continue
        try:
            posting = get("/" + identifier)
        except HTTPError as exc:
            if exc.code in (404, 410):
                continue
            raise
        if evidence.brand_key(posting.get("company", {}).get("name", "")) != brand:
            raise ValueError("Posting detail does not match the reviewed employer")
        seen.add(identifier)
        postings.append(posting)
    return {"listing": listing, "jobs": postings, "sample_limit": SAMPLE_SIZE}
