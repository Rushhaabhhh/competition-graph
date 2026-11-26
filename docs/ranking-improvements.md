# Comp-Finder Ranking Improvements

The current ranker provides a baseline for three proposed improvements. Dense
embeddings would help retrieve candidates whose products or hiring requirements
use different wording. A cross-encoder would help order a small set of eligible
matches. A human-reviewed gold dataset would show whether either change improves
the results people actually see. [Current architecture](architecture.md)

## 1. Gold dataset and evaluation

Build one set of judgments for direct business competitors and another for
talent peers. Sample across sectors and include easy matches, ambiguous matches,
and plausible candidates that a reviewer would reject. For each pair, store the
track, a relevance grade, a short reason, and the source evidence.

| Grade | Business | Talent |
| --- | --- | --- |
| 2 | A substitutable offering for comparable buyers in a relevant market | Strong overlap in hiring skills, roles, and relevant labor markets |
| 1 | A related offering with partial buyer or market overlap | Meaningful overlap for a narrower part of the workforce |
| 0 | Insufficient evidence of direct business competition | Insufficient evidence of meaningful hiring overlap |

Use deterministic rules and cross-encoder judgments to propose pairs for
review. Save reviewed judgments in `gold_pairs`. Hold out entire input companies
for evaluation so the same query company does not appear in both calibration
and evaluation. [Gold pair storage](../src/storage/db.py)

Report candidate recall before reranking and precision and nDCG at 25 after
reranking, separately for business and talent. Use the existing coverage audit
to track how often each variant supplies at least 25 eligible rows. Coverage
shows list size, while graded evaluation measures relevance and ordering.
[Coverage audit](../src/ranking/coverage.py)

## 2. Dense embeddings for candidate retrieval

Precompute local embeddings for specific business offerings and normalized
hiring summaries. Store the text hash and model version with each vector so
unchanged profiles can reuse their vectors. For a search, retrieve candidates
from three channels and merge them by company identity.

- Exact weighted offering or hiring-skill matches.
- BM25 for terms that appear directly in the profiles.
- Dense similarity for comparable offerings or roles described in different words.

For example, an embedding could retrieve a provider that says *dedicated business
internet* when the input says *enterprise leased line*. Its published offering,
buyer, and market evidence still determines eligibility for the business list.

## 3. Cross-encoder reranking

Apply the cross-encoder to a bounded shortlist after the deterministic
eligibility checks. For business, give it the matched offerings, buyers, markets,
and relevant evidence excerpts. For talent, give it the matched skills, role
mix, seniority, and comparable hiring evidence. Keep separate scores for each
track and retain the existing score breakdown as a baseline.
[Current deterministic scorer](../src/ranking/rank.py)

Compare the current ranker, dense retrieval with the current ranker, and dense
retrieval with cross-encoder reranking on the same held-out inputs. Use the
graded pairs to calibrate weights. Check relevance, completion, and latency
before enabling a new variant in the search path.
