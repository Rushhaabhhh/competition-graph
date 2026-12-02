# Direct competitor comparison architecture

Choose one of the 1,500 input companies. The application discovers candidates from the local inventory, cached buckets, indexed public research and external providers. It checks source-backed offerings and produces one company shortlist with up to 25 results. Ranked product matches appear first. Relevant unverified leads can fill open positions, with their own section and evidence for discovery.

## Workflow

```mermaid
flowchart TD
    Raw[500 directory + 1000 schema-normalized inputs] --> Spine[Data-Spine normalization and identity]
    Spine --> SQL[SQLite company inventory]
    Research[Cited product facts, ownership and portfolio references] --> SQL
    SQL --> Target[Selected company and sourced offerings]
    Target --> Warm{Current prepared result?}
    Warm -->|yes| UI[One ranked company shortlist]
    Warm -->|no| Retrieval[Scoped candidate retrieval]
    Cache[SQLite pages, proposals and reusable buckets] --> Retrieval
    Retrieval --> Local[Local retrieval and cached leads]
    Retrieval --> External[Gemini proposals and Firecrawl searches]
    Local --> Pool[Canonical candidate pool]
    External --> Pool
    Pool --> Evidence[Bounded first-party evidence completion]
    Evidence --> Sieve[Identity, family and hard product-category gate]
    Sieve --> Reject[Reject affirmative incompatibilities]
    Sieve --> Review[Unknown leads outside ranked results]
    Sieve --> Judge[Cached or bounded cited evidence judge]
    Judge --> Reject
    Judge --> Group[Corporate identity consolidation]
    Sieve --> Group
    Group --> Products[Score only category-compatible, core-overlapping products]
    Products --> Segments[Best match per focal offering + internal segment aggregation]
    Segments --> Overall[Company relationship, strength, coverage and uncertainty]
    Overall --> Rank[Rank by evidence-supported score, up to 25]
    Rank --> UI
    Rank -->|Up to 50 admitted candidates| Cache
    Rank --> Evaluation[Sourced development evaluation]
```

## 1. Data and provenance

`app/store.py` transactionally projects the sibling Data-Spine DuckDB snapshot into `data/dataset/companies.sqlite`. The selectable directory is restricted to the 500 + 1,000 inputs; the candidate universe is not restricted to these companies. Database builds fingerprint their source inputs and skip unchanged materialization.

Three evidence inputs supplement the normalized inventory:

- `catalog/offerings.tsv` and `catalog/imported-offerings.json` record named products, workflows, first-party URLs, excerpts and optional observed attributes. The imported catalog supplements the richer facts in `catalog/research.json`.
- `catalog/brands.tsv`: cited parent/brand relationships for consolidation.
- `catalog/research.json`: product variants, capability facets, per-attribute citations, limitations, corporate ownership and independently sourced focal portfolio references. `app/research.py` joins by explicit aliases **and** publisher domain. Third-party citations are eligible by claim and publisher under `config/source_policy.json`. Approved, dated excerpts must identify the exact product. Product identity, functionality and technical compatibility retain first-party proof requirements. Regulatory filings, opted-in customer publishers and listed analyst firms can support the specified buyer, geography, adoption or market-position fields.

Every observed fact carries its source URL, excerpt and optional observation date. The assistant-inspected catalog is not an independent SME audit. Raw descriptions, generic B2B defaults and HQ country do not establish product capabilities, actual buyers or operating markets. Missing evidence remains missing.

For Google, the corporate result is Google, with Alphabet recorded as parent and Cloud Platform/Workspace identified at product level. This avoids ranking Google Cloud and Google Workspace as unrelated companies. The grouping requires cited ownership and compatible publisher domains.

## 2. Retrieval and evidence completion

`app/retrieval.py` builds scoped requests from the focal company's documented products, workflows, industry, buyers and markets. Existing captures and offering buckets supply reusable leads. Gemini proposes names/URLs; Firecrawl searches comparison pages. Neither provider's proposed name constitutes a verified relationship.

Local retrieval combines lexical relevance, workflow matches, comparison links and cached observations through the existing retrieval fusion. Source origin does not earn a ranking bonus. Names resolve to canonical identities or stable provisional lead IDs. Bounded first-party crawling attempts to obtain actual product evidence; provider errors and robots restrictions remain visible failures, not positive evidence.

Provider and page responses retain their cache lifetimes. Negative pair decisions are reusable under the exact current evidence and policy. Reusing a bucket retrieves candidates; it never copies another target's competitive classification.

