CREATE TABLE seed (
    company_id VARCHAR, directory_id BIGINT, name VARCHAR, name_key VARCHAR,
    linkedin_id VARCHAR, linkedin_slug VARCHAR, declared_domain VARCHAR, declared_root VARCHAR,
    description VARCHAR, about VARCHAR, slogan VARCHAR, specialties VARCHAR[], industries VARCHAR[], similar_leads JSON,
    countries VARCHAR[], employees_linkedin BIGINT, source VARCHAR, version VARCHAR, observed_on DATE
);
CREATE TABLE identity_signal (
    company_id VARCHAR, linkedin_id VARCHAR, linkedin_slug VARCHAR, domain VARCHAR,
    registered_domain VARCHAR, name_key VARCHAR, status VARCHAR, source VARCHAR, version VARCHAR,
    source_url VARCHAR, quote VARCHAR, observed_on DATE, registry_id VARCHAR, group_id VARCHAR,
    legal_status VARCHAR
);
CREATE TABLE offering (
    company_id VARCHAR, product VARCHAR, workflow VARCHAR, offering_role VARCHAR,
    buyer VARCHAR, buyer_segments VARCHAR[], countries VARCHAR[], cities VARCHAR[],
    market_scope VARCHAR, category_level BOOLEAN, entity_role VARCHAR, delivery_mode VARCHAR,
    workloads VARCHAR[], active_status VARCHAR, status VARCHAR,
    action VARCHAR, object VARCHAR, output VARCHAR, quote VARCHAR, support_quote VARCHAR, source_url VARCHAR,
    source VARCHAR, version VARCHAR, observed_on DATE, expires_on DATE,
    market_source_url VARCHAR, market_quote VARCHAR, market_observed_on DATE, buyer_source_url VARCHAR, content_hash VARCHAR, archive JSON
);
CREATE TABLE page_observation (
    company_id VARCHAR, source_url VARCHAR, source VARCHAR, version VARCHAR,
    observed_on DATE, content_hash VARCHAR, archive JSON
);
CREATE TABLE page_cache (
    cache_key VARCHAR PRIMARY KEY, payload JSON
);

CREATE TABLE discovery_hint (
    company_id VARCHAR, name VARCHAR, source VARCHAR, source_url VARCHAR, workflows VARCHAR[]
);
