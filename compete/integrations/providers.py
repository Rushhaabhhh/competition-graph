"""Provider layer: LLMs, web search and a polite crawler behind one fault-tolerant API.

Every provider call is cached, budgeted, retried with backoff and guarded by a circuit
breaker. A failure raises ProviderError; callers turn it into an UNVERIFIED reason code,
never into an accept or a reject.
"""

import hashlib
import json
import random
import re
import socket
import threading
import time
import urllib.error
import urllib.request
import urllib.robotparser
from urllib.parse import quote, urlsplit

from ..core import text
from ..config import environment, fingerprint


class ProviderError(Exception):
    def __init__(self, provider, kind, message="", retryable=True):
        super().__init__(f"{provider}: {kind} {message}".strip())
        self.provider, self.kind, self.retryable = provider, kind, retryable


class BudgetExhausted(ProviderError):
    def __init__(self, resource):
        super().__init__(resource, "budget_exhausted", retryable=True)


class Budget:
    """Per-search caps on paid or slow work. Exhaustion is reported, not hidden."""

    def __init__(self, limits):
        self.limits = dict(limits)
        self.used = {key: 0 for key in limits}
        self.started = time.monotonic()
        self.lock = threading.Lock()

    def take(self, resource):
        with self.lock:
            if resource in self.limits and self.used[resource] >= self.limits[resource]:
                raise BudgetExhausted(resource)
            if self.expired():
                raise BudgetExhausted("seconds")
            self.used[resource] = self.used.get(resource, 0) + 1

    def expired(self):
        return time.monotonic() - self.started > self.limits.get("seconds", 1e9)

    def left(self, resource):
        return self.limits.get(resource, 0) - self.used.get(resource, 0)

    def report(self):
        return {"used": dict(self.used), "limits": dict(self.limits)}


def _http(method, url, headers=None, body=None, timeout=30, retries=2, provider="http"):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = dict(headers or {})
    if data is not None:
        headers.setdefault("Content-Type", "application/json")
    last = None
    for attempt in range(retries + 1):
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.status, dict(response.headers), response.read()
        except urllib.error.HTTPError as error:
            status = error.code
            if status == 429:
                # Rate limited: wait as told (bounded), then retry; reported as rate_limited.
                last = ProviderError(provider, "rate_limited", "HTTP 429")
                if attempt < retries:
                    try:
                        wait = float(error.headers.get("Retry-After") or 0)
                    except (TypeError, ValueError):
                        wait = 0.0
                    time.sleep(min(20.0, max(wait, 2.0 * 2**attempt)) + random.random())
                continue
            if status in (401, 403):
                raise ProviderError(provider, "auth", f"HTTP {status}", retryable=False)
            if status == 402:
                raise ProviderError(provider, "quota", "HTTP 402", retryable=False)
            if status not in (408, 409, 425, 429) and status < 500:
                raise ProviderError(provider, "bad_request", f"HTTP {status}", retryable=False)
            last = ProviderError(provider, "outage", f"HTTP {status}")
        except (urllib.error.URLError, socket.timeout, ConnectionError, TimeoutError) as error:
            last = ProviderError(provider, "outage", type(error).__name__)
        if attempt < retries:
            time.sleep(min(8.0, 0.5 * 2**attempt + random.random() * 0.25))
    raise last


def parse_json(raw):
    """Parse a model reply that should be JSON, tolerating code fences and prose."""
    if isinstance(raw, (dict, list)):
        return raw
    textual = str(raw).strip()
    textual = re.sub(r"^```(?:json)?\s*|\s*```$", "", textual)
    try:
        return json.loads(textual)
    except ValueError:
        match = re.search(r"\{.*\}|\[.*\]", textual, re.DOTALL)
        if match:
            return json.loads(match.group(0))
        raise


def as_object(result, key=None):
    """Models sometimes return a bare list or wrap the object in a list; normalise to a dict."""
    if isinstance(result, dict):
        return result
    if isinstance(result, list):
        if key and all(isinstance(x, dict) for x in result) and not (len(result) == 1 and key in result[0]):
            return {key: result}
        if result and isinstance(result[0], dict):
            return result[0]
    return {}


class Breaker:
    """Circuit breaker persisted in the cache so a dead provider is skipped across runs."""

    def __init__(self, store, failures, cooldown):
        self.store, self.failures, self.cooldown = store, failures, cooldown
        self.lock = threading.Lock()

    def open(self, name):
        state = self.store.get("breaker", name) or {}
        return state.get("open_until", 0) > time.time()

    def record(self, name, ok, kind=None):
        with self.lock:
            state = self.store.get("breaker", name) or {"fails": 0}
            if ok:
                state = {"fails": 0}
            elif kind == "rate_limited":
                return
            else:
                state["fails"] = state.get("fails", 0) + 1
                if kind in ("auth", "quota") or state["fails"] >= self.failures:
                    state["open_until"] = time.time() + self.cooldown
                    state["fails"] = 0
            self.store.put("breaker", name, state, self.cooldown * 4)