## 3. Verification and feature extraction

`app/verification.py` retains the existing identity/liveness/family sieve and cited Gemini review. Self/family matches, registered-inactive entities and affirmative pair incompatibilities are excluded. An accepted product cannot override a rejection on another product. Conversely, one rejected product does not erase a separately supported match. The judge requires supporting excerpts from both sides; timeouts do not manufacture approval.

The comparison layer first applies a **hard product-category gate**, then domain-specific checks. `config/product_taxonomy.json` declares registered leaf IDs, parent IDs, the fundamental customer problem, critical core facets and an explicit cross-category permission list. Workflow aliases map to those leaf IDs; domain labels alone do not permit comparison. A shared parent is not permission. Unknown categories, parent-only IDs and category/workflow/problem conflicts fail closed.

`app/categories.py` supplies the same gate to pre-judge verification and final product scoring. It requires:

1. The same normalized product category, or an explicitly permitted, product-scoped cross-category relationship.
2. The same fundamental customer problem implied by that validated category; contradictory explicit problem labels are blocked.
3. Actual overlapping **core** facets from the cited product claims. Shared deployment, generic storage words or buyer labels alone do not pass.
4. For a direct relationship, the additional buyer, use-case and replacement evidence described below.

A failing pair has no competitive score. Missing categories/core evidence are unknown; affirmative category incompatibility or known disjoint core features are not competitive matches. They cannot be promoted by text relevance, shared corporate ownership, an old cached sieve match or Gemini approval.

Cross-category permission is directional and **disabled by default**. Adding a permission requires a configuration reason and an exact product-pair evidence record: both product IDs, both source URLs, exact excerpts on each side and a bounded substitution explanation. Permission still cannot bypass shared-core evidence and never automatically grants direct status. The system does not silently treat spreadsheets as databases.

Each product has a stable `product_id` derived from publisher and normalized product name, independent of workflow. Source observations carry that product ID. Attributes are deep-copied, not shared across company/product objects. Cached claims that conflict with a known source-inspected product category, or attributes declaring a different product ID, are quarantined in `quarantined_claims`; source captures remain preserved. Unknown categories require a reviewed taxonomy addition, not a fallback generic competitor score. The verifier also resolves an admitted match by exact product name, workflow and source URL, rather than selecting a different product that happens to share a page.

Feature extraction is scoped by category. For example, literal word-processing and office-storage features are only eligible in the productivity category; they cannot become vector-search capabilities. Both warehouse imports and runtime cached-card merges apply these rules.

After this gate, the comparison layer applies domain-specific checks instead of treating shared categories as equivalent products. `config/domains.json` defines reusable feature adapters; `app/domains.py` applies them to **cited product text and explicit observations**. A workflow may select the adapter, but the workflow label cannot manufacture capability values.

| Domain | Critical comparison facets |
| --- | --- |
| IT services | Lifecycle, actual service scope, delivery, technology |
| Databases | Data model, query features, transactions, indexes, distribution, deployment, security |
| Creative software | Actual tools, formats, workflow and deployment |
| Cloud infrastructure | Compute, storage, networking, availability and deployment |
| CRM | Customer lifecycle, automation, analytics and integrations |
| Hardware | Specifications, compatibility and performance |
| Financial services | Service/customer scope, regulatory scope and markets |
| Other | Explicit capabilities, use cases and delivery |

The service adapter distinguishes consulting, development, modernization, maintenance, management, infrastructure, cloud transformation, integration, outsourcing and operations. Related lifecycle stages can establish adjacency, not full substitution. Explicitly scoped lifecycle observations take precedence over broader parent-catalog text.

For each critical facet, directional functionality is the fraction of the focal product's required values supported by the candidate. Configured feature implications are narrow: multi-document ACID can cover a single-collection transaction requirement; the reverse is not assumed. Unknown facets are unmeasured, not observed mismatches.

Database comparison preserves product/API variants. Generic Cosmos DB is not the MongoDB API product; Firestore Native is not Firestore Enterprise with MongoDB compatibility. API/migration evidence supports a partial substitution proxy with recorded limitations. Merely storing JSON does not prove interchangeable queries, indexing, transactions or enterprise support.

## 4. Product comparison and relationship

`app/comparison.py` selects active, source-backed offerings and removes duplicate observations. Only pairs passing category/problem/core compatibility use this fixed-weight rubric in `config/comparison.json`:

| Dimension | Weight | Evidence |
| --- | ---: | --- |
| Functionality | 35% | Critical capability facets, with a fixed missing-feature denominator |
| Workflow/use case | 25% | Explicit use cases or actual service-lifecycle stages |
| Buyer | 15% | Sourced buyer segments; default B2B earns no credit |
| Substitution | 15% | Same service scope, compatible API, documented migration or a previously admitted, sufficiently evidenced product pair |
| Compatibility | 10% | Observed API, deployment and migration attributes |

A direct product relationship requires verified identities, compatible categories, shared critical capabilities and substitution evidence. Database and broad service assessments retain measured-feature, use-case and deployment gates. Known buyer incompatibility blocks a match. Unknown buyers reduce measured evidence and leave substitution available when other scoped evidence supports it. For configured core tasks such as editing PDF content, both reviewed first-party sources can establish a direct relationship within that task. Broader compatibility stays unknown. Embedded capabilities remain attached to their parent offering and cannot pass the independent product gate.

The API and UI expose three distinct product metrics, all separate from company strength:

| Metric | Meaning | Missing evidence |
| --- | --- | --- |
| `category_match` | 1.0 means the same registered category; classification only, not full equivalence | Unknown categories are unscored; explicit cross-category exceptions have no invented category-similarity value |
| `functional_overlap` | Sum of shared critical-facet weight over the **full** critical-facet rubric | Unmeasured facets earn no supported overlap; they remain unknown in facet details |
| `competitive_substitutability` | Supported service/API/migration/replacement assessment with limitations | `null` when replacement evidence is missing |

```text
Supported functional overlap = Σ(critical_facet_weight × supported_directional_overlap)
Critical capabilities evidenced = Σ(weight of facets measured on both products)
```

A perfect match on just 45% of the critical rubric means 45/100 supported functional overlap, not 100/100 product equivalence. The internal conditional average remains a scoring detail, never the public “product match” headline. Product `score` is now the supported fixed-rubric contribution; `supported_score` is its compatibility alias. Neither is presented as a fully validated equivalence score. The UI explicitly labels category match as classification only.

A sourced partial capability overlap is **adjacent**. Explicit shared buyers/budget with no close substitution may be **indirect**, which is not included in the ranked list. Missing product evidence is **unknown**, retained as a review lead. Affirmatively incompatible pairs are **not competitors** and are not disguised as unknown review leads. Rejected entries cannot return through lexical scoring.

## 5. Portfolio and company comparison

The engine keeps the best validated match for each focal offering. It preserves alternate workflow evidence and counts the same product once in each reference segment. Product market names come from the validated offering and its scope. Reportable business segments supply weights for portfolio assessment.

| Measure | What it means |
| --- | --- |
| Researched focal portfolio | Weighted share of the cited reference with sufficient critical product attributes |
| Estimated reference overlap | Reference segment weights multiplied by the share of documented products in each segment with a validated match |
| Documented offering overlap | Share of the documented focal products with a validated match |
| Evidence coverage | Measured share of the applicable comparison rubric |

The full reference figures remain unknown when the company lacks a sourced portfolio reference. An offering match with zero overlap in a known reference remains a research lead. Equal weights apply where the cited portfolio supplies no revenue breakdown. Microsoft uses its annual report's financial weights. Defender matches are classified in Endpoint Security using the Defender product evidence.

Product-level and segment-level relationships can be direct even while the overall company relationship is unclassified. The focal portfolio rules assign assessment scope below 30% or unknown to product/segment only, 30% to below 60% to provisional company, 60% to 80% to tentative company, and more than 80% to overall eligibility. Overall classification also requires sufficient pair evidence. Direct requires material overlap across multiple business areas. Ecosystem requires evidence of integrated workflows. Specialist indicates direct competition in a limited area. Adjacent indicates compatible capabilities with limited documented substitution.

## 6. Strength, confidence and ranking

The product rubric produces a documented lower bound and measured evidence fraction for each offering pair. The strongest validated pair contributes once for each focal product. The reference scope distributes each cited segment's weight among its documented offerings. An uncovered reference segment retains its full weight and no confirmed points.

For offering `j`, `w` is its fixed focal weight, `c` its measured comparison fraction, and `m` its supported lower-bound score on a 0–100 scale. Uncovered offerings contribute zero to the lower bound and their unmeasured weight expands the upper bound.

```text
Ranking score          = sum(w × m) / sum(w)
Evidence coverage      = sum(w × c) / sum(w)
Observed strength      = ranking score / evidence coverage
Upper bound            = ranking score + 100 × (1 − evidence coverage)
```

