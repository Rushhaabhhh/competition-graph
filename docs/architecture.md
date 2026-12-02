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
    Warm -->|yes| UI[Numbered company shortlist]
    Warm -->|no| Retrieval[Scoped candidate retrieval]
    Cache[SQLite pages, proposals and reusable buckets] --> Retrieval
    Published[Indexed comparisons and company disclosures] --> Retrieval
    Retrieval --> Local[Local retrieval and cached leads]
    Retrieval --> External[Gemini proposals and Firecrawl searches]
    Local --> Pool[Canonical candidate pool]
    External --> Pool
    Pool --> Evidence[Bounded first-party evidence completion]
    Evidence --> Sieve[Identity, family and hard product-category gate]
    Sieve --> Reject[Reject affirmative incompatibilities]
    Sieve --> Leads[Eligible unverified leads]
    Sieve --> Judge[Cached or bounded cited evidence judge]
    Judge --> Reject
    Judge --> Group[Corporate identity consolidation]
    Sieve --> Group
    Group --> Products[Score only category-compatible, core-overlapping products]
    Products --> Segments[Best match per focal offering + internal segment aggregation]
    Segments --> Overall[Company relationship, strength, coverage and uncertainty]
    Overall --> Rank[Rank by evidence-supported score, up to 25]
    Leads --> Fill[Fill open slots by lead overlap]
    Rank --> Fill
    Fill --> UI
    Rank -->|Up to 50 admitted candidates| Cache
    Rank --> Evaluation[Sourced development evaluation]
