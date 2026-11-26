# Comp-Finder architecture

Comp-Finder accepts one company from a fixed 500-company workbook and ranks two independent candidate lists. **Business competitors** sell overlapping offerings to compatible customers. **Talent peers** compete for similar skills, roles, and seniority. The UI first shows up to 25 companies per list with rank, score, and reasoning. After ranking finishes, it appends the next qualifying company to each list every 20 seconds until that list runs out.

This document describes the implementation and the data snapshot inspected on **25 November 2026**. The sibling **Competiton-Finder** project supplies a local company-details snapshot and an optional business-profile catalog. Comp-Finder runs its own search, ranking, API, and browser UI.

## 1. Workflow at a glance

The [presentation workflow](Competitor-Finder.md) shows the search end to end. The [ranking benchmark](ranking-improvements.md) measures relevance, coverage, and latency for the local models.

```mermaid
flowchart TD
    A["Workbook<br/>500 company IDs and names"] --> B["Validate and normalize ID + name"]
    B --> C["data/companies.json"]
    C --> D[("SQLite company directory")]
    E["Competiton-Finder profiles<br/>source evidence and weighted labels"] --> F["Verify input identity<br/>map equivalent offering tags"]
    F --> G[("Shared business catalog")]
    S["Curated seed profiles"] --> P["Build input profile and candidate pool"]
    J["Official job boards or imported job JSON"] --> K["Snapshot, deduplicate, normalize"]
    K --> L[("Observed hiring profiles")]
    D --> P
    G --> P
    L --> P
    UI["Browser company picker + Find Peers"] --> H["POST /api/find"]
    H --> P
    P --> BR["Business scoring and eligibility"]
    P --> TR["Talent scoring and eligibility"]
    BR --> Dense["Dense similarity on qualified candidates"]
    TR --> Dense
    Dense <-->|"Reuse profile vectors"| Vectors[("SQLite embedding cache")]
    Dense --> Order["Order scores<br/>Business shortlist and core-offering rerank"]
    Order --> Cross["Cross-encoder rerank<br/>Up to 50 per track"]
    Cross --> Gate{"Short track and search capacity remains?"}
    Gate -- "Yes · business below 75 or talent below 25" --> X["Expand the short track<br/>AI Gateway, then Firecrawl"]
    Gate -- No --> Status{"25 qualified on each track?"}
    Status -- Yes --> Complete["Complete run"]
    X <--> Cache[("Provider response cache<br/>SQLite cache table")]
    G --> Evidence[("Reusable evidence<br/>peer_evidence and peer_signals")]
    L --> Evidence
    X -->|Verified profiles| Evidence
    Evidence --> P
    X --> P
    Status -- No --> Incomplete["Incomplete run + reason"]
    Complete --> R[("Run and ranked results")]
    Incomplete --> R
    R --> AP["GET /api/run?id=…"]
    AP --> UI2["Two ranked lists with scores,<br/>confidence and explanations"]
```

The batch path builds durable input data. The interactive path reads those inputs, reuses cached evidence, and expands the candidate pool on demand. Retrieval determines which companies can be considered. Eligibility determines which can appear in a list. The weighted scorers order the companies that qualify.

## 2. Inputs, ingestion, and storage

### Directory ingestion

The usable workbook is `data/raw/500 companies data.xlsx`. Its two columns are `S.No.` and `Company Name`.

1. `src.profiling.directory` reads the workbook with `openpyxl` in read-only mode.
2. It validates positive integer IDs, normalizes names to Unicode NFC, collapses whitespace, and rejects duplicate IDs or normalized names.
3. It writes `data/companies.json` with **only** `id` and `name`.
4. `src.storage.db` loads that JSON into SQLite. The workbook ID becomes `companies.sno`. The SQLite primary key `companies.id` links profiles, snapshots, and results. Re-import uses the canonical identity to retain existing SQLite IDs.
5. The search API filters to `sno IS NOT NULL`. An external company can have a canonical ID and appear in results independently of the original directory.

