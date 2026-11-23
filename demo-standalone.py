import argparse
from graph import scoring, evaluation
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import dataclass
from datetime import date, timedelta
from difflib import get_close_matches
from html import unescape
from itertools import combinations
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import sys
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit


DIRECT = "direct_competitors"
TALENT = "talent_peers"
LIMIT = 20
BASE_DIR = Path(__file__).resolve().parent
DEFAULT_DB = BASE_DIR / "data" / "competition_graph.sqlite3"
DEFAULT_DATA = BASE_DIR / "data" / "companies_IN_sample_1000.jsonl"

STOP_WORDS = frozenset("""
a an the and or at to for of from in on by with as is are was were be been that this
we our us they their it its you your through across into can will have has all more
company companies private limited pvt llp ltd inc india indian linkedin followers
http https www com amp leading leader best global high world quality solutions
solution service services provide provides providing offer offers offering clients
customers experience business businesses industry industries technology technologies
team years dedicated help helps make making work working trusted commitment
based out etc located location address deals dealing effective timely delivery
established incorporated incepted diverse different various range wide array
products product manufacturer manufacturing distributor distributing trader trading
wholesaler wholesaling supplier supplying center centre works enterprises group
government rules follows also regulations customer satisfaction information
andhra pradesh arunachal assam bihar chhattisgarh goa gujarat haryana himachal
jharkhand karnataka kerala ladakh madhya maharashtra manipur meghalaya mizoram
nagaland odisha orissa punjab rajasthan sikkim tamil nadu tamilnadu telangana
tripura uttar uttarakhand uttaranchal bengal jammu kashmir puducherry
""".split())

CITY_ALIASES = {
    "ahmedabad": "ahmedabad", "ahmadabad": "ahmedabad", "allahabad": "prayagraj",
    "prayagraj": "prayagraj", "bangalore": "bengaluru", "bengaluru": "bengaluru",
    "chandigarh": "chandigarh", "chennai": "chennai", "coimbatore": "coimbatore",
    "delhi": "delhi ncr", "faridabad": "delhi ncr", "ghaziabad": "delhi ncr",
    "gurgaon": "delhi ncr", "gurugram": "delhi ncr", "noida": "delhi ncr",
    "hyderabad": "hyderabad", "secunderabad": "hyderabad", "indore": "indore",
    "jaipur": "jaipur", "jalandhar": "jalandhar", "kochi": "kochi",
    "cochin": "kochi", "kolkata": "kolkata", "calcutta": "kolkata",
    "lucknow": "lucknow", "ludhiana": "ludhiana", "mumbai": "mumbai",
    "bombay": "mumbai", "thane": "mumbai", "mysore": "mysuru", "mysuru": "mysuru",
    "nagpur": "nagpur", "nashik": "nashik", "patna": "patna", "pune": "pune",
    "surat": "surat", "vadodara": "vadodara", "vizag": "visakhapatnam",
    "visakhapatnam": "visakhapatnam", "trivandrum": "thiruvananthapuram",
    "thiruvananthapuram": "thiruvananthapuram",
}
CITY_PATTERN = re.compile(r"\b(" + "|".join(CITY_ALIASES) + r")\b")
STOP_WORDS = STOP_WORDS.union(CITY_ALIASES)
LEGAL_SUFFIX = re.compile(r"(?: (?:pvt|private|limited|ltd|llp|inc|opc|india))+$")
LOCAL_TERMS = {"dental", "dentist", "salon", "restaurant", "spa", "catering", "clinic"}
LOCAL_INDUSTRIES = {"dentists", "medical practices", "restaurants", "personal care services"}
INDUSTRY_ALIASES = {"information technology services": "it services and it consulting"}

