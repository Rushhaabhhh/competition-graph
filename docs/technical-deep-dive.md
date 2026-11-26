# Comp-Finder technical deep dive

The same 500-company workbook drove four implementations. The first two tried to resolve and enrich companies as part of running the system. Competition-Finder built a reusable company corpus and a separate ranking database. Comp-Finder imports that evidence, adds observed hiring profiles as a second track, and ranks from local data before calling external providers. The persistent problem across the four versions is turning known company names into enough relevant, independently supported matches.

The copies of the workbook are byte-identical across all four folders. The run counts below refer to their saved artifacts and SQLite snapshots inspected on 25 November 2026. The historical story follows the surviving designs and runs. The direct data transfer from Competition-Finder to Comp-Finder is visible in the importers. For the earlier prototypes, the evidence shows how the approaches changed, while the reasons for those changes are inferred from the code and recorded outcomes.

```mermaid
flowchart LR
    W["500-company workbook"] --> A["Open-CG-0<br/>Durable collection queue and evidence-first ranking"]
    W --> B["Open-CG-1<br/>Interactive discovery and source-quoted AI assessments"]
    W --> C["Competition-Finder<br/>Bulk collection and taxonomy"]
    C -->|Company details and specific offerings| D["Comp-Finder<br/>Two local-first rankings"]
    E["Verified public job boards"] --> D
```

## 1. Open-CG-0 established what a match needed to prove

Open-CG-0 read and validated the XLSX, preserved original row groups, and scheduled identity resolution through a durable SQLite queue. The resolver scored Wikidata names, aliases, entity types, domains, and official page metadata. It used Wikipedia article titles as another identity lead. Close calls went to manual review. Worker leases and heartbeats let an interrupted process resume from saved checkpoints. Public collection used request and wall-clock budgets, per-host concurrency, timeouts, caching, robots rules, and backoff. Official sites and public job sources supplied the facts behind rankings. [Architecture](../../Open-CG-0/ARCHITECTURE.md) · [Worker](../../Open-CG-0/src/company_intelligence/workflow.py) · [Identity resolver](../../Open-CG-0/src/company_intelligence/identity.py)

The business ranker compared individual offerings. A direct match needed product similarity of at least 0.55, shared buyer evidence, a compatible market, and identity confidence of at least 0.79 on each side. Known corporate or partner relationships could suppress a candidate. A weaker match remained adjacent or required verification. Configured weights were 40% product, 25% buyers, 15% markets, 10% business model, and 10% text similarity. The hiring ranker used 35% occupation overlap, 25% skills, 25% location, and 15% responsibility text. It compared postings by role and compatible location, handled seniority conflicts, and gave rare skills more weight. Role and location filters could narrow the comparison to a particular hiring question. Sparse TF-IDF worked locally, with optional 384-dimensional MiniLM embeddings. [Ranking](../../Open-CG-0/src/company_intelligence/ranking.py) · [Feature extraction](../../Open-CG-0/src/company_intelligence/features.py) · [Weights](../../Open-CG-0/configs/default.toml)

The workbook-wide worker queued 500 inputs, ran 780 seconds, and made 520 HTTP requests. When its time budget expired, 478 queue jobs remained. The delivery report records 23 verified seed identities, 19 seeds with ranking snapshots, two seeds with a supported direct competitor, and one seed with a supported hiring peer. Wikimedia throttling, inaccessible sites, DNS failures, and sparse public postings slowed acquisition. Once results existed, 200 warm lookups across the 19 companies had a 2.744 ms median and 3.177 ms p95. The saved measurements locate the main delay in building the evidence corpus. [Delivery run and benchmark](../../Open-CG-0/EVALUATION.md)

HubSpot qualified for Salesforce through CRM, business buyers, and published market evidence. The Databricks hiring example had only one accessible sales posting in Denmark for the input. Canonical qualified through observed sales roles with compatible remote eligibility, with the small sample visible in the explanation. The 10 business and two talent judgments were enough for an ablation check, with dense-only business nDCG@5 of 0.3991 and evidence-reranked hybrid nDCG@5 of 0.3762. The sample was too small to establish a general winner. [Results and ablations](../../Open-CG-0/EVALUATION.md)

## 2. Open-CG-1 used the model to discover and assess candidates

