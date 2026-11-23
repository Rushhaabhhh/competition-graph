# Competition Graph — demo results and production options

*19 November 2026 · Standalone demo tested · Production integration under exploration*

Enter a company name and the competition graph (CG) returns two lists: **direct business competitors** that sell similar offerings, and **talent peers** that may recruit for similar work in the same labor market. Normalizing company descriptions increased coverage in the standalone demo. Dated hiring evidence is the main gap. We are now exploring third-party competitor data alongside the in-house approach.

## 1. Standalone demo

The demo uses Python, the supplied **1,000-company India sample**, and SQLite. A batch job cleans company names and descriptions, standardizes offerings and city names, and compares companies offline. A terminal lookup reads the two ranked lists and their supporting evidence. Business matching uses shared offerings and weighted keyword similarity (TF-IDF), supported by industry and location checks. Talent matching uses dated job announcements first. When available, a shared capability and listed metro can support an **inferred** talent match. Each result can show its reason, relevance score and evidence coverage. [Demo](../demo-standalone.py) · [Run instructions](../README.md)

### What changed and what we measured

All rows use the same 1,000 companies and **18 November 2026** snapshot date. Entries are directional: A listing B and B listing A count as two.

| Version | Direct entries / companies covered | Talent entries / companies covered | Companies with both lists |
|---|---:|---:|---:|
| First build, dated hiring only | 76 / 59 | 0 / 0 | 0 |
| Demo baseline, with capability and metro fallback | 76 / 59 | 52 / 19 | 5 |
| Normalized offerings and occupations | 114 / 71 | 56 / 20 | 13 |
| Weighted scoring and current scoped lookup | 114 / 71 | 56 / 20 | 13 |

- **Enrichment added 38 direct and four talent entries.** Shared offerings linked companies that described similar work in different words. Weighted scoring changed the first direct result for 12 companies and made the reasons easier to inspect. Role and city filters now search all stored qualifying talent matches before showing up to 20.
- **Example.** ShakShuka Media went from one direct result, Maplift Growth, to three, with DigiGlow Branding & Marketing and Conspix added. iDotcommers Digital LLP is an inferred talent peer based on digital marketing and Mumbai presence.
- **Evaluation.** Five tests passed, including scoped lookup beyond the first 20. In a four-pair provisional review for ShakShuka Media, the baseline returned one of three judged relevant direct matches and enrichment returned all three. This is a one-company spot check. Dataset-wide accuracy and calibrated confidence remain unmeasured. Median evidence coverage is 40% for direct results and 20% for talent results. Only three companies had usable dated hiring evidence, with zero shared qualifying role-and-market pairs. All 56 current talent entries are inferred. [Provisional judgments](../README.md)

### Research and ways to increase coverage

