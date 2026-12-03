"""HTTP server: the web application and a small JSON API.

    GET /                     web application (frontend/)
    GET /api/health           status, mode and store counts
    GET /api/companies?q=     name suggestions for the search box
    GET /api/search?q=        competitor report for one company

Online mode is progressive: a request answers immediately from stored evidence (or the
cached online result) and queues the online refinement (web discovery, AI judge,
importance ranking) on a background worker with its own database connection. The client
polls while `refinement == "running"`; the refined report replaces the quick one.
"""

import json
import queue
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from ..config import FRONTEND

STATIC = {
    "/": ("index.html", "text/html"),
    "/index.html": ("index.html", "text/html"),
    "/styles.css": ("styles.css", "text/css"),
    "/app.js": ("app.js", "application/javascript"),
}
SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; base-uri 'none'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
}
MAX_QUERY = 200


class Refiner:
    """One background worker running online searches; duplicate requests are merged."""

    def __init__(self, make_engine):
        self.make_engine = make_engine
        self.jobs = queue.Queue()
        self.pending, self.failed = set(), {}
        self.lock = threading.Lock()
        threading.Thread(target=self._run, name="refiner", daemon=True).start()

    @staticmethod
    def _key(query):
        return query.strip().lower()

    def submit(self, query):
        key = self._key(query)
        with self.lock:
            if key in self.pending:
                return
            self.pending.add(key)
            self.failed.pop(key, None)
        self.jobs.put(query)

    def status(self, query):
        key = self._key(query)
        with self.lock:
            return ("running" if key in self.pending else None), self.failed.get(key)

    def _run(self):
        engine = self.make_engine()  # created in this thread: its own SQLite connection
        while True:
            query = self.jobs.get()
            key = self._key(query)
            try:
                engine.search(query)
            except LookupError as error:
                with self.lock:
                    self.failed[key] = str(error)
            except Exception as error:  # keep serving; report the failure to the client
                print(f"refinement failed for {query!r}: {type(error).__name__}: {error}", file=sys.stderr)
                with self.lock:
                    self.failed[key] = "online refinement failed"
            finally:
                with self.lock:
                    self.pending.discard(key)


def serve(engine, host="127.0.0.1", port=8000, make_online_engine=None):
    lock = threading.Lock()  # the foreground engine's SQLite connection is used serially
    refiner = Refiner(make_online_engine) if make_online_engine else None
    peeker = {}
    started = time.time()

    def online_peek(query):
        """Cached online result, if any (a cache read on the foreground connection)."""
        if "engine" not in peeker:
            peeker["engine"] = make_online_engine(engine.store)
        return peeker["engine"].peek(query)

    def respond(query):
        if refiner is None:
            with lock:
                return engine.search(query), None
        state, error = refiner.status(query)
        if state is None:
            with lock:
                refined = online_peek(query)
            if refined:
                return refined, "complete"
        try:
            with lock:
                quick = engine.search(query)
        except LookupError:
            # Not in the data yet: only the online path (cold start) can find it.
            if error:
                raise LookupError(error)
            refiner.submit(query)
            return {"query": query, "results": [], "cold_start": True}, "running"
        if state is None and not error:
            refiner.submit(query)
            state = "running"
        return quick, ("failed" if error else state)

    class Handler(BaseHTTPRequestHandler):
        server_version = "compete"
        sys_version = ""

        def _send(self, status, body, content_type="application/json", cache="no-store"):
            data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False, default=str).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", content_type + "; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", cache)
            for name, value in SECURITY_HEADERS.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            parts = urlsplit(self.path)
            params = {k: v[0][:MAX_QUERY] for k, v in parse_qs(parts.query).items()}
            try:
                if parts.path in STATIC:
                    name, kind = STATIC[parts.path]
                    return self._send(200, (FRONTEND / name).read_bytes(), kind, cache="no-cache")
                if parts.path == "/api/health":
                    with lock:
                        companies = engine.store.count("company")
                    return self._send(200, {"status": "ok", "mode": "online" if refiner else "offline",
                                            "companies": companies, "uptime_seconds": round(time.time() - started)})
                if parts.path == "/api/companies":
                    with lock:
                        return self._send(200, engine.store.search_names(params.get("q", ""), 12))
                if parts.path == "/api/search":
                    query = params.get("q", "").strip()
                    if not query:
                        return self._send(400, {"error": "Enter a company name or website."})
                    try:
                        report, state = respond(query)
                    except LookupError:
                        hint = "" if refiner else " Live web research is off, so only companies already in the data can be searched."
                        return self._send(404, {"error": f"We couldn't find “{query}”. Check the spelling or try the company's website (for example example.com).{hint}"})
                    return self._send(200, {**report, "refinement": state})
                return self._send(404, {"error": "Not found"})
            except Exception as error:  # never leak internals to the client
                print(f"{self.path}: {type(error).__name__}: {error}", file=sys.stderr)
                return self._send(500, {"error": "Something went wrong. Please try again."})

        def log_message(self, fmt, *args):
            if args and str(args[1]).startswith(("4", "5")):
                sys.stderr.write("%s %s\n" % (self.log_date_time_string(), fmt % args))

    server = ThreadingHTTPServer((host, port), Handler)
    server.daemon_threads = True
    mode = "online (progressive)" if refiner else "offline"
    print(f"Serving on http://{host}:{port}  [{mode}]")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