Open-CG-1 exposed search and progress in a plain browser UI served by Python. The workbook still controlled which companies a user could search. A run resolved the input via Wikidata, reused recent official-page and job evidence, and could call Groq to extract attributes, propose business and talent candidates, and assess independently resolved candidates in groups of six. Wikipedia topic search and the existing registry provided additional leads. The model client used bounded response sizes and retries, while cache windows reused recent profiles and attempts. [Application guide](../../Open-CG-1/README.md) · [Pipeline](../../Open-CG-1/app/pipeline.py) · [Model client](../../Open-CG-1/app/llm.py)

A model assessment needed a score of at least 55 and a quote that occurred in the retrieved text for each company after whitespace and case normalization. When rules and model both matched a pair, the blend was 65% model score, 25% rules score, and 10% lexical or combined text similarity on the same scale. A model-only pair used an 85/15 blend. Optional local embeddings contributed to the text component when enabled. The rules used offering overlap and buyer or industry context for business. Hiring compared roles, skills, locations, and seniority, with an explicit low-confidence specialist-domain inference when comparable postings were missing. A rejected pair could be excluded on later runs through the review controls. [Assessment validation](../../Open-CG-1/app/intelligence.py) · [Ranking and review](../../Open-CG-1/app/ranking.py)

The saved database contains 500 imported identities, of which 26 were resolved, three needed review, and 471 were unresolved. It contains 440 candidate leads and 12 accepted model assessments, with only 41 external companies resolved and zero persisted job rows in the inspected snapshot. Across 35 saved ranking runs from seven distinct input companies, no list reached 25. A completed run meant the ranking job finished, even when lists were empty or short. The MongoDB export, run 31, returned five business and ten talent entries. Its top business match, Teradata, scored 66.4 out of 100 on the displayed scale. The attached excerpts were the name “MongoDB” and the phrase “data warehouse”. Those excerpts illustrate why quote matching secures provenance while leaving the strength of the relationship open to review. [Saved MongoDB run](../../Open-CG-1/data/exports/mongodb-peers.json) · [Saved database](../../Open-CG-1/data/app.sqlite3) · [Judged-pair evaluation](../../Open-CG-1/app/evaluation.py)

The richer discovery path increased the supply of leads, but lookup, identity checks, and evidence collection still had to succeed per company. Pair-by-pair model assessment introduced another dependency and additional work to the interactive path. The small number of resolved companies and saved assessments explains why a pipeline that could propose dozens of names still produced short lists.

## 3. Competition-Finder separated corpus building from business ranking

The upstream folder is named `Competiton-Finder` on disk. It built two databases. `companies.sqlite3` stores source records, acquisition attempts, and a unified `company_info` table mirrored to JSON. It collected from Wikidata, Wikipedia, public LinkedIn, and Bright Data using identity checks. The inspected `company_info` table covers all 500 rows, with 326 populated industry fields, 458 about fields, and 445 websites. Wikidata measurements keep the source unit and dates. A populated cell indicates source availability and still needs the right identity. The taxonomy review documents 11 suspect matches, including Tor Snowflake for Snowflake Inc. and United Airlines for Continental. [Collection workflow](../../Competiton-Finder/README.md) · [Source schema](../../Competiton-Finder/docs/source-schema.md) · [Identity review](../../Competiton-Finder/docs/taxonomy-v1.2-review.md)

`profiling.sqlite3` owns the normalized company, aliases and source links, deduplication decisions, cleaned text, taxonomy, label runs, and ranking cache. Import auto-merges only compatible LinkedIn URLs or eligible non-shared domains. Cleaning stores text hashes and marks thin descriptions. Labelling stores the model, taxonomy version, confidence, evidence, and rollups. The taxonomy separates L1 sector, L2 industry, and L3 offering. An unspecified L3 preserves an L2-only label in the rollup and is excluded from specific-offering matching. [Profiling schema](../../Competiton-Finder/src/competitors/sql/profiling.sql) · [Rule labeller](../../Competiton-Finder/src/competitors/profiling/rules.py) · [Taxonomy](../../Competiton-Finder/config/taxonomy.yaml)

The initial mock run produced 500 unlabelled runs. Its 327 distinct cache keys held the same empty mock response. Validation accepted it as an abstention, and replay confirmed that the cache worked. The subsequent offline rules and thin-profile enrichment produced 355 labelled inputs in the inspected database, of which 125 have a specific L3. The README’s earlier ranking checkpoint reports 353 labelled inputs and 123 specific L3s. These are separate checkpoints. [Mock cache audit](../../Competiton-Finder/docs/label-cache-audit.md) · [Saved profiling database](../../Competiton-Finder/data/db/profiling.sqlite3) · [Checkpoint notes](../../Competiton-Finder/README.md)

