# Discovery, scoring, ranking and re-ranking

All constants below are in `config/pipeline.json`; the values shown are the shipped
defaults. Code references: `compete/search/discovery.py`, `pipeline.py`, `score.py`,
`rank.py`.

## 1. Product lines

A multi-product company competes line by line: Acrobat against PDF editors, Premiere
against video editors. So the target's offerings are grouped into **product lines**
before retrieval and scoring.

```
for each target offering (largest term vector first):
    join the most similar existing line if cosine(offering terms, line terms) ≥ 0.40
    otherwise start a new line labelled with the offering's name
line terms = L2-normalised sum of its offerings' term vectors
line embedding = normalised mean of its offerings' embeddings (when available)
```

**Merging duplicates.** After discovery, two lines merge only if they retrieve largely the
same rivals **and** are semantically near-identical:

```
Jaccard(top candidates of A, top candidates of B) ≥ 0.50   AND   line_similarity(A, B) ≥ 0.95
```

This uses complete linkage: a line joins a group only if the rule holds against every
member, so generic multi-tool vendors cannot chain unrelated lines together.

`line_similarity` is calibrated to 0–1: `clip((cos_dense − 0.15)/0.35)`, or
`clip(cos_terms/0.3)` without embeddings.

## 2. Discovery and rank fusion

Each channel nominates candidates with a channel score. **No channel decides membership.**

| Channel | Candidates | Channel score | Limit |
| --- | --- | --- | --- |
| `lines` | Per line: postings for its top 15 terms (≤300 rows each), re-scored on the best offering | `line_match + 1/(2 + rank_in_line)`, best over lines | `max(12, 200 / n_lines)` per line |
| `dense` | Per line: nearest offering embeddings | `cos + 1/(2 + rank_in_line)` | 15 per line |
| `terms` | Postings for the target's top 30 terms | `Σ w_target(t) · w_posting(t)` | 120 |
| `vector` | Target's cluster-mates (≤600) plus term hits | `support(target vector, candidate vector)` | 150 |
| `industry` | Members of the target's industry buckets (≤5,000 members) | `0.05 + support` | 60 |
| `similar` | The target's `similar` list | `1 / (1 + rank)` | all |
| `learned` | Earlier edges (both directions), 2-hop edges, learned buckets | `score × {1.0 verified, 0.7 probable, 0.9 reverse, 0.45 two-hop, 0.6 learned bucket}` | 80 |
| `nomination` | Cached comparison and disclosure pages | `max(1/(1 + 0.2·rank)) + 0.2·(sources − 1)` | all |
| `llm` (online) | 30–40 proposed companies across every line | `1/(1 + 0.1·rank)` | all |
| `web` (online) | Names on comparison pages from about 12 searches (company, then per line, thinnest lines first) | `distinct publisher domains + 0.1·Σ 1/(1 + 0.05·(position − 1))` | all |

**Weighted reciprocal rank fusion** (k = 30):

```
fused(c) = [ Σ_channels  w_ch / (30 + rank_ch(c)) ] × (1 + 0.15 × (number of channels naming c − 1))
w: lines 1.3, dense 1.1, vector 1.0, llm 1.0, web 1.0, terms 0.9, learned 0.9, similar 0.8, nomination 0.8, industry 0.35
```

The target, its group and duplicates are removed. The pool is the top 200 by fused score,
and the shortlist is the top 120.

**Thin-pool detector** (escalates offline-only discovery when online):

```
strong = candidates with ≥2 channels or vector cosine ≥ 0.12
thin   = strong < 40  or  pool < 100  or  target quality C  or  some line has < 3 strong candidates
```

With providers configured, `always_use_llm` and `always_use_web` run both channels on every
first search, in parallel. Results are cached.

**Web parsing without an LLM** (`search/web.py`):

- Only pages about alternatives to, or comparisons with, the target or one of its lines are read.
- Entries are the page's headings, numbered or bulleted items and bold lines, with their
  outbound link and the following description.
- A parsed name counts only if it is a known company, links to its own site, or is named
  by two or more independent publishers.
