"""Lightweight stdlib HTTP server (no framework, no Streamlit — spec item 8).

Routes:
  GET  /                     -> UI
  GET  /api/search?q=        -> company name autocomplete over the 500
  POST /api/find {company}   -> start a run, returns {run_id}
  GET  /api/run?id=          -> progress + results (poll)
"""
import json
import logging
import uuid
from contextlib import closing
import os
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import src.storage.db as db
import src.app.pipeline as pipeline
import src.discovery.providers as providers
from src.ranking import rank, semantic
from src.storage import build
from src.storage.paths import INDEX

LOGGER = logging.getLogger(__name__)
MAX_REQUEST_BYTES = 4096
STATIC_FILES = {
    "/": (INDEX, "text/html; charset=utf-8"),
    "/styles.css": (INDEX.parent / "styles.css", "text/css; charset=utf-8"),
    "/app.js": (INDEX.parent / "app.js", "text/javascript; charset=utf-8"),
}


class Handler(BaseHTTPRequestHandler):
    def _json(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(parsed.query)
        if parsed.path in STATIC_FILES:
            path, content_type = STATIC_FILES[parsed.path]
            body = path.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if parsed.path not in ("/api/search", "/api/run"):
            return self._json(404, {"error": "not found"})
        with closing(db.connect()) as con:
            if parsed.path == "/api/search":
                return self._json(200, db.search_companies(con, qs.get("q", [""])[0]))
            result = pipeline.results(con, qs.get("id", [""])[0])
            return self._json(200 if result else 404, result or {"error": "unknown run"})

    def do_POST(self):
        if urllib.parse.urlparse(self.path).path != "/api/find":
            return self._json(404, {"error": "not found"})
        try:
            length = int(self.headers.get("Content-Length", 0))
        except ValueError:
            return self._json(400, {"error": "invalid content length"})
        if length <= 0 or length > MAX_REQUEST_BYTES:
            return self._json(413 if length > MAX_REQUEST_BYTES else 400, {"error": "invalid body size"})
        try:
            payload = json.loads(self.rfile.read(length))
        except ValueError:
            return self._json(400, {"error": "invalid JSON"})
        company = payload.get("company") if isinstance(payload, dict) else None
        if not isinstance(company, str) or not company.strip():
            return self._json(400, {"error": "company required"})
        with closing(db.connect()) as con:
            selected = db.get_company(con, company.strip())
            if not selected or selected["sno"] is None:
                return self._json(404, {"error": "company is absent from the directory"})
            name = selected["name"]
            scope = payload.get("scope")
            if scope is not None:
                if not isinstance(scope, dict):
                    return self._json(400, {"error": "scope must include kind and id"})
                query_profile, _ = rank.build_pool(con, name)
                scope = next((item for item in pipeline.available_scopes(query_profile)
                              if item["kind"] == scope.get("kind") and item["id"] == scope.get("id")), None)
                if scope is None:
                    return self._json(400, {"error": "scope is absent from the target's documented evidence"})
            run_id = uuid.uuid4().hex[:12]
            pipeline.start_run(con, name, run_id)

        def _worker():
            with closing(db.connect()) as con:
                try:
                    pipeline.run(con, name, run_id, scope=scope)
                except Exception as error:
                    LOGGER.error("Search %s failed (%s)", run_id, type(error).__name__)
                    with con:
                        con.execute(
                            "UPDATE runs SET status='error', blocker=? WHERE id=?",
                            ("Search could not be completed. Try again.", run_id),
                        )

        threading.Thread(target=_worker, daemon=True).start()
        self._json(200, {"run_id": run_id})


def main():
    mode = semantic.selected_mode()
    if mode != "baseline":
        semantic.load_ranker(mode, semantic.model_dir())
    with closing(db.connect()) as con:
        build.load(con)
    port = int(os.environ.get("PORT", 8000))
    print(f"peer-finder on http://localhost:{port}. Ranking: {mode}. {providers.provider_status()}")
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()


if __name__ == "__main__":
    main()