The ranker read the active profiles, compared compatible taxonomy versions, and calculated bucket overlap as the sum of the minimum shared weights. It blended L3/L2/L1 at 50/30/20. The configurable 70/30 directions produce the same value for that symmetric overlap formula. The full score weighted bucket overlap 45%, exact core match 10%, capability overlap 10%, customer type 5%, business model 5%, scale 5%, MiniLM cosine 10%, and reciprocal-rank-fused BM25 10%. A shared country and customer type were required for direct matches alongside the same core L3. An eligible broader overlap could rank as adjacent. The output was stored in `competitor_cache` and exported to a static browser snapshot. [Scoring](../../Competiton-Finder/src/competitors/ranking/score.py) · [Ranking settings](../../Competiton-Finder/config/ranking.yaml) · [Tier rules](../../Competiton-Finder/src/competitors/ranking/tier.py)

The discovery pilot could use a local registry, hosted search, or local Ollama proposals, then verify and profile candidates. The recorded Tata Consultancy Services run replayed reviewed web findings. It proposed, verified, and profiled 25 external companies with zero provider calls in that replay. Those candidates were scoped to the input. The inspected cache contains 4,034 rows for 281 inputs, including 198 direct and 3,836 adjacent rows. Only Tata Consultancy Services has 25 direct rows. The ranking and export pipeline worked, while specific-offering coverage, strict market evidence, scoped external pools, and zero graded pairs kept it from establishing a full business ranking for the workbook. This version had a business ranking target. The distinct hiring-peer ranking was handled by the Open-CG prototypes and later Comp-Finder. [Discovery pilot](../../Competiton-Finder/docs/discovery-pilot-review.md) · [TCS replay](../../Competiton-Finder/data/interim/discovery-ranking/26.json) · [Strict direct command](../../Competiton-Finder/src/competitors/discovery/direct.py)

## 4. Comp-Finder’s current data pipeline

```mermaid
flowchart TD
    W["XLSX and normalized companies.json"] --> I["Directory identities"]
    C["Competition-Finder collection database"] --> D["Company details snapshot"]
    P["Competition-Finder profiling database"] --> B["Catalog profiles and offering tags"]
    R["Reviewed company overrides and verified offerings"] --> B
    J["Public career boards"] --> S["Dated raw job snapshots"]
    S --> T["Observed role, skill, and seniority profiles"]
    B --> X["Reusable index by offering or skill"]
    T --> X
    I --> Q["Build the query profile and local candidate pool"]
    D --> Q
    X --> Q
    Q --> A["Business eligibility and score"]
    Q --> H["Talent eligibility and score"]
    A --> F["Persist results and diagnostics"]
    H --> F
    F --> U["Browser results"]
    F -->|Short list and budget available| L["Live discovery and verification"]
    L --> Q
```

### Directory, company profiles, and identity

The XLSX stores the workbook number and company name. `directory.py` normalizes whitespace and Unicode, validates unique IDs and normalized names, and writes `data/companies.json`. Loading that file records the workbook number in `companies.sno`. SQLite’s separate primary key links profiles, job snapshots, and results. The autocomplete API restricts searchable companies to `sno IS NOT NULL`. External candidates share the registry and can appear in results. [Directory validation](../src/profiling/directory.py) · [Storage](../src/storage/db.py)

The compact `company_details.json` joins by workbook ID and canonical name. It contributes company descriptions, industries, specialties, websites, and available headcount and revenue statements with source metadata. Flagged identities and domain conflicts are withheld from normal context merging. Headcount and revenue can exist in storage while contributing zero weight to the current ranker. [Company details import](../src/profiling/company_details.py)

The catalog importer selects a labelled run with precedence human, LLM, then rules, ordered by recency within the source. It takes specific weighted L3 buckets and maps a handful of equivalent IDs to common tags such as `crm`, `payments`, or `cloud-iaas`. Other IDs retain their taxonomy version. Scoped upstream external candidates enter with their discovery scope. At startup, eight reviewed profiles correct known identities or offerings. `verified_offerings.json` adds first-party records keyed by workbook identity or a website-backed external identity. It carries per-product buyers, known markets, links, and excerpts. The current file contains 172 company records. [Catalog import](../src/profiling/catalog.py) · [Reviewed overrides](../config/reviewed_company_profiles.json) · [Verified offering loader](../src/profiling/verified_offerings.py) · [Verified offerings](../data/verified_offerings.json)

