# Historical product comparison runs

## Submitted competitor lists

The four submitted lists are stored as name groups in `benchmarks/supplied-peers.json`. The development comparison counts corporate and product aliases once where the submission groups them. It uses these lists only to measure the published ranking and candidate pool. The groups include candidate leads and architectural substitutes alongside named direct rivals, so the measure is reference agreement.

| Focal company | Prior groups returned | Updated groups returned | Submitted groups |
| --- | ---: | ---: | ---: |
| Adobe | 13 | 14 | 24 |
| MongoDB | 5 | 11 | 22 |
| Microsoft | 9 | 13 | 22 |
| Tata Consultancy Services | 15 | 16 | 25 |

Canva and Figma lead Adobe. Wondershare moved from position 1 to 15 and Avid from 2 to 16. Editing the same file or video establishes a specific area of overlap. The revised comparison measures additional capabilities that the focal product documents, including PDF forms, scanning and redaction and video color and audio workflows. Adobe's provisional ranking uses reported fiscal 2024 Creative, Document Cloud and Digital Experience revenue as historical weights. [Adobe annual report](https://www.adobe.com/cc-shared/assets/investor-relations/pdfs/adbe-10k-fy24-final.pdf#page=66) · [Acrobat Pro](https://www.adobe.com/acrobat/acrobat-pro.html) · [Adobe Premiere](https://www.adobe.com/products/premiere.html) · [Affinity photo editing](https://www.affinity.studio/photo-editing-software) · [Figma Draw documentation](https://help.figma.com/hc/en-us/articles/31440438150935-Draw-with-illustration-tools)

MongoDB's ranked list expanded from six to 12, led by Couchbase and followed by Google, Amazon and Microsoft. FerretDB, Oracle, IBM Cloudant, ArangoDB, SurrealDB and MarkLogic have scoped document-product evidence. Generic JSON or vector support remains insufficient to establish an operational document database alternative. [FerretDB compatibility](https://docs.ferretdb.io/reference/supported-commands/) · [IBM Cloudant](https://cloud.ibm.com/docs/cloud-logs?topic=cloud-logs-extensions-db-cloudant) · [Oracle MongoDB API](https://docs.oracle.com/en/database/oracle/mongodb-api/mgapi/duality.html)

