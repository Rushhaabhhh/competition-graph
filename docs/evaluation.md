# Evaluation guide

Use coverage to measure how often the pipeline returns results. Use reference or independently judged pairs to measure how well it retrieves and orders relevant companies. Record the policy fingerprint, evidence snapshot and provider mode with any comparison.

## Which command to run

| Command | Input | Measures |
| --- | --- | --- |
| `make coverage` | All selectable inputs and the regular offline search path | Result counts by cohort, product-match coverage and fallback slots |
| `make precompute MODE=--offline` | Current priority 100 and remaining inputs for the reuse-only test | Priority coverage, evidence-ranked slots, and how often other inputs get results from the priority buckets |
| `make eval` | Data-Spine's sourced business-pair fixture | Recall of verified product matches and known exclusions in the relevant workflow |
| `make benchmark MODE="--offline --fresh"` | [`relevance.csv`](../benchmarks/relevance.csv) and [`supplied-peers.json`](../benchmarks/supplied-peers.json) | Candidate-pool recall, reference recall and ranking quality on five development targets |
| `make review-benchmark` | Independently graded company and product worksheets | Recall, precision, nDCG, classification accuracy and leakage on reviewed examples |

The five targets in the development benchmark are Adobe, MongoDB, Salesforce, Microsoft and Tata Consultancy Services. The benchmark counts synonyms and cited corporate aliases together. Submitted reference groups may include architectural alternatives, so their capture rate measures agreement with the supplied list. Coverage and the development fixture provide no independent precision estimate.

## Compare two development runs

Save the earlier mapping of company name to search report from the `reports` object of `data/dataset/evaluation.json`. Pass that mapping to the next benchmark.

```bash
make benchmark MODE="--offline --fresh --before /path/to/baseline-reports.json"
```

Read `data/dataset/evaluation.json` to distinguish three kinds of misses. A name absent from the candidate pool points to discovery. A known name present in the pool but missing from the output points to verification, shortlist selection or ranking. A relevant result near the bottom points to ordering within the displayed evidence scope. Check whether a returned name is an evidence-ranked product match or a fallback lead before making comparisons.

- **Recall@K** is the share of known positives returned among the first K results.
- **Pooled nDCG@25** rewards earlier placement of positively graded results. Its reference set comes from the judged pool.
- **Judged precision@10** uses the judged examples among the first ten. The judged fraction reports how much of that slice has a grade.
- **Known negatives returned** counts explicitly excluded references appearing in results.

## Run an independent review

1. Prepare the priority reports, then generate blind worksheets. Choose a new output directory to preserve earlier judgments.

   ```bash
   make precompute MODE=--offline
   make review-pool MODE="--review-dir data/dataset/review-next"
   ```

2. Give the company and product worksheets to a reviewer who has no access to the output ordering. The sampling excludes the five development targets and includes unrelated product controls. Ask the reviewer to add missed relevant companies to the company worksheet when measuring recall.
3. Preserve stable identifiers. Use grade `2` for direct, `1` for adjacent and `0` for unrelated. For product rows, set `relationship` to `direct`, `adjacent`, or `not_competitor` to match the grade. Record the reviewer identifier and leave uncertain rows blank.
4. Run `make review-benchmark MODE="--review-dir data/dataset/review-next"`. The report covers candidate recall@50, precision@25, nDCG@25, judged product precision, relationship accuracy and negative-pair leakage. Complete target judgments are required for list precision and nDCG. Retain the source report used to create the sample.

## Published measurements

- [Coverage history](coverage-update.md) includes the priority and full-directory results from the latest run.
- [Historical evaluation runs](history/evaluation-runs.md) include previous product-category checks, development benchmarks and comparisons.
- The generated [benchmark export](../data/dataset/evaluation.json) contains per-target results and reference details. It is available after `make benchmark`.
