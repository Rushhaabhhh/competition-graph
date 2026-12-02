"""Optional bounded LLM and web sources for candidate leads."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from .io import host, root_domain, text

_GATEWAY = "https://ai-gateway.vercel.sh/v1/chat/completions"
_GEMINI = "https://generativelanguage.googleapis.com/v1beta/models"
_DEFAULT_GEMINI_MODEL = "gemini-3.1-flash-lite"
_KEYS = {"GEMINI_API_KEY", "GOOGLE_API_KEY", "GEMINI_MODEL", "AI_GATEWAY_API_KEY",
         "AI_GATEWAY_MODEL", "FIRECRAWL_API_KEY"}
_FIRECRAWL = "https://api.firecrawl.dev/v2/search"
_HEADLINE_NOISE = re.compile(r"\b(?:alternative|compare|competitors?|pricing|review|best|top \d+|what is)\b", re.I)


def environment(path=None):
    """Read only supported provider settings from an optional dotenv file."""
    values = {}
    if path is not None:
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            key, _, value = line.strip().partition("=")
            if key in _KEYS:
                values[key] = value.strip().strip("\"'")
    return {**values, **{key: os.environ[key] for key in _KEYS if os.environ.get(key)}}


def _post(url, payload, timeout, token=None, *, gemini_key=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    if gemini_key:
        headers["x-goog-api-key"] = gemini_key
    request = Request(url, json.dumps(payload).encode(), headers=headers)
    with urlopen(request, timeout=timeout) as response:
        data = response.read(2 * 1024 * 1024 + 1)
    if len(data) > 2 * 1024 * 1024:
        raise ValueError("provider response exceeds size budget")
    return json.loads(data)


class Providers:
    """Turn provider responses into untrusted leads with source provenance."""

    def __init__(self, settings):
        self.settings = settings

    @property
    def gemini_key(self):
        return self.settings.get("GEMINI_API_KEY") or self.settings.get("GOOGLE_API_KEY")

    @property
    def gemini_model(self):
        return self.settings.get("GEMINI_MODEL") or _DEFAULT_GEMINI_MODEL

    def enabled(self, route):
        if route == "web":
            return bool(self.settings.get("FIRECRAWL_API_KEY"))
        return bool(self.gemini_key or (
            self.settings.get("AI_GATEWAY_API_KEY") and self.settings.get("AI_GATEWAY_MODEL")
        ))

    def version(self, route):
        if route == "web":
            return "firecrawl-v2"
        if self.gemini_key:
            return "gemini:" + self.gemini_model
        return "gateway:" + self.settings.get("AI_GATEWAY_MODEL", "")

    def llm(self, request, timeout):
        messages = [
            {"role": "system", "content": (
                "Propose up to 12 real businesses whose own offerings can substitute for the supplied "
                "workflows for the same buyers and markets. Prioritize outside names omitted from "
                "already_found. Do not infer company identity from a similar name. Return JSON "
                "{companies:[{name,website,product_url,workflow}]}. Give homepage and product URLs "
                "only when known, otherwise use null. No conclusions or commentary."
            )},
            {"role": "user", "content": json.dumps(request)},
        ]
        if self.gemini_key:
            content = self._gemini(messages, timeout)
        else:
            response = _post(_GATEWAY, {
                "model": self.settings["AI_GATEWAY_MODEL"], "temperature": 0, "max_tokens": 1550,
                "response_format": {"type": "json_object"}, "messages": messages,
            }, timeout, self.settings["AI_GATEWAY_API_KEY"])
            content = response["choices"][0]["message"]["content"]
        document = json.loads(content)
        if not isinstance(document, dict) or not isinstance(document.get("companies"), list):
            raise ValueError("provider response is missing the companies array")
        return [dict(item, route="llm", source_url=None) for item in document["companies"][:12]
                if isinstance(item, dict) and text(item.get("name"))]

    def _gemini(self, messages, timeout):
        model = self.gemini_model
        if not re.fullmatch(r"gemini-[a-zA-Z0-9._-]+", model):
            raise ValueError("GEMINI_MODEL must be a Gemini model ID")
        response = _post(f"{_GEMINI}/{model}:generateContent", {
            "systemInstruction": {"parts": [{"text": messages[0]["content"]}]},
            "contents": [{"role": "user", "parts": [{"text": messages[1]["content"]}]}],
            "generationConfig": {
                "temperature": 0, "maxOutputTokens": 1550, "responseMimeType": "application/json",
            },
        }, timeout, gemini_key=self.gemini_key)
        return "".join(part["text"] for part in response["candidates"][0]["content"]["parts"]
                       if "text" in part and not part.get("thought"))

    def web(self, request, timeout):
        response = _post(_FIRECRAWL, {"query": request["query"], "limit": 12},
                         timeout, self.settings["FIRECRAWL_API_KEY"])
        data = response.get("data") if isinstance(response, dict) else None
        web = data.get("web") if isinstance(data, dict) else None
        if not isinstance(web, list) or not response.get("success"):
            raise ValueError("web provider did not return a successful search result")
        leads = []
        for row in web:
            if not isinstance(row, dict):
                continue
            url, title = row.get("url"), text(row.get("title"))
            domain = host(url)
            if not domain or not isinstance(url, str) or not url.startswith(("https://", "http://")):
                continue
            if request.get("purpose") == "evidence":
                leads.append({"product_url": url})
                continue
            if _HEADLINE_NOISE.search(title):
                continue
            # Search titles such as "Vendor | Product" also require publisher corroboration.
            parts = re.split(r"\s+[|–—-]\s+", title)
            brand = (root_domain(domain) or domain).split(".")[0]
            brand_key = re.sub(r"[^a-z0-9]", "", brand.casefold())
            name = next((part for part in parts if 1 <= len(part.split()) <= 6 and
                         brand_key in re.sub(r"[^a-z0-9]", "", part.casefold())), None)
            if name:
                leads.append({"name": name, "website": "https://" + urlsplit(url).netloc + "/", "product_url": url,
                              "workflow": request.get("workflow"), "route": "web", "source_url": url})
        return leads
