Competitor-Finder takes a company name from a directory of 500 companies and returns two ranked lists.

- **Direct competitors** sell a comparable product or service to similar buyers.
- **Talent peers** hire for similar skills, roles, and seniority. Hiring location adds context where available.
- **Each result** shows a relevance score, the main match signals, and the evidence behind them.

## 1. Workflow

```mermaid
flowchart TD
    subgraph INGEST["1. Data Ingestion & Enrichment"]
        Raw["Raw data · 500 companies"]
        Sources["Bright Data, LinkedIn, Wikidata / Wikipedia"]
        Directory[("SQL directory")]
        Jobs["Job boards / imported JSON"]
        Hiring["Observed hiring profiles"]
        Enrich["LLM & Firecrawl enrichment"]
        Normalize["Normalize, featurize & label"]
        Buckets["Weighted buckets"]
        Profile["Structured input profile<br/>Offerings, skills, roles, seniority"]
        Cache[("SQLite cache<br/>Provider responses and reusable bucket evidence")]

        Raw --> Sources --> Directory
        Raw --> Directory
        Jobs --> Hiring
        Directory --> Enrich
        Hiring --> Directory
        Enrich --> Normalize --> Buckets --> Profile
        Enrich --> Cache
        Buckets --> Cache
    end

    subgraph RETRIEVAL["2. Candidate Retrieval & Dual-Lens Scoring"]
        Pool["Candidate pool"]
        Verify["Business VERIFIER<br/>Public offering, buyer and market evidence"]
        Industry["Verified offering and industry"]
        Business["Direct business scoring<br/>Offerings, buyers, and market overlap"]
        Talent["Talent peer scoring<br/>Skills, role families, and seniority"]
        Base["Base scoring & comparison signals<br/>Weighted buckets<br/> BM25 <br/> TF-IDF <br/> weighted Jaccard"]

        Pool --> Verify --> Industry --> Business --> Base
        Pool --> Talent --> Base
    end

    subgraph RANKING["3. Multi-Stage Ranking & Reranking"]
        L1["L1 · Fast filtering"]
        L2["L2 · Feature and bucket scoring"]
        Dense["Dense embeddings<br/>Compare qualified profiles by meaning"]
        L3["L3 · Fine-grained multi-signal aggregation"]
        Rules["Deterministic reranker<br/>Business shortlist and core-offering coverage"]
        Cross["Cross-encoder reranker<br/>Score up to 50 query–candidate pairs per track"]

        L1 --> L2 --> Dense --> L3 --> Rules --> Cross
    end

    subgraph OUTPUT["4. Final Output & Offline Evaluation"]
        Results["Final ranked results<br/>Top 25 business and top 25 talent"]
        Eval["Offline evaluation<br/>Compare ranks against reviewed pairs"]

        Results -.-> Eval
    end

    Profile --> Pool
    Cache --> Pool
    Base --> L1
    Cross --> Results
    Eval -. "Tuning and calibration" .-> Buckets
    Eval -. "Model and weight review" .-> Cross
```

## 2. Data ingestion and enrichment

**Company workbook + collected business details + job postings → normalized profiles → weighted buckets and hiring features in SQLite.**

- **Load the directory.** Validate the 500 workbook entries and import their stable IDs and names, these are the companies users can search for. The result pool also includes companies found outside the directory.
- **Build business profiles.** Merge the stored company snapshot collected from BrightData, Linkedin, Wikidata and Wikipedia with trusted offering records. Keep available descriptions, industries, specialties, buyer types, markets, and source links.
- Assign offerings to **sector → industry → specific offering** buckets, with weights that distinguish core products from adjacent offerings.
- **Build hiring profiles.** Save dated snapshots of public job boards or imported postings. Deduplicate by requisition or posting ID, then map titles to role families and seniority levels.
- Normalize skill aliases such as `K8s` → `Kubernetes` and retain hiring locations.
- **Save evidence for reuse.** SQLite links profiles and job snapshots to company IDs. An offering and skill index makes verified candidates available to later searches. The provider cache stores prior lookups. [SQLite schema](../src/storage/db.py) · [Evidence index](../src/discovery/inventory.py)

