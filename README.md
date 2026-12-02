# Direct competitor search

Select a company from the 1,500-company directory to see up to 25 business competitors and discovery leads. Product matches appear first with their scores, evidence coverage and citations. When there are open slots, the most relevant unverified leads appear in their own section.

## Run locally

The application uses Python 3.12 and the sibling [Data-Spine project](../../Data-Spine/README.md) for its virtual environment, source adapters and normalized company snapshot. Use an existing Data-Spine snapshot or run `make setup` and `make demo` in Data-Spine with its input files available.

From this directory, start the application with stored evidence.

```bash
make web MODE=--offline PORT=8000
```

Open [the search page](http://127.0.0.1:8000), select a company, and click **Search**. Omit `MODE=--offline` to enable configured providers. See the [operations guide](docs/operations.md) for setup, credentials, commands and troubleshooting.

## Repository layout

| Path | Responsibility |
| --- | --- |
| [`direct_search/`](direct_search/) | Search engine, retrieval, verification, product comparison, ranking and data access |
| [`direct_search/interfaces/`](direct_search/interfaces/) | Command-line dispatch and the local HTTP server |
| [`direct_search/operations/`](direct_search/operations/) | Batch preparation, coverage, benchmarks and independent review |
| [`web/`](web/) | Browser interface with static HTML, CSS and JavaScript |
| [`config/`](config/) | Search budgets, taxonomy, feature rules, score weights and coverage settings |
| [`catalog/`](catalog/) | Reviewed product evidence, ownership records and public discovery sources |
| [`benchmarks/`](benchmarks/) | Development judgments and reference lists used by evaluation |
| [`tests/`](tests/) | Unit and regression tests |
| [`docs/`](docs/) | Architecture, data reference, operations and evaluation |
| `data/` | Local database, generated reports, checkpoints and review artifacts |

## Common commands

| Command | Result |
| --- | --- |
| `make build` | Materialize the current Data-Spine snapshot into SQLite |
| `make precompute MODE=--offline` | Prepare the priority 100, refresh reusable buckets and publish coverage |
| `make coverage` | Check the normal offline search path for every selectable input |
| `make benchmark MODE="--offline --fresh"` | Recompute the five-target development benchmark from stored evidence |
| `make test` | Run Python tests |
| `make check` | Run tests, Ruff lint and format checks, and the JavaScript syntax check |

## Documentation

- [Architecture](docs/architecture.md) traces a search through each component and explains the gates, metrics, and ranking formulas.
- [Data reference](docs/data.md) maps input sources and evidence to SQLite tables, cache records, and exports.
- [Operations guide](docs/operations.md) explains configuration, provider modes, precomputation, the API, and troubleshooting.
- [Evaluation guide](docs/evaluation.md) explains what each benchmark measures and how to run an independent review.
- [Coverage history](docs/coverage-update.md) records published results and their evidence thresholds.
