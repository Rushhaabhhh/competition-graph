# Company & Talent Peer Finder

[Architecture guide](docs/architecture.md) walks through ingestion, both ranking tracks, and the browser workflow.

Pick one company from the supplied 500-company workbook; get two ranked lists of
25 — **direct business competitors** and **talent peers** — each row with rank,
score, and an evidence-based explanation.

## Run locally

From the project root:

```bash
make setup
make web
```

Open http://127.0.0.1:8000 and search for **Salesforce** to see both offline
lists. Use `PORT=8001 make web` if port 8000 is in use.
The server listens on loopback. Stop it with Ctrl+C.

`make setup` uses Python 3.12 or `uv` to create a fresh environment. It installs
the Python dependencies and downloads about 45 MB of pinned model files on
first use. The supplied models target x86-64 CPUs with AVX2. After setup,
ranking runs locally.

## Data and layout

- `data/raw/500 companies data.xlsx` has 500 unique company IDs and names.
  It is the usable source for this directory. It contains no enrichment fields,
  and this check does not verify the companies' current legal names.
- `data/companies.json` contains only `id` and `name`. IDs retain their workbook values.
  The exporter normalizes Unicode and whitespace and rejects duplicate IDs or
  normalized names. The current workbook did not require any display-name edits.
  Regenerate the JSON with `.venv/bin/python -m src.profiling.directory`.
- `data/company_details.json` is the local company snapshot copied from
  Competiton-Finder's `company_info` table. It keeps websites, descriptions,
  reported industries, specialties, headquarters, country codes, size,
  headcount, revenue statements and source references where available. Eleven
  flagged source identities keep their directory entries while the conflicting
  details are withheld.
- `data/peerfinder.db` holds the directory, a `company_details` table linked by
  company ID, weighted profiles, cached evidence, and results. The server loads
  both local JSON files at startup. The import preserves existing company IDs.
- `src/` contains the Python app, `web/` the browser interface, and
  `tests/` the offline acceptance checks.

## How enrichment and discovery work

The app ranks the seed, imported company catalog, observed hiring profiles,
and matching records in the reusable offering and skill index. A business
candidate can enter that index from the trusted catalog or from a profile
with first-party source URLs. An observed hiring profile enters the talent
index when its public posting snapshot is saved.

Company details come from the local snapshot. Industries, specialties and
description excerpts inform business discovery and text similarity. The weighted
offering labels and buyer compatibility still determine business eligibility.
When a list is short, AI Gateway is used only to propose candidate names.
Firecrawl searches the public web for candidate names, official product pages,
and careers pages. The job pipeline fetches postings from a supported public
board after confirming which employer owns it. AI-generated names and claims
without independent business or hiring evidence cannot qualify for a list.
Provider credentials live in `.env`. Business discovery uses
`FIRECRAWL_API_KEY` or `SEARCH_API_KEY` to check live evidence. The optional
`AI_GATEWAY_API_KEY` can improve candidate retrieval. Gateway HTTP 401 means
the credential was rejected. Replace it with a valid Gateway key and restart
the server to try it again. Firecrawl HTTP 429 starts a cooldown while
existing cached evidence remains usable.

The browser shows local matches while expansion runs. The live stage defaults
to 35 seconds and up to 32 outbound requests, configured by
`PEERFINDER_LIVE_SEARCH_SECONDS` and `PEERFINDER_MAX_PROVIDER_REQUESTS`.
If the selected company lacks offering or hiring evidence, the app tries
to obtain that track's input profile before expanding candidates.

```bash
.venv/bin/python -m src.discovery.inventory
make hiring
```

The first command indexes existing trusted catalog and hiring records.
The second snapshots the reviewed public boards listed in
`config/career_boards.json` and reports unavailable feeds separately from empty
boards. Reviewed SmartRecruiters mappings use the public posting API and check
the employer name. Workday mappings use reviewed public employer career sites and collect
up to 15 distinct job descriptions per employer. SQLite stores the dated source
response and normalized skill and role profile. These Workday samples describe
observed skills and roles. The sample size measures collected postings.
To refresh a single employer, run
`.venv/bin/python -m src.hiring.careers --company 'NVIDIA'`.
Exhausted budgets, missing first-party or hiring evidence, and too few
eligible peers are distinct reasons for an incomplete result.

## Ranking

- **Business** (`rank.rank_business`): weighted offering overlap + customer-type
  + market/geo overlap + BM25 + local TF-IDF cosine. Qualifies only with a
  shared (substitutable) offering for a compatible customer type.
- **Talent** (`rank.rank_talent`): idf-discounted skill overlap + role-mix +
  seniority-mix similarity + cosine. A directed mobility-flow graph + PageRank
  tier are used *only* where authorized aggregate flow data exists; absent that
  (the default here) it uses hiring-profile similarity and reports **low
  confidence**. Business and talent are scored independently.

Both tracks add local dense similarity after the evidence checks. The business
ranker then blends in core-offering coverage. A local cross-encoder reranks up to
50 candidates per track. SQLite reuses embeddings for unchanged profile text.

