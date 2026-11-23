"""Serve the competition graph's local browser interface."""
import argparse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import sqlite3
import sys
from urllib.parse import parse_qs, urlsplit


ROOT = Path(__file__).resolve().parent
spec = spec_from_file_location("competition_demo", ROOT / "demo-standalone.py")
demo = module_from_spec(spec)
sys.modules[spec.name] = demo
spec.loader.exec_module(demo)

ASSETS = {
    "/": ("index.html", "text/html"),
    "/styles.css": ("styles.css", "text/css"),
    "/app.js": ("app.js", "text/javascript"),
}


class Handler(BaseHTTPRequestHandler):
    def send_body(self, status, mime, body):
        self.send_response(status)
        self.send_header("Content-Type", f"{mime}; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, status, payload):
        self.send_body(status, "application/json", json.dumps(payload, ensure_ascii=False).encode())

    def do_GET(self):
        request = urlsplit(self.path)
        if request.path in ASSETS:
            filename, mime = ASSETS[request.path]
            self.send_body(HTTPStatus.OK, mime, (ROOT / "web" / filename).read_bytes())
        elif request.path == "/api/lookup":
            self.lookup(parse_qs(request.query))
        else:
            self.send_error(HTTPStatus.NOT_FOUND)

    def lookup(self, params):
        name, role, city = (params.get(key, [""])[0].strip() for key in ("company", "role", "city"))
        if not demo.key(name) or any(len(value) > 200 for value in (name, role, city)):
            self.send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid_search"})
            return
        try:
            result = demo.filter_talent(demo.lookup(self.server.database, name), role, city)
        except sqlite3.Error as error:
            self.log_error("Snapshot query failed: %s", error)
            self.send_json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "snapshot_unavailable"})
            return

        result.pop("_all_talent_matches", None)
        status = {
            "company_not_found": HTTPStatus.NOT_FOUND,
            "ambiguous_company": HTTPStatus.CONFLICT,
        }.get(result.get("error"), HTTPStatus.OK)
        self.send_json(status, result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--db", type=Path, default=demo.DEFAULT_DB)
    args = parser.parse_args()
    if not args.db.is_file():
        parser.error("Snapshot missing. Run python3 demo-standalone.py build first.")
    with ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
        server.database = args.db.resolve()
        print(f"Competition Graph is available at http://127.0.0.1:{server.server_port}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