## 3. Candidate retrieval and dual-track scoring

**Reuse known companies → search for missing candidates → check evidence → score each track.**

- **Build the pool.** Start with the local catalog and SQLite records that share offering tags or hiring skills with the input. Remove the input company and deduplicate by name or website.
- **Expand when needed.** AI Gateway can propose company names, and Firecrawl searches for leads and supporting evidence.
- Business searches use the highest-weight offerings, buyers, and markets. Talent searches use hiring skills and employer context.
- Product pages and job postings supply evidence for new profiles, which can be reused in later searches. [Discovery code](../src/discovery/providers.py) · [Evidence index](../src/discovery/inventory.py)

**Business verifier workflow**

1. Search the stored catalog and cached evidence for leads. Search providers can add names when the pool is short.
2. Check each side of a proposed match for a specific product or service on the company’s own site. Save the matched offering, industry, buyer type, known markets, excerpt and URL. Broad tags guide retrieval. Job pages, comparisons and unsupported keyword mentions cannot qualify a pair.
3. Admit a pair when both sides substantiate the same workflow for compatible buyers and any known markets overlap. Apply the same checks when reusing cached profiles. If a source is unavailable, use previously verified evidence and return the results it supports.
4. Pass the verified offering and its industry to business scoring. For Adobe, the configured scope is branded asset creation from reusable team templates. Canva, Figma Buzz, Marq and Visme have supporting product evidence. A photography editor does not qualify through Photoshop overlap in that scope.

[Business verifier](../src/discovery/verifier.py) · [Public offering catalog](../data/reference/verified_offerings.json)

The engine calculates each score as **the sum of each signal multiplied by its weight**.

| Track                  | What qualifies                                                                                                           | Scoring weights                                                                                |
| ---------------------- | ------------------------------------------------------------------------------------------------------------------------ | ---------------------------------------------------------------------------------------------- |
| **Direct competitors** | First-party evidence of a specific shared offering for compatible buyers in overlapping markets when known. | 40% offering overlap, 12% buyer compatibility, 10% market overlap, 18% BM25, 20% TF-IDF cosine |
| **Talent peers**       | Shared skills backed by observed postings or a curated offline profile for each employer.                                | 45% skill overlap, 20% role mix, 15% seniority mix, 20% TF-IDF cosine                          |

- **Offerings and skills.** Weighted Jaccard divides shared weight by total combined weight. For offerings, that is $\sum\min(w_A,w_B)/\sum\max(w_A,w_B)$ across the offering tags. For skills, rarer skills carry more weight.
- **Role and seniority mix.** Compare the share of postings in each category.
- **Text.** BM25 rewards matching terms and adjusts for document length. TF-IDF cosine compares profiles while giving common words less influence. [Scoring code](../src/ranking/rank.py)

## 4. Ranking and reranking

**Qualified candidates → dense similarity → deterministic ordering → cross-encoder reranking.**

1. **Dense embeddings compare profile meaning.** MiniLM encodes profiles separately and compares their vectors by cosine. This helps match wording like “enterprise leased lines” and “dedicated business internet.” SQLite reuses vectors by model version and text hash.
2. **The business reranker rewards core matches.** Take up to 75 qualified business candidates and blend 90% of their current score with 10% of the share of the input’s core offerings matched, measured by offering weight. The talent list keeps its combined hiring and dense scores.
3. **The cross-encoder compares each pair together.** It reads the input’s search intent and one candidate profile at a time for the first 50 candidates per track. [Semantic scoring](../src/ranking/semantic.py)

## 5. Results

**Save both rankings → show the top 25 per track → measure relevance, coverage, and speed.**

- **Results.** Each row shows rank, score, and a reason grounded in shared offerings, skills, or role mix. The UI explains a shortfall when fewer than 25 qualify. Additional qualified matches appear every 20 seconds when available.



## Next steps

- Verify substitutability at the workflow level, including cases where equivalent offerings have different labels.
- Add a separate industry review and evaluate it on independently reviewed company pairs.
- Assess talent overlap using comparable roles, locations, and aggregate employee movement when suitable evidence is available.