- With an LLM, pages are read 4 per call, and each name needs a verbatim quote from the page.

**Name resolution.** A name or website resolves, in order, to:

1. a domain alias,
2. an exact name,
3. a singular or plural variant,
4. a unique longer name ("Cerebras" → "Cerebras Systems"),
5. a known company prefix ("Affinity Suite" → Affinity),
6. a fuzzy name match (trigram Jaccard ≥ 0.88).

Otherwise a `discovered` company is created. A known company without a website adopts
the one a nominator supplied.

## 3. Evidence completion

For shortlisted candidates that are new or quality C, the network phase (crawl the
homepage plus one product page, then LLM extraction) runs in parallel. The database phase
then runs in sequence. Online, the crawl is limited to 25 companies and the per-search
budget.

## 4. Verification

[Verification](verification.md) produces each candidate's outcome, its product-line
coverage and its nominations.

## 5. Corporate roll-up

Non-rejected members with the same `group_id` become **one competitor**:

| Field | Aggregation |
| --- | --- |
| Covered lines | Per line, the best-scoring member's match. `effective_lines` and `coverage` are recomputed and clamped to ≤1 |
| content, shared words, reverse | max |
| Nominations, sources | union |
| Judge | `substitute` beats `partial_overlap` beats the rest |
| employees, followers | max |
| offering_count, centrality | sum |
| Status | Best member |

**Display name:**
1. a member whose name is a word-prefix of every other member's (Google > Google Cloud);
2. else the parent named by the members (Canva for Affinity);
3. else the strongest member.

The other members are listed as `brands` ("incl. Affinity").

## 6. Features

Every feature is in [0, 1]. All of them are computed per corporate group.

| Feature | Formula | Meaning |
| --- | --- | --- |
| `depth` | `min(1, content/0.5) × min(1, shared_words/3)` | How closely the best match fits |
| `breadth` | `1 − e^(−effective_lines/1.5)` | Distinct target lines contested (1 → 0.49, 2 → 0.74, 3 → 0.86) |
| `share` | `coverage` (clamped) | Share of the target's (effective) lines contested |
| `reverse` | Share of the candidate's offerings matching a target offering | Focus: how much of the candidate's business is the overlap |
| `prominence` | Mean of the available: `clip((log₁₀ employees − 1)/4)`, `clip((log₁₀ followers − 2)/5)`, `1 − e^(−offerings/4)`, `1 − e^(−centrality/3)` | Market weight |
| `exclusivity` | `max over covered lines of 1/√N_line`, where N_line = competitors covering that line | With N rivals on a line, each holds about 1/√N of the pressure |
| `importance` | `1 − position/(K − 1)` from the importance step; 0.5 when unavailable | Model-judged competitive importance |
| `core_share` | `Σ share(line)` over covered lines, using the importance step's line shares; else `coverage` | Share of the target's *business* contested |
| `nominations` | `min(1, distinct external nominators/3)` | Independent confirmation |
| `proposal` | `1/(1 + 0.08·(LLM rank − 1))` | The LLM's proposal rank |
| `judge` | substitute 1, partial 0.5, else 0 | Evidence-only judge |
| `dense` | `clip((max line embedding cos − 0.3)/0.4)` | Semantic closeness |
| `rerank` | Cross-encoder probability for the best line (top 50 only) | Small positive bonus |
| `industry` | Jaccard of industry labels | |
| `geo` | 1 same country or a global scope; 0.3 different; 0.5 unknown | |
| `role` | same 1, compatible 0.7, partial 0.4, unknown 0.3 | |
| `evidence` | Quality A 1, B 0.6, C 0.2 | |

## 7. Importance step (online re-ranking input)

One cached call per search (`gemini-2.5-flash`), with its own budget so a slow discovery
cannot starve it.

- **Input:** the target, its product lines, and the top 40 non-unverified candidates by
  preliminary score, each with the lines it contests.