The workbook establishes membership and identity. It has no company descriptions, offering labels, job postings, or headcount fields. [Directory validation](../src/profiling/directory.py) · [Directory loader](../src/storage/db.py)

### Database relationships

```mermaid
erDiagram
    COMPANIES ||--o| COMPANY_DETAILS : collected_company_metadata
    COMPANIES ||--o| CATALOG_PROFILES : imported_company_evidence
    COMPANIES ||--o| PROFILES : persisted_business_profile
    COMPANIES ||--o| TALENT_PROFILES : persisted_talent_profile
    COMPANIES ||--o{ JOB_SNAPSHOTS : historical_postings
    COMPANIES ||--o| OBSERVED_TALENT : latest_normalized_snapshot
    COMPANIES ||--o{ CANDIDATES : discovered_for_input
    COMPANIES ||--o{ RUNS : queried_company
    RUNS ||--o{ RESULTS : business_and_talent_rows
    COMPANIES ||--o{ RESULTS : ranked_candidate
```

| Table | Purpose |
| --- | --- |
| `companies` | Canonical identity, workbook number where applicable, website, scale fields, and source metadata |
| `company_details` | Compact local metadata and source references from the collected company database, linked by SQLite company ID |
| `catalog_profiles` | Imported offering tags, sector, industry, business attributes, provenance, and optional external input scope |
| `profiles`, `talent_profiles` | Profiles saved for the selected input and companies shown in results |
| `job_snapshots` | Raw posting payloads by employer, date, and source URL |
| `observed_talent` | Latest normalized hiring features from posting snapshots |
| `cache` | Provider, query and parameter hashes, plus responses used by enrichment and discovery |
| `embedding_cache` | Normalized vectors keyed by the local encoder version and profile text hash |
| `candidates` | Logged associations between a query company and candidates, including source and offering context |
| `runs`, `results` | Progress, terminal status, ranks, scores, feature values, explanations, and blockers |
| `gold_pairs` | Separate storage for human relevance judgments |

All runtime tables live in `data/peerfinder.db`. The current interactive pool is assembled from the seed, catalog, local company details, observed hiring profiles, and provider discovery and enrichment. The `candidates` table records candidates associated with runs. The separate `peer_evidence` and `peer_signals` tables index reusable profiles by exact offering or observed skill. [SQLite schema](../src/storage/db.py) · [Persistence](../src/app/pipeline.py)

## 3. Company enrichment and weighted offering profiles

Comp-Finder keeps collected company details alongside the offering evidence used to qualify competitors.

| Source | How it enters the system |
| --- | --- |
| Curated seed | 36 profiles with company names, weighted offering tags, customer types, capabilities, geography, and curated hiring features |
| Local details snapshot | Reads `data/company_details.json` into SQLite and attaches collected metadata to compatible directory profiles |
| Imported catalog | Reads evidence from the sibling project’s profiling SQLite database, including active taxonomy labels and already verified, scoped external candidates |
| On-demand provider | AI Gateway proposes names. Firecrawl supplies first-party web evidence or links to supported public career boards. |

The details snapshot comes from `company_info` in Competiton-Finder's
`data/db/companies.sqlite3`. The transfer matches both workbook ID and
normalized name. It keeps a bounded description, specialties, reported
industries, URL, location, organization type, size and latest available
headcount and revenue statements. The statements retain the reported date
where available and original unit. LinkedIn employee counts are stored
separately. Rows flagged in the upstream identity review retain only their
directory identity and the review reason. Reviewed company profiles take
precedence. [Snapshot loader](../src/profiling/company_details.py)

The catalog importer opens the upstream database read-only. It matches original rows on workbook source ID and normalized name. Upstream `label_run` precedence is human, then LLM, then rules, with the newest valid run preferred within a source. Comp-Finder imports the specific offering labels and supporting quotes from that run.

The logical hierarchy is **sector → industry → specific offering**. Each offering has a weight and a core or adjacent role. For example, the catalog translates an upstream `saas_crm` label into the seed’s `crm` tag. Other specific offering IDs retain their upstream taxonomy version to avoid accidental collisions. A broad industry label or a system-generated unspecified offering contributes context for discovery while leaving the specific-offering list empty. External catalog candidates remain scoped to their original discovery inputs.

