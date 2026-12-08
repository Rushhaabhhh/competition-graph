# Competitor Finder engineering journal

The goal was to take a company name and return up to 25 defensible direct business competitors, with enough evidence to explain each match. The hardest part was deciding whether two companies actually compete for the same purchase. A better score could improve the order only after discovery found the right candidates and the verifier understood what they sold.

## 1. Direct web search using LLM 

**Approach.** Give a search-grounded model a company name and ask it for 25–30 direct competitors. Use the proposed list to see what a good answer might include and which product lines a comparison should cover.

**Why it worked.** For recognizable companies, it could produce a list quickly enough to explore a target. It also surfaced companies and product lines that the local inventory missed. Those lists gave me a starting point for reference sets and failure analysis.

**Where it failed.** Every repeated search repeated the research cost and latency. A plausible name still needed a first-party offering, an overlapping buyer need, and market evidence where relevant. The prompts did not consistently supply that proof, especially for obscure or regional companies. I had no independent precision estimate for this approach. My original budget model put one grounded pass over 17M companies at roughly, about **$0.074 per company** which is roughly **$100K** total under then-assumed search and token prices. That was a planning estimate, with no actual bill or current quote behind it.

**What led to the next approach.** Keep model and web discovery available, but reuse the research. That made precomputation and a cache-first query path the next design to test.

## 2. Precompute competitor lists at ingestion

**Approach.** Generate a list once per company and store it as a field on the company document or as directed graph edges. Read stored results first, then try local retrieval and targeted research for cold searches.

**Why it worked as a design.** A cache can eliminate repeat provider work for a stable company and evidence snapshot. Graph edges also make a candidate reusable in related searches. For example, an earlier Adobe search can nominate a brand-design vendor for another design company.

**Where it failed.** Caching preserves whichever answer it receives. A plausible but unsupported suggestion would become persistent data, and retrieving it for another company could make one guess look like multiple confirmations. Relationships also depend on product, buyer, market and date. A list attached to a company record alone loses that context. The raw profiles often had names, industries and descriptions but no usable product evidence, buyer segment, market availability or product liveness.

**What led to the next approach.** Keep the cache and the cheap-to-expensive search path. Store cited facts separately from model proposals and only attach a verdict to a particular pair and its evidence. That required building a product evidence layer.

## 3. Compare offerings in enriched data and pipeline

**Approach.** Data-Spine assembled an evidence warehouse. The later `direct-search` prototype compared product pairs using normalized categories, capabilities, buyer and market evidence. The unit of comparison became the offering. Adobe Express versus Canva tells us about a specific buyer workflow. Adobe versus a design job board tells us little if the only signal is that both profiles mention design.

**Why it worked.** Product scope made false positives diagnosable. The small Data-Spine audit verified all 10 expected direct pairs and excluded the same-company pair. In `direct-search`, the category-gate test rejected all 1,892 unrelated category combinations in the fixture. One scoped rerun increased candidates with direct product matches from 0 to 14 for Adobe and 0 to 3 for Microsoft. These were evidence and regression checks on the selected cases.

**Where it failed.** The warehouse held 1,856 company records, but only 202 were searchable through documented offerings at that point. Just 54 of 500 inputs got any candidate, and only seven had a pool large enough to contain 25–30 names. That was an inventory ceiling. In an early `direct-search` run MongoDB went from 150 candidates to six verified results. Of the remaining 144, the run attributed 102 to missing identity evidence, 22 to missing offering evidence and 20 to no documented shared workflow. Among 100 refreshed inputs in a separate early run, only 19 had ranked results and none had 25. The answer quality also varied by focal evidence. A researched Adobe run returned 25 product matches, 11 with direct product evidence, while a later Goldman Sachs example returned no product matches and 20 unverified leads.

**What led to the next approach.** Keep product-level comparison while letting descriptions and sourced nominations propose candidates. Separate contradictory evidence from missing evidence. That allows a thin-data candidate to remain visible for review without giving it the confidence of a supported product match. [Archived prototype evaluation](../archive/legacy-engine/docs/history/evaluation-runs.md) · [Project history](../archive/context.md)

## 4. Give the verifier control of eligibility

**Approach.** Use discovery only to nominate. Verify from the candidate’s own offerings and corroborating signals, then hand eligible candidates to the ranker. The verifier checks identity, business role, complements, documented local-market conflicts, delivery mode and product-line coverage. An eligible online evidence judge sees the relevant line and must cite text found on both sides for a substantive decision to count.

**Why it worked.** Different failure modes became explicit. A brand owned by the target can be dropped as the same company. A job board can be rejected when its business role is clearly incompatible with selling the target’s software. A provider selling hosting built on the target’s products fails the complement check if its remaining offerings show no substitution. In a captured NVIDIA search, IBM reached the pool through industry, learned and vector channels. The cited IBM Cloud offering used NVIDIA GPUs, so the verifier recorded `builds_on_target` and excluded IBM. AMD matched the accelerator hardware line and qualified.