- **Output:**
  1. the candidates ordered by competitive importance (threat to the target's revenue across its lines),
  2. each candidate's employee band (`1-10 … 50001+`),
  3. each target line's share of the target's business (0–100).
- **Use:**
  - `importance` and `core_share` features;
  - estimated sizes fill only missing `employees`, stored once per company with `fields.size_source = "llm_estimate"`;
  - scores are then recomputed.

This is the re-ranking step. It can change order, but never membership: candidates
outside the top 40 keep the neutral 0.5, and an answer that ranks fewer than half the
candidates is ignored.

## 8. Score

```
z     = bias + Σ_i w_i · f_i        bias = −9.0
score = 100 × σ(z) = 100 / (1 + e^(−z))
```

| Feature | Weight | Feature | Weight |
| --- | ---: | --- | ---: |
| prominence | 4.0 | judge | 1.5 |
| breadth | 3.0 | depth | 1.0 |
| importance | 3.0 | share | 1.0 |
| core_share | 3.0 | nominations | 1.0 |
| exclusivity | 2.0 | dense | 0.6 |
| | | proposal | 0.6 |
| | | role | 0.4 |
| | | reverse, industry, geo, evidence | 0.3 each |
| | | rerank | 0.2 |

**Learning the weights.** `python -m compete fit` runs a logistic regression (gradient
descent, 400 epochs, learning rate 0.1, L2 pull 0.01 towards the priors above) on graded
pairs. These are the `label` table, filled by `evaluate` from the benchmarks or by
reviewers, joined with the feature snapshots stored on `edge`. The fitted model is stored
in `meta.score_model` and changes the result version.

### Worked example: AMD for NVIDIA (offline run)

AMD contests 2 of NVIDIA's 4 lines (accelerator hardware and H200).

| Feature | f | w | w·f |
| --- | ---: | ---: | ---: |
| depth | 1.000 | 1.0 | 1.000 |
| breadth | 0.607 | 3.0 | 1.821 |
| share | 1.000 | 1.0 | 1.000 |
| reverse | 0.500 | 0.3 | 0.150 |
| prominence | 0.509 | 4.0 | 2.036 |
| dense | 1.000 | 0.6 | 0.600 |
| rerank | 0.995 | 0.2 | 0.199 |
| exclusivity | 0.577 (3 rivals on its best line) | 2.0 | 1.154 |
| importance | 0.500 (offline: neutral) | 3.0 | 1.500 |
| core_share | 1.000 | 3.0 | 3.000 |
| nominations | 1.000 | 1.0 | 1.000 |
| industry / geo / role / evidence | 0.5 / 0.5 / 1 / 1 | | 1.000 |
| **z = −9 + 14.46** | | | **5.46** |

**score = 100 × σ(5.46) = 99.6**

A GPU-cloud host covering one crowded hosted-compute line has exclusivity ≈ 0.15 (about 40
hosts) and a lower core share once the importance step weights NVIDIA's lines (accelerators
0.65, hosted compute 0.15), so it ranks below AMD.

## 9. Ranking and re-ranking

`rank.rank()` turns scored competitors into the top 25 (`result_limit`).

1. **Eligibility.** Rejected and dropped candidates never appear. An `unverified`
   candidate is eligible only if it was independently named, or contests a line without
   being an adjacent business role.
2. **One per corporate group** (after roll-up).
3. **Line guarantee.** For each target line in order, the highest-scoring eligible
   candidate that covers it is taken, if its score is ≥ 5 and its role is not partial. A
   multi-product company therefore sees its e-signature or commerce rival, not 25 photo
   editors.
4. **Diversity-penalised fill.** The remaining slots are filled greedily by:

   ```
   key = ( unverified last,  −score × 0.8^( picks already on the candidate's main line × (1 − prominence) ) )
   ```

   - The *main line* is the candidate's strongest line.
   - Large rivals (high prominence) are penalised less for sharing a crowded line, so a
     diversified rival is not squeezed out by many specialists.
   - With decay 0.8, the 4th pick on one line by a small specialist needs about twice the
     score of a first pick elsewhere.
5. **Final order** is by score (unverified leads last). Positions 1…n are `rank`.

The online **re-ranking** happens before step 3, through the `importance` and `core_share`
features (§7). The ranker itself is deterministic given the scores.