Every candidate in a search uses the same score denominator. A sufficiently researched focal reference supplies the reference denominator. A reference may also weight a provisional ranking when all known offerings map to cited business lines. The remaining inputs use documented offerings as the denominator. Overall company strength and relationship require adequate focal completeness and candidate evidence.

A same-task relationship receives partial substitution credit and must match enough of the focal capabilities documented for that task to qualify as direct. Domain tools remain scoped to their product categories. For services with unknown buyers, substitution additionally requires independently admitted evidence or a shared specific service scope.

The order is descending ranking score, observed strength and evidence coverage. Identical numerical measures share a display rank, with company ID giving a stable order. Product and company relationships are explanatory. Evidence confidence uses source support and remains separate from the measured scoring denominator.

## 7. Storage, reuse and invalidation

Use **`data/dataset/`**:

| Artifact | Contents |
| --- | --- |
| `companies.sqlite` | Serving company cards and persistent SQLite caches |
| `inputs.json` | The 1,500 selectable input profiles and available cited facts |
| `companies.json` | Selected top-100 reports and review leads |
| `sources.json` | Public-directory name projections, URLs and provenance |
| `coverage.json` | Current-policy result and qualification counts |
| `similar-companies.json` | Bucket-retrieval measurements for other inputs |
| `evaluation.json` | Five-company sourced development comparison |

The old `data/companies.sqlite` path is a compatibility symlink. Internal checkpoints and historical reports live in `data/interim/`; they are not a second authoritative dataset.

SQLite `search_cache` stores `(kind, key, payload, expiry)` entries for provider/page/product comparisons and results. Product-comparison keys include exact profiles, admitted pair evidence, sources, date, code and domain/rubric configuration. `prepared_result` additionally records policy and target hash. `evaluated_bucket` stores origin-linked candidates and source evidence. Changing category taxonomy, category gates, capability rules or evidence invalidates verdicts, comparisons and prepared results without deleting the original provider captures. The original raw/cached evidence is re-normalized before reuse; legacy API `matches` cannot expose a pair excluded from the new product comparison.

Implementation versions are frozen when the Python process imports its modules. An old running server cannot stamp newly edited source hashes onto results computed by old code. Restart the server after code changes. Confirmed product workflows enter the confirmed bucket cache; adjacent relationships can still be reused as leads and must be requalified for every new target.

## 8. UI, evaluation and limits

```bash
make build
make test
make benchmark                 # offline by default
make precompute MODE=--offline
make web MODE=--offline PORT=8000
```

The vanilla HTML/CSS/JavaScript app has one company field, one search button and one overall list. Product-level evidence is expandable under its company result. There are no offering filters or alternative ranking views. DOM text nodes prevent data-driven HTML insertion; source links accept HTTP(S), and secrets remain server-side.

Top-100 preparation is serial, checkpointed and cache-first. Its two passes allow reuse of newly populated buckets. Selection is a directory-order/observed-headcount prominence heuristic, not competitive scoring. Offline rebuilding does not consume provider calls.

Add `--fresh` to the benchmark or `?fresh=1` to the browser URL to bypass prepared results and pair scores. The source, discovery and reviewed evidence caches still supply inputs. The API includes scoring, taxonomy and implementation fingerprints with calculation and evidence timestamps.

The five-target benchmark reports reference recall, pooled nDCG, judged precision, judged coverage and known-negative leakage. It is a **development fixture**, not held-out SME evaluation. The reviewed examples influenced both data and design. Separate classification regressions test service stages, API limits, ownership, missing evidence, rejection isolation, all unrelated taxonomy leaf pairs, product-scoped attributes and sparse-evidence score semantics.

Remaining limits: many inputs lack capability, buyer, operating-market and complete portfolio evidence; crawling and provider quotas constrain collection; the feature dictionaries are incomplete; substitution proxies and scoring weights need reviewed judgments. This implementation fixes false equivalence and misleading coverage semantics. It does not establish perfect top-25 precision or independently expert-reviewed competitors for all 1,500 inputs.


After ranking, `evaluated_bucket` stores the evidence-ranked matches and the admitted reserve through rank 50. Normalized category entries require a category-gate-passing product pair. A market entry further requires both product claims to document the shared country. Workflow, offering and industry entries provide broader leads. Multi-origin support breaks ties within a bucket type. Each new search merges these leads into the candidate pool before verification and reranking. The new target gets its own score and verdict. Both bucket-only results and unverified fallback leads are excluded from publication into the bucket index. Indexed public research retains its original market scope, source URL and date in a separate discovery cache path.