ROLE_PATTERNS = {
    "software engineering": r"(?:software|backend|front end|frontend|full stack|ios|android|react|node js|web) (?:developers?|engineers?)",
    "mechanical engineering": r"mechanical (?:design )?(?:engineers?|engineering)|robotics engineers?",
    "sales": r"(?:sales|tele sales|telesales) (?:tele )?(?:executives?|associates?|managers?)|business development executives?|lead generation specialists?",
    "marketing": r"digital marketing (?:experts?|specialists?|executives?)|marketing executives?|social media managers?",
    "education": r"english faculty|educators?|academic counsellors?|instructors?|teachers?",
    "video editing": r"video editors?",
    "production operations": r"(?:production|manufacturing) (?:managers?|supervisors?)|(?:manager|supervisor) production",
    "recruiting": r"hr interns?|recruiters?|talent acquisition specialists?",
    "accounting": r"accountants?|accounting associates?|articled assistants?",
}
ROLE_PATTERNS = {
    role: re.compile(r"\b(?:" + pattern + r")\b")
    for role, pattern in ROLE_PATTERNS.items()
}
# Specific operating capabilities that imply a plausible occupation.
TALENT_CAPABILITIES = {
    "software engineering": {"software development", "web development", "mobile app", "application development"},
    "marketing": {"digital marketing", "seo", "content marketing"},
    "visual design": {"graphic design", "visual design", "brand identity"},
    "photography": {"wedding photography", "event photography", "product photography", "portrait photography"},
    "video production": {"video production", "video editing", "film production"},
    "mechanical engineering": {"mechanical design", "machine design", "industrial automation"},
    "civil engineering": {"civil engineering", "structural engineering", "structural design"},
    "dental care": {"dental care", "dental implants", "root canal", "dental clinic"},
    "accounting": {"chartered accountants", "tax audit", "financial accounting", "statutory audit"},
    "medical coding": {"medical coding", "medical billing"},
    "recruiting": {"talent acquisition", "executive search", "staffing recruitment"},
    "food service": {"outdoor catering", "event catering", "corporate catering"},
}
# Canonical offerings are based on explicit phrases in company descriptions.
OFFERING_ALIASES = {
    "search engine optimization": ("search engine optimization", "search engine optimisation", "seo"),
    "digital marketing": ("digital marketing", "online marketing", "internet marketing"),
    "social media marketing": ("social media marketing", "social media management", "social media advertising"),
    "web development": ("web development", "website development", "website design and development"),
    "mobile app development": ("mobile app development", "mobile application development", "android app development", "ios app development"),
    "software development": ("software development", "software engineering", "custom software development"),
    "graphic design": ("graphic design", "graphic designing", "graphics design"),
    "branding": ("brand strategy", "branding services", "brand identity"),
    "video production": ("video production", "film production", "video editing"),
    "wedding photography": ("wedding photography", "wedding photographer", "wedding photographers"),
    "event photography": ("event photography", "event photographer"),
    "dental implants": ("dental implants", "dental implant"),
    "medical coding": ("medical coding", "medical billing and coding"),
    "medical billing": ("medical billing", "medical billing services"),
    "talent acquisition": ("talent acquisition", "recruitment services", "recruiting services", "staffing services"),
    "structural design": ("structural engineering", "structural design", "structural engineers"),
    "tax services": ("tax audit", "taxation services", "tax consulting"),
    "industrial automation": ("industrial automation", "factory automation"),
    "event management": ("event management", "event planning", "event organisers", "event organizers"),
    "interior design": ("interior design", "interior designing", "interior designers"),
}
OFFERING_ROLES = {
    "search engine optimization": "marketing", "digital marketing": "marketing",
    "social media marketing": "marketing", "web development": "software engineering",
    "mobile app development": "software engineering", "software development": "software engineering",
    "graphic design": "visual design", "branding": "visual design",
    "video production": "video production", "wedding photography": "photography",
    "event photography": "photography", "dental implants": "dental care",
    "medical coding": "medical coding", "medical billing": "medical coding",
    "talent acquisition": "recruiting", "structural design": "civil engineering",
    "tax services": "accounting", "industrial automation": "mechanical engineering",
}
BUSINESS_MODELS = {
    "recruiter": ("recruitment agency", "recruitment services", "staffing services"),
    "manufacturer": ("manufacturer", "manufacturing"),
    "distributor": ("distributor", "wholesaler", "wholesale", "trading"),
    "agency": ("marketing agency", "advertising agency", "digital agency"),
}
CUSTOMER_SEGMENTS = {
    "businesses": ("b2b", "business to business", "enterprise clients", "enterprise customers"),
    "consumers": ("b2c", "business to consumer", "individual consumers"),
}
HIRING = re.compile(
    r"\b(?:we(?:['’]re|\s+are)\s+(?:actively\s+)?hiring|now hiring|hiring alert|join our team)\b",
    re.I,
)
ROLE_LABEL = re.compile(
    r"\b(?:position|role|job title|open roles?)\s*[:\-]\s*([^.!?\n|]{1,120})",
    re.I,
)
MARKET_LABEL = re.compile(
    r"\b(?:work location|job location|location|based in)\s*[:\-]?\s*([^.!?\n|]{1,85})",
    re.I,
)
THIRD_PARTY = re.compile(r"\b(?:our client|on behalf of|third party payroll)\b", re.I)


