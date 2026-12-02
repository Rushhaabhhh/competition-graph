# Company Data Spine

Build a company and product evidence warehouse for direct business competitor
search. The warehouse resolves company identity, preserves evidence provenance,
reports what is usable at each scope, and returns up to 25 verified competitors
for a company or primary offering workflow.

```mermaid
flowchart LR
    A[Raw company exports] --> B[Normalize and resolve identity]
    I[Bulk identity snapshots] --> B
    B --> P[Join archive index to company domains]
    C[Local WARC and page snapshots] --> E[Extract source-backed offering claims]
    P --> C
    R[Reviewed offering catalog] --> E
    E --> D[DuckDB and partitioned Parquet evidence]
    D --> F[Readiness report and pair audit]
    D --> V[Verify offering pairs with source evidence]
    V --> C
    V --> O[Ranked direct competitors]
    V --> W[Partial overlap and withheld reasons]
```

## Run on the available sample

Run the commands from this folder. The demo reads the raw 1,000-company sample
from Demo-Standalone and the 500-company directory, local company context, and
reviewed offerings from Comp-Finder. It also loads the small first-party
evidence pack in `examples/first_party_offerings.json`. It writes a new snapshot under `data/`.

```bash
make setup
make demo
make test
make report
.venv/bin/python -m spine profile MongoDB
.venv/bin/python -m spine find MongoDB
.venv/bin/python -m spine find MongoDB --scope self-managed-document-databases
.venv/bin/python -m spine audit examples/business_pairs.csv
```

Python 3.12 and `uv` are required for setup. The demo, report, and evidence audit read local inputs. Add the supplied bounded archive replay with
`make demo PAGES=data/local/common-crawl-pilot.ndjson.gz AS_OF=2026-12-02`.
The archived input is optional. Set `ROOT=/path/to/CG-Hiretap` for a different
checkout location, or use `spine build` with your own paths.

## Find direct business competitors

The available input directory consists of the 500 curated company IDs and 1,000
raw sample company IDs. The candidate inventory includes those companies and
additional catalog and cached companies. A company found by external discovery
can enter the pool after its identity resolves.

```bash
.venv/bin/python -m spine pool MongoDB --offline
.venv/bin/python -m spine find MongoDB --offline
.venv/bin/python -m spine pool-audit --references examples/business_pairs.csv
```

**Retrieval.** Product, buyer, market, and liveness labels carry evidence
status. Descriptions, industries, inferred workflow tags, and LinkedIn
`similar` supply leads. The system merges per-offering BM25 and workflow
rankings with sourced comparison leads. An inferred label can put a company
in the pool. The evidence sieve decides whether it appears in results.

**Expansion.** The detector looks for a cold target, few plausible survivors,
low corroboration, and gaps in individual offerings. Provider proposals need
an unambiguous known identity or corroboration from a first-party publisher.
The recovery pass spends the remaining budget on leads backed by a workflow
or a discovery channel. It searches for the missing product on that company's
domain and rechecks after the bounded fetch. The same evidence rules apply to
local and outside candidates. Final ordering uses documented workflow coverage,
buyer and market evidence, and stable ties.

**Providers.** Copy `.env.example` to `.env` and set `GEMINI_API_KEY` for
Google Gemini discovery. The default is `gemini-3.1-flash-lite`, configurable
with `GEMINI_MODEL`. Vercel AI Gateway is an alternative using
`AI_GATEWAY_API_KEY` and `AI_GATEWAY_MODEL`. Add `FIRECRAWL_API_KEY` for web
discovery and first-party page selection. The CLI accepts `--env-file FILE`. When a
provider is configured and the detector triggers, `find` can use the provider.
`--offline` uses local records and the cache. Request and page limits are in
`config/discovery.json`.

**Cache.** `data/search.sqlite3` stores discovered company cards, page
captures, unresolved identities, provider responses, and pair verdicts,
including rejected and unverified pairs. Changed evidence or sieve code
invalidates the corresponding verdict cache key. Prior discovery records
become searchable on later related queries.

**Evaluation.** Pool counts measure breadth. Use a reviewed reference list
with `pool-audit` to measure Recall@50, @100, @200, and @300. The included
pair file is a regression fixture. Measuring capture of the correct 25–30
competitors requires independently reviewed target lists of that size.

## Offering verification

The verifier records a decision and two source excerpts for each comparable
offering pair. A controlled workflow or an exact, sourced action, object and
outcome can establish a task match. Buyer fit and required availability still
have to pass. A narrow offering can verify in its own scope. A secondary
offering that otherwise qualifies goes to `partial_overlaps`. Only
`verified_direct` enters the direct results. `unverified` indicates missing or
conflicting evidence. `rejected` includes affirmative incompatibilities and
same-company or group exclusions.

```bash
.venv/bin/python -m spine find Microsoft --scope spot-virtual-machine-compute --offline
.venv/bin/python -m spine verify-audit examples/business_pairs.csv
.venv/bin/python -m spine compare-verifiers --company MongoDB --save /tmp/mongodb-pool.json
.venv/bin/python -m spine compare-verifiers --replay /tmp/mongodb-pool.json
```

The comparison runs both verifiers against the same frozen cards with no
provider calls. Use `--company MongoDB --reuse-pool /tmp/mongodb-pool.json` after
a warehouse refresh to bind the same candidate IDs to current evidence.
Gemini supplies leads for discovery. Source-backed checks make the admission
decision. No labelled performance target has been established on the complete
company population.