**Where it failed or remained uncertain.** An affirmative contradiction can justify a rejection. Missing buyer, city or product evidence leaves the verdict uncertain. The verifier can keep an eligible candidate `unverified`, but it cannot infer what is missing. Two routes can also echo the same source. Within the implementation, `verified` requires corroborating signal families, sufficiently strong content or a supported substitute judgment, and first-party evidence for the candidate. `Probable` and `unverified` preserve lower confidence. The software labels still need independent review to establish their precision.

**What led to the next approach.** Combine the verifier with broader retrieval, bounded evidence completion, company-level roll-up, per-line ranking and evaluation that tracks where each missed reference was lost. [Verifier rules and reason codes](verification.md)

## 5. Final approach in `competition-graph`

### Architecture

```mermaid
flowchart TD
    A[Reference and raw company data] --> B[Normalize identity and enrich cited offerings]
    B --> C[Build lexical, bucket and optional embedding indexes]
    C --> DB[(SQLite serving store and caches)]
    Q[Company name or domain] --> K{Resolve target and check report cache}
    DB --> K
    K -->|Current cached report| R[Ranked report with evidence]
    K -->|Cache miss| D[Retrieve per product line and fuse channels]
    DB --> D
    O[Optional Gemini, web search and first-party crawl] --> D
    D --> V[Complete evidence and verify candidates]
    O --> V
    V -->|Dropped or rejected| X[Record reason and exclude]
    V -->|Eligible| S[Roll up brands, score and rank]
    S --> R
    S -->|Store decisions, reports and reusable leads| DB
```

| Component | What it does |
| --- | --- |
| **Build and index** | Merge reference and raw records by identity. Extract products, business roles, markets and excerpts when available. Index TF-IDF terms, postings, industry buckets and clusters. Compute offering embeddings when the semantic layer is installed. |
| **Discovery** | Retrieve by product line through eight local or stored channels, plus Gemini proposals and live comparison-page search when enabled. Weighted reciprocal rank fusion combines the channels into a pool of about 200. The default shortlist is 120. The thin-pool detector flags weak retrieval. With online providers active, the shipped configuration also enables both live channels for an uncached search regardless of the thin-pool signal. |
| **Verification** | Try to fill evidence gaps for a bounded set of candidates. Apply identity, role, market, complement and product-specific checks. A cached or online judge can contribute where the cited evidence supports it. An outage stays an unavailable signal. |
| **Scoring and reranking** | Group brands under documented corporate ownership and use the strongest eligible match per line. A weighted logistic model combines 17 features, including depth, breadth, prominence, line exclusivity and external nominations. Ranking first gives eligible product lines a place where possible, then adjusts for repeated lines while filling the shortlist. Online importance and optional semantic reranking contribute scoring signals. |
| **Serving and reuse** | Return up to 25 results with available evidence and preserve the verified, probable or unverified status in the report. SQLite caches provider responses, observations, verdicts and result reports. Prior edges and buckets can nominate future candidates, whose relationship is checked again. The online UI can serve a stored-evidence answer while a background worker refines it. |

[Architecture](architecture.md) · [Data schema](data-schema.md) · [Discovery, scoring and ranking](scoring-and-ranking.md) · [Cache keys and lifetimes](caching.md)

### Findings from the recorded online benchmark

| Target | Reference groups | Pool recall | Recall@25 |
| --- | ---: | ---: | ---: |
| Adobe | 33 | 0.94 | 0.42 |
| BrowserStack | 1 | 1.00 | 1.00 |
| Microsoft | 26 | 0.85 | 0.58 |
| MongoDB | 26 | 0.96 | 0.54 |
| NVIDIA | 25 | 0.68 | 0.36 |
| Salesforce | 6 | 1.00 | 1.00 |
| Tata Consultancy Services | 25 | 0.96 | 0.64 |
| Zoho | 3 | 1.00 | 0.67 |
| **Mean across eight targets** | | **0.92** | **0.65** |

All eight returned 25 results, and none of the known negatives appeared. The benchmark measures agreement with development references. BrowserStack’s perfect recall covers its single reference group. The report also includes probable results. Independent precision, long-tail coverage and capture of at least 25 of 30 reviewed competitors remain unmeasured. The earlier 54-of-500 result counted nonempty candidate pools on a different inventory, so it cannot serve as the baseline for these recall scores. [Saved benchmark report](../data/reports/evaluation.json) · [Metric definitions](evaluation.md)

**Why it works better.** The system can retrieve a credible lead before every field is populated, and a lead still needs its own evidence to qualify at higher confidence. Product-line retrieval gives narrow specialists and diversified companies a way into the same pool. Cached evidence keeps repeat work low, and stage-loss attribution identifies which component to improve.

