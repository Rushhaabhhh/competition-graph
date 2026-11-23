"""Loopback service for standalone lookup and the scoped bundle contract."""
from contextlib import closing
from errno import EADDRINUSE
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import sqlite3
from urllib.parse import parse_qs, urlsplit

from .releases import Release
from .simulator import simulate


def serve(root, version, port, demo_candidates=None):
    web_root = Path(__file__).with_name("web")
    assets = {url: ((web_root / filename).read_bytes(), mime) for url, (filename, mime) in {
        "/": ("index.html", "text/html; charset=utf-8"),
        "/styles.css": ("styles.css", "text/css; charset=utf-8"),
        "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    }.items()}
    routes = {"/v1/competitors": "competitors", "/v1/hiring-context": "context"}

    class Handler(BaseHTTPRequestHandler):
        def respond(self, status, payload):
            self.send_body(status, json.dumps(payload, ensure_ascii=False).encode(), "application/json; charset=utf-8")

        def send_body(self, status, body, mime):
            self.send_response(status)
            self.send_header("Content-Type", mime)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'self'; object-src 'none'; frame-ancestors 'none'")
            self.send_header("Content-Length", len(body))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            route = urlsplit(self.path)
            if route.path in assets:
                self.send_body(200, *assets[route.path])
                return
            if route.path not in {*routes, "/healthz", "/v1/simulate"}:
                self.respond(404, {"error": "not_found"})
                return
            try:
                query = parse_qs(route.query, keep_blank_values=True, max_num_fields=12)
                if any(len(values) != 1 for values in query.values()):
                    raise ValueError("Duplicate query parameter")
                params = {name: values[0] for name, values in query.items()}
                with closing(Release(root, version)) as release:
                    if route.path == "/healthz":
                        result = release.metadata()
                    else:
                        if not params.get("company"):
                            raise ValueError("Company is required")
                        if "limit" in params:
                            params["limit"] = int(params["limit"])
                        if route.path == "/v1/simulate":
                            if "deadline_ms" in params:
                                raise ValueError("The service owns the deadline")
                            result = simulate(release, demo_candidates, **params)
                        else:
                            result = getattr(release, routes[route.path])(**params)
                status = {"company_not_found": 404, "ambiguous_company": 409, "simulator_unavailable": 503}.get(result.get("error"), 200)
                self.respond(status, result)
            except (ValueError, TypeError):
                self.respond(400, {"error": "invalid_request"})
            except (OSError, sqlite3.Error):
                self.respond(503, {"error": "snapshot_unavailable"})

        def log_message(self, format, *args):
            # Request URLs can contain confidential account or company metadata.
            pass

    with closing(Release(root, version)):
        pass
    try:
        server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    except OSError as error:
        if error.errno == EADDRINUSE:
            raise ValueError(f"Port {port} is already in use. Stop the previous server or choose another --port.") from error
        raise
    with server:
        print(f"Open the Competition Graph at http://127.0.0.1:{server.server_port}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
