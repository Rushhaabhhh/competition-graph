"""Synthetic LinkedIn/Ziplabs-style rows spanning unrelated industries, plus fake providers."""

import json
import tempfile
from pathlib import Path

from compete.config import load
from compete.integrations.providers import ProviderError, Providers
from compete.core.store import Store


def row(slug, name, about, industries, specialties="", website=None, country="US", employees=500, similar=(), locations=()):
    return {
        "id": slug, "company_id": abs(hash(slug)) % 10**8, "name": name, "url": f"https://www.linkedin.com/company/{slug}",
        "description": name, "about": about, "specialties": specialties, "industries": [{"name": i} for i in industries],
        "website": website or f"https://www.{slug}.com", "country_code": country, "employees_in_linkedin": employees,
        "similar": [{"name": s, "url": f"https://www.linkedin.com/company/{s.lower().replace(' ', '-')}"} for s in similar],
        "formatted_locations": list(locations),
    }


DESIGN = "Design Services"
SOFTWARE = "Software Development"
ROWS = [
    # creative software
    row("pixelforge", "PixelForge", "PixelForge is photo editing software. Edit photos with layers, masks and retouching tools, and create graphic designs from templates.", [SOFTWARE], "photo editing, image retouching, graphic design templates", employees=20000),
    row("canvasly", "Canvasly", "Canvasly lets teams create branded graphic designs from templates and edit photos online with layers and filters.", [SOFTWARE], "graphic design, design templates, photo editing", similar=["PixelForge"]),
    row("rasterpro", "RasterPro", "RasterPro photo editing software for photographers: layers, masks, RAW retouching and image editing tools.", [SOFTWARE], "photo editing, raw processing, retouching"),
    row("vectory", "Vectory", "Vectory is vector illustration and graphic design software with templates for brand assets.", [SOFTWARE], "vector illustration, graphic design"),
    row("snapedit", "SnapEdit", "SnapEdit is an online photo editor app to edit photos, remove backgrounds and retouch images with layers.", [SOFTWARE], "photo editor, image editing"),
    # the classic false positive: same domain words, different business
    row("designjobs", "Design Jobs Hub", "Design Jobs Hub is a job board for designers. Post a job, find graphic design jobs and reach design job seekers. Photo editing and retouching vacancies daily.", ["Staffing and Recruiting"], "design jobs, job listings, graphic design careers"),
    row("designweekly", "Design Weekly", "Design Weekly is an online magazine and newsletter covering graphic design, photo editing tips and creative industry news.", ["Online Audio and Video Media"], "design news, magazine"),
    # accounting software
    row("ledgerly", "Ledgerly", "Ledgerly is accounting software for small businesses: invoicing, bookkeeping, expense tracking and tax reports.", [SOFTWARE], "accounting software, invoicing, bookkeeping", employees=3000),
    row("booksmart", "BookSmart", "BookSmart cloud accounting software helps small businesses with bookkeeping, invoicing and payroll.", [SOFTWARE], "cloud accounting, bookkeeping, invoicing, payroll"),
    row("taxwise", "TaxWise", "TaxWise accounting and tax software: bookkeeping, invoicing, expense tracking for small businesses and accountants.", [SOFTWARE], "tax software, bookkeeping, expense tracking"),
    row("numbercrunch", "NumberCrunch Consulting", "NumberCrunch is an accounting consulting firm providing bookkeeping services and tax advisory to small businesses.", ["Accounting"], "bookkeeping services, tax advisory, consulting"),
    # local mobility
    row("zipride", "ZipRide", "ZipRide: book a bike taxi or cab ride in minutes. Bike taxi rides across Pune and Mumbai.", ["Technology, Information and Internet"], "bike taxi, ride hailing", country="IN", locations=["Pune, Maharashtra, India", "Mumbai, Maharashtra, India"]),
    row("motogo", "MotoGo", "MotoGo lets riders book a bike taxi ride. Our bike taxi rides operate in Pune and Bengaluru.", ["Technology, Information and Internet"], "bike taxi, ride booking", country="IN", locations=["Pune, Maharashtra, India", "Bengaluru, Karnataka, India"]),
    row("cityhop", "CityHop", "CityHop: book a bike taxi ride in Jakarta. Bike taxi and cab rides near you.", ["Technology, Information and Internet"], "bike taxi, ride hailing", country="ID", locations=["Jakarta, Indonesia"]),
    # a multi-product company: photo editing AND accounting
    row("omniworks", "OmniWorks", "OmniWorks sells two products: photo editing software with layers and retouching tools, and accounting software for small businesses with invoicing and bookkeeping.", [SOFTWARE], "photo editing software, accounting software, invoicing", employees=40000),
    # filler from other industries so document frequencies are realistic
    *[
        row(f"bakery{i}", f"Crumb Bakery {i}", "Artisan bakery baking sourdough bread, pastries and cakes for local cafes.", ["Food and Beverage Manufacturing"], "bread, pastries")
        for i in range(8)
    ],
    *[
        row(f"freight{i}", f"Haulage Lines {i}", "Freight forwarding and ocean shipping logistics for importers and exporters.", ["Transportation, Logistics, Supply Chain and Storage"], "freight forwarding, ocean freight")
        for i in range(8)
    ],
    *[
        row(f"clinic{i}", f"CarePoint Clinic {i}", "Primary care clinic offering family medicine, diagnostics and vaccinations.", ["Hospitals and Health Care"], "family medicine, diagnostics")
        for i in range(8)
    ],
    *[
        row(f"cyber{i}", f"ShieldNet {i}", "Endpoint security software that detects and responds to threats on laptops and servers.", ["Computer and Network Security"], "endpoint security, threat detection")
        for i in range(8)
    ],
]


def build_store(tmp):
    from compete.indexing import buckets, enrich, ingest

    config = load()
    path = Path(tmp) / "rows.json"
    path.write_text(json.dumps(ROWS))
    store = Store(Path(tmp) / "test.sqlite")
    ingest.load_file(store, path, "ziplabs")
    enrich.enrich_all(store)
    buckets.build_index(store, config)
    return store, config


class FakeLLM:
    """Scripted LLM: a function from (system, user_json) to a JSON-able reply, or an exception."""

    name = "fake"

    def __init__(self, handler):
        self.handler = handler
        self.calls = []

    def complete(self, system, user, purpose=None):
        self.calls.append((system, json.loads(user)))
        result = self.handler(system, json.loads(user))
        if isinstance(result, Exception):
            raise result
        return json.dumps(result)


class FakeSearch:
    name = "fakesearch"

    def __init__(self, pages):
        self.pages = pages

    def search(self, query, limit, scrape=True):
        return self.pages(query) if callable(self.pages) else self.pages


def providers(store, config, llm=None, search=None):
    return Providers(store, config, online=True, env={}, llms=[llm] if llm else [], searchers=[search] if search else [], crawl=False)


def outage(*_):
    return ProviderError("fake", "outage", "HTTP 503")


def tempdir():
    return tempfile.TemporaryDirectory()