**Where it still fails.** Of 68 missed reference groups across the eight targets, 41 were recorded below the final cutoff, 10 below the verification shortlist, 9 missing from inventory, 7 outside the pool and 1 rejected. Adobe had 31 of its 33 reference groups in the pool but returned only 14. Of those missed, 13 ranked below the limit and four fell below the shortlist. NVIDIA missed eight references before shortlisting, including six absent from inventory. That calls for different work. For Adobe, inspect shortlist selection and score contributions. For NVIDIA, add missing identities and relevant offering evidence before tuning the ranker. Sparse company profiles, ambiguous ownership, stale claims and city-level availability can still produce short lists or uncertain leads. Local latency observations do not establish a service-level target at 17M.

### Ingesting and serving against the 17M-company main system

The following is an integration plan. The current implementation uses a local SQLite inventory. There is no completed 17M ingest, production relevance report or scale test in this journal.

1. **Make the main company ID the join key.** Ingest the Ziplabs export into the existing company index using versioned, replayable bulk jobs. Normalize name aliases, publisher domains, source IDs, locations and available company text. Quarantine conflicting identity claims and shared hosting domains before assigning ownership. Record source timestamps and support updates and deletions.
2. **Index affordable fields across the full inventory.** Bulk-load descriptions, specialties, industries and existing public extracts as discovery signals. Join cached or licensed evidence where stable identifiers permit it. Store enriched offerings, buyer and market claims in a separate evidence index keyed by company and offering IDs. Keep source URLs, excerpts, observation dates and provenance. Preserve unknowns explicitly. Backfill offering embeddings for usable product text and compare lexical versus hybrid retrieval on a measured slice before expanding it.
3. **Replace the local inventory lookup behind a search adapter.** Keep the existing main search index, such as OpenSearch, as the large-universe retrieval layer. Query it by product line and resolve the top hits back to canonical IDs. Add bounded web or model discovery for inventory misses. Return the same candidate and evidence contract to the verifier and ranker. Evaluate the local and main-index routes side by side using the same inputs and verifier policy to isolate retrieval changes.
4. **Enrich and verify where it changes the answer.** Warm results for high-demand targets identified from real traffic. Prioritize first-party evidence for shortlisted candidates with a plausible offering match. Use shared response caches, request deduplication, per-provider budgets and a background queue with backoff. Save company facts once and use targeted pair checks for the evidence-dependent decisions. A five-query research pass across all 17M targets would mean **85M web searches** before retries. This is a workload illustration, not a projection of actual usage.
5. **Keep competitor results in a versioned sidecar.** Store each pair with target ID, candidate ID, product-line IDs, evidence IDs, outcome, reason, score, observation dates and policy version. Materialize hot reports from those records. Track both the provenance and expiry of cached nominations. Refresh affected entries when product evidence or identity changes. Read the sidecar at query time or attach a compact, versioned result reference to the company document. The main entity index does not need a rewrite for every competitor refresh.
6. **Roll out in slices and measure each gate.** Begin with the available sample, then shadow a representative slice of the main index before broader backfill. Include popular, multi-product, niche B2B and regional businesses. Measure independently reviewed precision@25, recall of known rivals in the pool, negative leakage, verdict mix, ingestion throughput, storage, cache hit rates, p95 latency and paid calls per cold search. Report full lists separately from relevance. Where a reviewer can find 30 defensible rivals, track whether the pool contains at least 25. Set release thresholds after measuring the baseline, and version the indexes and reports so the rollout can be reversed.

## What changed between approaches

| Approach | Observed delta or lesson | What changed in the next version |
| --- | --- | --- |
| **1. Search-grounded LLM prompt** | Produced useful candidate leads and example lists. Repeat calls were expensive and citations did not consistently prove substitution. | Cache discovery work and use model answers to propose candidates. |
| **2. Precomputed lists at ingestion** | Exposed the difference between cheap retrieval and reliable evidence. A broad 17M precompute was considered and costed only. | Store cited facts and versioned pair decisions separately from the company row. |
| **3. Evidence-first product matching** | Stopped category errors and improved direct-product audits, but just 202 of 1,856 company records were product-searchable in the early snapshot. | Let descriptive and cited leads broaden retrieval. Keep explicit unknowns and preserve product evidence for verification. |
| **4. Eligibility verifier** | Made drops, evidence-backed rejections and uncertainty distinguishable. The IBM–NVIDIA exclusion shows how it blocks a complement even after several channels nominate it. | Add bounded evidence completion, corporate roll-up, ranking and stage-by-stage evaluation. |
| **5. Integrated engine** | Reached 0.92 mean pool recall and 0.65 mean recall@25 on eight development targets. The loss report identified final selection as the largest measured loss and inventory gaps as a separate issue. | Tune against an independently reviewed sample and pilot the main-index adapter before making any 17M coverage or latency claim. |

The main lesson was to measure each stage with its own denominator. A candidate missing from inventory requires sourcing. An available candidate missing from the pool requires retrieval work. A false rejection requires verifier evidence or a corrected gate. A supported rival below the cutoff requires ranking review. Treating all four as scoring problems would repeat the failures that shaped the project.