def clean(value):
    if not isinstance(value, str):
        return ""
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", unescape(value))).strip()


def key(value):
    return " ".join(re.findall(r"[^\W_]+", clean(value).casefold()))


def json_rows(path):
    with path.open(encoding="utf-8") as source:
        for number, line in enumerate(source, 1):
            if line.strip():
                row = json.loads(line)
                if not isinstance(row, dict):
                    raise ValueError(f"{path}:{number} must contain a JSON object")
                yield row


def company_slug(url):
    path = urlsplit(url).path if isinstance(url, str) else ""
    parts = path.strip("/").split("/")
    return parts[1].casefold() if len(parts) >= 2 and parts[0] == "company" else ""


def company_links(row, field):
    return {
        slug
        for item in row.get(field) or []
        if isinstance(item, dict)
        if (slug := company_slug(item.get("Links")))
    }


def metros(value):
    return {CITY_ALIASES[city] for city in CITY_PATTERN.findall(key(value))}


def business_terms(row):
    description = []
    for part in clean(row.get("description")).split("|"):
        part = re.sub(r"^\s*[\d,.]+\s+followers on linkedin[.\s]*", "", part, flags=re.I)
        if key(part) and key(part) != key(row["name"]):
            description.append(part)
    about = clean(row.get("about"))
    if key(about) == key(row["name"]):
        about = ""
    specialties = clean(row.get("specialties"))
    slogan = clean(row.get("slogan"))
    fields = [about or " ".join(description), specialties, slogan]
    features = set()
    for field in fields:
        tokens = [
            word for word in key(field).split()
            if len(word) >= 3 and word.isalpha() and word not in STOP_WORDS
        ]
        features.update(tokens)
        features.update(" ".join(pair) for pair in zip(tokens, tokens[1:]))
    return features


@dataclass
class Company:
    id: str
    slug: str
    name: str
    industry: str
    countries: set
    cities: set
    similar: set
    affiliated: set
    terms: set
    hiring: dict
    enrichment: dict


def extract_enrichment(row):
    sources = {}
    for field in ("about", "specialties", "slogan", "description"):
        text = key(row.get(field))
        if text and text != key(row["name"]):
            sources[field] = text

    def find_phrases(vocabulary):
        found = {}
        for label, phrases in vocabulary.items():
            matches = [
                {"field": field, "phrase": phrase}
                for field, text in sources.items()
                for phrase in phrases
                if re.search(r"(?<!\\w)" + re.escape(phrase) + r"(?!\\w)", text)
            ]
            if matches:
                found[label] = matches
        return found

    market_evidence = []
    for field, text in sources.items():
        for match in re.finditer(r"\b(?:serving|operating in|serve clients in|customers in) ([a-z ]{3,60})", text):
            for city in metros(match.group(1)):
                market_evidence.append({"market": city, "field": field, "phrase": match.group(0)})
    return {
        "offerings": find_phrases(OFFERING_ALIASES),
        "business_models": find_phrases(BUSINESS_MODELS),
        "customer_segments": find_phrases(CUSTOMER_SEGMENTS),
        "markets_served": market_evidence,
        "source_kind": "inferred_from_company_text",
    }