### Job evidence and reusable search state

The hiring manifest maps an employer to a reviewed board. The batch collector supports Greenhouse, Lever, Ashby, public Workday, and public SmartRecruiters. Workday and SmartRecruiters retain a listing response and sample up to 15 detailed postings. SmartRecruiters checks the publisher name on the list and detail responses. Supplied JSON also supports importing other public sources. In an interactive search, Firecrawl can locate Greenhouse, Lever, or Ashby via an official careers page. The job collector then fetches the board behind that page. [Batch collector](../src/hiring/careers.py) · [Workday](../src/hiring/workday.py) · [SmartRecruiters](../src/hiring/smartrecruiters.py)

The normalizer chooses a requisition ID or provider posting identifier and discards duplicate IDs within the snapshot. It takes the first matching role and seniority rule from the title, then scans the title and cleaned description for word-bounded skill aliases. It stores per-skill counts, hiring geography, role and seniority distributions, and joint role/seniority counts. Distributions divide by the number of recognized labels, which can be smaller than the collected posting count. Same-day snapshots are keyed by company and source URL. A sufficiently recent snapshot updates `observed_talent`, which refreshes the talent index. [Posting normalization and persistence](../src/hiring/jobs.py)

| Store | What it retains | How it is used |
| --- | --- | --- |
| `companies`, `company_details`, `catalog_profiles` | Directory identities, collected metadata, curated corrections, weighted offerings and source evidence | Build the base pool |
| `job_snapshots`, `observed_talent` | Historical raw payloads and the current normalized observed profile | Reuse employer hiring evidence |
| `peer_evidence`, `peer_signals` | Trusted business records and indexed offering tags or observed skills | Retrieve previously processed peers |
| `cache` | Provider, hashes of query and parameters, JSON response, timestamps | Reuse discovery and evidence requests |
| `profiles`, `talent_profiles` | Materialized profiles for processed inputs or candidates | Retain what the worker processed |
| `candidates`, `runs`, `results` | Candidate provenance, progress, blockers, ranks, scores, explanations, feature vectors | Persist and serve a search |
| `gold_pairs` | Human relevance judgments | Benchmark data store, empty in the inspected database |

See [storage schema](../src/storage/db.py), [peer indexing](../src/discovery/inventory.py), and [search persistence](../src/app/pipeline.py).

### What happens after a user clicks Search

```mermaid
sequenceDiagram
    participant Browser
    participant API as Python server
    participant Worker
    participant DB as SQLite
    participant Sources as Gateway or Firecrawl
    Browser->>API: GET /api/search
    API->>DB: Match names in the workbook cohort
    API-->>Browser: Company suggestions
    Browser->>API: POST /api/find
    API->>DB: Create running search
    API-->>Browser: Run ID
    Worker->>DB: Load profiles, evidence and candidate index
    Worker->>DB: Save local results
    loop While a list is short and budget remains
        Worker->>DB: Check cached responses
        opt Evidence lookup needed
            Worker->>Sources: Discover or verify candidates
            Sources-->>Worker: Names or source evidence
        end
        Worker->>DB: Save evidence and reranked results
    end
    Browser->>API: Poll GET /api/run
    API->>DB: Read run and ranked rows
    API-->>Browser: Both lists, progress and any shortfall
```

