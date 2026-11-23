# Competition graph terminal demo

Run `python3 demo-standalone.py`. Rebuild with `python3 demo-standalone.py build --as-of 2026-11-18`. Lookup scoped candidates with:

```sh
python3 demo-standalone.py lookup "ShakShuka Media" --role marketing --location Mumbai --explain
```

Role and location filtering uses all stored qualified talent edges before the 20-result display limit. It is still a filter on the scopes already detected in the source, with no new search of outside companies. Observed and inferred evidence are labeled separately. Outputs include evidence coverage and an explicitly heuristic, uncalibrated confidence value.

Enrichment identifies a limited vocabulary of offerings, business models and customer segments from text, plus a small set of explicit markets served. Source field and matching phrase are retained. Company office locations are not treated as sales or recruiting markets. Empty fields mean unknown. Source information is derived from the existing catalog, not independently verified.

Optional semantic scoring requires installing sentence-transformers and having model weights cached locally. Use `build --embedding-model intfloat/multilingual-e5-small`. The input uses the E5 query prefix, normalized vectors and an equal combination of semantic similarity and existing TF-IDF similarity in business scoring. It reranks candidates already found by lexical rules, so it does not improve candidate retrieval recall. Default build requires no dependency. The optional model was not run in this environment because the package and weights are unavailable.

The `evaluate` command accepts CSV columns source_company_id,candidate_company_id,relation,relevance where relevance is 0, 1 or 2. For example:

```sh
python3 demo-standalone.py evaluate --labels /path/to/reviewed_pairs.csv
```

Judged precision and judgment coverage are reported separately. Recall and NDCG on a small incomplete set of judged pairs are illustrative. Calibration bins produce an empirical rate only after at least 10 judged results in each bin. They describe the reviewed evaluation sample and require a separate held-out sample for validation. They do not replace the displayed confidence heuristic or train a calibration model.

The supplied data and schema are unchanged. Update `--as-of` to set the 365-day hiring window. Accepted job observations can be passed with `build --hiring PATH` using JSONL fields company_id, role_family, labor_market, date, and source_id.

## Browser interface

Run `python3 web_ui.py` from this directory and open `http://127.0.0.1:8765/`.
Search by company name to see both lists, their relevance, coverage, and reasons. The server reads the
existing SQLite snapshot in `data/`. If it is missing, run `python3 demo-standalone.py build`.
Use `--port` to select another local port or `--db` to use a different snapshot.

## Project layout

- `demo-standalone.py` and `web_ui.py` provide the terminal and browser entry points.
- `graph/` contains scoring, evaluation and optional embedding logic.
- `data/` contains the supplied company sample and generated SQLite snapshot.
- `web/` contains browser assets.
- `docs/` contains the company schema and research notes.
- `integrations/` contains the Coresignal script.
