"""Optional bounded live evidence capture for one resolved company."""

from __future__ import annotations

import ipaddress
import socket
import time
from datetime import datetime, timezone
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from urllib.robotparser import RobotFileParser

from .io import first_party, host

AGENT = "CompanyDataSpine/1.0"


def _check(domain, url):
    parsed = urlsplit(url)
    if parsed.scheme not in ("http", "https") or not first_party(domain, url):
        raise ValueError("URL must be on the selected company's verified domain")
    addresses = {r[4][0] for r in socket.getaddrinfo(parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)}
    if not addresses or any(not ipaddress.ip_address(address).is_global for address in addresses):
        raise ValueError("company URL must resolve only to public IP addresses")


def page(domain, url, *, timeout=10):
    """Fetch one first-party page after checking the robots policy."""
    class SamePartyRedirect(HTTPRedirectHandler):
        def redirect_request(self, request, response, code, message, headers, newurl):
            raise ValueError("capture the canonical URL directly so its robots policy can be checked")

    opener = build_opener(SamePartyRedirect())
    deadline = time.monotonic() + timeout

    def get(address, limit):
        _check(domain, address)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("page budget elapsed")
        with opener.open(Request(address, headers={"User-Agent": AGENT}), timeout=remaining) as response:
            payload = response.read(limit + 1)
            if len(payload) > limit:
                raise ValueError("response exceeds the capture size budget")
            return response.geturl(), response.headers.get_content_type(), payload

    robot_url = urljoin(url, "/robots.txt")
    _, _, robots = get(robot_url, 512 * 1024)
    policy = RobotFileParser(robot_url)
    policy.parse(robots.decode(errors="replace").splitlines())
    if not policy.can_fetch(AGENT, url) or policy.crawl_delay(AGENT) or policy.request_rate(AGENT):
        raise ValueError("robots policy disallows this bounded refresh")
    final, mime, html = get(url, 4 * 1024 * 1024)
    if host(url) != host(final) or not policy.can_fetch(AGENT, final) or mime not in ("text/html", "application/xhtml+xml"):
        raise ValueError("capture needs robots permission and HTML on the original host")
    observed = datetime.now(timezone.utc).date().isoformat()
    return {"url": final, "observed_on": observed, "source": "live_first_party", "version": observed,
            "html": html.decode(errors="replace")}
