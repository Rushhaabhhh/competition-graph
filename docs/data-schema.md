# Data schema

## 1. Input files

All inputs live under `data/` and are read by `python -m compete build`.

```
data/
├── reference/                      versioned inputs (committed)
│   ├── companies.json              the directory: [{id, name}]; `precompute` warms these
│   ├── verified_offerings.json     offering records per company (see 1.2)
│   ├── reviewed_company_profiles.json  one reviewed profile per company (see 1.3)
│   ├── first_party_offerings.json  first-party evidence pack, same shape as 1.2
│   ├── semantic_ranking.json       pinned ONNX model revisions and SHA-256 hashes
│   └── catalog/                    researched offering catalog (see 1.4)
├── benchmarks/                     evaluation references; never used as features
├── raw/                            raw company exports (Ziplabs/LinkedIn JSON, JSONL, CSV)
├── models/                         downloaded ONNX models        (git-ignored)
├── runtime/compete.sqlite          the store and all caches      (git-ignored)
└── reports/evaluation.json         `make evaluate` output        (git-ignored)
```

### 1.1 Raw company exports (`data/raw/*`)

Any `.json`, `.jsonl`, `.ndjson` or `.csv` file. A row carrying LinkedIn fields (`about`,
`specialties` or `employees_in_linkedin`) uses the rich mapping; other rows use the generic
mapping.

| Source field | Stored as | Notes |
| --- | --- | --- |
| `id` (slug) or `company_id` | `company.id = "li:<slug>"` | Stable key |
| `name` | `name`, `name_key` | `name_key` = lower-case, legal suffixes and punctuation removed |
| `description` | `fields.description` | Dropped when it only repeats the name |
| `unformatted_about` / `about` | `fields.about` | Markup stripped |
| `slogan`, `specialties` | `fields.slogan`, `fields.specialties[]` | Specialties are split on `, ; \| •` |
| `industries` / `industry` | `industries[]` | Objects and lists are flattened to labels |
| `website` / `website_simplified` | `domain` (registered domain), `fields.website` | |
| `country_code` / `country_codes_array` | `country` | |
| `employees_in_linkedin` / `company_size` | `employees` | A size band uses its geometric middle |
| `followers` | `followers` | |
| `formatted_locations`, `headquarters`, `locations` | `locations[]` | |
| `similar` | `similar[] {name, url, slug}` | A nomination channel and a centrality signal |
| `affiliated` | `fields.affiliated[]` | Excluded as the same group |
| `organization_type` = Self-Employed | `selectable = 0` | |

Generic CSV columns: `name, website|domain|url, description, industry|industries, country, employees, specialties`.

### 1.2 Offering records (`verified_offerings.json`, `first_party_offerings.json`)

```json
{"name": "Adobe", "website": "https://www.adobe.com", "corporate_parent": "…", "corporate_group_id": "…",
 "website_aliases": ["…"],
 "offerings": [{"name": "<tag>", "title": "…", "product_name": "…", "industry": "…", "customer_type": "B2B",
                "buyer_segments": ["…"], "use_cases": ["…"], "workloads": ["…"], "buyer_outcome": "…",
                "delivery_mode": "…", "quote": "verbatim excerpt", "source_url": "https://…"}],
 "disclosed_competitors": [{"name": "…", "source_url": "…"}],
 "product_alternative_leads": [{"name": "…", "source_url": "…"}]}
```

- The offering's `name` tag (for example `raster-photo-editing`) becomes a readable bucket
  label. It is never treated as a category rule.
- `corporate_parent` and `corporate_group_id` feed corporate grouping.
- `disclosed_competitors` and `product_alternative_leads` become cited nominations.

### 1.3 Reviewed profiles (`reviewed_company_profiles.json`)

`{name, website, sector, industry, offering, tag, customer_type, evidence_url, buyer_segments?, use_cases?, additional_profiles?[]}`.
Each profile adds one offering (tier 2) and its industry and tag as labels.

### 1.4 Catalog (`data/reference/catalog/`)

| File | Content | Use |
| --- | --- | --- |
| `imported-offerings.json`, `research.json`, `offerings.tsv` | Product names, verbatim excerpts, URLs; ownership | Offerings (tier 1) and parents. Hand-assigned workflow labels are ignored |
| `brands.tsv` | `brand → parent` | Corporate grouping |
| `discovery.json` | Comparison pages naming alternatives per target | Cached nominations |

### 1.5 Benchmarks (`data/benchmarks/`)

