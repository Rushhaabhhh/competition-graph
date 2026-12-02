CREATE VIEW evidence AS
SELECT company_id, 'identity' AS dimension, 'domain' AS field, to_json(domain) AS value_json, status,
       quote, source_url, source, version, observed_on, NULL::VARCHAR AS content_hash, NULL::JSON AS archive
FROM matched_identity_signal WHERE domain IS NOT NULL
UNION ALL
SELECT s.company_id,'identity',attrs.field,to_json(attrs.value),s.status,s.quote,s.source_url,s.source,s.version,s.observed_on,NULL,NULL
FROM matched_identity_signal s, LATERAL (
    VALUES ('registry_id',s.registry_id),('corporate_group',s.group_id),('legal_status',s.legal_status)
) attrs(field,value) WHERE attrs.value IS NOT NULL
UNION ALL
SELECT company_id,'product',workflow,to_json(product),status,quote,source_url,source,version,observed_on,content_hash,archive FROM offering
UNION ALL
SELECT company_id,'product','supporting_excerpt',to_json(workflow),status,support_quote,source_url,source,version,observed_on,content_hash,archive
FROM offering WHERE support_quote IS NOT NULL
UNION ALL
SELECT company_id,'buyer','buyer_type',to_json(buyer),status,quote,buyer_source_url,source,version,observed_on,content_hash,archive
FROM offering WHERE buyer IS NOT NULL
UNION ALL
SELECT company_id,'market','availability',json_object('workflow',workflow,'countries',countries,'cities',cities),
       status,market_quote,market_source_url,source,version,market_observed_on,content_hash,archive
FROM offering WHERE market_source_url IS NOT NULL
UNION ALL
SELECT company_id,'liveness','archive_http_200',to_json(observed_on),'observed',
       NULL,source_url,source,version,observed_on,content_hash,archive FROM page_observation;
