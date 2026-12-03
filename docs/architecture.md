# Architecture

Competitor Finder answers one question: **given a company, which companies sell something
its buyers could choose instead, and how strongly does each one compete?** It returns the
top 25 rivals with the evidence behind every match.

Everything is generic. No industry, category or company is hard-coded: the same procedure
runs for a chip maker, a design-software suite, an IT-services firm or a bike-taxi app.
What changes between industries is the data, never the code.

## 1. System overview

```mermaid
flowchart LR
    subgraph Offline["Offline: build (batch)"]
        R[Reference data and raw exports] --> I[Ingest]
        I --> E[Enrich: role, offerings, market, quality]
        E --> X[Index: TF-IDF, postings, clusters]
        X --> M[Embed offerings]
    end
    subgraph Online["Per search"]
        Q[Company name] --> T[Resolve target]
        T --> C{Cached?}
        C -- yes --> OUT[Report]
        C -- no --> D[Discovery: product lines and channels]
        D --> V[Evidence completion]
        V --> S[Verification sieve]
        S --> G[Corporate roll-up]
        G --> F[Features and importance step]
        F --> K[Rank and re-rank]
        K --> OUT
        K --> W[Write-back: edges, learned buckets, caches]
    end
    M --> D
    W --> D
```

| Layer | Modules | Responsibility |
| --- | --- | --- |
| Interfaces | `compete/interfaces/cli.py`, `server.py` | Command line, HTTP API, progressive online serving |
| Search | `compete/search/pipeline.py` | Orchestrates one search end to end |
| | `discovery.py`, `web.py` | Product lines, candidate channels, web comparison parsing, rank fusion |
| | `verify.py` | Identity, complement, role, market, delivery-mode and content gates; AI judge |
| | `score.py`, `rank.py` | Features, logistic score, line guarantee and diversity ranking |
| Indexing | `compete/indexing/ingest.py`, `enrich.py`, `buckets.py` | Raw data in; labels; vectors, postings, clusters, groups, centrality |
| Integrations | `compete/integrations/providers.py`, `semantic.py` | LLM, web search, crawler (cached, budgeted, breaker-guarded); ONNX embeddings |
| Core | `compete/core/text.py`, `vectors.py`, `store.py` | Tokenising, TF-IDF maths, SQLite store |
| Evaluation | `compete/evaluation/evaluate.py` | Recall, stage-loss attribution, labels for `fit` |
| Frontend | `frontend/` | Static web app: search, results, evidence, filters, export |

The core runs on the Python standard library. The semantic layer (onnxruntime, tokenizers,
numpy) and the providers (Gemini, Firecrawl, optional Anthropic) are optional. Every part
degrades gracefully when they are missing.

## 2. Offline build

`python -m compete build` (or `make build`) runs these steps in order:

1. **Ingest** ([data schema](data-schema.md#1-input-files)) loads:
   - the researched catalog (`data/reference/catalog`),
   - the reference directory, offerings and profiles (`data/reference`),
   - the first-party evidence pack,
   - every raw export in `data/raw/`.

   Rows merge by id, domain or normalised name.
2. **Enrich** ([labels](labels-and-features.md#1-company-labels)) derives a business role,
   offerings with verbatim quotes, market scope, markets and a quality tier for each company.
3. **Index** ([features](labels-and-features.md#2-text-features)):
   - merges duplicate discovered records and isolates hosting-platform domains,
   - resolves corporate groups,
   - counts document frequencies,
   - writes TF-IDF vectors and keyphrase postings,
   - builds label buckets,
   - fits two-level k-means clusters on a sample and assigns every company,
   - computes external-citation centrality.
4. **Embed**: offering texts, with the company's own name removed, become 384-dimension
   sentence embeddings when the semantic layer is installed.

The build streams in batches, so memory does not grow with the number of companies. On
30,000 synthetic companies it took 35 s and 128 MB.

## 3. One search

| Step | What happens | Detail |
| --- | --- | --- |
| Resolve | Name, website or id becomes a company. Online, an unknown company is found on the web, crawled, enriched and indexed (cold start) | `pipeline.find_target`, `cold_start` |
| Cache | The versioned result cache answers immediately when valid | [caching](caching.md) |
| Product lines | The target's offerings are grouped into lines | [scoring §1](scoring-and-ranking.md#1-product-lines) |
| Discovery | 10 channels nominate candidates. The LLM and web channels run in parallel online. Rank fusion produces a pool of about 200 | [scoring §2](scoring-and-ranking.md#2-discovery-and-rank-fusion) |
| Evidence completion | New or thin candidates are crawled and extracted in parallel. Writes happen in sequence | `enrich.gather` / `enrich.apply` |
| Verification | Gates, line coverage, then the batched evidence-only judge. Outcomes are dropped, rejected, verified, probable or unverified | [verification](verification.md) |
| Roll-up | Brands and business units merge into one competitor per corporate group | [scoring §5](scoring-and-ranking.md#5-corporate-roll-up) |
| Features | 17 features per competitor. Online, one importance call adds a rank, size bands and line shares | [scoring §6–7](scoring-and-ranking.md#6-features) |
| Score | Logistic model with configurable, learnable weights | [scoring §8](scoring-and-ranking.md#8-score) |
| Rank | Per-line guarantee, then diversity-penalised greedy selection, then score order | [scoring §9](scoring-and-ranking.md#9-ranking-and-re-ranking) |
| Write-back | Pair edges, learned buckets and the result cache are stored | [caching](caching.md) |

## 4. Online and offline modes

| | Offline | Online |
| --- | --- | --- |
| Sources | Stored evidence, index, embeddings | Also web search, crawling and the LLM |
| Discovery | 8 local channels | Plus LLM proposals and web comparison pages |
| Verification | Gates and content | Plus the evidence-only AI judge |
| Ranking | Evidence features | Plus the importance rank, size estimates and core-line shares |
| Typical latency | about 0.3 s, or about 1 ms when cached | 30–60 s for a company never searched online, then about 1 ms |

**Progressive serving.** `serve --online` answers every request in under a second. A
cached online report is returned if one exists. Otherwise the offline report is returned
and the online refinement is queued on a background worker with its own database
connection. The page polls and swaps in the refined report. Requests for the same company
are deduplicated.

## 5. Design principles

1. **Channels nominate; the verifier decides.** A web page, an LLM or an earlier result can
   put a company in the pool. Only evidence about the company's own offerings can keep it
   there.
2. **Model output is a lead or a feature, never a verdict on its own.**
   - The judge's quotes must appear verbatim in the evidence, or its verdict is discarded.
   - The importance step can reorder candidates but never add or remove one.
   - An LLM-reported owner never merges companies; corporate groups come only from data.
3. **Missing is not negative.** Unknown evidence gives `unverified` or a neutral feature
   value. Only affirmative evidence rejects.
4. **Outages cannot accept or reject.** A provider failure produces "unavailable" reason
   codes. Rate limits fall back to another model, and circuit breakers skip a dead provider.
5. **Everything is cached and budgeted.** Every network call has a cache, a per-search
   budget and a timeout.
6. **Earlier outputs never count as evidence.** Learned buckets and edges help retrieval
   but are excluded from nominations and centrality, so a past guess cannot confirm itself.
