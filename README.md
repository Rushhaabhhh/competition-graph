# Competitor Finder

Enter a company name or website; get its **top 25 competitors**, ranked by how directly
each one competes across the company's products, with the evidence behind every match.

One generic pipeline serves every company, industry and size. There are no hand-written
categories or company-specific rules.

- **Enrich:** each company gets a business role, offerings with verbatim quotes, markets
  and an evidence tier.
- **Bucket:** TF-IDF, keyphrase postings and induced two-level clusters.
- **Discover:** candidates per product line from the index, embeddings, earlier searches,
  AI proposals and web comparison pages.
- **Verify:** reject complements, other kinds of business and other markets, using
  evidence-only judgments.
- **Score and rank:** product-line breadth, market weight, line exclusivity and AI
  importance re-ranking.

## Quick start

```bash
make setup        # optional, recommended: .venv + semantic models (ONNX, hash-verified)
make build        # ingest data/reference + data/raw, enrich, index, embed
make serve        # http://127.0.0.1:8000  (needs .env keys for live web research)
make serve-offline  # same app using stored evidence only
```

Copy `.env.example` to `.env` and set `GEMINI_API_KEY` and `FIRECRAWL_API_KEY` for live
research. Run `make doctor` to check them. Without keys, everything runs on stored evidence.

```bash
make search Q="Adobe"                 # command-line report
make search Q="NVIDIA" MODE=--online  # with web research and the AI judge
make precompute                       # warm the cache for the 500 directory companies
make evaluate                         # recall + stage-loss report -> data/reports/
make test                             # 41 tests, no network
```

## How fast

| Situation | Time |
| --- | --- |
| Any company searched before | about 1–10 ms (cached) |
| Stored evidence only | about 0.3 s |
| Web app, online | under 1 s for the first answer; live research refines it in the background (30–60 s, once per company) |

## Project structure

```
compete/                 Python package (standard library; optional extras)
  config.py              paths and configuration loading
  core/                  text.py (tokens, stemming), vectors.py (TF-IDF, support), store.py (SQLite)
  indexing/              ingest.py, enrich.py (labels), buckets.py (index, clusters, groups)
  integrations/          providers.py (LLM, web search, crawler), semantic.py (ONNX embeddings)
  search/                pipeline.py, discovery.py, web.py, verify.py, score.py, rank.py
  evaluation/            evaluate.py
  interfaces/            cli.py, server.py
frontend/                index.html, styles.css, app.js (static web app)
config/pipeline.json     thresholds, weights, budgets, providers
data/
  reference/             directory, offerings, profiles, first-party evidence, model pins, catalog/
  benchmarks/            evaluation references
  raw/                   drop raw company exports here
  models/ runtime/ reports/   generated (git-ignored)
docs/                    architecture and reference documentation
tests/                   unit and end-to-end tests
archive/                 earlier engine, Data-Spine copy, history (not used; git-ignored)
```

## Documentation

| Document | Contents |
| --- | --- |
| [Architecture](docs/architecture.md) | Components, build, one search end to end, online and offline, design principles |
| [Data schema](docs/data-schema.md) | Input files, SQLite tables, the search report and API |
| [Labels and features](docs/labels-and-features.md) | Roles, offerings, markets, quality, groups, delivery mode, TF-IDF, embeddings, buckets |
| [Verification](docs/verification.md) | Gates, complements, delivery mode, line coverage, the judge, decision rules, reason codes |
| [Scoring and ranking](docs/scoring-and-ranking.md) | Product lines, channels and fusion, roll-up, features, importance re-ranking, score, ranking (worked example) |
| [Caching](docs/caching.md) | Every cache, its keys, TTLs, versioning and warming |
| [Operations](docs/operations.md) | Setup, configuration, commands, deployment, performance, troubleshooting |
| [Evaluation](docs/evaluation.md) | Benchmarks, metrics, stage-loss attribution, latest results, tests |

## API

| Request | Returns |
| --- | --- |
| `GET /api/search?q=Adobe` | Competitor report ([schema](docs/data-schema.md#3-search-report-api-get-apisearchq-and-search---json)); `refinement: running` while live research continues |
| `GET /api/companies?q=ado` | Name suggestions |
| `GET /api/health` | Status, mode and counts |