The app loads `data/verified_offerings.json` at startup. It stores source URLs, excerpts, buyer types, and known markets for reviewed directory companies and external providers. The US checking cohort uses first-party product pages and the Bank On certification directory. [Bank On certified accounts](https://joinbankon.org/accounts/)

The local pool preserves the curated seed’s richer offerings and can add distinct imported offerings. It can also retrieve previously indexed candidates through their matching offering tags, including previously scoped external candidates. Observed hiring data is merged independently. During expansion, first-party company pages can fill missing business offerings, and supported public career boards can fill missing hiring evidence. A company's evidence can support one track while leaving the other track sparse. [Curated profiles](../src/profiling/seed.py) · [Catalog import and merge](../src/profiling/catalog.py) · [Profile enrichment](../src/discovery/providers.py)

## 4. Hiring ingestion and talent preprocessing

```mermaid
flowchart LR
    A["Verified employer and board mapping"] --> B["Greenhouse, Lever, Ashby, Workday,<br/>SmartRecruiters or supplied JSON"]
    B --> C[("Dated raw snapshot")]
    C --> D["Deduplicate by requisition or job identifier"]
    D --> E["Normalize titles, HTML text, and locations"]
    E --> F["Rule-based role and seniority categories"]
    E --> G["Controlled skill aliases"]
    F --> H["Normalized employer hiring profile"]
    G --> H
    H --> I["Prefer observed evidence over<br/>curated or inferred hiring signals"]
    I --> J["Reusable skills index and talent ranking"]
```

`src.hiring.jobs` collects published postings for a specified employer and board slug using the documented Greenhouse, Lever, or Ashby feed. The reviewed batch collector also samples postings from public Workday career sites where crawler rules allow collection. Each Workday snapshot retains the listing response and up to 15 distinct job descriptions. The batch collector also reads public SmartRecruiters postings, checks employer identities, and samples up to 15 descriptions. Custom sources can be imported as supplied JSON with an official source URL. Board mappings are explicit inputs. Coverage therefore depends on the employer boards that have been identified and collected.

For each snapshot, preprocessing:

1. Stores the raw JSON and snapshot date.
2. Keeps one posting per requisition identifier, falling back to other source posting identifiers where necessary.
3. Removes markup from descriptions and matches role families such as backend, data, ML, SRE, and design from titles.
4. Maps explicit seniority terms and normalizes the recognized role and seniority counts into separate distributions.
5. Retains the joint role-by-seniority counts and extracts skills using a controlled dictionary, including aliases such as `K8s → kubernetes`. It counts each skill once per distinct posting.
6. Retains hiring locations, posting count, normalized features, and source URL. The latest observed snapshot supplies the hiring profile for ranking.

The talent scorer uses the **set of observed skills** and the normalized distributions. Posting counts, skill counts, and hiring geography remain available for analysis. They have no direct weight in the current formula. Historical snapshots provide the data needed for future trend features. A current recorded snapshot can be small because only positions exposed by that feed are counted. [Job collectors and preprocessing](../src/hiring/jobs.py) · [Talent scoring](../src/ranking/rank.py#L233)

## 5. Search orchestration, expansion, and caching

```mermaid
sequenceDiagram
    participant B as Browser
    participant S as HTTP server
    participant W as Search worker
    participant D as SQLite
    participant P as Providers

    B->>S: GET /api/search?q=…
    S->>D: Look up original directory names
    S-->>B: Matching names and IDs
    B->>S: POST /api/find with company
    S->>D: Persist run before returning its ID
    S-->>B: run_id
    S->>W: Start background search
    W->>D: Build profile and local pool
    W->>W: Rank both tracks
    loop Up to three rounds for short tracks
        W->>D: Look up cached discovery and enrichment
        opt Cache miss and request budget available
            W->>P: Track-specific LLM or web search
            P-->>W: Candidate names and company evidence
            W->>D: Cache usable responses
        end
        W->>W: Merge candidates and rerank both lists
    end
    W->>D: Save results and terminal status
    B->>S: GET /api/run?id=…
    S-->>B: Progress, result lists, and blocker if present
```

**Initial pass.** The ranker loads the stored input profile and reuses matching offering and skill evidence. It scores the local candidate pool and publishes provisional results while live discovery is underway.

**Business expansion.** The worker targets 75 eligible business candidates, including when it already has enough to display 25. It checks cached proposals and consumes pending leads before requesting another batch. The LLM and Firecrawl use the industry and the highest-weight specific offering buckets, including recorded buyer types and markets. The worker verifies leads against company evidence and indexes their own offering tags in `peer_signals`. A later search in the same bucket can reuse those profiles. Talent expansion still runs when the talent list is short.

**Cost and retries.** The tracks share a default budget of 32 outbound calls and 35 seconds of live lookup time, with up to three expansion rounds. Cache hits avoid outbound calls. The budget, provider responses, and available evidence can leave fewer than 75 verified candidates. The run API reports proposal count, verified shortlist size, and target in `business_pool`.

**Limit of verification.** Imported external catalog records come from the upstream verified pool. The web path uses keyword matches on first-party domains and stores evidence URLs. AI Gateway names alone are excluded from ranking. On-demand talent candidates need a matching public job board, while the curated seed hiring profiles remain available with low confidence. True corporate-family resolution and independently checked offering evidence for every live discovery candidate are still coverage and quality work. [Search worker](../src/app/pipeline.py) · [Provider code](../src/discovery/providers.py) · [Candidate pool](../src/ranking/rank.py#L139)

## 6. Scoring, qualification, and reranking

Both tracks score against the current candidate pool. The scoring corpus includes the selected input and the available candidates. Base text consists of industry, sector, offering tags, capabilities, and business model. Business ranking also uses copied reported industries, specialties and a short description excerpt. Tokens are lowercased alphanumeric terms. This is a local lexical/vector implementation with BM25 and **TF-IDF cosine**. Scores and explanations can change as the candidate pool changes because document frequencies are recalculated for that pool.

### Business competitors

| Feature | Weight | Calculation |
| --- | ---: | --- |
| Offering overlap | 40% | Weighted Jaccard, the sum of minimum tag weights divided by the sum of maximum tag weights |
| Customer compatibility | 12% | 1 for equal nonblank types, 0.5 for B2B versus B2B2C, otherwise 0 |
| Market overlap | 10% | Jaccard overlap between normalized geography strings |
| BM25 | 18% | Lexical relevance with `k1=1.5` and `b=0.75`, scaled as `BM25 / (BM25 + 3)` |
| Text cosine | 20% | Cosine between the two TF-IDF profile vectors |

The current business eligibility gate requires **first-party or trusted catalog evidence, at least one shared offering tag, and positive customer compatibility**. Each shared offering uses its own customer type when recorded and falls back to the company-level type. A shared offering qualifies only if its markets overlap when both records specify markets. Market similarity uses the stronger overlap between the shared offering and company geography. Core and adjacent tags both participate.

### Talent peers

| Feature | Weight | Calculation |
| --- | ---: | --- |
| Skill overlap | 45% | IDF-weighted Jaccard over skill sets, reducing the influence of widely shared skills |
| Role mix | 20% | One minus normalized L1 distance between role distributions |
| Seniority mix | 15% | One minus normalized L1 distance between seniority distributions |
| Text cosine | 20% | TF-IDF cosine from company profile text |

The talent gate requires a shared skill. If both profiles have observed postings, the explanation cites observed hiring evidence and returns medium confidence. When a match relies on an existing curated hiring profile, the result is low confidence. The implementation has no mobility-flow or PageRank component, and the score is a similarity measure rather than a calibrated probability.

### Final ordering

1. Compute the weighted features for each track, then apply its evidence checks.
2. Encode qualified company profiles with MiniLM and blend cosine similarity into both tracks. SQLite reuses normalized vectors by model version and text hash.
3. For business, rerank up to 75 eligible candidates using 90% of the combined score and 10% matched core-offering coverage. For talent, carry forward the combined hiring and dense score.
4. Run the cross-encoder on up to 50 candidates per track. It scores the query and candidate text together, then blends relevance into the leading rows. The ranker sorts by descending score with company name as the tie-breaker.
5. Save ranks, component scores, and explanations. Report a shortfall when fewer than 25 candidates qualify on either track.

Both models run on CPU as part of the standard app. `make setup` installs shared dependencies and verifies the downloaded model files. The offline Salesforce test checks 25 unique rows per track, both semantic signals, reproducible scores, and embedding reuse. [Ranking code](../src/ranking/rank.py) · [Local models](../src/ranking/semantic.py)

## 7. Storage, browser output, and measurement

Each run has an ID and stores its input company, progress, stage, configuration version, and blocker. Result rows store candidate IDs, rank, score, explanation, confidence, and the feature breakdown for each track. Generated results are separate from human `gold_pairs`.

The stdlib HTTP server serves a plain HTML/CSS/JavaScript app on loopback. The page autocompletes company names, starts a run with one button, and polls for progress and results. Each panel shows up to 25 rows initially. The final response includes the remaining ranks. The browser appends those rows on a 20-second timer without additional network requests, and a new search clears the timer. The user sees partial evidence when a run is incomplete, with a distinct explanation.

| Status | Meaning |
| --- | --- |
| `running` | Input profiling, ranking, expansion, or persistence is underway |
| `done` | Both lists have 25 qualifying results |
| `incomplete` | At least one list is short after available expansion |
| `blocked` | The worker could not build a usable input profile |
| `error` | The worker encountered an unexpected failure |

`src.ranking.coverage` counts qualifying local candidates for each original company. It reads the stored catalog, seed, and observed hiring profiles. It performs no provider calls and exits nonzero when any input lacks 25 on either track. This measures **completion coverage**. Human judgments are needed to measure relevance. [Server routes](../src/app/server.py) · [Browser UI](../web/index.html) · [Offline coverage audit](../src/ranking/coverage.py)

### Offline coverage on 25 November 2026

| Measure | Count |
| --- | ---: |
| Original input companies | 500 |
| Catalog records | 636 |
| Catalog records with specific offering evidence | 294 |
| Directory employers with observed hiring and extracted skills | 113 |
| Distinct postings across 114 directory employers with snapshots | 4,847 |
| Inputs with at least one business result | 145 |
| Inputs with at least one talent result | 121 |
| Inputs with 25 business results | 53 |
| Inputs with 25 talent results | 113 |
| Inputs with both lists complete | 19 |
| Human-graded pairs | 0 |

The main path to wider coverage is better source evidence. For business ranking, that means multiple specific offerings, customer and market facts, and larger verified pools for sparse sectors. For talent ranking, it means more verified career-board mappings and observed postings.

## 8. Run and inspect the pipeline

From the Comp-Finder project root:

```bash
# Recreate the two-field directory from the source workbook if needed.
.venv/bin/python -m src.profiling.directory
.venv/bin/python -m src.profiling.company_details

# Refresh the local details snapshot from the collected source database.
.venv/bin/python -m src.profiling.company_details \
  --source ../Competiton-Finder/data/db/companies.sqlite3 \
  --identity-review ../Competiton-Finder/config/label_identity_review.json

# Refresh business catalog evidence from the sibling project.
.venv/bin/python -m src.profiling.catalog ../Competiton-Finder/data/db/profiling.sqlite3

# Index existing evidence and refresh the reviewed career-board manifest.
.venv/bin/python -m src.discovery.inventory
make hiring

# Measure workbook coverage and run the tests.
.venv/bin/python -m src.ranking.coverage --output data/coverage.json
.venv/bin/python -m unittest discover -s tests
.venv/bin/python -m tests.test_app

# Start the browser interface.
make web
```

Open `http://127.0.0.1:8000` and select **Salesforce** to trace a complete search. Use **Tata Consultancy Services** to inspect the distinction between a full business list and missing talent evidence. Provider configuration lives in Comp-Finder’s local `.env`. [Installation and provider setup](../README.md)