def hiring_from_updates(row, window_start, as_of):
    observations = defaultdict(set)
    for update in row.get("updates") or []:
        if not isinstance(update, dict):
            continue
        repost = update.get("repost")
        if isinstance(repost, dict) and any(repost.values()):
            continue
        body = update.get("text")
        if not isinstance(body, str):
            continue
        marker = HIRING.search(body[:220])
        if not marker or THIRD_PARTY.search(body):
            continue
        try:
            observed = date.fromisoformat(str(update.get("date"))[:10])
        except ValueError:
            continue
        if not window_start <= observed <= as_of:
            continue
        market_mentions = {
            city for match in MARKET_LABEL.finditer(body) for city in metros(match[1])
        }
        if len(market_mentions) != 1:
            continue
        role_labels = [match[1] for match in ROLE_LABEL.finditer(body)]
        headline = key(body[marker.end():marker.end() + 120])
        role_text = key(" ".join(role_labels)) if role_labels else headline
        source_id = update.get("post_url") or update.get("post_id")
        if not source_id:
            continue
        market = next(iter(market_mentions))
        for role, pattern in ROLE_PATTERNS.items():
            if pattern.search(role_text):
                observations[(role, market)].add(str(source_id))
    return observations


def load_companies(path, hiring_path, as_of):
    window_start = as_of - timedelta(days=364)
    companies = {}
    for row in json_rows(path):
        company_id = str(row["company_id"])
        name, slug = clean(row["name"]), clean(row["id"]).casefold()
        if not name or not slug or row["company_id"] is None or company_id in companies:
            raise ValueError(f"Missing identity or duplicate ID: {company_id}")
        industry = key(row.get("industries"))
        countries = {
            value.upper()
            for value in [row.get("country_code"), *(row.get("country_codes_array") or [])]
            if isinstance(value, str) and len(value) == 2
        }
        cities = metros(row.get("headquarters"))
        for location in row.get("locations") or []:
            cities.update(metros(location))
        companies[company_id] = Company(
            company_id, slug, name, INDUSTRY_ALIASES.get(industry, industry),
            countries, cities, company_links(row, "similar"),
            company_links(row, "affiliated"), business_terms(row),
            hiring_from_updates(row, window_start, as_of), extract_enrichment(row),
        )
    if not companies:
        raise ValueError("Company catalog is empty.")
    if hiring_path:
        for row in json_rows(hiring_path):
            company_id = str(row["company_id"])
            if company_id not in companies:
                raise ValueError(f"Hiring observation uses unknown company_id: {company_id}")
            role = key(row["role_family"])
            market_text = key(row["labor_market"])
            market = CITY_ALIASES.get(market_text, market_text)
            observed = date.fromisoformat(row["date"])
            source_id = clean(row["source_id"])
            if not (role and market and source_id):
                raise ValueError(f"Incomplete hiring observation for company_id: {company_id}")
            if window_start <= observed <= as_of:
                companies[company_id].hiring[(role, market)].add(source_id)
    return companies


def build_vectors(companies):
    frequencies = Counter(term for company in companies.values() for term in company.terms)
    vectors = {}
    for company in companies.values():
        weights = {
            term: (1 + math.log((1 + len(companies)) / (1 + frequencies[term])))
            * (1.30 if " " in term else 1.0)
            for term in sorted(company.terms)
            if 2 <= frequencies[term] <= max(2, len(companies) * 0.22)
        }
        magnitude = math.sqrt(sum(number ** 2 for number in weights.values()))
        vectors[company.id] = {term: weight / magnitude for term, weight in weights.items()}
    return vectors


