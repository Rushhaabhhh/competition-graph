# Raw company exports

Put raw company files here: Ziplabs/LinkedIn exports as `.json`, `.jsonl`/`.ndjson` or
`.csv`, or any company CSV with `name, website, description, industry, country, employees`.
Then run `make build`.

- Rows merge with existing companies by id, domain or normalised name.
- Only new or changed companies are re-enriched.
- Field mapping is in [docs/data-schema.md](../../docs/data-schema.md#11-raw-company-exports-dataraw).

Files here are git-ignored (licensed data); only this README is versioned.