Run `make benchmark-semantic` to compare ranking quality, coverage, and CPU
latency on the stored review set. [Benchmark details](docs/ranking-improvements.md)

## Files

| file | role |
|------|------|
| `db.py` | SQLite schema, 500-directory loader, cache, stable IDs/dedup |
| `seed.py` | versioned 3-level taxonomy + offline pilot knowledge base |
| `company_details.py` | Selective offline transfer and local company context |
| `providers.py` | Candidate discovery and cached first-party evidence |
| `rank.py` | Eligibility, weighted scoring, and shortlist ordering for both tracks |
| `semantic.py` | Local models, SQLite embedding cache, and cross-encoder reranking |
| `pipeline.py` | run orchestration, progress, profile/result persistence |
| `server.py` + `index.html` | stdlib HTTP API + single-field/one-button UI |
| `test_app.py` | spec item-7 acceptance checks |

## Known ceilings (deliberate)

- The 500-company directory includes profiles with missing fields, offering
  evidence or hiring evidence. The search reports how many candidates qualified
  when either list falls short.
- Public Greenhouse, Lever and Ashby feeds and reviewed Workday career sites
  can supply observed jobs. Custom sites use imported posting snapshots. Talent ranking uses
  hiring-profile similarity. Aggregate mobility-flow data is still missing.


## Improvements that preserve the ranking logic

1. **Expand evidence-backed company profiles.** Import vetted profiles from the
   existing collection work, including sites, multiple offerings, customer
   types, and markets. Start with the most-used companies. This improves
   coverage without changing the scoring weights.
2. **Reuse verified candidates by offering and market.** Look up relevant
   cached candidates before a metered request, then send them through the
   current verification and ranking functions.
3. **Replace inferred hiring profiles with observed postings.** Start with
   Greenhouse, Lever, and Ashby where accessible. Normalize requisitions,
   role families, seniority and skills with rules, and feed the resulting
   features into the existing talent ranker.
4. **Measure the improvement.** Grade a small, representative pool of business
   and talent pairs. Compare top-25 completion and relevance before adopting
   scoring or eligibility changes.

A mobility graph and a new reranker need additional data or evidence of
benefit. The offline app can use the first three improvements with its current
scoring model.

## Coverage rebuild and acceptance

The browser submits one search. The worker ranks a shared local pool first,
then expands business and talent separately for up to three rounds when either
track is short. The LLM and web adapters reuse cached queries and share the
`PEERFINDER_MAX_PROVIDER_REQUESTS` ceiling for the run (32 by default).
Only workbook companies appear in the picker. A run is complete when both
tracks contain 25 qualifying results.

```mermaid
flowchart LR
  A[500 workbook companies] --> B[SQLite company directory]
  C[Evidence-backed company profiles] --> D[Shared profile catalog]
  E[Official job snapshots] --> F[Observed hiring profiles]
  B --> G[Build local candidate pool]
  D --> G
  F --> G
  G --> H["Rank business and talent<br/>Evidence checks, dense similarity, cross-encoder"]
  H --> I{Both have 25}
  I -- No --> J[Bounded expansion for short track]
  J --> H
  I -- Yes --> K[Store completed results]
  J --> L[Store incomplete results if evidence runs out]
```

Import the existing profiling data when the sibling project is available:

```bash
.venv/bin/python -m src.profiling.catalog ../Competiton-Finder/data/db/profiling.sqlite3
```

The import matches original workbook IDs and names and retains scoped external
candidates. At startup the app also imports `data/verified_offerings.json`.
That snapshot records specific products with source URLs and buyer types for
directory companies and reusable external candidates. When both records
include markets for a shared offering, they must overlap to qualify. It preserves specific offerings and evidence quotes. Broad
industry labels provide query context. The importer does not convert an L2
industry label into a direct offering claim.

Collect a public posting board after verifying its employer mapping:

```bash
.venv/bin/python -m src.hiring.jobs Cloudflare --provider greenhouse --board cloudflare
```

To import an existing Workday or custom snapshot, pass `--file` and the
official `--source-url`. The importer stores dated raw postings and derives
skills and role/seniority mix after requisition deduplication. Observed hiring
profiles take precedence over inferred or curated skills. Public posting
sources include [Greenhouse](https://developers.greenhouse.io/job-board.html),
[Lever](https://github.com/Lever/postings-api), and
[Ashby](https://developers.ashbyhq.com/docs/public-job-posting-api).

Audit every original input against stored evidence:

```bash
.venv/bin/python -m src.ranking.coverage --output data/coverage.json
.venv/bin/python -m unittest discover -s tests
```

The audit makes zero provider calls. Run `make coverage` to check the target
of 300 workbook companies with both lists of 25. Override the target with
`make coverage MIN_COMPLETE=500` to check the entire directory. The full-coverage rollout needs verified offerings
for sparse inputs, substantially more observed job boards, and a shared
graded set to check relevance as recall expands. A result count alone does
not establish ranking quality.
