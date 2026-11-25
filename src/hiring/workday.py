"""Collect a bounded sample from a reviewed public Workday careers site."""

import json
import re
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request
from urllib.robotparser import RobotFileParser

USER_AGENT = "CompFinder"
SAMPLE_SIZE = 15


def snapshot(url, opener):
    """Return the public list response and up to 15 distinct job descriptions."""
    parsed = urlsplit(url)
    hostname = parsed.hostname or ""
    match = re.fullmatch(r"([a-z0-9-]+)\.wd\d+\.myworkdayjobs\.com", hostname)
    path = re.fullmatch(r"/(?:[a-z]{2}-[A-Z]{2}/)?([\w-]+)/?", parsed.path)
    if not match or not path or parsed.scheme != "https" or parsed.netloc != hostname:
        raise ValueError("Expected a public Workday careers site URL")
    origin = f"https://{hostname}"
    site = path[1]
    feed = f"{origin}/wday/cxs/{match[1]}/{site}"

    def request(endpoint, data=None):
        return opener(Request(endpoint, data=data, headers={
            "User-Agent": USER_AGENT, "Content-Type": "application/json",
        }), timeout=12)

    robots = RobotFileParser()
    try:
        with request(f"{origin}/robots.txt") as response:
            robots.parse(response.read().decode("utf-8", errors="replace").splitlines())
    except HTTPError as exc:
        if exc.code != 404:
            raise
        robots.parse([])
    if not all(robots.can_fetch(USER_AGENT, location) for location in (f"{origin}/{site}/", f"{feed}/jobs")):
        raise PermissionError("Public feed disallowed by robots.txt")

    body = json.dumps({"limit": 20, "offset": 0, "searchText": "", "appliedFacets": {}}).encode()
    with request(f"{feed}/jobs", body) as response:
        listing = json.load(response)
    jobs = []
    seen = set()
    for item in listing["jobPostings"]:
        external_path = item.get("externalPath", "")
        if not re.fullmatch(r"/job/[a-zA-Z0-9_./%-]+", external_path) or ".." in external_path:
            continue
        detail_url = feed + external_path
        if not all(robots.can_fetch(USER_AGENT, location) for location in (detail_url, f"{origin}/{site}{external_path}")):
            continue
        try:
            with request(detail_url) as response:
                job = json.load(response)["jobPostingInfo"]
        except HTTPError as exc:
            if exc.code in (404, 410):
                continue
            raise
        requisition = job.get("jobReqId")
        if requisition and requisition not in seen and job.get("jobDescription"):
            seen.add(requisition)
            jobs.append(job)
            if len(jobs) >= SAMPLE_SIZE:
                break
    return {"listing": listing, "jobs": jobs, "sample_limit": SAMPLE_SIZE}