# ------------------------------------------------------------------ LLM adapters
class AnthropicLLM:
    name = "anthropic"
    strong_purposes = set()

    def __init__(self, env, config):
        import anthropic  # optional dependency: pip install anthropic

        self.anthropic = anthropic
        self.client = anthropic.Anthropic(api_key=env.get("ANTHROPIC_API_KEY"), timeout=config["timeout"] * 4, max_retries=config["retries"])
        self.model = env.get("ANTHROPIC_MODEL") or config["anthropic_model"]
        self.effort = env.get("ANTHROPIC_EFFORT") or config.get("anthropic_effort", "low")

    def complete(self, system, user, purpose=None):
        anthropic = self.anthropic
        try:
            response = self.client.beta.messages.create(
                model=self.model,
                max_tokens=16000,
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
                output_config={"effort": self.effort},
                system=system,
                messages=[{"role": "user", "content": user}],
            )
        except anthropic.AuthenticationError:
            raise ProviderError(self.name, "auth", retryable=False)
        except anthropic.PermissionDeniedError:
            raise ProviderError(self.name, "auth", retryable=False)
        except anthropic.RateLimitError:
            raise ProviderError(self.name, "outage", "rate limited")
        except anthropic.BadRequestError as error:
            raise ProviderError(self.name, "bad_request", str(error.message)[:200], retryable=False)
        except anthropic.APIStatusError as error:
            raise ProviderError(self.name, "outage", f"HTTP {error.status_code}")
        except anthropic.APIConnectionError:
            raise ProviderError(self.name, "outage", "connection")
        if response.stop_reason == "refusal":
            raise ProviderError(self.name, "refusal", retryable=False)
        return "".join(block.text for block in response.content if block.type == "text")


class GeminiLLM:
    name = "gemini"

    def __init__(self, env, config):
        self.key = env.get("GEMINI_API_KEY") or env.get("GOOGLE_API_KEY")
        if not self.key:
            raise KeyError("GEMINI_API_KEY")
        self.model = env.get("GEMINI_MODEL") or config["gemini_model"]
        self.strong_model = env.get("GEMINI_STRONG_MODEL") or config.get("gemini_strong_model") or self.model
        self.strong_purposes = set(config.get("strong_purposes", []))
        self.fallbacks = list(config.get("gemini_fallback_models", []))
        self._cooling = {}
        self.config = config

    def complete(self, system, user, purpose=None):
        """Try the preferred model, then the fallback chain: a rate-limited or overloaded
        model is skipped immediately instead of waiting out its back-off."""
        first = self.strong_model if purpose in self.strong_purposes else self.model
        chain = list(dict.fromkeys([first, self.model, *self.fallbacks]))
        last = None
        for model in chain:
            if self._cooling.get(model, 0) > time.time():
                continue
            try:
                return self._complete(model, system, user)
            except ProviderError as error:
                if error.kind not in ("outage", "rate_limited", "bad_request"):
                    raise
                if error.kind == "rate_limited":
                    self._cooling[model] = time.time() + 60  # skip this model for a minute
                last = error
        raise last or ProviderError(self.name, "rate_limited", "all models cooling down")

    def _complete(self, model, system, user):
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{quote(model)}:generateContent"
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {"responseMimeType": "application/json", "temperature": 0},
        }
        _, _, raw = _http("POST", url, {"x-goog-api-key": self.key}, body, self.config.get("llm_timeout", 25),
                          self.config.get("llm_retries", 1), self.name)
        payload = json.loads(raw)
        try:
            parts = payload["candidates"][0]["content"]["parts"]
        except (KeyError, IndexError, TypeError):
            raise ProviderError(self.name, "bad_output", "no candidates", retryable=False)
        return "".join(part.get("text", "") for part in parts)


