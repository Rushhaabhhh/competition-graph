CREATE TABLE active_offering AS
SELECT o.* EXCLUDE (countries,cities,market_source_url,market_quote),
       CASE WHEN m.as_of - o.market_observed_on <= 90 AND o.market_observed_on<=m.as_of THEN o.countries ELSE [] END AS countries,
       CASE WHEN m.as_of - o.market_observed_on <= 90 AND o.market_observed_on<=m.as_of THEN o.cities ELSE [] END AS cities,
       CASE WHEN m.as_of - o.market_observed_on <= 90 AND o.market_observed_on<=m.as_of THEN o.market_source_url END AS market_source_url,
       CASE WHEN m.as_of - o.market_observed_on <= 90 AND o.market_observed_on<=m.as_of THEN o.market_quote END AS market_quote
FROM offering o JOIN identity i USING(company_id) CROSS JOIN metadata m
WHERE o.status='evidence' AND o.offering_role='primary'
  AND i.status='evidence' AND NOT i.group_conflict
  AND coalesce(i.legal_status,'') NOT IN ('dissolved','inactive')
  AND coalesce(o.active_status,'') NOT IN ('discontinued','inactive','conflicting')
  AND (o.expires_on IS NULL OR o.expires_on >= (SELECT as_of FROM metadata))
  AND (o.observed_on IS NULL OR o.observed_on BETWEEN (SELECT as_of FROM metadata) - INTERVAL 12 MONTH
                                                      AND (SELECT as_of FROM metadata))
QUALIFY row_number() OVER (PARTITION BY o.company_id,lower(o.product),o.workflow
                           ORDER BY o.buyer IS NULL,
                                    CASE WHEN o.market_source_url IS NOT NULL AND m.as_of-o.market_observed_on BETWEEN 0 AND 90 THEN 0 ELSE 1 END,
                                    o.observed_on DESC NULLS LAST,o.source_url,o.content_hash)=1;
CREATE INDEX offering_workflow ON active_offering(workflow);

CREATE TABLE readiness AS
WITH live AS (
    SELECT company_id, max(observed_on) AS last_seen
    FROM page_observation WHERE observed_on <= (SELECT as_of FROM metadata) GROUP BY 1
), counts AS (
    SELECT company_id, count(*) AS primary_offerings, count(*) FILTER (WHERE buyer IS NOT NULL) AS buyer_offerings,
       count(*) FILTER (WHERE buyer IS NOT NULL AND (
         (market_scope='city' AND length(cities)>0 AND market_source_url IS NOT NULL)
         OR (coalesce(market_scope,'')<>'city' AND length(countries)>0 AND market_source_url IS NOT NULL)
       )) AS market_offerings,
       count(*) FILTER (WHERE buyer IS NOT NULL AND (
           CASE market_scope WHEN 'city' THEN length(cities)>0 AND market_source_url IS NOT NULL
                WHEN 'country' THEN length(countries)>0 AND market_source_url IS NOT NULL
                ELSE true END)) AS comparable_offerings
    FROM active_offering GROUP BY 1
), status AS (
    SELECT c.company_id,c.directory_id,c.name,c.industries,c.countries AS registration_countries,
        c.employees_linkedin,c.source AS directory_source,i.domain,i.status AS identity_status,
        i.group_id,i.group_conflict,i.registry_ids,
        CASE WHEN p.primary_offerings>0 THEN 'evidence' ELSE 'missing' END AS product_status,
        CASE WHEN p.buyer_offerings>0 THEN 'evidence' ELSE 'missing' END AS buyer_status,
        CASE WHEN p.primary_offerings>0 AND p.market_offerings=p.primary_offerings THEN 'evidence'
             WHEN p.primary_offerings>0 THEN 'partial' ELSE 'missing' END AS market_status,
        CASE WHEN i.legal_status IN ('dissolved','inactive') THEN 'registered_inactive'
             WHEN i.legal_status='active' AND i.legal_observed_on >= m.as_of-INTERVAL 30 DAY THEN 'registered_active'
             WHEN live.last_seen >= m.as_of-INTERVAL 30 DAY THEN 'website_recent'
             WHEN live.last_seen IS NOT NULL THEN 'website_stale' ELSE 'unknown' END AS liveness_status,
        live.last_seen,coalesce(p.primary_offerings,0) AS primary_offerings,
        coalesce(p.comparable_offerings,0) AS comparable_offerings
    FROM company c JOIN identity i USING(company_id)
    LEFT JOIN counts p USING(company_id) LEFT JOIN live USING(company_id) CROSS JOIN metadata m
)
SELECT *,
    CASE WHEN comparable_offerings=0 THEN 'C'
         WHEN market_status='evidence' AND liveness_status IN ('website_recent','registered_active') THEN 'A'
         ELSE 'B' END AS readiness_class
FROM status;
