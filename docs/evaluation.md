# Evaluation

`make evaluate` (`python -m compete evaluate [--online] [targets…]`) runs every benchmark
target and writes `data/reports/evaluation.json`.

## 1. References

The reference lists for each target are merged from `data/benchmarks/` ([schema](data-schema.md#15-benchmarks-databenchmarks)):

| Source | Positives | Negatives |
| --- | --- | --- |
| `expected-lists.json` | Every group (Adobe, NVIDIA reviewed top-25 lists) | |
| `supplied-peers.json` | Every group | |
| `semantic_benchmark.csv` | label ≥ 2 | label 0 |
| `business_discovery_reference.csv` | every row | |
| `business_pairs.csv` | `direct` | `excluded` |
| `relevance.csv` | grade 2 | grade 0 |

A group lists aliases (`["Canva", "Affinity"]`). A result matches a group by exact
`name_key`, trigram similarity ≥ 0.9, or a word-prefix ("Google" matches "Google Cloud").
Benchmarks are **never** used as features. `evaluate` stores their grades in the `label`
table, which only `fit` reads.

## 2. Metrics

| Metric | Definition |
| --- | --- |
| `recall_at_25` | Share of reference groups present in the returned list |
| `in_pool` | Share of reference groups that reached the candidate pool |
| `negatives_returned` | Known negatives (job boards, owners, unrelated) in the list. Must be 0 |
| `full_lists` | Targets returning the full 25 |
| `tiers` | Verified, probable and unverified counts in the list (confidence mix) |
| `loss_by_stage` | Where each missed reference was lost (below) |

## 3. Stage-loss attribution

Every missed reference is assigned the stage that lost it. Each stage has a different fix.

| Stage | Meaning | Typical fix |
| --- | --- | --- |
| `not_in_inventory` | The name is not in the data and was not discovered | Add raw data; run online |
| `not_in_pool` | Known but no channel nominated it | Enrich its offerings; check product lines |
| `below_shortlist` | In the pool, outside the top 120 | Channel weights, evidence |
| `ranked_below_limit` | Verified but scored below the 25th | Prominence data (headcount), importance step, weights (`fit`) |
| `rejected:<reason>` | The verifier removed it | Inspect the reason: a wrong rejection is a verifier bug |
| `dropped:<reason>` | Same-company rules removed it | Check corporate group data |

## 4. Latest results (online: Firecrawl and Gemini)

| Target | Recall@25 | Pool recall |
| --- | ---: | ---: |
| Adobe | 0.42 | 0.94 |
| BrowserStack | 1.00 | 1.00 |
| Microsoft | 0.58 | 0.85 |
| MongoDB | 0.54 | 0.96 |
| NVIDIA | 0.36 | 0.68 |
| Salesforce | 1.00 | 1.00 |
| Tata Consultancy Services | 0.64 | 0.96 |
| Zoho | 0.67 | 1.00 |
| **Mean** | **0.65** | **0.92** |

All 8 targets return full lists, and no known negatives are returned.

The reference lists were also used during development, so these figures measure agreement,
not independent precision. For a release-grade precision estimate, grade a fresh sample of
result pairs, store the grades as labels, and keep them out of `fit`.

## 5. Tests

`make test` runs 41 unit and end-to-end tests on synthetic multi-industry data with
scripted providers, so no network is used. They cover:

- tokenisation;
- ingestion, roles, quotes, markets;
- vectors and support;
- clustering;
- the design-job-board and wrong-city cases;
- complements and delivery modes;
- corporate roll-up;
- the line guarantee and diversity ranking;
- judge validation, batching and outages;
- web nomination parsing;
- the importance step;
- the reference loader.
