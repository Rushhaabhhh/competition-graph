# Caching

Every expensive step is cached in SQLite (`data/runtime/compete.sqlite`). The store is
the only cache: there is no separate service. Generic caches use the `cache(ns, key,
value, expires)` table, and domain caches use their own tables.

## 1. Cache inventory

| Namespace / table | Key | Value | TTL | Invalidated by |
| --- | --- | --- | --- | --- |
| `cache:result` | `fp(version, target_id, online, limit)` | Full search report | 7 days (`ttl_days.result`) | `version` change, TTL |
| `cache:verdict` | `fp(version, target vectors, candidate vectors, channels, judge?, roles, markets, group)` | One verification decision | 60 days | Any input change. Outage outcomes are never cached |
| `cache:judge_pair` | `fp(pair evidence)` | Validated judge verdict for one pair | 60 days | Evidence text change |
| `cache:llm` | `fp(system, user[, strong model])` | Parsed LLM JSON | 90 days | Prompt or input change |
| `cache:page_names` | `fp(target, url, page text)` | Names read from one comparison page | 30 days | Page text change |
| `cache:search` | `fp(query, limit, scrape)` | Web search results (with page markdown) | 30 days | |
| `cache:nominations` | `name_key(target)` | Comparison pages naming alternatives `[{url, scope, names, observed}]` | 30 days (web) or permanent (reference) | Appended by web discovery |
| `cache:breaker` | provider name | Circuit-breaker state | 4 × cooldown | Successful call |
| `page` table | URL | Crawled page text and content hash | 30 days (`ttl_days.page`) | Refetched after TTL |
| `embedding` table | `(company_id, offering_id)` | Offering embedding | Until text changes | `text_hash` mismatch |
| `edge` table | `(target, candidate)` | Last decision, score and feature snapshot | Overwritten per search | |
| `bucket` (`learned:*`) | `(bucket, company)` | Verified or probable competitors written back per cluster or industry | Max weight kept | |

`fp(…)` is the first 20 hex characters of SHA-256 over the canonical JSON of its arguments.

## 2. The result version

`Engine.version()` is a fingerprint of everything that can change a result:

- the config, **excluding** operational settings (`providers`, `budgets`, `ttl_days`,
  `*_workers`, `verify.workers`, `importance.seconds`),
- the index version (set on every `index` rebuild),
- the fitted score model, if any,
- a hash of the source of the result-defining modules (`verify`, `score`, `discovery`,
  `rank`, `web`, `vectors`, `text`).

So tuning workers, timeouts, budgets or models keeps cached results. Changing a threshold,
a weight, ranking logic or rebuilding the index recomputes them.

## 3. Read path for one search

1. `cache:result`: return in about 1 ms on a hit.
2. Discovery reads `cache:search`, `cache:page_names` and `cache:llm` before any network call.
3. Verification reads `cache:verdict` per pair. The judge reads `cache:judge_pair` per pair,
   and only uncached pairs are batched to the LLM (5 pairs per call).
4. The crawler reads the `page` table before fetching. Embeddings are recomputed only when
   offering text changes.

## 4. Warming

| Command | Effect |
| --- | --- |
| `python -m compete precompute` | Offline results for every directory company, about 25 s for 500 |
| `python -m compete precompute --online --limit N` | Online refinement for the first N directory companies. Uses web-search and LLM credits (about 5 searches and 10 LLM calls each) |
| `serve --online` | Each first request answers immediately and refines in the background; later requests hit the cache |

## 5. Resetting

- `make clean-runtime` deletes the store; rebuild with `make build`.
- To drop only results, run
  `DELETE FROM cache WHERE ns IN ('result','verdict')` against `data/runtime/compete.sqlite`.
  Provider caches survive, so recomputing costs no credits.
