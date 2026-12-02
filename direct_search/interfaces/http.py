"""Serve the static interface and read the existing search API."""

import json
import sqlite3
from contextlib import closing
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlsplit

from ..engine import Engine
from ..store import ROOT, companies, connect


class Handler(BaseHTTPRequestHandler):
    """Serve the application assets and the two read-only HTTP routes."""

    def send(self, status, data, kind="application/json"):
        payload = (
            json.dumps(data, default=str).encode()
            if kind == "application/json"
            else data
        )
        self.send_response(status)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        url = urlsplit(self.path)
        files = {
            "/": ("index.html", "text/html"),
            "/styles.css": ("styles.css", "text/css"),
            "/app.js": ("app.js", "text/javascript"),
        }
        if url.path in files:
            name, kind = files[url.path]
            return self.send(200, (ROOT / "web" / name).read_bytes(), kind)
        with closing(connect()) as db:
            if url.path == "/api/companies":
                return self.send(200, companies(db))
            if url.path == "/api/search":
                query = parse_qs(url.query)
                company = query.get("id", [""])[0]
                fresh = query.get("fresh") == ["1"]
                try:
                    with closing(Engine(db, self.server.online)) as engine:
                        return self.send(200, engine.search(company, fresh=fresh))
                except ValueError as exc:
                    return self.send(400, {"error": str(exc)})
                except (OSError, sqlite3.Error, KeyError, TypeError, RuntimeError):
                    self.log_error("Search failed for the requested ID")
                    return self.send(
                        500,
                        {
                            "error": "Search failed. Check the local database and provider settings."
                        },
                    )
        self.send(404, {"error": "Unknown endpoint"})


def serve(port: int, *, online: bool) -> None:
    """Run the local HTTP server with optional online discovery."""
    with HTTPServer(("127.0.0.1", port), Handler) as server:
        server.online = online
        print(f"http://127.0.0.1:{port}", flush=True)
        server.serve_forever()