def is_local_service(company):
    return company.industry in LOCAL_INDUSTRIES or bool(company.terms & LOCAL_TERMS)


def business_profile_usable(company):
    has_text = sum(" " not in term for term in company.terms) >= 3
    return bool(company.countries and has_text and (company.cities or not is_local_service(company)))


def direct_match(left, right, vectors):
    if not left.countries.intersection(right.countries):
        return None
    shared_cities = left.cities.intersection(right.cities)
    if (is_local_service(left) or is_local_service(right)) and not shared_cities:
        return None
    same_industry = bool(left.industry and left.industry == right.industry)
    linked = right.slug in left.similar or left.slug in right.similar
    shared_offerings = left.enrichment["offerings"].keys() & right.enrichment["offerings"].keys()
    if not same_industry and not linked:
        return None
    left_vector, right_vector = vectors[left.id], vectors[right.id]
    common = sorted(left_vector.keys() & right_vector.keys())
    if sum(" " not in term for term in common) < 2 and not shared_offerings:
        return None
    if not same_industry and not shared_offerings and not any(" " in term for term in common):
        return None
    cosine = sum(left_vector[term] * right_vector[term] for term in common)
    threshold = 0.19 if same_industry else 0.29
    if cosine < threshold:
        if not (same_industry and shared_offerings and cosine >= 0.13):
            return None
        if "education" in left.industry or "school" in left.industry:
            return None
    evidence = sorted(
        common, key=lambda term: (-left_vector[term] * right_vector[term], term)
    )[:5]
    score = cosine + 0.06 * same_industry + 0.025 * linked + 0.015 * bool(shared_cities)
    if shared_offerings:
        score += 0.08
    return {
        "score": round(min(1.0, score), 6),
        "evidence_type": "inferred_business_overlap",
        "shared_terms": evidence,
        "shared_normalized_offerings": sorted(shared_offerings),
        "offering_sources": {
            company.id: {name: company.enrichment["offerings"][name] for name in sorted(shared_offerings)}
            for company in (left, right)
        },
        "shared_listed_metros": sorted(shared_cities),
        "same_industry": same_industry,
        "linked_as_similar": linked,
    }


def talent_capabilities(company):
    roles = {
        role: company.terms & phrases
        for role, phrases in TALENT_CAPABILITIES.items()
        if company.terms & phrases
    }
    for offering in company.enrichment["offerings"]:
        role = OFFERING_ROLES.get(offering)
        if role:
            roles.setdefault(role, set()).add(offering)
    return roles


def inferred_talent_match(left, right, capabilities):
    cities = left.cities & right.cities
    if not cities:
        return None
    left_roles, right_roles = capabilities[left.id], capabilities[right.id]
    shared = {
        role: left_roles[role] & right_roles[role]
        for role in left_roles.keys() & right_roles.keys()
    }
    shared = {role: phrases for role, phrases in shared.items() if phrases}
    if not shared:
        return None
    return {
        "score": round(len(shared) / len(left_roles.keys() | right_roles.keys()), 6),
        "evidence_type": "inferred_talent_overlap",
        "shared_capabilities": {role: sorted(phrases) for role, phrases in sorted(shared.items())},
        "shared_listed_metros": sorted(cities),
    }


def talent_match(left, right):
    shared = left.hiring.keys() & right.hiring.keys()
    if not shared:
        return None
    return {
        "score": round(len(shared) / len(left.hiring.keys() | right.hiring.keys()), 6),
        "evidence_type": "shared_hiring_demand",
        "shared_scopes": [
            {
                "role_family": role,
                "labor_market": market,
                "sources": [
                    {"company_id": company.id, "references": sorted(company.hiring[(role, market)])}
                    for company in (left, right)
                ],
            }
            for role, market in sorted(shared)
        ],
    }


