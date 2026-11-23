# Competition Graph V1

Local reference implementation of the Competition Graph architecture. It reads the company catalog and candidate observations in separate JSONL files, then publishes direct competitors, talent peers, and HireTap-ready hiring context. The supplied active release uses real company profiles with **fictional hiring histories**.

## Run it

Python 3.10 or newer. Run from this directory. The bundled release is ready to query.

~~~sh
python3 -m hiretap_cg lookup 'LeadIT Digital Marketing'
python3 -m hiretap_cg context 33582593 --role 'mechanical engineering' --market Mumbai
python3 -m hiretap_cg serve --port 8780
~~~

Open [the company lookup](http://127.0.0.1:8780/) after the server starts. The server binds to loopback. `GET /v1/competitors?company=...` accepts a company name or ID and optional role, market, and limit. `GET /v1/hiring-context?company=...` takes a canonical ID and optional role, market, and seniority. `GET /healthz` exposes the pinned release metadata. The API returns insufficient evidence explicitly when appropriate. It is a local interface for contract testing.

Build and activate a new release under a new version:

~~~sh
python3 -m hiretap_cg build \
  --companies data/companies/companies_IN_sample_1000.jsonl \
  --candidates data/candidates/candidates_IN_synthetic_2250.jsonl \
  --as-of 2026-11-21 --version synthetic-next --kind synthetic
python3 -m hiretap_cg activate synthetic-next
python3 -m hiretap_cg registry > employer-registry.jsonl
python3 -m hiretap_cg activate synthetic-v1
~~~

The last command rolls back to the bundled release. Activation verifies checksums before replacing the active pointer. Lookups pin one release for the duration of each request. Each built release has a manifest with cutoff, source, input checksums, registry/taxonomy/policy versions, quality counts and artifact sizes. Exports contain company IDs, never a list of candidates or private histories.

## Pipeline and decisions

| Module | Role |
| --- | --- |
| `catalog.py`, `profiles.py`, `ranking.py` | Reuse the existing business engine. Build normalized company aliases, weighted sparse TF-IDF, and bounded inverted postings. Qualify direct matches with offerings, text, industry and market evidence. |
| `histories.py` | Validate candidate observations and pick the latest available at the cutoff in SQLite staging. Resolve employer IDs, aliases and names. Derive dated movements, separate internal moves and unknown fields, normalize role, market, title and seniority. |
| `releases.py` | Aggregate distinct people by populated company, role, market and band slices. Build a market baseline, materialize peer lists and supported bundles, then publish read-only SQLite artifacts with a versioned manifest. |
| `flows.py` | Rank coarse peers using decayed hiring counts, source IDF, sparse cosine and repeated shared-source support. Compile fine-scope own, competitor and talent-peer evidence with source lift and reliability. |
| `replay.py` | Evaluate one archived candidate window across baseline, market prevalence, own history and peer variants. Apply a bounded adjustment while preserving original eligibility and priority groups. |
| `api.py` | Expose company lookup, scoped context, and release health. |

Peers use role family and market or broader supported scopes. Bundles can distinguish seniority. Back-off first drops seniority, then widens geography while preserving the requested role. Each family records its used scope. A scoped peer can contribute only when its hiring evidence supports the resolved scope. Own, direct-competitor and flow-peer contributions stay separate in the payload. The target company is excluded from its peers' employer-source distributions. Market lift is smoothed and clipped. Defaults such as minimum support of three, a half-life of 180 days, and an eight-observation prior are configurable in source and require real evaluation before deployment.

Business retrieval uses the inherited caps up to 48 keys and 160 scored candidates per list. Flow retrieval uses up to 24 source keys, 128 postings per key, and 160 scored candidates, with up to 20 results. Materialization defaults to scopes seen in the hires. Pass `--active-scopes` with JSONL rows containing `company_id`, `role`, `market`, and `seniority` to bound bundle creation to a pilot scope set.

## Real data handoff

Map the authorized Ziplabs candidate export to the candidate-input-v1 contract described in `data/candidates/candidates_schema.md`. Use `--kind profile_reported_start` with the corresponding normalized input source. The builder rejects mixed synthetic and reported candidate observations and rejects tenant-private inputs on the shared path. Candidate employment date fields require exact ISO dates in this adapter. Month-only dates require a normalization policy before import. The raw vendor mapping, fuzzy/parent resolution, and private ATS overlays are separate production tasks.

Optional `skills` and `skills_observed_on` on the previous job can provide bounded skill-pair evidence if available by the start of the new job. Profile-wide skills stay out of at-hire evidence. The supplied synthetic file exercises employer and title signals. The reference reranker uses those two families. For a production Search integration, add canonical employer IDs to the candidate index, pass a scoped versioned bundle, and apply the adjustment after the incumbent score. A late or unavailable bundle yields the original order. The caller must handle workspace authorization and pagination-window pinning. No live HireTap deployment or OpenSearch migration is included.

## Verification

~~~sh
python3 -B -m unittest discover -s tests -v
python3 -m hiretap_cg audit --exact-anchors 1000 --exact-flow \
  --baseline ../Demo-Standalone/data/competition_graph.sqlite3
python3 -m hiretap_cg replay --windows /path/to/archived-searches.jsonl
~~~

Each replay record includes `company_id`, `searched_on`, `positive_ids`, requested scope, and `candidates` in baseline order. Candidate entries use `candidate_id`, `base_score` on 0–100, optional `eligible`, `sort_group`, `current_company_id`, and `title`. Replay rejects a release built after a search. It reports Hit@15, NDCG@15, largest-employer share, and positives outside the original window. Rolling cutoffs, recruiter judgments, and live load tests require the actual historical search and outcome datasets.

See **[measured results](reports/validation.md)**. Exact shortlist agreement measures retrieval against the same scorer. Synthetic movement coverage and replay test mechanics, while business precision and recruiter lift require independent evidence.

## Local expansion demo

Open [the browser demo](http://127.0.0.1:8780/) after serving. Enter a hiring company, role and market. For a covered scope, try company ID **33582593**, **mechanical engineering**, **Mumbai**, and **CAD** as a required skill. An explicit hiring-company override replaces the company selection for the request. The four views show competitors, hiring context, candidate ranking and diagnostics.

The candidate demo is limited to synthetic releases. It loads the matching fixture by checksum. Pass **--demo-candidates** to the serve command when using a different fixture path. The context and competitor endpoints also work when candidate simulation is unavailable. Ranking uses keyword/TF-IDF retrieval with the documented Contextual Match formula and compares the same eligible window with context enabled or disabled.

Build a separate scenario set with **python3 tools/scenarios.py /tmp/cg-planted** or use **--null** for the shuffled-source, balanced-label control. Build a snapshot with that folder's company and candidate JSONL files and the cutoff **2026-11-20**, then run **replay** with that folder's windows JSONL. Generated scenario inputs stay separate from the bundled company and candidate files.

See [expansion verification](reports/expansion.md) for the requirement tests, replay measures and local HTTP checks. The bundled active release is synthetic-v2. Synthetic-v1 remains available for rollback.