Google and Amazon lead Microsoft. Actual VM, disk and zone capabilities support the Azure comparisons. Infosys, NTT DATA and Accenture lead Tata Consultancy Services. Their matches include scoped cloud or application services. [Amazon EC2 documentation](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/concepts.html) · [Azure VM documentation](https://learn.microsoft.com/azure/virtual-machines/windows/overview) · [TCS cloud migration services](https://www.tcs.com/what-we-do/services/cloud/google/solution/cloud-migration-services-digital-transformation-modernization-journey)

The [benchmark export](../../data/dataset/evaluation.json) lists returned names, names retrieved outside results, and names absent from discovery. Independent quality judgments remain pending.

On the earlier, smaller development reference set for the same four companies, mean pooled nDCG@25 rose from 0.705 to 0.791 and mean reference recall@25 moved from 87.5% to 83.3%. Adobe accounted for the recall drop, going from five to four of six previously labeled positives in its top 25.

## Independent release review

`make review-pool` creates `company-pairs.csv` and `product-pairs.csv` in `data/dataset/review/`. It samples across available industries and excludes all five targets from the development benchmark. The worksheets hide rank, score and the model's relationship. The product sheet includes intentionally mismatched categories as controls. The exporter preserves existing sheets and accepts a new directory via `MODE="--review-dir path/to/new-review"`.

Use an independent reviewer who has no access to the application ordering. Keep the stable ID columns. Grade companies and products with `2` for direct, `1` for adjacent, and `0` for unrelated. On product rows enter `direct`, `adjacent`, or `not_competitor` to match the grade. Add the reviewer identifier for each completed judgment. Leave uncertain rows blank. For retrieval recall, independently look for missed relevant companies and add them to the company sheet with a stable ID, such as `external:vendor.example` for a company absent from the inventory.

`make review-benchmark` reports candidate recall@50 against reviewer-supplied positives, precision@25 and nDCG@25, judged product precision, direct/adjacent accuracy, zero-overlap leakage, and negative product pairs returned. It also reports judgment coverage and observed relevance by score band. Precision@25 and nDCG@25 require all displayed results for a target to have grades. Empty rows remain unjudged. The scores are evidence-supported weights and the bands measure how they relate to graded relevance. They are not probabilities. Keep the reports used to create the review sheets if you want to reproduce the exact evaluation after later pipeline changes.

The release sample starts blank. The development benchmark below has known limitations and supplies no independent release judgments.

## Portfolio-weighted ranking check

The offline version-five benchmark used the same five development targets. Mean nDCG@25 rose from 0.713 to 0.756 and mean reference recall@25 rose from 86.7% to 90.0%. Adobe's nDCG declined from 0.486 to 0.387, and TCS declined from 0.793 to 0.781. The four named product and service regressions passed against the inspected catalog. Fresh browser searches returned 25 for Adobe, TCS and Microsoft, and six for MongoDB.

The new independent review pool contains 20 targets across 12 industries, 1,003 company pairs and 384 product pairs. It has zero independent judgments to date. The current substitution thresholds remain fixed pending those judgments. See [company sheet](../../data/dataset/review/company-pairs.csv) and [product sheet](../../data/dataset/review/product-pairs.csv).

## Scoped ranking regression check

The four reported examples were recomputed before and after the changes. Both runs bypassed prepared results and cached comparison scores and used the stored source and decision evidence. The current run used no provider calls.

| Company | Ranked results before → after | Candidates with a direct product match before → after | Verified behavior |
| --- | ---: | ---: | --- |
| Adobe | 25 → 25 | 0 → 14 | Wondershare ranks above MoEngage. Foxit, Nitro, Corel, Blackmagic Design and DocuSign have direct matches for specific products. The overall relationship remains unclassified. |
| Tata Consultancy Services | 25 → 25 | 4 → 6 | LTIMindtree ranks above HCLTech on observed strength. Custom application development and application management retain separate assessments. |
| MongoDB | 25 → 6 | 2 → 2 | Couchbase retains direct product matches. Percona and RavenDB qualify as database comparisons. Vector-only overlaps remain in discovery without a ranking score. |
| Microsoft | 25 → 25 | 0 → 3 | Teams–Zoom is direct for meetings. CrowdStrike, Fortinet and SentinelOne match Defender for Endpoint under Endpoint Security. The company assessment is provisional. |

Mean nDCG@25 on the four-company development reference set moved from 0.652 to 0.667. Mean reference recall@25 stayed at 83.3%. MongoDB recovered two reference names. Adobe and Microsoft each returned one fewer reference name, and their individual nDCG@25 declined. Zero explicitly rejected reference candidates appeared in either run. These judgments are a sparse development reference, and independent precision remains unmeasured.

Microsoft's reportable segment weights are retained for portfolio calculations. Defender’s product market and unit come from the product evidence. [Microsoft annual report](https://www.microsoft.com/investor/reports/ar26/) · [Defender for Endpoint](https://www.microsoft.com/en-us/security/business/endpoint-security/microsoft-defender-endpoint) · [Teams online meetings](https://www.microsoft.com/en-us/microsoft-teams/online-meetings) · [Zoom Meetings](https://www.zoom.com/en/products/virtual-meetings/)

The added MongoDB alternatives have different evidence. Percona publishes a compatible MongoDB server and migration details. RavenDB documents a JSON document database with its own drivers and transaction behavior. [Percona software](https://www.percona.com/mongodb/software/) · [RavenDB documentation](https://ravendb.net/faq)

The [generated benchmark](../../data/dataset/evaluation.json) includes calculation and evidence timestamps, policy versions and the prior fixture scores. The [coverage report](../coverage-update.md) tracks cohort-level changes.

## Earlier category-gate regression check

This offline development check compares the new category-gated policy with the immediately preceding published reports saved in `data/interim/category-gate-v3/`. The fixtures influenced development and are not independent SME review or a held-out precision estimate. Counts and reference recall are distinct from correctness of every displayed match.

## P0 regression checks

- Category gates run before competitive scoring and before judge/catalog acceptance. All 1,892 directional combinations of unrelated registered leaf categories are rejected in the test matrix, even with identical generic capabilities.
- Actual stored MongoDB Atlas vector-search claims versus Google Workspace and Microsoft 365 Business Standard return `incompatible_categories`, with `score = null`. Google/Microsoft can still qualify through actual database/search offerings.
- Observations carry stable product IDs. Cached category conflicts and attributes declaring a different product are quarantined. Source pages shared by multiple products require exact product identity during verifier lookup.
- The generic product-match headline is gone. Category match is classification; supported functional overlap uses the full critical-feature denominator; substitution is a separate evidence-dependent metric.

| Actual stored Adobe pair | Category match | Supported functional overlap | Substitutability |
| --- | ---: | ---: | --- |
| Adobe Acrobat ↔ Foxit PDF Editor | 100/100 | 45/100 | Unknown |
| Adobe Illustrator ↔ CorelDRAW | 100/100 | 45/100 | Unknown |
| Adobe Customer Journey Analytics ↔ Google Analytics | 100/100 | 50/100 | Unknown |

These are the pipeline values from the current evidence, not externally validated equivalence scores. A perfect comparison of the observed 45% of a rubric cannot earn 100/100 supported functionality. A matching category does not prove buyer, market or replacement compatibility.

## Sourced development fixture

| Company | Before results | Current results | Before recall@25 | Current recall@25 | Before pooled nDCG@25 | Current pooled nDCG@25 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Adobe | 10 | 10 | 83.3% | 83.3% | 0.749 | 0.749 |
| MongoDB | 4 | 6 | 66.7% | 66.7% | 0.775 | 0.775 |
| Salesforce | 1 | 1 | 20.0% | 20.0% | 0.339 | 0.339 |
| Microsoft | 8 | 9 | 33.3% | 66.7% | 0.282 | 0.650 |
| Tata Consultancy Services | 17 | 24 | 87.5% | 87.5% | 0.891 | 0.891 |

This change fixes a structural admission/scoring defect; the table is not a universal precision claim. Reference labels are sparse and mostly judge product overlap rather than overall company directness. Several true competitors still lack sufficient capability, buyer, geography or replacement evidence. Additional adjacent names do not count as newly verified direct matches. Improved reference capture or ordering must not be attributed solely to the gate: policy changes also requalify cached leads and source observations.

## Returned-pair audit

The rebuilt 100-company export contains 373 returned product pairs. Checks found **zero** unpermitted category pairs, failed gates exposed as matches, functional-overlap scores exceeding evidence coverage, supported product scores exceeding their assessed weight, or mismatched source product IDs. This is a structural consistency audit, not verification that every cited fact or competitor judgment is correct.

The legacy API `matches` field is filtered to supported returned product pairs, so older bucket/sieve payloads cannot re-expose blocked relationships through another field. Cache fingerprints include taxonomy, domain features and gate code; old prepared results cannot satisfy the current policy.

## Coverage

All 100 selected inputs were refreshed: 19 have ranked results, 0 have 25 results, with 18 product-verified slots and 313 adjacent/provisional slots. The other 1400 inputs were checked through bucket-only reuse; 9 had results. There were 0 unresolved batch failures. No live provider calls were made.

## Validation and reproduction

- 64 tests pass, including category isolation, explicit cross-category exception contracts, product-scoped provenance, exact verifier product lookup, sparse-evidence scores, rejection persistence and source ownership.
- Python lint/format and JavaScript syntax checks pass.
- Unknown taxonomy categories and absent core evidence fail closed. New sectors require grounded taxonomy/feature additions; the system does not invent a generic directness score.
- Weights, critical-feature thresholds and substitution proxies remain engineering assumptions requiring independently reviewed pairs.

```bash
make test
make precompute MODE=--offline
PYTHONPATH=../../Data-Spine SPINE_HOME=../../Data-Spine ../../Data-Spine/.venv/bin/python -m direct_search benchmark --offline --before data/interim/category-gate-v3/reports.json
make web MODE=--offline PORT=8000
```

The full benchmark reports are in `data/dataset/evaluation.json`; the unified coverage export is `data/dataset/coverage.json`. The reviewed reference CSV is evaluation input only and does not generate candidates or assign scores.
