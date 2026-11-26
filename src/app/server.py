"""Lightweight stdlib HTTP server (no framework, no Streamlit — spec item 8).

Routes:
  GET  /                     -> UI
  GET  /api/search?q=        -> company name autocomplete over the 500
  POST /api/find {company}   -> start a run, returns {run_id}
  GET  /api/run?id=          -> progress + results (poll)
"""
import json
import os
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import src.profiling.catalog as catalog
import src.profiling.company_details as company_details
import src.storage.db as db
import src.app.pipeline as pipeline
import src.discovery.providers as providers
from src.profiling import verified_offerings
from src.ranking import semantic
from src.storage.paths import INDEX, ROOT

def _ensure_directory(con):
    db.load_directory(con)
    company_details.load_details(con)
    reviewed = ROOT / "config/reviewed_company_profiles.json"
    if reviewed.is_file():
        catalog.import_reviewed(con, reviewed)
    verified_offerings.load(con)


class Handler(BaseHTTPRequestHandler):
    def _json(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(parsed.query)
        static_files = {
            "/": (INDEX, "text/html; charset=utf-8"),
            "/styles.css": (INDEX.parent / "styles.css", "text/css; charset=utf-8"),
            "/app.js": (INDEX.parent / "app.js", "text/javascript; charset=utf-8"),
        }
        if parsed.path in static_files:
            path, content_type = static_files[parsed.path]
            body = path.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        con = db.connect()
        if parsed.path == "/api/search":
            self._json(200, db.search_companies(con, qs.get("q", [""])[0]))
        elif parsed.path == "/api/run":
            res = pipeline.results(con, qs.get("id", [""])[0])
            self._json(200 if res else 404, res or {"error": "unknown run"})
        else:
            self._json(404, {"error": "not found"})
        con.close()

    def do_POST(self):
        if urllib.parse.urlparse(self.path).path != "/api/find":
            return self._json(404, {"error": "not found"})
        length = int(self.headers.get("Content-Length", 0))
        payload = json.loads(self.rfile.read(length) or b"{}")
        company = (payload.get("company") or "").strip()
        if not company:
            return self._json(400, {"error": "company required"})
        con = db.connect()
        selected = db.get_company(con, company)
        if not selected or selected["sno"] is None:
            con.close()
            return self._json(404, {"error": f'"{company}" is not in the 500-company directory'})
        import uuid
        run_id = uuid.uuid4().hex[:12]
        pipeline.start_run(con, selected["name"], run_id)
        con.close()

        def _worker():
            c = db.connect()
            try:
                pipeline.run(c, selected["name"], run_id)
            except Exception as e:
                c.execute("UPDATE runs SET status='error', blocker=? WHERE id=?",
                          (f"internal error: {e}", run_id))
                c.commit()
            finally:
                c.close()
        threading.Thread(target=_worker, daemon=True).start()
        self._json(200, {"run_id": run_id})


def main():
    mode = semantic.selected_mode()
    if mode != "baseline":
        semantic.load_ranker(mode, semantic.model_dir())
    con = db.connect()
    _ensure_directory(con)
    con.close()
    port = int(os.environ.get("PORT", 8000))
    print(f"peer-finder on http://localhost:{port}. Ranking: {mode}. {providers.provider_status()}")
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()


if __name__ == "__main__":
    main()
