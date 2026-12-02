# Data and storage

## Source layers

| Source | What it contributes | How search uses it |
| --- | --- | --- |
| Data-Spine `data/current/spine.duckdb` | Normalized company identities, descriptions, industries, active offerings and discovery hints | `make build` imports company cards and selectable IDs into SQLite |
| [`catalog/offerings.tsv`](../catalog/offerings.tsv) | Products and services with workflow labels, publisher URLs and excerpts | Adds documented offerings when the company and publisher match |
| [`catalog/brands.tsv`](../catalog/brands.tsv) | Cited brand and parent relationships | Supports corporate deduplication and family exclusion |
| [`catalog/research.json`](../catalog/research.json) | Product attributes, business-line weights, limitations and ownership | Supplies cited, product-specific evidence to the comparator |
| [`catalog/imported-offerings.json`](../catalog/imported-offerings.json) | Imported product observations | Supplements the primary research catalog |
| [`catalog/discovery.json`](../catalog/discovery.json) | Dated market comparisons, named alternatives and known aliases | Nominates leads with a source and market scope |
| `data/dataset/sources.json` | Local projections of public-directory names and citations | Imported by priority precomputation into the comparison cache |
| [`benchmarks/`](../benchmarks/) | Reference pairs and submitted names grouped by corporate identity | Read by evaluation to compare actual output against references |

The warehouse supplies 500 curated directory inputs and 1,000 supplemental inputs. The `company` table also contains ineligible-for-selection cards used as candidates. Discovery can add external candidates at search time. The browser directory only reads rows whose source is `directory` or `raw`.

## Evidence and identity

- A company card stores its stable ID, display name, publisher domain, corporate grouping and available profile text. The card can have primary claims, secondary or contextual claims, and discovery hints.
- A product claim records a named offering, workflow and cited evidence. Its stable product ID combines publisher and normalized product name. Category and capability observations are attached to that product ID.
- The source policy specifies which publishers can support third-party claims such as buyer segments and markets. Technical functionality and identity use first-party evidence. Descriptions and industry labels are available for retrieval and lead overlap.
- Comparison projections record that a source named an alternative. They enter discovery with their market scope, URL and observation date. A product judgment requires the verifier's own evidence.

## SQLite tables

`data/dataset/companies.sqlite` is the serving database. `data/companies.sqlite` is its compatibility symlink. The materializer takes a transactional snapshot of changed source inputs. It uses SQLite WAL mode and skips work if the upstream and catalog fingerprints match.

| Table | Key | Stores |
| --- | --- | --- |
| `company` | `id` | Name, input source and serialized company card |
| `meta` | `key` | Materialization version, upstream snapshot ID and as-of date |
| `search_cache` | `(kind, key)` | Versioned or content-addressed JSON payloads with expiry |
| `prepared_result` | `company_id` | Whole priority result, engine policy, target hash and expiry |
| `evaluated_bucket` | `(bucket, origin_id, candidate_id)` | Source-linked evidence-ranked leads and the originating search |

## Cache reuse

| Record | Reuse unit | What carries forward |
| --- | --- | --- |
| Comparison search, model leads, page captures | Request, provider or URL as appropriate | The original response or extracted names |
| `card` and `lead_card` | Canonical or provisional company ID | Resolved identity and sourced evidence, or discovery-only references |
| `verdict`, `judge`, `product_comparison` | Exact evidence and the applicable policy | Pair decisions and comparison scores, including reusable rejections |
| `bucket` and `evaluated_bucket` | Workflow, category, market, offering group or industry | Candidate IDs and applicable provenance. The new target gets a new verdict and score. |
| `result` and `prepared_result` | Company, current policy and the cache's additional validity fields | Completed search payload |

Ordinary results include the provider mode and inventory or bucket generation in their cache key. Prepared results use a policy fingerprint, target fingerprint and expiry. Offline search can serve a valid short prepared list. Online search can refresh one with fewer than 25 evidence-ranked matches. `fresh=1` recomputes the result from the available evidence and preserves access to cached captures and judge decisions. A pure file move preserves source fingerprints when the source bytes remain the same.

## Published files

| Path under `data/dataset/` | Contents | Produced by |
| --- | --- | --- |
| `companies.sqlite` | Serving inventory and persistent caches | `make build`, search and precomputation |
| `inputs.json` | Selectable IDs and available company profile facts | `make precompute` |
| `companies.json` | Priority selection and one complete report per prepared company | `make precompute` |
| `coverage.json` | Priority coverage, failures and shared-bucket counts | `make precompute` |
| `similar-companies.json` | Results of the priority-bucket-only evaluation on other inputs | `make precompute` |
| `evaluation.json` | Development benchmark metrics and per-target reports | `make benchmark` |
| `directory-coverage.json` | Saved full-directory audit from the published run | `make coverage` produces the underlying totals on stdout |
| `review/` | Company- and product-level worksheets for independent review | `make review-pool` |

Batch checkpoints live in `data/interim/top100/`. The application serves from SQLite. JSON reports are useful for inspection, comparison and independent review.
