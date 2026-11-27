# Competitor-Finder

Search one company from a 500-company directory to see up to 25 **direct business competitors** and 25 **talent peers**. Each result includes its rank, relevance score, and the evidence behind the match. Short lists indicate that the stored and discoverable evidence supported fewer matches.

## Run locally

Use Python 3.12, or install `uv` to provision it, and run these commands from the project root:

```sh
make setup
make build
make web
```

Open http://127.0.0.1:8000 and try Salesforce or Adobe. Use `PORT=8001 make web` to change the port. The server binds to loopback and serves only the application files and search API.

Setup installs the pinned Python packages and downloads approximately 45 MB of CPU model artifacts. Their revisions and checksums are in `data/reference/semantic_ranking.json`. On a machine without the model artifacts, `PEERFINDER_RANKING_MODE=baseline make web` uses the deterministic ranker. Search and build work from stored evidence with zero provider requests. To enable optional live discovery, copy `.env.example` to `.env` and set the appropriate key. Set `PEERFINDER_MAX_PROVIDER_REQUESTS=0` to force offline search even if keys are present.

## How results are built

1. **Load the company directory and evidence.** Stable workbook IDs identify the searchable companies. Reviewed offerings and employer observations can also describe external candidates.
2. **Retrieve and verify.** Search the local catalog and cached evidence before using live discovery. AI Gateway proposes names. Firecrawl finds public pages. A business match requires first-party evidence of a specific shared offering, compatible buyers, and overlapping markets when both are known. The verifier records both source URLs.
3. **Score and serve.** Business scoring combines offering overlap, buyer and market compatibility, and text similarity. Talent scoring uses shared hiring skills and role and seniority distributions. Optional dense embeddings and a cross-encoder refine the ordering. SQLite stores the evidence, caches, and search runs.

See [architecture.md](docs/architecture.md) for the workflow diagram, verifier, and ranking details. Current talent results reflect hiring profile similarity. Employee movement data and independent review at full catalog scale are open items.

## Repository layout

| Path | Purpose |
|---|---|
| `src/` | Storage, profiling, hiring, discovery, ranking, and HTTP app |
| `web/` | Browser interface |
| `tests/` | Unit and end-to-end checks |
| `data/reference/` | Versioned company IDs and names, reviewed offerings, career-board mappings, and model settings |
| `data/evaluation/` | Small labelled reference set for ranking comparisons |
| `data/local/` | Optional private workbook, enriched company details, and job snapshots |
| `data/reports/` | Generated coverage and benchmark reports |
| `data/peerfinder.db` and `data/models/` | Local database and downloaded models |

The repository includes the normalized list of company IDs and names and curated reference inputs. The original workbook, enriched source exports, raw job samples, search history, databases, and credentials remain local. Keep source terms in mind when distributing inputs or evidence. Back up `data/local/` and the database before resetting a local environment.

## Regenerate and validate

| Command | Result |
|---|---|
| `make build` | Imports reference inputs and available local snapshots into SQLite. Safe to rerun. |
| `make directory` | Regenerates the company ID and name JSON from `data/local/500 companies data.xlsx`. |
| `make coverage` | Audits result counts for every directory company and writes `data/reports/coverage.json`. |
| `make coverage MIN_COMPLETE=100` | Runs the same audit and fails if fewer than 100 inputs have both lists complete. |
| `make benchmark-semantic` | Compares the three ranking modes and writes `data/reports/semantic_benchmark.json`. |
| `make hiring` | Fetches configured public career boards and stores dated snapshots. Uses network access. |
| `make test` | Runs unit tests and an offline end-to-end check. |

For a separate database, set `PEERFINDER_DB` to a new path. To reproduce the checked-in reference build even when private files are present, run:

```sh
PEERFINDER_DB=data/reference-build.db .venv/bin/python -m src.storage.build --reference-only
```

A fresh build can use only the checked-in reference inputs. To add previously collected evidence, place `company_details.json` and `hiring_snapshots.json` in `data/local/` and rerun `make build`. The hiring file uses dated batches with a `companies` map of source URLs and posting lists. Live ATS captures, upstream catalog imports, cached lookups, and search history can contribute additional coverage on an existing database. Retain a database backup to reproduce that exact local state.

Use the coverage report to measure how many companies have results. The benchmark uses a small reviewed sample and measures how well the ranker orders those known pairs. Coverage and ranking quality answer different questions.