1. The browser sends the selected company to `POST /api/find`. The server verifies it belongs to the workbook, creates a run ID with status `running`, and launches a background worker. The browser polls `GET /api/run?id=…` every 650 ms while the run is active. [Server](../src/app/server.py) · [Browser client](../web/app.js)
2. The worker merges the curated seed, stored catalog and offering records, compatible metadata, and observed hiring evidence. Catalog and seed tags are combined, and observed jobs can replace curated hiring signals. The peer index can retrieve previously verified candidates with a shared offering or skill. Candidate deduplication removes the input and collapses repeated normalized names or matching site domains. [Pool merge](../src/profiling/catalog.py) · [Candidate pool](../src/ranking/rank.py)
3. Both tracks rank the local pool first. If a track is short, the worker can publish the current rows and try up to three rounds of expansion. It tries to fill missing input offering or hiring evidence before expanding that track. An optional AI Gateway request proposes names from the company and track context. Firecrawl searches for more names on a short initial proposal list or later rounds and can verify offerings from first-party snippets and page text. Offering rules turn page text into tags. A candidate name alone supplies no qualifying evidence. [Worker](../src/app/pipeline.py) · [Discovery and enrichment](../src/discovery/providers.py)
4. The two tracks share up to 32 outbound requests and a 35-second live lookup budget by default. Each expansion attempts at most 12 candidate enrichments. Cache reads can avoid outbound requests, rate-limit responses can pause Firecrawl, and certain Gateway errors disable that provider for the process. The worker merges new evidence, reranks, and persists results. The budget limits live lookups. Local work and persistence also contribute to elapsed time. [Provider budget and caching](../src/discovery/providers.py)
5. Each result carries its rank, name, score, confidence, explanation, and feature values. The UI renders two independent lists and displays diagnostic text when either is short. The worker sets `done` when both lists reach 25 and `incomplete` on a shortfall. The run history preserves prior results so it can contain older outcomes for the same input. [Result serialization](../src/app/pipeline.py) · [Browser rendering](../web/app.js)

### Business ranking from raw signals to the list

The current business ranker compares weighted offering tags using weighted Jaccard. Each tag contributes its smaller weight to the numerator and its larger weight to the denominator. For tags weighted `{crm: 1.0, analytics: 0.7}` and `{crm: 0.8, support: 0.6}`, the overlap is `0.8 / (1.0 + 0.7 + 0.6) ≈ 0.348`. The denominator penalizes different offerings on either side.

An eligible pair needs trusted evidence and at least one shared offering with compatible customer types. Offering-level buyer types take precedence when present. Equal known types score 1, B2B versus B2B2C scores 0.5, and other pairs score 0. Disjoint explicitly known product markets eliminate that shared offering. Missing product markets still permit an eligible match, and company geography can contribute to the market score. The overall overlap term uses all weighted tags. The eligibility gate uses the buyer- and market-compatible shared tags.

The text document combines sector, industry, offering tags, capabilities, and business model. Business text can also include up to four reported industries, eight specialties, and 65 words from the saved description. Tokens are lowercase ASCII letters and digits. Across the pool, the code computes `IDF(t) = log(1 + N / (1 + df(t)))`. TF-IDF multiplies that by token count divided by document length. Cosine compares the sparse vectors. BM25 uses the same IDF, unique query terms, candidate term frequency and length normalization with `k1 = 1.5` and `b = 0.75`. The ranker scales BM25 as `BM25 / (BM25 + 3)`.

```text
Business score = 0.40 × weighted offering overlap
               + 0.12 × customer compatibility
               + 0.10 × market overlap
               + 0.18 × scaled BM25
               + 0.20 × TF-IDF cosine
```

Scores are rounded to four decimals and sorted descending, with company name as the tie-breaker. The ranker filters out unqualified rows and numbers up to 25 eligible results. Matching rules and weights live in Python, and TF-IDF and BM25 depend on the candidate pool used for that run. [Business implementation](../src/ranking/rank.py)

### Talent ranking from job snapshots to the list

The talent track requires at least one shared skill, with observed or curated hiring evidence for each employer. It uses IDF-weighted Jaccard on skill presence, so a skill found throughout the pool contributes less than a rarer one. The observed per-skill counts provide provenance, while the scoring term operates on sets. Role and seniority similarity each use one minus half the absolute difference between the two normalized distributions, clipped to the interval from 0 to 1. Missing distributions contribute zero. The final cosine uses the company profile text fields. The hiring geography, job counts, and role-by-seniority counts are available in storage. They have no direct weight in this score.

```text
Talent score = 0.45 × rarity-weighted skill overlap
             + 0.20 × role mix similarity
             + 0.15 × seniority mix similarity
             + 0.20 × profile text cosine
```

The current confidence rule reports medium when both profiles use observed jobs and low when a curated seed contributes. The 25-result cap, tie-breaker, and behavior on short lists follow the business track. This score reflects similarity in observed or curated hiring signals. Employee transfers would require authorized movement data and a different model. [Talent implementation](../src/ranking/rank.py)

## 5. Worked example from a saved run

Razorpay’s recorded run `12a335cc9217` stored 25 business competitors and 25 talent peers. The two top rows show how the same input can lead to different companies.

