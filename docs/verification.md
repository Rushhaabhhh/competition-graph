# Verification

The verifier (`compete/search/verify.py`) decides **membership**: whether a nominated
candidate is a real substitute for the target. It never ranks. Every candidate on the
shortlist (top 120 of the fused pool) gets exactly one outcome.

| Outcome | Meaning | Shown |
| --- | --- | --- |
| `drop` | Not a separate company: self, same group, same domain, same name, affiliated | No |
| `rejected` | Affirmative evidence that it is not a substitute | In "considered and excluded" |
| `verified` | Evidence on both sides, and at least two independent signal families agree | Yes |
| `probable` | One strong signal, nothing against it | Yes |
| `unverified` | Not enough evidence | Only when independently named or contesting a line |

Tiers are confidence labels used for ranking inputs and diagnostics. The web app does not
display them.

## 1. Gate order

```
identity → role → complement filter → market → content and line coverage
         → (online) evidence-only judge → decision
```

### 1.1 Identity (`identity_gate`)

The candidate is **dropped** if its id is the target's, or it shares the target's
`group_id`, registered domain, `name_key` or an `affiliated` name.

### 1.2 Business role (`role_gate`)

Roles come from [labels §1.1](labels-and-features.md#11-business-role). Compatibility is set in
`config.roles.compatible`:

| Target role                      | Compatible candidate roles              |
| -------------------------------- | --------------------------------------- |
| vendor                           | vendor, marketplace, services (partial) |
| services                         | services, vendor (partial)              |
| marketplace                      | marketplace, vendor (partial)           |
| job_board                        | job_board, staffing                     |
| publisher                        | publisher, review_directory             |
| education, investor, association | the same role                           |

How the gate resolves:

- **Incompatible + both confident** (`role_score ≥ 2.0`) : rejected as `role_mismatch`, with
  both role quotes. This is the design-job-board case.
- **Role from third-party text only:** never rejects (treated as unknown).
- **Semantic override:** an incompatible but *weakly* evidenced role (`role_score < 4.0`)
  is overridden when the candidate's offerings semantically cover a target line (embedding
  similarity ≥ 0.45). A community-built image editor is still an image editor. Strongly
  evidenced roles always hold.
- **Partial pair** (vendor and services): never `verified`. It is held back as unverified
  `adjacent_business_role` unless independently named or the judge says it is a substitute.

### 1.3 Complement filter (`complement_offerings`)

An offering whose **own** (tier 1–2) text names the target's brand without substitution
wording is a complement: something the candidate hosts, resells, integrates or builds on
the target ("NVIDIA GPU Server Hosting").

```
brand tokens = words of the target name with ≥ 3 letters, excluding generic ones (group, systems, cloud, …)
complement   = text mentions a brand token AND no substitution cue
substitution cues: alternative, compatible, replace, drop-in, instead of, vs, versus, migrate,
                   switch from, compared to, competitor(s), rival(s), clone, X-like, than,
                   unlike, outperform, challenge, beat
```

Complement offerings are removed from line matching. The profile vector is set aside only
when **every** offering is a complement. If nothing else matches, the candidate is rejected
as `builds_on_target`. Third-party text never marks a complement.

### 1.4 Market (`market_gate`)

The market gate applies only when the target or the candidate is `local`.

- Markets disjoint: rejected as `market_mismatch`.
- Either side has no markets on record: unknown (no effect).

## 2. Delivery mode