## Inputs

| Flag | File contract |
| --- | --- |
| `--raw` | Company exports in JSONL, a JSON array, or Parquet. Gzip and bzip2 text inputs are supported. |
| `--directory` and `--details` | Directory names and stable IDs, plus optional company context keyed by the same ID. |
| `--reviewed` | Comp-Finder's named product and service evidence catalog with the original directory IDs where available. |
| `--identity` | JSONL or Parquet of projected identity and registry records. Use `linkedin_id`, `linkedin_slug`, or `company_id`, plus `domain`, `source_url`, `source`, `version`, `observed_on`, and `status`. Optional fields are `quote`, `registry_id`, `group_id`, and `legal_status`. Use `evidence` only for an authoritative, exact identity mapping. |
| `--wikidata` | A line-formatted Wikidata dump or sliced export, optionally compressed. Joins official websites (P856) through LinkedIn slugs (P4264) or numeric IDs (P14756). Parent claims (P749) carry QID provenance. |
| `--pages` | NDJSON with `url`, `observed_on`, `html`, optional source and version, and optional archive byte-range metadata. |

The bulk registry contract accepts exact ID crosswalks from sources such as
GLEIF, Companies House, or an internal registry. Provider-specific joins
require their exported source files and ID crosswalk. Location registries and
company headquarters are context for corroboration. Product market evidence
comes from a documented product-level availability claim.

Normalized company records preserve genuine zero employee counts and discard
name echoes from descriptive features. A directory row and a raw row can share
an ID when their normalized name and exact host agree uniquely. Ambiguous
LinkedIn keys and conflicting authoritative domains are withheld from direct
matching. WAT backlinks supply inferred identity leads, and archived
Organization `sameAs` can confirm them when the organization name agrees.
The file `config/workflows.json` defines conservative local extraction rules
for a bounded set of workflows. The reviewed catalog contributes additional
documented workflows.

## Bring in public bulk archive data

Load Common Crawl URL Index Parquet shards for the selected crawl partitions.
The Common Crawl URL Index provides the exact columns used by the local join.
The project reads the shards you provide. [Common Crawl URL Index](https://www.commoncrawl.org/url-index)

```bash
.venv/bin/python -m spine probe /path/to/index/*.parquet --output /tmp/spine-captures.ndjson
.venv/bin/python -m spine capture /tmp/spine-captures.ndjson \
  --warc-root /path/to/local/warc-root --limit 300 \
  --output /tmp/spine-pages.ndjson --errors /tmp/spine-capture-errors.ndjson
make demo PAGES=/tmp/spine-pages.ndjson
```

`probe` reports domains with selected pages and counts by page type, based on
the supplied partitions. It keeps the newest captures and caps captures per
domain and page type. `capture --allow-network` is an explicit bounded
alternative to local WARC files and reads public archive byte ranges. The
working slice was validated on captures from CC-MAIN-2026-47. Use WAT files
with `scan-wat ... --version CRAWL_ID --output links.ndjson`, then add that
manifest with `build --identity links.ndjson`.

For a late candidate with missing or stale evidence, `refresh-page COMPANY URL
--output fresh.ndjson` captures one page on a verified domain after checking
robots. Supply that file on the next build along with the existing source
inputs. Apply the upstream terms for each archive and dataset.

## Outputs and verification

`data/current` points to the published snapshot. `spine.duckdb` serves local
queries. `profiles.parquet` is a compact projection for a serving index.
`evidence/` contains Parquet partitions by source and dataset version, with
identifiers, field values, excerpts, source URLs, observation dates, and
archive locations where available. `manifest.json` records source file
hashes, the effective date, and code and extraction rule versions.
An identical build reuses the published snapshot. A refresh uses cached page
extraction for unchanged content and rules.

- **Class A** has comparable product and buyer evidence, documented market
  availability for its primary offerings, and a recent site or registry signal.
- **Class B** has comparable primary offering evidence and some missing or
  stale evidence, such as incomplete markets or recent activity.
- **Class C** has insufficient evidence to compare a primary offering.

A direct result requires verified identity and primary offerings, a shared
workflow, compatible buyer evidence, and availability where the workflow
requires it. Category-only overlap requires an additional shared workload and
buyer segment. Same-owner and same-domain candidates are excluded. The result
preserves both products and their evidence. The number shown is a count of
documented matches available to the selected scope.

Use the audit command with a CSV containing `target,candidate,workflow,expected`.
Expected labels are `direct`, `excluded`, and `undecidable`. The command
reports resolved, correct, and abstained pairs separately. The included
examples exercise the pipeline. A held-out pair set and independent claim
review are needed to estimate extraction accuracy and precision.

## Refresh and scope limits

Re-run the build when new source partitions arrive. The current rules apply a
12-month window to dated offering evidence, a 90-day window to dated market
evidence, and a 30-day recency window to site or registry activity signals.
A successful archive response is a website observation. Registry status and
product availability remain separate. Keep the source snapshots used for
each published build so the evidence can be replayed.

The project includes a local DuckDB server-side query path and Parquet export.
The full production corpus, archive shards, licensed vendor data, and bulk
registry crosswalks must be supplied for a larger audit. Readiness for the
available sample is measured. Corpus-wide coverage, the proposed 200-page
review, and the economic limits of a 17M-row build require separate validation.