- **Build from evidence.** Add product lines, customer segments and markets served for direct matches. Add dated job postings with employer ID, role, skills, work location and a source reference for talent matches. Product-text matching and labor-flow research informed the two approaches. [Product-market research](https://www.journals.uchicago.edu/doi/10.1086/688176) · [Labor-flow research](https://doi.org/10.1002/smj.2014)
- **Try wider retrieval and measure quality.** Semantic search can shortlist companies that use different wording. A learned graph could be tested once there are enough reviewed examples. The optional embedding adapter currently reranks keyword candidates and has yet to run locally. Review top-five precision and coverage on the same diverse set of companies before promoting a change. [OpenSearch hybrid search](https://docs.opensearch.org/latest/vector-search/ai-search/hybrid-search/) · [GraphSAGE research](https://papers.nips.cc/paper_files/paper/2017/hash/5dd9db5e033da9c6fb5ba83c7a7ebea9-Abstract.html)
- **Buy or combine.** We are approaching third-party providers such as **Tracxn** for direct competitor lists. Crunchbase offers ranked lists with reasons. Owler and Coresignal are additional data options. ZoomInfo is also a candidate to ask about competitor-list access. Test the same sample of Indian companies with each provider and compare correct name resolution, top-five precision, coverage, cost and rights to store and display results. Ask separately about role- and city-level hiring evidence. A vendor list could supplement the in-house graph or serve as a comparison for it. Craft, CB Insights and PitchBook also show company competitors, and Similarweb offers company lookalikes. [Tracxn API](https://help.tracxn.com/en/articles/11142764-miscellaneous-faqs-on-tracxn-apis) · [Crunchbase API](https://support.crunchbase.com/hc/en-us/articles/47255911485843-Competitors-in-the-API) · [Owler licensing](https://www.owler.com/data-licensing) · [Coresignal data](https://coresignal.com/use-cases/private-market-data/)

**At 1.5 million companies**, exhaustive comparison grows from about 500,000 pairs to **1.125 trillion**. Full precomputation gives fast reads but has refresh and storage costs. Fifty neighbors per relationship would allow up to 150 million stored entries before role and market slices. On-demand search saves edge storage but adds search load and latency. An option between them is to index compact profiles, score a bounded shortlist, precompute frequent scopes and cache the rest. Compare shortlist recall with the exhaustive demo and measure cold-cache latency and storage before choosing. [OpenSearch filtered vector search](https://docs.opensearch.org/latest/vector-search/filter-search-knn/efficient-knn-filtering/)

## 2. CG inside the live recommendation pipeline

The current flow is **Ziplabs data → OpenSearch → keyword and semantic retrieval → reciprocal rank fusion (RRF) to up to 3,000 candidates → reranking in batches of 50 → reasons and pagination**. The parser extracts about 30 fields from the prompt, Boolean search or job description. A proposed small integration point is **after the existing reranker and before pagination**. Test a limited ranking adjustment using role-relevant evidence already available for the candidate. For example, peer hiring patterns can highlight a capability, and the candidate earns a boost through demonstrated experience with that capability. The talent graph supplies those signals, while business competitor lists support company research. The recruiter’s requirements still determine eligibility. If context is late or missing, return the baseline order. [OpenSearch RRF](https://docs.opensearch.org/latest/vector-search/ai-search/hybrid-search/rrf/)

**Pass one structured context object alongside the parsed request.** Resolve the hiring company from the authenticated account. Use the parsed role and market to scope two fields. Attach the evidence date, strength and source to each summary. Prepare active scopes in advance and fetch the bundle in one deadline-bound read. Use aggregate observations in scoring.

| Field | What it contains |
|---|---|
| `own_hiring_context` | The hiring company’s business context and relevant patterns from its trailing 12 months of authorized hiring data. |
| `peer_hiring_context` | Scoped talent peers and a compact, weighted summary of commonly sought capabilities from public or licensed data. |

| Independent trigger | How it would work | Trade-off |
|---|---|---|
| **On company login** | Start a background refresh for a stale or missing company bundle. Reuse it during the session. | Lower call volume and little impact on login. Context is broader, and the first search can arrive before it is ready. |
| **On query submission** | After parsing, fetch a bundle keyed by company, role and market in parallel with retrieval. Reuse matching scopes from cache. | More specific to the job. Cold misses add work, so use a deadline and baseline fallback. |

**MCP with OpenSearch is another interface to explore.** A recruiting assistant could call restricted tools such as `get_company_context` and `get_hiring_history` to retrieve source-backed summaries. Keep each client’s private hiring history tenant-scoped. Compare MCP-assisted research or background enrichment with a direct lookup of a prepared bundle for live ranking. A prior illustrative estimate for one OpenSearch-plus-LLM call was roughly 4–7 seconds for a 500-token answer and $0.0065 in model tokens at the example rates. Actual latency and total cost depend on the model, cache, query load and tool calls. [OpenSearch MCP server](https://docs.opensearch.org/latest/ai-agent-integrations/mcp-server/index/) · [OpenSearch agentic search](https://docs.opensearch.org/latest/query-dsl/specialized/agentic/) · [Example model pricing](https://platform.claude.com/docs/en/about-claude/pricing)

**Production validation.** Start with shadow runs that record ranking changes without showing them to clients, then compare baseline, own context, and own plus peer context behind a feature flag. Measure qualified shortlists, interview outcomes where available, first-page relevance, fallback rate and added p95/p99 latency. Consider an additional retrieval step only if replay shows that useful candidates regularly fall outside the existing 3,000. Vendor data, login and query triggers, and the serving architecture remain open to comparison.

