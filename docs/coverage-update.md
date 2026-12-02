# Coverage update

## Unverified lead completion

The two-pass offline rebuild completed all 100 priority searches. The first section of each result uses the existing product verifier and ranking. The second fills available slots with leads ordered by product, workflow or profile overlap and scoped public research. A lead keeps its source when one is available. Known rejections and duplicate entities are excluded from the displayed list.

| Priority cohort measure | Before | After |
| --- | ---: | ---: |
| Companies with at least one displayed result | 52 | 100 |
| Companies with at least three displayed results | 46 | 100 |
| Companies with at least 10 displayed results | 41 | 84 |
| Companies with 25 displayed results | 37 | 48 |
| Companies with 25 evidence-ranked product matches | 37 | 37 |
| Displayed slots | 1,003 | 1,816 |
| Slots with verified direct product matches | 58 | 58 |

The final export contains 1,003 evidence-ranked results and 813 unverified leads. Forty-eight companies rely entirely on unverified leads. Independent review is needed to measure their precision. Indexed research contributed displayed leads to 27 priority searches. See [priority coverage](../data/dataset/coverage.json) and the [per-company export](../data/dataset/companies.json).

Aon returned Marsh McLennan, Willis Towers Watson, Arthur J. Gallagher and Lockton from its filing. MongoDB returned 12 product matches followed by 13 unverified leads and matched 18 of the 22 supplied reference groups, up from 11. The offline audit checked ordering, duplicates, category gates and rejected IDs across all 100 priority reports and the five benchmark searches. The live provider probes returned HTTP 402 for Firecrawl and HTTP 503 for Gemini. [Aon annual filing](https://www.sec.gov/Archives/edgar/data/315293/000162828026008116/aon-20251231.htm) · [Five-company benchmark](../data/dataset/evaluation.json)

The all-directory audit ran the normal search for each of the 1,500 inputs. It found results for 346 of the 500 directory companies and 468 of the 1,000 supplemental inputs. Of those cohorts, 102 and 112 respectively reached 25 displayed results. The supplemental inputs' results were all unverified leads. The narrower priority-bucket-only test remained at 21 of 1,400 companies with results, including 13 with 25. [Full-directory coverage](../data/dataset/directory-coverage.json)

## Product evidence and portfolio ranking rebuild

The offline rebuild processed all 100 priority inputs with the same selection and bucket-reuse procedure. It completed without batch failures or provider calls.

| Measure | Prior build | Updated build |
| --- | ---: | ---: |
| Priority companies with any ranked results | 51 | 52 |
| Priority companies with 25 ranked results | 36 | 37 |
| Priority ranked slots | 994 | 1,003 |
| Priority ranked slots with a direct product match | 261 | 58 |
| Other inputs with any results from priority buckets | 20 | 21 |
| Other inputs with 25 results from priority buckets | 13 | 13 |

A shared task earns partial substitution credit. The direct-product classification now also requires enough overlap across observed core capabilities. The drop in direct markings records that stricter rule. It does not measure a change in independently reviewed precision. Forty-four priority inputs have no documented offerings. The structural audit checked 1,003 ranked rows and 1,211 product pairs for duplicate candidates, rank order, category-gate compliance and source product IDs. See the [cohort export](../data/dataset/coverage.json) and the [submitted-list benchmark](history/evaluation-runs.md#submitted-competitor-lists).

## Portfolio-weighted rebuild

All 100 priority inputs were rebuilt offline. Full lists stayed at 36, and the 994 ranked positions included 261 with a source-backed direct product match, up from 42 under the prior product rule. Unknown buyer information now reduces measured coverage and can coexist with a direct match supported by the other product evidence. Those counts describe the verifier's outputs. The independent precision measurements are pending reviewer judgments.

The structural audit checked all 994 ranked rows, including portfolio overlap and stable rank order. The other 1,400 inputs retained 20 with results from priority buckets, including 13 full lists. See [coverage.json](../data/dataset/coverage.json) and [evaluation](evaluation.md).

## Scoped ranking rebuild

The corrected policy rebuilt all 100 priority companies and checked reuse for the other 1,400 inputs offline. The rebuild completed without provider calls or batch failures.

| Measure | Prior build | Corrected build |
| --- | ---: | ---: |
| Priority companies with 25 ranked results | 39 | 36 |
| Priority companies with any ranked results | 52 | 51 |
| Priority ranked results | 1,040 | 994 |
| Priority slots with a direct product match | 18 | 42 |
| Other inputs with any bucket-reuse results | 21 | 20 |
| Other inputs with 25 bucket-reuse results | 14 | 13 |

The structural audit covered all 994 ranked rows and 1,163 product pairs. It checked competitive-strength order, tied ranks, sourced product identities, positive overlap when a portfolio reference is present, and category-gate compliance. All 75 tests passed. Fresh browser API requests for Adobe, Microsoft, MongoDB and Tata Consultancy Services used the same policy as the benchmark. Adobe also returned a prepared result under that policy.

See [coverage.json](../data/dataset/coverage.json) for the complete cohort results and [evaluation](evaluation.md) for the four-company regression checks.

## Priority rebuild with cached reserve and category reranking

The offline rebuild processed the same 100 priority companies in two passes. It also tested bucket reuse for all 1,400 other inputs with the priority cohort as the source of reusable leads.

| Measure | Before | After |
| --- | ---: | ---: |
| Priority companies with 25 ranked results | 30/100 | 39/100 |
| Priority companies with any ranked results | 48/100 | 52/100 |
| Priority companies with 25 direct-product verified results | 0/100 | 0/100 |
| Priority ranked slots | 882/2,500 | 1,040/2,500 |
| Priority slots with direct-product verification | 18 | 18 |
| Other inputs with any bucket-reuse results | 20/1,400 | 21/1,400 |
| Other inputs with at least 10 bucket-reuse results | 13/1,400 | 15/1,400 |
| Other inputs with 25 bucket-reuse results | 13/1,400 | 14/1,400 |
| Ranked slots from bucket reuse across the other inputs | 342 | 417 |

Adobe, Darwinbox, Elastic, Freshworks, LeadSquared, MongoDB, Salesforce, ServiceNow and Workday gained full lists. No previously full list became short. Atlassian went from 0 to 12. Among the other inputs, Couchbase went from 9 to 25, Redis went from 0 to 24, and Boston Consulting Group went from 1 to 8 through the reuse-only path. The 61 short priority lists include 43 inputs without documented offerings and 18 with documented offerings and fewer than 25 participants admitted by the comparison rules.

The rebuild added or refreshed cited product evidence across HR, CRM, vector search, IT service management, PDF editing, video editing and behavioral analytics. The new IT service management category routes incident resolution and service-request evidence separately from CRM and agile issue tracking. ManageEngine counts under Zoho ownership. [ServiceNow ITSM](https://www.servicenow.com/docs/r/it-service-management/r_ITServiceManagement.html) · [Jira Service Management](https://www.atlassian.com/collections/service/guides/it-service-management) · [Zoho ownership citation](https://www.zoho.com/wallet/terms-and-conditions.html) · [Qdrant documentation](https://qdrant.tech/documentation/) · [Avid Media Composer](https://www.avid.com/media-composer)

SQLite retains 359 additional ranked reserve slots through position 50 and 254 distinct reusable candidates across 76 buckets. Related searches try sourced market-within-category entries first, then normalized category, workflow, offering and industry entries. The original target and provenance travel with each lead. Each search runs its own verifier and reranker. New searches add reusable evidence when a candidate passes on an independent discovery route. That prevents a sequence of borrowed matches from creating its own evidence.

The adjacent reranker applies a small repetition penalty after verification. The five-company development fixture improved macro recall@25 from 75.3% to 86.7%. Pooled nDCG@25 declined from 0.704 to 0.694 relative to the original baseline, chiefly because Adobe's reference matches moved down the list as more candidates were admitted. On the same expanded inventory, the reranker moved pooled nDCG from 0.652 to 0.694 and restored Oracle to Microsoft’s top 25. The fixture found zero returns of its explicitly rejected references. The judgments cover only a subset of each list and were used during development. See [evaluation.json](../data/dataset/evaluation.json).

All 70 tests passed. The structural audit checked 1,040 published rows, 359 reserve rows and 1,609 product pairs for product binding, category-gate admission, duplicate identities and supported functionality. Seven prepared lists returned 25 through the local HTTP success path without provider calls. The batch completed without provider calls or batch failures. The most recent earlier live checks reported Gemini HTTP 429 and Firecrawl HTTP 402. The 39 full lists can include evidence-backed adjacent or specialist relationships. Independent review of their precision remains open.

See [coverage.json](../data/dataset/coverage.json) for all 39 completed list names, [companies.json](../data/dataset/companies.json) for ranked results and provenance, and [similar-companies.json](../data/dataset/similar-companies.json) for the reuse-only measurements.

## Earlier priority-company rebuild

The two-pass offline rebuild inspected the original cohort of 100 priority companies and tested bucket reuse for the other 1,400 inputs. Both passes completed without batch failures.

| Measure | Previous published run | Current run |
| --- | ---: | ---: |
| Priority companies with 25 ranked results | 0/100 | 30/100 |
| Priority companies with any ranked results | 19/100 | 48/100 |
| Priority companies with 25 results carrying direct-product verification | 0/100 | 0/100 |
| Priority result slots | 332/2,500 | 882/2,500 |
| Priority slots carrying direct-product verification | 18 | 18 |
| Other inputs with any bucket-derived ranked results | 9/1,400 | 20/1,400 |
| Other inputs with 25 bucket-derived ranked results | 0/1,400 | 13/1,400 |

The priority export has 864 adjacent or provisional slots. Of the 70 companies with short lists, 43 have no documented offerings in their scored profiles and 27 have offerings but fewer than 25 candidates passing the comparison rules. The export includes the exact 30 names with full lists, plus all per-company results and product evidence. See [coverage.json](../data/dataset/coverage.json) and [companies.json](../data/dataset/companies.json).

The rebuild imports a snapshot of cited Comp-Finder offerings, validates publisher ownership, and adds a category retrieval channel for those products. Per-category feature rules read the product text and the existing gate still requires shared core capabilities. Regional products also require sourced shared markets. The catalog carries 474 offering citations across 401 company and publisher records. It includes reviewed domain migration citations for [HDFC Bank](https://www.hdfc.bank.in/useful-links/website-usage-terms) and [Axis Bank](https://application.axis.bank.in/Webforms/Axis-Support/Blogs/identify_genuine.aspx).

The result audit checked 882 ranked rows for duplicate names, sequential ranks, self matches and category-gate failures. This was a structural audit. The results have not been independently graded for precision. Search-grounded Gemini returned HTTP 429 with `RESOURCE_EXHAUSTED` on both attempts, and the earlier Firecrawl check received HTTP 402.

## Earlier runs

The category bucket now stores source-backed candidates by normalized target product category when the original product pair passed the category gate. Searches for a related company can retrieve leads across differing workflow labels. Candidate identity, family exclusion, target-specific offering evidence and the category gate run again; scores and verdicts are not inherited. Borrowed matches do not recursively propagate.

The offline rebuild processed 100 priority inputs and tested bucket retrieval for the other 1,400. Compared with the immediately preceding published run:

| Measure | Before | After |
| --- | ---: | ---: |
| Priority inputs with at least one ranked result | 19/100 | 19/100 |
| Priority inputs with 25 ranked results | 0/100 | 0/100 |
| Priority inputs with 25 verified results | 0/100 | 0/100 |
| Priority result slots with direct-product verification | 18 | 18 |
| Priority adjacent/provisional slots | 313 | 314 |
| Other inputs with bucket-derived ranked results | 9/1,400 | 9/1,400 |

A direct-product verification is not a guarantee of company-wide direct competition. The additional provisional slot does not establish a precision improvement. Offline bucket testing is not full live discovery. No independent expert-reviewed precision measurement has been completed for this change.

A bounded live Salesforce discovery attempted one web call and eight page captures. The web provider returned HTTP 402 and page capture also reported ValueError. Salesforce returned one ranked result, with zero direct-product verified. The configured environment detected a web provider but no enabled LLM provider. The HTTP status does not establish the specific billing or quota cause; inspect the provider account and configuration.

The goal of 25 accurate competitors for each priority company remains unmet. Expanding source-backed product evidence, resolving identities and collecting compatible buyer and market information are required before additional names can pass the verifier. A fixed result count and perfect precision cannot be established from the existing data.

Reproduce offline with `make precompute MODE=--offline`; see `data/dataset/coverage.json` for the machine-readable output and `make test` for regression checks.

A subsequent configuration audit found that the local `.env` hid the sibling Data-Spine Gemini key. The application now combines nonempty local settings with shared defaults. A bounded live Salesforce search made one Gemini call; it returned one ranked result, zero direct-product verified, and page errors HTTP 403, timeout and ValueError. This does not establish that all 100 inputs can be completed with the current sources.
