# Operations

## 1. Setup

```bash
# Core: Python 3.9+, standard library only
make build                      # ingest data/reference + data/raw, enrich, index

# Recommended: semantic layer (sentence embeddings + reranker)
make setup                      # .venv + requirements-optional.txt + pinned, hash-verified models
make build                      # now also embeds offerings
```

`make` uses `.venv/bin/python` when it exists, and `python3` otherwise.

## 2. Configuration

### 2.1 Secrets (`.env`, never committed)

| Variable | Purpose |
| --- | --- |
| `GEMINI_API_KEY` | Gemini: proposals, page reading, offering extraction, judge, importance ranking |
| `GEMINI_MODEL` | Bulk model (default `gemini-2.5-flash`) |
| `GEMINI_STRONG_MODEL` | Proposals and importance (default `gemini-2.5-flash`) |
| `FIRECRAWL_API_KEY` | Web search with page markdown |
| `BRAVE_API_KEY` | Alternative web search (snippets only) |
| `ANTHROPIC_API_KEY`, `ANTHROPIC_MODEL` | Optional Claude provider (needs the `anthropic` package, Python 3.10+) |
| `AI_GATEWAY_API_KEY`, `AI_GATEWAY_MODEL`, `AI_GATEWAY_URL` | Optional OpenAI-compatible gateway |
| `COMPETE_DB`, `COMPETE_CONFIG` | Override the store or config path |

Check the keys with `make doctor`. It reports missing settings and makes one minimal live
call per provider.

### 2.2 Pipeline (`config/pipeline.json`)

| Section | Controls |
| --- | --- |
| `result_limit` | Competitors returned (25) |
| `index` | TF-IDF, postings, clustering, sampling, hosting-platform threshold |
| `discovery` | Channel weights and limits, RRF k, web query counts, workers |
| `verify` | Shortlist, judge limit and batch size, content thresholds, role confidence |
| `roles` | Role compatibility matrix |
| `semantic` | Embedding coverage, veto and offset thresholds; reranker on or off |
| `score` | Logistic bias and weights (priors for `fit`) |
| `importance` | Online importance step: on or off, top K, time budget |
| `rank` | Diversity decay, per-line guarantee, minimum score for a guaranteed slot |
| `budgets` | Per-search caps: LLM calls, web searches, page fetches, seconds |
| `ttl_days` | Cache lifetimes |
| `providers` | Model order and fallbacks, timeouts, retries, circuit breaker, crawler politeness |

Operational settings (`providers`, `budgets`, `ttl_days`, workers) do not invalidate
cached results. Everything else does ([caching](caching.md#2-the-result-version)).

## 3. Running

| Command | Purpose |
| --- | --- |
| `make serve` | Web app at http://127.0.0.1:8000 with instant answers and background online refinement |
| `make serve-offline` | Web app using stored evidence only, with no API usage |
| `make search Q="Adobe" [MODE=--online]` | Command-line report (`--json` for the full report) |
| `make precompute [MODE=--online]` | Warm the cache for the directory companies |
| `make evaluate [MODE=--online]` | Benchmark report in `data/reports/evaluation.json` |
| `python -m compete fit` | Learn the score weights from graded pairs |
| `make stats`, `python -m compete buckets` | Store statistics; the largest induced clusters |
| `python -m compete serve --host 0.0.0.0 --port 8080` | Bind for a container or VM |

**Adding data.** Put raw exports (Ziplabs/LinkedIn JSON, JSONL or CSV) in `data/raw/`
and run `make build`. Rows merge by id, domain or name, and only changed companies are
re-enriched. For online enrichment of the head of the data, run
`python -m compete enrich --online --limit 500`.

## 4. Production deployment

- **Process.** Run `python -m compete serve --online --host 0.0.0.0 --port 8000` behind a
  reverse proxy (TLS, compression, rate limiting). The server is a threaded standard-library
  HTTP server. The foreground engine serialises its SQLite access, and the online
  refinement runs on one background worker with its own connection.
- **Storage.** `data/runtime/compete.sqlite` uses WAL mode. Back it up with
  `sqlite3 compete.sqlite ".backup backup.sqlite"`. It holds all caches, so keeping it
  saves provider credits.
- **Security.** The server only serves files from an allow-list and sends CSP, nosniff,
  no-referrer and frame-deny headers. Errors return generic JSON (details go to stderr),
  and query length is capped at 200 characters. Page text is never treated as instructions
  in AI prompts.
- **Costs.** A first online search uses about 5 web searches and about 10 LLM calls
  (batched). Repeats use none. Budgets cap the worst case per search
  (`budgets`: 80 LLM calls, 20 searches, 40 page fetches, 150 s).
- **Health.** `GET /api/health` returns `{status, mode, companies, uptime_seconds}`.

## 5. Performance

| Situation | Typical time |
| --- | --- |
| Cached result | about 1–10 ms |
| Offline search | about 0.3 s |
| Online, first search of a company (served progressively) | the page answers in under 1 s; refinement takes 30–60 s |
| Index build | about 1 s for 2,000 companies; 35 s for 30,000 |

**Scaling.** Per-search work is bounded by fixed limits (postings, cluster members,
shortlist), not by corpus size.

- `posting` maps onto a BM25 index such as OpenSearch.
- `DenseIndex.search` is a brute-force matrix product; replace it with FAISS/HNSW or
  OpenSearch k-NN above a few million offerings.
- k-means fits on a reservoir sample and assigns by streaming, so the build is a batch
  job at any size.

## 6. Troubleshooting

| Symptom | Check |
| --- | --- |
| Online search is slow, `rate_limited` in notes | The model is rate-limited. Fallbacks handle it, but set `GEMINI_MODEL` to a model with quota (`make doctor`) |
| `web_discovery:skipped_circuit_open` | A provider failed repeatedly and is paused for 5 minutes; check `make doctor` |
| A company is "not found" | Offline: it is not in the data, so add it to `data/raw/` or serve online. Online: no official site was found |
| Results did not change after a code or config edit | The server keeps its engine version from start-up: restart it |
| A competitor is missing | Run `make evaluate`: each missed reference is attributed to a stage ([evaluation](evaluation.md)) |
| Semantic layer off | `make setup` (installs packages and downloads models) |