| File | Shape | Meaning |
| --- | --- | --- |
| `expected-lists.json` | `{target: [[name, alias…], …]}` | Reviewed top-25 lists (Adobe, NVIDIA) |
| `supplied-peers.json` | same | Submitted peer groups |
| `relevance.csv` | `target,candidate,aliases,grade,…` | Grade 2 = positive, 0 = known negative |
| `semantic_benchmark.csv` | `seed,candidate,kind,group,label,…` | Label ≥ 2 positive, 0 negative |
| `business_discovery_reference.csv` | `target,…,candidate,…` | Positives |
| `business_pairs.csv` | `target,candidate,workflow,expected` | `direct` positive, `excluded` negative |

## 2. SQLite store (`data/runtime/compete.sqlite`)

WAL mode. Every table is keyed so it can move to a sharded store without changing callers.

| Table | Key | Columns |
| --- | --- | --- |
| `company` | `id` | `name, name_key, domain, group_id, country, employees, followers, industries[], fields{}, similar[], locations[], role, role_score, role_quote, market_scope, markets[], quality, centrality, status (indexed\|discovered), source, selectable, enriched_at, indexed_at, updated_at` |
| `offering` | `id` | `company_id, name, description, buyer, outcome, delivery, quote, source_url, source_tier (1 first-party, 2 profile, 3 third-party), method (seed\|heuristic\|llm\|web_mention), observed_at` |
| `alias` | `(key, company_id)` | `kind`: `name` (name_key) or `domain` (`domain:<registered domain>`) |
| `page` | `url` | Crawled page: `company_id, status, title, text, content_hash, fetched_at` |
| `vector` | `company_id` | `terms` (sparse TF-IDF JSON), `offering_vectors` (`[{id, name, terms}]`); `simhash` is reserved and unused |
| `embedding` | `(company_id, item)` | `vec` (float16 × 384), `text_hash` (re-embed only on change) |
| `term_df` | `term` | `df`, `surface` (readable form of the stem) |
| `posting` | `(term, company_id)` | `weight`: the company's top 40 terms (inverted index) |
| `bucket` | `id` | `kind` (`industry`\|`cluster`\|`learned`), `label`, `parent`, `size`, `centroid` |
| `bucket_member` | `(bucket_id, company_id)` | `weight`, `source`, `updated_at` |
| `edge` | `(a, b)` | Last decision for target a and candidate b: `status, score, reasons[], features{}, version, created_at` |
| `label` | `(target, candidate)` | `grade`, `source`: training labels for `fit` |
| `cache` | `(ns, key)` | `value` (JSON), `expires`. See [caching](caching.md) |
| `meta` | `key` | `doc_count, index_version, index_built_at, score_model` |

### Company id prefixes

| Prefix | Origin |
| --- | --- |
| `li:` | LinkedIn/Ziplabs raw export |
| `seed:` | Researched catalog |
| `reference:` / `directory:` / `spine:` | Reference data, directory, first-party pack |
| `web:` | Discovered online (`web:<domain>` or `web:<name>`), `status = discovered` |

## 3. Search report (API `GET /api/search?q=` and `search --json`)

```jsonc
{
  "query": "Adobe",
  "target": {"id", "name", "domain", "role", "market_scope", "quality", "industries": [],
             "offerings": [{"name", "quote", "url"}], "buckets": [{"id", "kind", "label"}]},
  "results": [{
    "rank": 1, "id": "seed:canva", "name": "Canva", "brands": ["Affinity"], "domain": "canva.com",
    "score": 98.9,                       // 0-100, see scoring §8
    "status": "verified|probable|unverified",   // confidence; not shown in the web app
    "explanation": "Competes in 6 of 13 product lines: …",
    "reasons": ["signals_agree:content+nomination"],
    "product_lines": [{"line", "their_offering", "company", "similarity"}],
    "lines_covered": 6, "lines_total": 13,
    "offering_matches": [{"target_offering", "candidate_offering", "similarity",
                          "evidence": [{"side": "target|candidate", "company", "quote", "url"}]}],
    "judge": {"verdict", "shared_job", "quotes", "reasons"} | null,
    "nominated_by": ["web:pcmag.com", "llm"], "channels": ["dense", "lines", …], "sources": ["https://…"],
    "role", "quality", "features": {…}, "size_estimated": false
  }],
  "counts": {"verified", "probable", "unverified", "returned", "pool", "shortlist", "rejected", "dropped"},
  "complete": true,
  "rejected": [{"id", "name", "explanation", "reasons"}],
  "dropped": [{"id", "name", "reason"}],
  "pool": [{"id", "name", "fused", "channels"}],
  "diagnostics": {"version", "online", "trace", "notes", "provider_calls", "provider_errors",
                  "budget", "new_entities", "seconds", "timings"},
  "cache_hit": false,
  "refinement": null | "running" | "complete" | "failed"     // server only
}
```

Other endpoints: `GET /api/health` returns `{status, mode, companies, uptime_seconds}`, and
`GET /api/companies?q=` returns `[{id, name, domain}]`.
