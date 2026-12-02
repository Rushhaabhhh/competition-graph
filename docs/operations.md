# Operations guide

## Set up a workspace

1. Open the `direct-search` project directory. Its default `SPINE` setting resolves `../../Data-Spine` from here.
2. Confirm Data-Spine has `.venv/bin/python` and a published `data/current/spine.duckdb`. For a new workspace, run its `make setup` to install pinned dependencies and `make demo` with the documented input assets. See the [Data-Spine README](../../../Data-Spine/README.md).
3. Run `make build`. The command prints the upstream snapshot ID used for the serving database.
4. Start `make web MODE=--offline PORT=8000` and open [the local search page](http://127.0.0.1:8000).

If the upstream project is elsewhere, use `make build SPINE=/path/to/Data-Spine` and pass the same `SPINE` to later commands. `PYTHON=/path/to/python` can select an existing Python 3.12 environment containing the Data-Spine dependencies.

## Enable providers

Use [`.env.example`](../.env.example) as a template for a local `.env`. Environment variables and nonempty project settings override shared defaults from Data-Spine. Keep credentials local.

| Setting | Purpose |
| --- | --- |
| `GEMINI_API_KEY` or `GOOGLE_API_KEY` | Enables Google Gemini proposals and cited-pair review |
| `GEMINI_MODEL` | Overrides the shared Gemini model default |
| `FIRECRAWL_API_KEY` | Enables comparison-page search and web evidence discovery |
| `AI_GATEWAY_API_KEY` and `AI_GATEWAY_MODEL` | Enable the hosted proposal route when Gemini has no key |

`make web` and `make precompute` permit configured providers by default. Pass `MODE=--offline` to use local and cached evidence only. `make benchmark` defaults to offline and accepts `MODE=--online`. `make coverage` evaluates offline and prints cohort totals as JSON.

## Prepare and inspect a run

```bash
make precompute MODE=--offline
make benchmark MODE="--offline --fresh"
make coverage
```

1. Precompute selects the priority 100 using the existing directory-order and employee-count heuristic. It imports stored comparison projections and processes the cohort serially in two passes so early targets can benefit from later bucket entries.
2. Each search saves a checkpoint and a versioned prepared result. File exports are published individually with atomic replacements. Check `data/dataset/coverage.json` for `failures` and `recovered_failures` after the batch.
3. Inspect the reports using the [data reference](data.md). Use the [evaluation guide](evaluation.md) to compare changes and keep independent review worksheets attached to the run they describe.

The equivalent module entry point is `python -m direct_search` from the repository root, with the Data-Spine package on `PYTHONPATH` and `SPINE_HOME` set to the upstream directory. `make` sets both for you. Existing `python -m app.main ...` scripts can still invoke the same CLI.

## Local API

The server binds to `127.0.0.1`. The browser uses the same process for assets and API requests.

| Request | Returns |
| --- | --- |
| `GET /` | Search page and its local assets |
| `GET /api/companies` | Selectable company IDs and names sorted for the dropdown |
| `GET /api/search?id=directory%3A56` | Company profile, ranked results, fallback leads, diagnostics and provider errors |
| `GET /api/search?id=directory%3A56&fresh=1` | Recalculated result with prepared results and cached comparison scores bypassed |

Result `position` is the sequential number shown in the page. Evidence-ranked entries also retain statistical `rank`, which can tie. `evidence_ranked_count`, `fallback_count` and `verified_count` report different outcomes. See [ranking and fallback](architecture.md#6-strength-confidence-and-ranking) for their definitions.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| Missing `spine` or Python executable | Check the `SPINE` path, Data-Spine environment and published snapshot |
| An empty result or only unverified leads | Inspect the company's documented products and the available discovery sources. Rerun with `?fresh=1` after evidence changes. |
| Provider errors in the results | Check the configured provider and its account limits. The search can keep using cached and local evidence. |
| Stale process policy or output after a code change | Restart `make web`. The server computes its policy fingerprint at startup. |
| Port already in use | Set a different `PORT`, such as `make web MODE=--offline PORT=8010` |

## Check a change

Run `make test` for the Python suite or `make check` for tests, Ruff lint and formatting checks, and JavaScript syntax validation. `make check` expects `ruff` and `node` on `PATH`, or explicit `RUFF` and `NODE` overrides. Run `make benchmark MODE="--offline --fresh"` when a change can affect the pipeline, and keep coverage and independent quality measurements separate.