From [labels §1.6](labels-and-features.md#16-delivery-mode-per-offering-computed-at-verification-time):
for each target line, candidate offerings whose mode conflicts with the line's mode
(physical vs hosted) are excluded before coverage is computed. The profile vector is also
excluded when all of the candidate's known modes conflict.

## 3. Evidence presence

A candidate **has evidence** when it has a non-empty vector and either offerings or own
profile text (description, about, slogan, specialties). A nominator's note (`lead_note`) is
never evidence. Without evidence:

- named by ≥2 independent sources: `probable`, reason `insufficient_evidence`,
- otherwise: `unverified`.

## 4. Content and product-line coverage

For each target product line *L* (see [scoring §1](scoring-and-ranking.md#1-product-lines)), over the
allowed candidate offerings *o*:

```
lexical(L)  = max( max_o support(L, o),  0.8 × support(L, candidate profile vector) )
words(L)    = distinct words shared with the best match
covered     = lexical ≥ pair_match (0.12)  AND  words ≥ 2

with embeddings:
dense(L)    = max_o cos(embed(L), embed(o))
covered     = covered OR dense ≥ dense_cover (0.45)
veto        : a lexical-only match with dense < 0.35 and lexical < 0.35 is NOT covered
              (e.g. "cloud, automation" in CRM text vs browser-testing text)
line score  = max(lexical, 0.6 × max(0, dense − 0.25))
```

The candidate-level content values are:

```
content         = max(company support, best offering-pair support, best line score)
lines_covered   = number of covered lines
effective_lines = Σ over covered lines, in descending score order, of (1 − max similarity to lines already counted)
coverage        = effective_lines / effective_lines(all target lines)
reverse         = share of the candidate's offerings that match some target offering
```

Line similarity for `effective_lines` is calibrated to 0–1:
`clip((cos_dense − 0.15) / 0.35)` with embeddings, or `clip(cos_terms / 0.3)` without.

**Content signal.** When the target has product lines, `moderate` means at least one line is
covered, and `strong` means a covered line scores ≥ `content_direct = 0.22`. Company-wide
vocabulary alone is never a content signal. Without lines: ≥2 shared words (or dense ≥ 0.45)
and content ≥ 0.12 (`moderate`) or ≥ 0.22 (`strong`).

**Offering mismatch.** If both sides are quality A, content < 0.02, company cosine < 0.03,
there is no nomination and the judge did not say substitute: rejected as `offering_mismatch`.

## 5. Evidence-only judge (online)

The judge runs for the top 25 shortlisted candidates that have evidence.

- **Line-specific input.** The target side shows only the offerings of the line the
  candidate contests most, not the company-wide description. The candidate side shows its
  offerings, matching ones first.
- **Name-blind.** Both company names are replaced by `[COMPANY]`.
- **Adversarial prompt.** The model lists the strongest reasons the two are *not*
  substitutes, then decides: `substitute | partial_overlap | not_substitute |
  insufficient_evidence`, with verbatim quotes from each side.
- **Validation.** A verdict other than `insufficient_evidence` is kept only if at least one
  quote from each side appears verbatim in that side's evidence. Otherwise it becomes
  `insufficient_evidence`.
- **Batching and caching.** 5 pairs per call, calls in parallel, results cached per pair
  (`cache:judge_pair`). A failed batch yields `judge_unavailable` for its pairs, never an
  accept or a reject.
- **Effect.** `not_substitute` rejects (`judge_cited_mismatch`) only when content is not
  strong **and** the candidate contests at most one line. One judged line cannot refute a
  multi-line rival.

## 6. Decision

```
nominations = distinct external nominators: similar list, comparison pages (one per publisher domain),
              LLM proposal, web pages.   Earlier results ("learned") never count.
families    = {content if moderate} ∪ {nomination if any} ∪ {judge if substitute}

verified    if |families| ≥ 2  AND  (content or judge) ∈ families  AND  (strong or judge = substitute)
               AND role ≠ partial
probable    elif any family, or judge = partial_overlap
unverified  otherwise ("weak_offering_overlap")

verified → probable if the candidate has no first-party evidence ("third_party_evidence_only")
```

## 7. Reason codes

| Code | Meaning |
| --- | --- |
| `self`, `same_group`, `same_domain`, `same_name`, `affiliated` | Dropped: same company |
| `role_mismatch` | Different kind of business (both roles confidently evidenced) |
| `builds_on_target` | Sells offerings built on the target's product |
| `market_mismatch` | Local markets do not overlap |
| `judge_cited_mismatch` | The judge cited evidence of a different product (single-line match) |
| `offering_mismatch` | Rich evidence on both sides with no overlap |
| `insufficient_evidence` | No usable evidence for the candidate yet |
| `adjacent_business_role` | Vendor and services pair, not independently confirmed |
| `signals_agree:<families>` | Why a candidate is verified |
| `single_signal:<family>` | Why a candidate is probable |
| `third_party_evidence_only` | Verified downgraded to probable |
| `judge_<kind>` | The judge was unavailable (outage, rate limit, budget) |
| `weak_offering_overlap` | Unverified |