def build_results(companies, vectors, dense=None):
    edges = {company_id: {DIRECT: [], TALENT: []} for company_id in companies}
    usable_business = {
        company.id for company in companies.values() if business_profile_usable(company)
    }
    capabilities = {company.id: talent_capabilities(company) for company in companies.values()}
    for left, right in combinations(companies.values(), 2):
        if left.slug == right.slug or right.slug in left.affiliated or left.slug in right.affiliated:
            continue
        business_match = (
            direct_match(left, right, vectors)
            if left.id in usable_business and right.id in usable_business
            else None
        )
        hiring_match = talent_match(left, right)
        if hiring_match is None and capabilities[left.id] and capabilities[right.id]:
            hiring_match = inferred_talent_match(left, right, capabilities)
        for relation, evidence in ((DIRECT, business_match), (TALENT, hiring_match)):
            if evidence:
                metrics = (
                    scoring.business(left, right, vectors, dense)
                    if relation == DIRECT else
                    scoring.talent(evidence, capabilities[left.id], capabilities[right.id])
                )
                if metrics is None:
                    continue
                evidence.update(metrics)
                if relation == DIRECT:
                    evidence["classification"] = (
                        "strong candidate" if evidence["score"] >= 80
                        else "potential direct or adjacent" if evidence["score"] >= 60
                        else "weak or related"
                    )
                else:
                    evidence["classification"] = (
                        "observed hiring demand overlap"
                        if evidence["evidence_type"] == "shared_hiring_demand"
                        else "inferred talent similarity"
                    )
                edges[left.id][relation].append((right.id, evidence))
                edges[right.id][relation].append((left.id, evidence))

    def rank(match):
        target_id, evidence = match
        inferred = evidence["evidence_type"] == "inferred_talent_overlap"
        return inferred, -evidence["score"], key(companies[target_id].name), target_id

    results = {}
    for company_id, company in companies.items():
        status = {}
        explanations = {}
        payload = {
            "company": company.name, "company_id": company_id,
            "enriched_profile": {
                **company.enrichment,
                "listed_metros": sorted(company.cities),
                "listed_country_codes": sorted(company.countries),
                "inferred_occupation_families": sorted(capabilities[company_id]),
                "observed_hiring_scopes": [
                    {"role_family": role, "labor_market": market,
                     "source_references": sorted(references)}
                    for (role, market), references in sorted(company.hiring.items())
                ],
            },
        }
        supported = {
            DIRECT: company_id in usable_business,
            TALENT: bool(company.hiring or (company.cities and capabilities[company_id])),
        }
        for relation in (DIRECT, TALENT):
            all_matches = sorted(edges[company_id][relation], key=rank)
            matches = all_matches[:LIMIT]
            if relation == TALENT:
                payload["_all_talent_matches"] = [
                    {"company_id": target, "name": companies[target].name, **evidence}
                    for target, evidence in all_matches
                ]
            payload[relation] = [companies[target].name for target, _ in matches]
            explanations[relation] = [
                {"company_id": target, "name": companies[target].name, **evidence}
                for target, evidence in matches
            ]
            if matches:
                status[relation] = "available"
            elif supported[relation]:
                status[relation] = "no_qualified_match"
            else:
                status[relation] = "insufficient_evidence"
        payload["talent_evidence"] = [
            {"name": edge["name"], "evidence_type": edge["evidence_type"]}
            for edge in explanations[TALENT]
        ]
        results[company_id] = {**payload, "status": status, "explanations": explanations}
    return results