```

## Component responsibilities

| Component | Inputs | Outputs and responsibility |
| --- | --- | --- |
| [`store.py`](../direct_search/store.py), [`portfolio.py`](../direct_search/portfolio.py), [`research.py`](../direct_search/research.py) | Upstream snapshot, cited product and ownership catalogs | Materialized company cards with stable IDs, product observations and cited portfolio weights |
| [`engine.py`](../direct_search/engine.py) | Selected company ID, provider mode and cache state | Runs the search stages and assembles the response with counts, evidence and diagnostics |
| [`retrieval.py`](../direct_search/retrieval.py), [`alternatives.py`](../direct_search/alternatives.py) | Products, workflow labels, descriptions, stored searches and provider responses | Fused candidate pool and canonical or provisional company IDs |
| [`verification.py`](../direct_search/verification.py), [`categories.py`](../direct_search/categories.py) | Company identities, exact product claims and cached or live review decisions | Admitted pairs, partial evidence, unknowns and rejections |
| [`domains.py`](../direct_search/domains.py), [`comparison.py`](../direct_search/comparison.py) | Compatible product pairs, cited attributes and portfolio reference | Functional overlap, substitutability, evidence coverage and company relationship |
| [`ranking.py`](../direct_search/ranking.py), [`leads.py`](../direct_search/leads.py) | Product comparisons and remaining candidates | Evidence-ranked results, qualified reserve and ordered unverified leads |
| [`buckets.py`](../direct_search/buckets.py) | Evidence-ranked candidates and prepared results | Origin-linked bucket reuse and policy-scoped prepared results |
| [`interfaces/`](../direct_search/interfaces/), [`web/`](../web/) | CLI arguments, HTTP requests and search reports | Local commands, JSON endpoints and the browser result page |
| [`operations/`](../direct_search/operations/) | Serving database, snapshots, reference pairs and review worksheets | Priority prep, published coverage, benchmark reports and independent review |

## 1. Data and provenance

`direct_search/store.py` transactionally projects the sibling Data-Spine DuckDB snapshot into `data/dataset/companies.sqlite`. The selectable directory is restricted to the 500 + 1,000 inputs; the candidate universe is not restricted to these companies. Database builds fingerprint their source inputs and skip unchanged materialization.

Three evidence inputs supplement the normalized inventory:

- `catalog/offerings.tsv` and `catalog/imported-offerings.json` record named products, workflows, first-party URLs, excerpts and optional observed attributes. The imported catalog supplements the richer facts in `catalog/research.json`.
- `catalog/brands.tsv` supplies cited parent and brand relationships for consolidation.
- `catalog/research.json` records product variants, capability facets, per-attribute citations, limitations, corporate ownership and independently sourced focal portfolio references. `direct_search/research.py` joins by explicit aliases **and** publisher domain. Third-party citations are eligible by claim and publisher under `config/source_policy.json`. Approved, dated excerpts must identify the exact product. Product identity, functionality and technical compatibility retain first-party proof requirements. Regulatory filings, opted-in customer publishers and listed analyst firms can support the specified buyer, geography, adoption or market-position fields.

Every observed fact carries its source URL, excerpt and optional observation date. The assistant-inspected catalog is not an independent SME audit. Raw descriptions, generic B2B defaults and HQ country do not establish product capabilities, actual buyers or operating markets. Missing evidence remains missing.

For Google, the corporate result is Google, with Alphabet recorded as parent and Cloud Platform/Workspace identified at product level. This avoids ranking Google Cloud and Google Workspace as unrelated companies. The grouping requires cited ownership and compatible publisher domains.

## 2. Retrieval and evidence completion

1. **Build queries.** The engine uses documented products and workflows, with company text, buyer, and market context available to discovery. Company and product queries look for alternatives at the relevant scope.
2. **Collect candidates.** The inventory contributes lexical results, normalized categories and workflow matches. Cached providers, offering buckets, linked company hints and indexed comparison pages contribute additional names. In online mode, Gemini can propose companies and URLs, and Firecrawl can search comparison pages. A bounded request plan uses SQLite before calling providers and temporarily backs off after selected HTTP failures.
3. **Resolve and fuse.** Candidate names resolve to a known identity where the evidence permits it. Public comparisons can create stable provisional IDs. Data-Spine fuses candidate lists using reciprocal ranks and preserves each discovery route and its source. Candidates from internal and external inventories proceed to the same verifier.
4. **Complete evidence where available.** Bounded first-party collection can fill an identity or product-evidence gap. A proposal remains a lead until it is supported. Provider failures are recorded in diagnostics and cached results can still contribute evidence.

A borrowed bucket entry carries candidate identity and provenance. The engine reassesses the selected company and candidate together before assigning a verdict.

## 3. Verification and feature extraction

`direct_search/verification.py` retains the existing identity/liveness/family sieve and cited Gemini review. Self/family matches, registered-inactive entities and affirmative pair incompatibilities are excluded. An accepted product cannot override a rejection on another product. Conversely, one rejected product does not erase a separately supported match. The judge requires supporting excerpts from both sides; timeouts do not manufacture approval.

The comparison layer first applies a **hard product-category gate**, then domain-specific checks. `config/product_taxonomy.json` declares registered leaf IDs, parent IDs, the fundamental customer problem, critical core facets and an explicit cross-category permission list. Workflow aliases map to those leaf IDs; domain labels alone do not permit comparison. A shared parent is not permission. Unknown categories, parent-only IDs and category/workflow/problem conflicts fail closed.

`direct_search/categories.py` supplies the same category gate to pre-judge verification and final scoring. `direct_search/comparison.py` applies market and core-evidence checks as part of product compatibility. A compatible product pair satisfies the following checks.

1. The same normalized product category, or an explicitly permitted, product-scoped cross-category relationship.
2. The same fundamental customer problem implied by that validated category; contradictory explicit problem labels are blocked.
3. Actual overlapping **core** facets from the cited product claims. Shared deployment, generic storage words or buyer labels alone do not pass.
4. For a direct relationship, the additional buyer, use-case and replacement evidence described below.

A failing pair has no competitive score. Missing categories/core evidence are unknown; affirmative category incompatibility or known disjoint core features are not competitive matches. They cannot be promoted by text relevance, shared corporate ownership, an old cached sieve match or Gemini approval.

Cross-category permission is directional and **disabled by default**. Adding a permission requires a configuration reason and an exact product-pair evidence record: both product IDs, both source URLs, exact excerpts on each side and a bounded substitution explanation. Permission still cannot bypass shared-core evidence and never automatically grants direct status. The system does not silently treat spreadsheets as databases.

Each product has a stable `product_id` derived from publisher and normalized product name, independent of workflow. Source observations carry that product ID. Attributes are deep-copied, not shared across company/product objects. Cached claims that conflict with a known source-inspected product category, or attributes declaring a different product ID, are quarantined in `quarantined_claims`; source captures remain preserved. Unknown categories require a reviewed taxonomy addition, not a fallback generic competitor score. The verifier also resolves an admitted match by exact product name, workflow and source URL, rather than selecting a different product that happens to share a page.

Feature extraction is scoped by category. For example, literal word-processing and office-storage features are only eligible in the productivity category; they cannot become vector-search capabilities. Both warehouse imports and runtime cached-card merges apply these rules.

After this gate, the comparison layer applies domain-specific checks instead of treating shared categories as equivalent products. `config/domains.json` defines reusable feature adapters; `direct_search/domains.py` applies them to **cited product text and explicit observations**. A workflow may select the adapter, but the workflow label cannot manufacture capability values.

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

`direct_search/comparison.py` selects active, source-backed offerings and removes duplicate observations. Only pairs passing category/problem/core compatibility use this fixed-weight rubric in `config/comparison.json`:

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

A sourced partial capability overlap is **adjacent**. Explicit shared buyers/budget with no close substitution may be **indirect**, which is not included in the ranked list. Missing product evidence leaves the relationship **unknown**. A non-rejected candidate with enough separate overlap can appear as an unverified lead. Affirmative incompatibilities exclude the corresponding product pair. Company-level rejections also exclude fallback admission.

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

The order is descending ranking score, competitive strength and evidence coverage, with company ID breaking ties. The API retains tied `rank` values and sequential `position` values. The browser numbers each displayed entry by position. Product and company relationships are explanatory. Evidence confidence uses source support and remains separate from the measured scoring denominator.

### Unverified leads

If the ranked list has fewer than 25 entries, `direct_search/leads.py` can fill the open positions. It combines scoped comparison references, shared categories or workflows, profile-text overlap weighted by term rarity, and supplemental signals such as shared industry. For a text-only lead, overlap must meet a relevance threshold. When scoped public research exists, text-only leads must also align with a researched topic. The pipeline removes duplicate identities, inactive companies, known rejections and incompatible known categories. A fallback result carries an explanation and available sources. It has no product judgment or product-match score.

The response counts evidence-ranked product matches, verified direct-product matches and appended fallback leads separately. A 25-result response can contain both product matches and leads. For example, the latest MongoDB report contained 12 product matches and 13 leads. See the [coverage history](coverage-update.md).

## 7. Storage, reuse and invalidation

The serving database holds company cards, source responses, product verdicts, prepared results and reusable candidates. See the [data reference](data.md) for the table keys and report paths.

`evaluated_bucket` can store evidence-ranked candidates and the admitted reserve through position 50. Category entries require a product pair that passed the gate. Market entries require documented shared geography. Workflow, offering and industry entries provide broader retrieval routes. Bucket-only matches and fallback leads are excluded from bucket publication. Each new target receives its own verdict and score.

Depending on the cache, version keys incorporate source files, configuration, evidence and date. The server loads implementation versions at startup, so restart after changes. The API `matches` field contains evidence only from product pairs admitted by the current comparator.

## 8. Response, preparation and evaluation

- **Browser.** The local server returns the selected profile, ordered results, evidence and diagnostics. The page builds text nodes from the report and renders HTTP(S) citations as links. Users can expand product evidence without changing the order.
- **Priority preparation.** The batch uses the same engine as the browser. Two serial passes save checkpoints and let earlier companies benefit from evidence shared by later ones. The selection uses directory prominence and observed headcount. See the [operations guide](operations.md#prepare-and-inspect-a-run).
- **Evaluation.** Full-directory coverage counts how many inputs return results. The development fixture measures reference recall and ordering on selected companies. Independent review measures quality against separately collected judgments. See the [evaluation guide](evaluation.md).
- **Limits.** Thin profiles, incomplete portfolio coverage and provider outages can leave short results. The quality of additional leads depends on the available sources. Product evidence and independent judgments remain separate.
