# Direct competitor search

Choose one of 1,500 internal companies to find ranked business competitors from local evidence, external discovery and reusable offering buckets. Results include product matches, source URLs, competitive strength and separate evidence confidence. Directory and shared-bucket proposals remain review leads until product evidence establishes a competitive relationship.

```bash
make web PORT=8000
```

Open http://127.0.0.1:8000. Use `make web MODE=--offline PORT=8000` to search collected evidence without provider calls. This project uses the sibling Data-Spine environment and published warehouse. On a fresh workspace, run `make setup` and `make demo` in Data-Spine first.

## Unified dataset

Use **`data/dataset/`** for the published data:

| File | Contents |
| --- | --- |
| `companies.sqlite` | Authoritative serving inventory and all persistent caches |
| `evaluation.json` | Sourced five-company development comparison against the saved previous results |
| `inputs.json` | All 1,500 selectable company IDs, descriptions, industries and evidence-backed offerings |
| `companies.json` | The selected top 100, selection measurements and their complete search reports |
| `sources.json` | Inspected public-directory name projections, source URLs and collection dates |
| `coverage.json` | Current-policy result counts, verified/provisional totals and bucket reuse measurements |
| `similar-companies.json` | Counts and candidate IDs for shared-bucket retrieval on the other 1,400 inputs |

`data/dataset/companies.sqlite` is the authoritative serving database. The old `data/companies.sqlite` path is a compatibility symlink. Its `prepared_result` table holds prepared searches and `evaluated_bucket` holds reusable candidates. The JSON files are exports of that same pipeline. Changes to JSON exports alone do not change search results. `sources.json` is imported by the preparation command as provisional discovery evidence.

```bash
make precompute MODE=--offline  # reuse collected evidence; zero provider calls
make precompute                # permit configured discovery and enrichment providers
make test
```

Preparation runs serially to avoid concurrent SQLite writes, saves a checkpoint after every company, and runs two passes so early targets can use buckets populated later. Internal checkpoints live in `data/interim/top100/`. The top 100 are selected using supplied directory order and observed LinkedIn employee counts, with weights in `config/precompute.json`. This is a prominence heuristic, not a global revenue ranking.

Prepared full lists are reused while their policy, target fingerprint and lifetime remain valid. Short lists are retried as evidence grows. The SQLite reuse index retains source-backed candidates from the top 50 admitted by each search, including reserve candidates beyond the 25 shown. Shared markets within a product category receive the highest retrieval priority, followed by shared categories, workflows, offering groups and industry. The verifier checks every borrowed lead against the new target before ranking. Only candidates with independent retrieval evidence can be published again into the reuse index. See [the coverage report](docs/coverage-update.md) for the measured effect.

## Validation and limits

`make eval` runs the scoped source fixture audit. `make benchmark` evaluates five varied companies against the sourced development judgments and writes `data/dataset/evaluation.json`. `make benchmark MODE="--offline --fresh"` recomputes ranking and pair scores from stored evidence. `make benchmark MODE=--online` permits provider calls. `make test` checks source citations, rejection handling, timeouts, ranking, prepared-cache validity and bucket isolation.

Coverage counts measure returned results separately from verified results. They do not measure independent match precision. Some companies still lack enough evidence for 25 defensible matches. Gemini timeouts and Firecrawl rate limits affected the collection run; the offline refresh uses the successful captures. We do not manufacture approval or restore rejected entries to fill those gaps.

See [architecture](architecutre.md), [evaluation](docs/evaluation.md) and generated `data/dataset/coverage.json`. Provider credentials stay in `.env`; `data/` and secrets are ignored by version control. No talent-peer workflow is included in this application.

## Independent review

Run `make review-pool MODE="--review-dir data/dataset/review-next"` after producing the priority report. It exports company and product sheets across sectors, with the five development companies excluded and ranks hidden. The product sheet includes cross-category controls. An independent reviewer supplies grades and a reviewer identifier. Run `make review-benchmark MODE="--review-dir data/dataset/review-next"` to score the marked sheets. See [review instructions](docs/evaluation.md) for the rubric and metric definitions.

## Product-first comparison

The product rubric weighs functionality 35%, workflow 25%, buyer evidence 15%, substitution 15%, and compatibility 10%. Each focal product contributes its strongest validated match to the portfolio-weighted lower bound. The list sorts by that ranking score, followed by observed strength, evidence coverage and stable company ID. Documented-scope strength remains visible alongside overall company strength, which requires adequate portfolio and comparison evidence. Product and segment classifications explain the matches. Company-level relationships remain unclassified when the overall evidence is incomplete.

The rubric is in `config/comparison.json`; its behavior and formulas are in [architecture](architecutre.md). The newer no-forced-matches rule means a search can return fewer than 25 competitors. Source-backed names lacking product evidence remain in the review queue.

The latest rubric uses sourced portfolio references; without one, full-company overlap stays unknown. Confidence varies with source support and coverage instead of sharing a fixed catalog cap. See `catalog/research.json` for cited attributes and `config/domains.json` for feature adapters. The data and weights still need independent review; no claim of perfect competitor precision is made.

## Product category safety

`config/product_taxonomy.json` defines normalized product categories and fundamental customer problems. A hard gate blocks unrelated categories **before** feature scoring and judge acceptance. Shared parent categories or words such as “document” and “storage” are insufficient. Cached attributes are bound to stable product IDs; conflicting claims remain quarantined for audit. Cross-category substitutions require an explicit permission plus source-backed pair evidence and are disabled by default.

Product details show **category match**, **supported functional overlap** and **competitive substitutability** separately. A category match of 100 is classification only. Matching the known 45% of the capability rubric produces 45/100 functional overlap; unproven substitution stays unknown. There is no generic “100/100 product match” headline.