class GatewayLLM:
    """Any OpenAI-compatible chat-completions gateway (for example a hosted AI gateway)."""

    name = "gateway"

    def __init__(self, env, config):
        self.key = env["AI_GATEWAY_API_KEY"]
        self.model = env["AI_GATEWAY_MODEL"]
        self.url = env.get("AI_GATEWAY_URL") or config["gateway_url"]
        self.config = config

    def complete(self, system, user, purpose=None):
        body = {
            "model": self.model,
            "temperature": 0,
            "response_format": {"type": "json_object"},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        }
        _, _, raw = _http("POST", self.url, {"Authorization": f"Bearer {self.key}"}, body, self.config["timeout"], self.config["retries"], self.name)
        try:
            return json.loads(raw)["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError, ValueError):
            raise ProviderError(self.name, "bad_output", "no choices", retryable=False)


# ------------------------------------------------------------------ search adapters
class FirecrawlSearch:
    name = "firecrawl"

    def __init__(self, env, config):
        self.key = env["FIRECRAWL_API_KEY"]
        self.config = config

    def search(self, query, limit, scrape=True):
        body = {"query": query, "limit": limit}
        if scrape:
            body["scrapeOptions"] = {"formats": ["markdown"], "onlyMainContent": True}
        _, _, raw = _http("POST", "https://api.firecrawl.dev/v2/search", {"Authorization": f"Bearer {self.key}"}, body, self.config["timeout"] * 2, self.config["retries"], self.name)
        payload = json.loads(raw)
        data = payload.get("data")
        rows = data.get("web", []) if isinstance(data, dict) else data or []
        return [
            {
                "title": row.get("title") or (row.get("metadata") or {}).get("title", ""),
                "url": row.get("url") or (row.get("metadata") or {}).get("sourceURL"),
                "snippet": row.get("description", ""),
                "text": (row.get("markdown") or "")[:60000] if scrape else "",
            }
            for row in rows
            if isinstance(row, dict)
        ]


class BraveSearch:
    name = "brave"

    def __init__(self, env, config):
        self.key = env["BRAVE_API_KEY"]
        self.config = config

    def search(self, query, limit, scrape=True):
        url = f"https://api.search.brave.com/res/v1/web/search?q={quote(query)}&count={min(limit, 20)}"
        _, _, raw = _http("GET", url, {"X-Subscription-Token": self.key, "Accept": "application/json"}, None, self.config["timeout"], self.config["retries"], self.name)
        rows = (json.loads(raw).get("web") or {}).get("results", [])
        return [{"title": r.get("title", ""), "url": r.get("url"), "snippet": text.clean(r.get("description", "")), "text": ""} for r in rows]


LLM_ADAPTERS = {"anthropic": AnthropicLLM, "gemini": GeminiLLM, "gateway": GatewayLLM}
SEARCH_ADAPTERS = {"firecrawl": FirecrawlSearch, "brave": BraveSearch}


class Providers:
    """Fallback chains for LLM and search plus a robots-aware fetcher, all cached."""

    def __init__(self, store, config, online=True, env=None, llms=None, searchers=None, crawl=True):
        self.store = store
        self.config = config
        self.pconf = config["providers"]
        self.online = online
        self.crawl = crawl
        self.ttl = {k: v * 86400 for k, v in config["ttl_days"].items()}
        self.breaker = Breaker(store, self.pconf["breaker_failures"], self.pconf["breaker_cooldown"])
        self.errors = []
        self.calls = {}
        self.unavailable = {}
        self._robots = {}
        self._last_hit = {}
        self._lock = threading.Lock()
        env = environment() if env is None else env
        self.llms = llms if llms is not None else self._build(LLM_ADAPTERS, self.pconf["llm_order"], env)
        self.searchers = searchers if searchers is not None else self._build(SEARCH_ADAPTERS, self.pconf["search_order"], env)

    def _build(self, adapters, order, env):
        built = []
        if not self.online:
            return built
        for name in order:
            try:
                built.append(adapters[name](env, self.pconf))
            except KeyError as missing:
                self.unavailable[name] = f"missing setting {missing}"
            except ImportError:
                self.unavailable[name] = "optional package not installed"
        return built

    def doctor(self):
        """Configuration and one minimal live call per configured provider."""
        report = {"unavailable": dict(self.unavailable), "llm": {}, "search": {}}
        budget = Budget({"llm_calls": 5, "web_searches": 5, "seconds": 120})
        for provider in self.llms:
            try:
                parse_json(provider.complete("Return JSON only.", 'Reply with {"ok": true}.', "propose"))
                report["llm"][provider.name] = "ok"
            except (ProviderError, ValueError) as error:
                report["llm"][provider.name] = str(error)
        for provider in self.searchers:
            try:
                rows = provider.search("example company competitors", 1, False)
                report["search"][provider.name] = f"ok ({len(rows)} result)"
            except (ProviderError, ValueError) as error:
                report["search"][provider.name] = str(error)
        del budget
        return report

    @property
    def has_llm(self):
        return self.online and any(not self.breaker.open(p.name) for p in self.llms)

    @property
    def has_search(self):
        return self.online and any(not self.breaker.open(p.name) for p in self.searchers)

    def _count(self, key):
        with self._lock:
            self.calls[key] = self.calls.get(key, 0) + 1

    def _error(self, error):
        with self._lock:
            label = f"{error.provider}: {error.kind}" + (f" ({error.args[0].split(error.kind, 1)[-1].strip()})" if error.args and error.kind in error.args[0] and error.args[0].split(error.kind, 1)[-1].strip() else "")
            if label not in self.errors:
                self.errors.append(label)

    # ---------------- LLM
    def llm_json(self, system, user, budget, purpose="llm"):
        """Return parsed JSON from the first healthy model; cached by prompt."""
        strong = purpose in set(self.pconf.get("strong_purposes", []))
        key = fingerprint([system, user, self.pconf.get("gemini_strong_model") if strong else None])
        cached = self.store.get("llm", key)
        if cached is not None:
            self._count(purpose + ":cache")
            return cached
        if not self.online:
            raise ProviderError("llm", "offline", retryable=False)
        last = ProviderError("llm", "unavailable", "no LLM provider configured", retryable=False)
        for provider in self.llms:
            if self.breaker.open(provider.name):
                last = ProviderError(provider.name, "circuit_open")
                continue
            budget.take("llm_calls")
            self._count(purpose + ":" + provider.name)
            try:
                result = parse_json(provider.complete(system, user, purpose))
            except ProviderError as error:
                self.breaker.record(provider.name, False, error.kind)
                self._error(error)
                last = error
                continue
            except ValueError:
                error = ProviderError(provider.name, "bad_output", "invalid JSON", retryable=False)
                self._error(error)
                last = error
                continue
            self.breaker.record(provider.name, True)
            return self.store.put("llm", key, result, self.ttl["llm"])
        raise last

    # ---------------- search
    def search(self, query, budget, limit=8, scrape=True):
        key = fingerprint([query, limit, scrape])
        cached = self.store.get("search", key)
        if cached is not None:
            self._count("search:cache")
            return cached
        if not self.online:
            raise ProviderError("search", "offline", retryable=False)
        last = ProviderError("search", "unavailable", "no search provider configured", retryable=False)
        for provider in self.searchers:
            if self.breaker.open(provider.name):
                last = ProviderError(provider.name, "circuit_open")
                continue
            budget.take("web_searches")
            self._count("search:" + provider.name)
            try:
                rows = [row for row in provider.search(query, limit, scrape) if row.get("url")]
            except (ProviderError, ValueError) as error:
                error = error if isinstance(error, ProviderError) else ProviderError(provider.name, "bad_output")
                self.breaker.record(provider.name, False, error.kind)
                self._error(error)
                last = error
                continue
            self.breaker.record(provider.name, True)
            return self.store.put("search", key, rows, self.ttl["search"])
        raise last

    # ---------------- crawler
    def _allowed(self, url):
        parts = urlsplit(url)
        base = f"{parts.scheme}://{parts.netloc}"
        if base not in self._robots:
            parser = urllib.robotparser.RobotFileParser()
            try:
                _, _, raw = _http("GET", base + "/robots.txt", {"User-Agent": self.pconf["user_agent"]}, None, 8, 0, "robots")
                parser.parse(raw.decode("utf-8", "ignore").splitlines())
            except ProviderError as error:
                # 4xx robots means no restrictions; an outage means do not crawl now.
                parser.parse([] if error.kind in ("bad_request", "auth") else ["User-agent: *", "Disallow: /"])
            self._robots[base] = parser
        return self._robots[base].can_fetch(self.pconf["user_agent"], url)

    def fetch(self, url, budget, company_id=None):
        """Fetch one page politely; returns the stored page row or None."""
        if not url or not url.startswith(("http://", "https://")):
            return None
        stored = self.store.page(url)
        if stored and stored["fetched_at"] > time.time() - self.ttl["page"]:
            self._count("fetch:cache")
            return stored if stored["status"] == 200 else None
        if not (self.online and self.crawl):
            return None
        if not self._allowed(url):
            self._count("fetch:robots_blocked")
            return None
        budget.take("page_fetches")
        domain = text.root_domain(url)
        with self._lock:
            wait = self._last_hit.get(domain, 0) + self.pconf["per_domain_delay"] - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        with self._lock:
            self._last_hit[domain] = time.monotonic()
        self._count("fetch")
        try:
            status, headers, raw = _http(
                "GET", url,
                {"User-Agent": self.pconf["user_agent"], "Accept": "text/html,application/xhtml+xml"},
                None, self.pconf["timeout"], 1, "fetch",
            )
        except ProviderError as error:
            self.store.save_page(url, company_id, 0 if error.retryable else 404, "", "", None)
            return None
        content_type = headers.get("Content-Type", headers.get("content-type", ""))
        if "html" not in content_type and "text" not in content_type:
            return None
        markup = raw[: self.pconf["max_page_bytes"]].decode("utf-8", "ignore")
        page = text.html_to_page(markup, url)
        body = "\n".join(filter(None, [page["description"], page["text"]]))[:80000]
        digest = hashlib.sha256(body.encode("utf-8")).hexdigest()[:20]
        self.store.save_page(url, company_id, status, page["title"], body, digest)
        row = self.store.page(url)
        row["links"] = page["links"]
        return row
