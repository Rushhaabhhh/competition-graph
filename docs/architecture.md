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
        Rules["Deterministic reranker<br/>Verified business-line coverage"]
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
3. Verify that both product owners substantiate a shared workflow for compatible buyers. Use documented buyer segments and markets when available. Apply the same checks to saved evidence.
4. Send category-level matches to the relevant scoped view. A shared IaaS tag needs a documented buyer segment and workload in common to qualify for the company list. The audit records scoped substitutes and their sources.
5. Pass eligible offerings and their business lines to scoring. For Adobe, the configured scope is branded asset creation from reusable team templates. Canva, Figma Buzz, Marq and Visme have supporting product evidence. A photography editor does not qualify through Photoshop overlap in that scope.

[Business verifier](../src/discovery/verifier.py) · [Public offering catalog](../data/reference/verified_offerings.json)

Company results identify product-line and multi-line matches. Each row shows
documented offering coverage, the supporting products, and the evidence basis.
A scoped view can also show infrastructure substitutes. The discovery audit
compares a separate sourced reference list with candidates discovered, admitted
by the verifier, and present in the first 25.

Group verified offerings into business lines. A line combines related product
workflows, such as cloud VM hosting and hosted GPU compute. Each verified pair
still needs a match on a specific workflow. Discovery rotates through distinct
offering lines within the request budget.

## 4. Ranking and reranking

- **Business.** Within a line, coverage is the matched input workflow weight
  divided by the line's documented workflow weight. The company-wide view
  weights each line by its highest offering weight and rolls up candidates with
  reviewed common ownership. Product market overlap uses documented offering
  availability. Missing availability is unknown.
- **Text signals.** BM25 and TF-IDF help distinguish ties in the overall business
  view. Dense embeddings and a cross-encoder add tie-break signals when enabled.
  Semantic inputs include verified product names and evidence excerpts.
- **Talent.** The existing skill, role mix and seniority ranker keeps its
  separate scoring and semantic reranking.

The overall shortlist is capped at 75. Each line view takes up to 25 candidates
from the verified pool before that overall cap. [Ranking](../src/ranking/rank.py)
· [Semantic scoring](../src/ranking/semantic.py)

## 5. Results

**Save both rankings → show the top 25 per track → measure relevance, coverage, and speed.**

- **Results.** Each row shows rank, score, and a reason grounded in shared offerings, skills, or role mix. The UI explains a shortfall when fewer than 25 qualify. Additional qualified matches appear every 20 seconds when available.



## Next steps

- Verify substitutability at the workflow level, including cases where equivalent offerings have different labels.
- Add a separate industry review and evaluate it on independently reviewed company pairs.
- Assess talent overlap using comparable roles, locations, and aggregate employee movement when suitable evidence is available.