def write_snapshot(path, companies, results, as_of):
    with NamedTemporaryFile(dir=path.parent, prefix=".competition-", delete=False) as temp:
        temporary = Path(temp.name)
    try:
        with closing(sqlite3.connect(temporary)) as db, db:
            db.executescript("""
                CREATE TABLE results (id TEXT PRIMARY KEY, payload TEXT NOT NULL);
                CREATE TABLE aliases (
                    alias TEXT NOT NULL, company_id TEXT NOT NULL, priority INTEGER NOT NULL,
                    PRIMARY KEY (alias, company_id)
                );
            """)
            for company in companies.values():
                payload = {**results[company.id], "as_of": as_of.isoformat()}
                db.execute("INSERT INTO results VALUES (?, ?)", (company.id, json.dumps(payload)))
                name_key = key(company.name)
                aliases = (
                    name_key, key(company.slug), LEGAL_SUFFIX.sub("", name_key), key(company.id)
                )
                db.executemany(
                    "INSERT OR IGNORE INTO aliases VALUES (?, ?, ?)",
                    [(alias, company.id, priority) for priority, alias in enumerate(aliases) if alias],
                )
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def lookup(path, query):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        rows = db.execute("""
            SELECT a.priority, r.payload
            FROM aliases a JOIN results r ON a.company_id = r.id
            WHERE a.alias = ? ORDER BY a.priority, a.company_id
        """, (key(query),)).fetchall()
        if not rows:
            names = [item[0] for item in db.execute("SELECT DISTINCT alias FROM aliases")]
            return {"error": "company_not_found",
                    "suggestions": get_close_matches(key(query), sorted(names), n=5, cutoff=0.7)}
        best_priority = rows[0][0]
        matches = [json.loads(payload) for priority, payload in rows if priority == best_priority]
    if len(matches) > 1:
        return {"error": "ambiguous_company",
                "choices": [{"name": item["company"], "id": item["company_id"]} for item in matches]}
    return matches[0]


def filter_talent(result, role, location):
    if "error" in result or not (role or location):
        return result
    filtered = []
    role = key(role) if role else None
    location = key(location) if location else None
    location = CITY_ALIASES.get(location, location)
    for match in result.get("_all_talent_matches", result["explanations"][TALENT]):
        if match["evidence_type"] == "shared_hiring_demand":
            scopes = match["shared_scopes"]
            keep = any((not role or role in key(scope["role_family"])) and
                       (not location or location == scope["labor_market"]) for scope in scopes)
        else:
            keep = ((not role or any(role in key(r) for r in match["shared_capabilities"])) and
                    (not location or location in match["shared_listed_metros"]))
        if keep:
            filtered.append(match)
    filtered = filtered[:LIMIT]
    result["explanations"][TALENT] = filtered
    result[TALENT] = [item["name"] for item in filtered]
    result["talent_evidence"] = [
        {"name": item["name"], "evidence_type": item["evidence_type"]} for item in filtered
    ]
    if filtered:
        result["status"][TALENT] = "available"
    elif result["status"][TALENT] == "available":
        result["status"][TALENT] = "no_qualified_match_in_stored_results"
    return result


def render(result, as_json, explain):
    if as_json or "error" in result:
        payload = result.copy()
        payload.pop("_all_talent_matches", None)
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return
    print(result["company"])
    for relation, label in ((DIRECT, "Direct business competitors"),
                            (TALENT, "Hiring from the same talent pool")):
        print(f"\n{label} ({result['status'][relation]})")
        for match in result["explanations"][relation]:
            qualifier = ""
            if match["evidence_type"] == "inferred_talent_overlap":
                qualifier = " [inferred from capability and metro]"
            elif match["evidence_type"] == "shared_hiring_demand":
                qualifier = " [dated hiring evidence]"
            print(
                f"  {match['name']}{qualifier} — relevance {match['score']}/100, "
                f"coverage {match['evidence_coverage']}%, "
                f"confidence heuristic {match['confidence']}%"
            )
            if relation == DIRECT:
                print("    Evidence:", ", ".join(match["shared_normalized_offerings"] or match["shared_terms"]))
            elif match["evidence_type"] == "shared_hiring_demand":
                print("    Evidence:", ", ".join(f"{x['role_family']} in {x['labor_market']}" for x in match["shared_scopes"]))
            else:
                print("    Evidence:", ", ".join(match["shared_capabilities"]), "in", ", ".join(match["shared_listed_metros"]))
            if explain:
                print("    " + json.dumps(match, ensure_ascii=False))


