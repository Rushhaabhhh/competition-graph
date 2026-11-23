
## Standalone competition graph

- Enter a company name and the competition graph (CG) returns two lists: **direct business competitors**, and **talent peers** that may recruit for similar work.

- Tested a terminal demo on 1000 Indian companies data from Ziplabs. For business competitors I looked at offerings, industry and geography. For talent peers I looked for dated hiring evidence, with shared capabilities and office location as a fallback.

- Normalizing offerings and occupations then took direct entries from 76 to 114 and talent entries from 52 to 56. Companies with both lists went from 5 to 13. Given more weight to text scoring and updated matching rules based on services, industry and descriptions, took direct matches from 114 to 248

## Production integration

- Where does the competition graph fit into the existing pipeline. 
  **Ziplabs data → OpenSearch → keyword and semantic retrieval → reciprocal rank fusion (RRF) to up to 3,000 candidates → reranking → reasons and pagination**

- The search parser extracts 30 parameters. I’m exploring adding one company-context object with two fields - the hiring company’s past 12 months of hiring, and of the competitor companies which comes from competition graph.

- On login, prepare the company context in the background and reuse it across searches. That reduces repeated lookups.

- On query, fetch context once the parser knows the role and location, in parallel with candidate search. That gives a more targeted signal. If the lookup takes too long, the recruiter gets the existing ranking.

- I’m also exploring **MCP with OpenSearch** to retrieve company profiles and authorized hiring-history summaries. I’d compare it with a direct lookup of prepared data to see which is more reliable and how much time each adds.




- I’m also exploring third-party data from providers like Tracxn, Owler, Crunchbase, and Coresignal. I want to see how many companies in our sample they cover.

- This could solve the direct business competitors but also checking whether they provide hiring data by role and city, since that would help with talent matching.

