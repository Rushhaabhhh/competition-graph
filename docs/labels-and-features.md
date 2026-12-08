# Labels and feature engineering

Every label is computed from a company's own text by one generic procedure. Nothing here
names an industry, a product category or a company.

## 1. Company labels

Labels are computed by `compete/indexing/enrich.py` and stored on `company` and `offering`
([schema](data-schema.md#2-sqlite-store-dataruntimecompetesqlite)).

### 1.1 Business role

Roles describe kinds of business that exist in every industry:

`vendor`, `services`, `marketplace`, `job_board`, `staffing`, `publisher`,
`review_directory`, `education`, `investor`, `association`, `unknown`.

Each role has one pattern set (`ROLE_PATTERNS`), matched against the profile text (description,
about, slogan, specialties, offerings, crawled pages) and separately against the industry labels:

```
score(role) = w_role × ( min(hits_in_text, 4) + 2 × min(hits_in_industry_labels, 1) )
w_vendor = 0.6, w_services = 1.2, otherwise 1.0
role = argmax score   (ties prefer a non-vendor role)
```

`role_score` is the winning score. `role_quote` is the first sentence that matched.
The verifier treats a role as confident when `role_score ≥ verify.role_confidence = 2.0`.
With an LLM, the extractor may set the role if its quote is verbatim in the source; it is
then stored with `role_score ≥ 3`.

Examples of signals:
- `job_board`: "job board", "post a job", "job seekers", "vacancies".
- `services`: "consulting", "agency", "managed services", "application development services", "product engineering".
- `vendor`: "software", "platform", "app", "products", "we make".

### 1.2 Offerings

Each offering is stored with `name, description, buyer, outcome, delivery, quote, source_url, source_tier, method`.

| Method | Source | Tier | Rule |
| --- | --- | --- | --- |
| `seed` | Reference records and catalog | 1 (profiles: 2) | As supplied: title, use cases and buyer segments become text |
| `heuristic` | Specialties | 2 | One offering per specialty item |
| `heuristic` | Profile sentences | 2 | Sentences of 20–400 characters containing an offering cue (offer, provide, platform, software, service, helps, enables, manufacture, sell…) |
| `heuristic` | Crawled pages | 1 | Meta description, then up to 6 sentences of ≥6 words with an offering cue; navigation and banner text (skip to, cookies, sign in, ©, book a demo…) is skipped |
| `llm` | Profile and up to 4 pages | 1–2 | Structured extraction (name, what it does, buyer, outcome, delivery, quote). **The quote must appear verbatim** (case and whitespace insensitive) in the source, or the offering is dropped |
| `web_mention` | Comparison-page description of a discovered company | 3 | Used for matching only; never enough for "verified" |

Up to 24 heuristic offerings per company, de-duplicated by normalised quote.

### 1.3 Market scope and markets

```
scope = local     if a local cue matches (near you, our stores/branches/clinics, delivery in, ride/cab/taxi…)
      = global    elif a global cue matches (global, worldwide, international, N+ countries)
      = national  elif a national cue matches (nationwide, across the country)
      = unknown   otherwise
markets = [country code] + [first component of each location (city), lower-cased]
```

With an LLM, the extracted scope and markets override these when their quote is verified.

### 1.4 Quality tier (evidence richness)

```
A  if ≥2 quoted offerings and (crawled pages, or profile text ≥200 characters, or a seed/llm offering)
B  elif any quoted offering, or profile text ≥80 characters, or specialties
C  otherwise (nothing usable: matched only once crawled online)
```

### 1.5 Corporate group

`group_id` resolution (`enrich.group_of`, `resolve_groups`), in order:

1. Follow `fields.parent` to a known company (up to 5 hops) and take its group.
2. If the parent is unknown, use `group:<name_key(parent)>`. Google Cloud and Google
   Workspace share `group:alphabet` this way.
3. Otherwise the explicit `corporate_group_id`, then the registered domain, then `name:<name_key>`.

Parents come **only from data**: reference `corporate_parent` / `corporate_group_id`, the
catalog's ownership records and `brands.tsv`. An owner reported by the LLM is stored as
`fields.reported_owner` for information and never groups companies. A private-equity owner
does not make its portfolio companies one competitor.

Two cleanups keep groups correct:
- **Hosting platforms**: a registered domain shared by ≥5 differently named companies
  (`shared_domain_min`) is a hosting platform, so each company there keeps its own full host
  name.
- **Duplicates**: a discovered record whose name is an unambiguous word-prefix of exactly
  one other company ("Cerebras" and "Cerebras Systems") merges into it, unless their
  websites differ.

### 1.6 Delivery mode (per offering, computed at verification time)

```
hosted    if a hosted cue (cloud, hosted, instances, as a service, VM, on-demand, rental, bare metal)
          and no strong physical cue (hardware, chip, semiconductor, silicon)
physical  if a physical cue (hardware, chip, processor, GPU, accelerator, device, laptop, console, CPU, switch, router, sensor)
          and no hosted cue, or a strong physical cue
None      otherwise (most software)
```

A line's mode is the mode its offerings agree on. The verifier ignores candidate offerings
whose mode conflicts with the line's: buying accelerators is not renting GPU instances.

### 1.7 Centrality (external citations)

```
centrality(c) = | { citing companies whose `similar` list names c } ∪ { targets whose cached comparison pages name c } |
```

Earlier outputs of this system (edges, learned buckets) are never counted.

## 2. Text features

### 2.1 Tokens and terms (`core/text.py`)

1. Unicode normalisation, HTML removal, lower-casing.
2. English function words are removed. Boilerplate is not listed by hand: it is removed
   statistically in step 2.2.
3. A suffix stemmer is applied repeatedly until stable (`editing → edit`, `managed → manag`,
   `databases → databas`). `term_df.surface` keeps a readable form for labels.
4. Terms are unigrams plus bigrams **within a clause**, so bigrams never cross punctuation.

### 2.2 Company vector (`core/vectors.py`)

```
bag(term) = Σ_fields  w_field × count(term in field) × (1.5 if bigram) × (0.3 if term contains the company's own name)
field weights: offerings 3.0, specialties 2.0, about 1.0, slogan 1.0, description 1.0, industries 0.75, lead note 0.5

idf(term) = ln((N + 1) / (df + 1)) + 1
          = 0  if df > 0.25·N   (boilerplate: "solutions", "leading", …)          when N ≥ 50
          = 0  if df < 2        (terms only one company uses cannot match anyone) when N ≥ 50
weight(term) = (1 + ln(bag(term))) × idf(term)
vector = top 120 terms by weight, L2-normalised
```

The own-name weight of 0.3 keeps a weak signal for rivals that advertise compatibility
("MongoDB-compatible", "Photoshop alternative").

**Offering vectors** are built the same way from each offering's text (name, description,
outcome, buyer, quote), keeping the top 40 terms. **Postings** store each company's top 40
terms as an inverted index (`posting`).

### 2.3 Similarity

```
cosine(a, b)  = Σ a_t · b_t
support(a, b) = cosine(a, b) × (1 − 0.5^d)
   d = distinct shared words + number of shared bigrams
```

One shared word keeps 50% of the cosine, two keep 75%, and three keep 87.5%. This stops two
tiny profiles that both say "enterprise" from looking identical.

### 2.4 Sentence embeddings (optional, `integrations/semantic.py`)

- **Model:** `sentence-transformers/all-MiniLM-L6-v2` (ONNX, revision and SHA-256 pinned in `semantic_ranking.json`), mean-pooled and L2-normalised.
- **Input:** the offering text with the company's own name removed, so brand words do not make every product of one company look alike.
- **Storage:** float16 in `embedding`, re-embedded only when the text hash changes.
- **Line vector:** the normalised mean of its offerings' embeddings.
- **Typical cosine:** about 0.15 for unrelated text and about 0.5 for the same market. The thresholds in [verification](verification.md#4-content-and-product-line-coverage) are calibrated on this scale.
- **Reranker:** `cross-encoder/ms-marco-MiniLM-L6-v2` scores `("software for " + line, best offering)`. It is used only as a small positive bonus, because it scored near zero on many true product pairs.

## 3. Buckets (dynamic categories)

| Kind                                | Built from                                                       | Use                                       |
| ----------------------------------- | ---------------------------------------------------------------- | ----------------------------------------- |
| `industry:<label>`                  | Every industry or offering-tag label in the data                 | Industry channel (buckets ≤5,000 members) |
| `cluster:<i>` and `cluster:<i>.<j>` | Two-level spherical k-means on company vectors                   | Vector channel; cluster labels            |
| `learned:<cluster or industry>`     | Verified and probable competitors written back after each search | Learned channel (retrieval only)          |

**Clustering** (`indexing/buckets.py`):

```
sample   = reservoir sample of up to 50,000 vectors
k₁       = min(400, max(2, round(√(n/2))))              spherical k-means++, 12 iterations
level 2  : clusters with ≥24 members → k₂ = max(2, round(√(n/3)))
           clusters with 4–23 members → bisect (k = 2) only if mean cosine to centroid improves by ≥ 0.15
label    = top 3 centroid terms, shown with their readable surface forms
assign   = every company to its nearest level-1 centroid, then the nearest child centroid
           (inverted index over centroid terms)
```

The index never blocks a search: new and cold-start companies are assigned to the
existing structure incrementally (`buckets.assign`).

**Learned buckets.** After a search, each verified or probable competitor is written into
`learned:<bucket>` for every cluster and industry bucket of the target:

```
weight = w_status × score/100        (w_verified = 1.0, w_probable = 0.6; the max is kept)
```