def run_prompt(db_path, data_path, as_of):
    if not db_path.exists():
        companies = load_companies(data_path, None, as_of)
        write_snapshot(db_path, companies, build_results(companies, build_vectors(companies)), as_of)
    print("Competition graph. Enter a company name or press Enter to quit.")
    while True:
        try:
            name = input("\nCompany name: ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if not name:
            return
        render(lookup(db_path, name), as_json=False, explain=False)


def main():
    parser = argparse.ArgumentParser(description="Standalone company competition graph")
    commands = parser.add_subparsers(dest="command")
    prompt = commands.add_parser("prompt", help="look up company names interactively")
    prompt.add_argument("--data", type=Path, default=DEFAULT_DATA)
    prompt.add_argument("--db", type=Path, default=DEFAULT_DB)
    prompt.add_argument("--as-of", type=date.fromisoformat, default=date.today())
    build = commands.add_parser("build")
    build.add_argument("--data", type=Path, default=DEFAULT_DATA)
    build.add_argument("--hiring", type=Path)
    build.add_argument("--embedding-model", help="local SentenceTransformer model name or path")
    evaluate = commands.add_parser("evaluate", help="evaluate a snapshot against reviewed CSV labels")
    evaluate.add_argument("--labels", required=True, type=Path)
    evaluate.add_argument("--db", type=Path, default=DEFAULT_DB)
    build.add_argument("--as-of", type=date.fromisoformat, default=date.today())
    build.add_argument("--db", type=Path, default=DEFAULT_DB)
    search = commands.add_parser("lookup")
    search.add_argument("name")
    search.add_argument("--db", type=Path, default=DEFAULT_DB)
    search.add_argument("--json", action="store_true")
    search.add_argument("--explain", action="store_true")
    search.add_argument("--role", help="filter talent results by role family")
    search.add_argument("--location", help="filter talent results by city")
    args = parser.parse_args()
    try:
        if args.command is None:
            run_prompt(DEFAULT_DB, DEFAULT_DATA, date.today())
            return 0
        if args.command == "prompt":
            run_prompt(args.db, args.data, args.as_of)
            return 0
        if args.command == "evaluate":
            labels = evaluation.load_labels(args.labels)
            results = evaluation.read_snapshot(args.db)
            print(json.dumps({"evaluation": evaluation.evaluate(results, labels),
                              "calibration_bins": evaluation.reliability_bins(results, labels)}, indent=2))
            return 0
        if args.command == "lookup":
            result = filter_talent(lookup(args.db, args.name), args.role, args.location)
            render(result, args.json, args.explain)
            return 2 if "error" in result else 0
        companies = load_companies(args.data, args.hiring, args.as_of)
        vectors = build_vectors(companies)
        if args.embedding_model:
            from graph import embeddings
            dense = embeddings.encode_profiles(companies, args.embedding_model)
        else:
            dense = None
        results = build_results(companies, vectors, dense)
        for result in results.values():
            result["embedding_model"] = args.embedding_model or "tf-idf"
        write_snapshot(args.db, companies, results, args.as_of)
        print(json.dumps({
            "companies": len(companies),
            "business_profiles_usable": sum(business_profile_usable(company) for company in companies.values()),
            "hiring_profiles_usable": sum(bool(c.hiring) for c in companies.values()),
            "talent_entries_by_evidence": dict(Counter(
                edge["evidence_type"]
                for result in results.values() for edge in result["talent_evidence"]
            )),
            "statuses": {
                relation: dict(Counter(result["status"][relation] for result in results.values()))
                for relation in (DIRECT, TALENT)
            },
            "published_entries": {
                relation: sum(len(result[relation]) for result in results.values())
                for relation in (DIRECT, TALENT)
            },
            "as_of": args.as_of.isoformat(),
            "database": str(args.db),
        }, indent=2))
        return 0
    except (OSError, sqlite3.Error, ValueError, KeyError, RuntimeError) as error:
        print(f"Competition graph: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