| Track and first result | Stored components | Stored score |
| --- | --- | ---: |
| Business → **CCAvenue** | Offering 1.000, customer 1.000, market 1.000, scaled BM25 0.684, cosine 0.624 | **0.8681** |
| Talent → **PhonePe** | Skill overlap 0.571, role mix 0.496, seniority mix 0.850, text cosine 0.290 | **0.5413** |

Razorpay and CCAvenue have `payments` as a weighted offering, B2B buyers, and India as a recorded product market. The displayed components give `0.400 + 0.120 + 0.100 + 0.12312 + 0.1248 ≈ 0.868`. The stored rank is computed before feature rounding, which explains the small difference. The product source records are retained in the offering snapshot. [Verified offering records](../data/verified_offerings.json)

Razorpay’s saved hiring profile contains 24 unique Greenhouse postings. PhonePe’s profile uses 15 public SmartRecruiters descriptions sampled from a listing response with 161 openings. Shared skill examples stored in the result include Azure, backend, data engineering, distributed systems, Java, and JavaScript. The rounded values give `0.25695 + 0.0992 + 0.1275 + 0.058 ≈ 0.542`. The different score reflects a different objective and different features. It should be compared with other scores on that same track and run. [Recorded runs and profiles](../data/peerfinder.db)

A saved BSNL run demonstrates the shortfall path. It returned three business competitors, led by Reliance Jio through business broadband, and no talent peers. Its blocker records missing hiring skills and a Gateway HTTP 401. Other saved runs show Firecrawl HTTP 429 and timeout errors. These logs establish both data scarcity and live-provider failures as reasons for partial lists. [Saved run history](../data/peerfinder.db)

## 6. What improved and what remains

| Checkpoint across 500 Comp-Finder inputs | 25 business | 25 talent | Both lists |
| --- | ---: | ---: | ---: |
| Before the observed-hiring expansion | 13 | 12 | 2 |
| After the first large hiring batch | 13 | 92 | 2 |
| After offering pools for IT, cloud, payments, and banking | 36 | 103 | 9 |
| After freight, data warehouses, and additional hiring boards | 53 | 113 | 19 |

The latest offline report shows 145 inputs with any business result, 121 with any talent result, and 113 with observed hiring skills. The database has 114 directory employers with dated snapshots, including 4,847 postings counted in their current profiles. The reported 19 complete inputs are 3.8% of the directory and 281 short of the 300-company target. `make coverage` checks that exact same-input target. Ranking coverage and ranking quality are different measurements. This report counts rows that satisfy the current gates. The zero human-graded pairs leave relevance at rank 25 unmeasured. [Coverage report](../data/coverage.json) · [Audit command](../Makefile) · [Current architecture](architecture.md)

The version history identifies three practical priorities:

1. **Build source evidence before interactive search.** Import offerings and hiring profiles in batches, prioritizing companies that already have one complete list. Expand by a specific product and market, using pools that can be reused across inputs. Track the fraction lost at identity resolution, evidence collection, and eligibility. A large lead pool only helps if companies survive all three steps.
2. **Restore stronger context where it affects relevance.** The original prototype’s job-level geography and role filtering can help distinguish shared labor markets. Current talent rankings can qualify on one skill even when job locations differ. Business matching also benefits from explicit product markets when sources provide them. Alias collisions, empty domains, and parent or brand relationships need identity review before profiles are combined.
3. **Measure before changing the ranking model.** Review a representative set of pairs per track and report candidate recall, precision, and nDCG@25 alongside completion. The Open-CG-0 ablations provide a pattern for comparison. With held-out judgments, compare the current weights with stronger role alignment, evidence-aware market treatment, and optional semantic retrieval or reranking.

## 7. Reproducing the current checks

Run these commands from Comp-Finder. The tests use offline fixtures and the coverage audit reads the existing database. The audit writes the per-company report and exits nonzero when the number of complete inputs falls below the target.

```bash
make test
make coverage
make web
```

`make hiring` refreshes reviewed public boards and updates dated snapshots. `python -m src.profiling.catalog ../Competiton-Finder/data/db/profiling.sqlite3` imports the upstream catalog and then applies reviewed business records. The hosting and public access requirements are separate from retrieval and ranking behavior. The current HTTP server is local by default. [Project commands](../README.md) · [Coverage implementation](../src/ranking/coverage.py)
