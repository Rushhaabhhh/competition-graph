-- Resolve immutable identity keys without merging ambiguous names or LinkedIn slugs.
CREATE TABLE company AS
WITH dedup AS (
    SELECT * FROM seed
    QUALIFY row_number() OVER (
        PARTITION BY company_id ORDER BY observed_on DESC NULLS LAST, version, name, declared_domain
    ) = 1
), shared_domains AS (
    SELECT declared_domain, name_key
    FROM dedup WHERE declared_domain IS NOT NULL
    GROUP BY ALL
    HAVING count(*) = 2 AND count(directory_id) = 1
      AND count(*) FILTER (WHERE starts_with(company_id, 'linkedin:')) = 1
)
SELECT d.*, coalesce(d.linkedin_id, r.linkedin_id) AS resolved_linkedin_id,
       coalesce(d.linkedin_slug, r.linkedin_slug) AS resolved_linkedin_slug
FROM dedup d
LEFT JOIN shared_domains k ON d.declared_domain=k.declared_domain AND d.name_key=k.name_key
LEFT JOIN dedup r ON d.directory_id IS NOT NULL AND starts_with(r.company_id, 'linkedin:')
    AND r.declared_domain=k.declared_domain AND r.name_key=k.name_key
WHERE NOT (starts_with(d.company_id, 'linkedin:') AND k.declared_domain IS NOT NULL);

CREATE TABLE matched_identity_signal AS
WITH numeric_keys AS (
    SELECT resolved_linkedin_id AS key, min(company_id) AS company_id
    FROM company WHERE resolved_linkedin_id IS NOT NULL GROUP BY 1 HAVING count(*)=1
), slug_keys AS (
    SELECT resolved_linkedin_slug AS key, min(company_id) AS company_id
    FROM company WHERE resolved_linkedin_slug IS NOT NULL GROUP BY 1 HAVING count(*)=1
), matched AS (
    SELECT coalesce(s.company_id,n.company_id,l.company_id) AS matched_company_id, s.*
    FROM identity_signal s
    LEFT JOIN numeric_keys n ON s.linkedin_id=n.key
    LEFT JOIN slug_keys l ON s.linkedin_id IS NULL AND s.linkedin_slug=l.key
)
SELECT m.* EXCLUDE (company_id, matched_company_id), c.company_id
FROM matched m JOIN company c ON c.company_id=m.matched_company_id
WHERE m.source <> 'archive_same_as' OR (m.name_key<>'' AND c.name_key=m.name_key);

CREATE TABLE identity AS
WITH observed AS (
    SELECT company_id,
      count(DISTINCT domain) FILTER (WHERE status='evidence') AS verified_domains,
      min(domain) FILTER (WHERE status='evidence') AS verified_domain,
      min(registered_domain) FILTER (WHERE status='evidence') AS verified_root,
      count(DISTINCT domain) AS proposed_domains, min(domain) AS proposed_domain,
      min(registered_domain) AS proposed_root,
      list(DISTINCT registry_id ORDER BY registry_id) FILTER (WHERE status='evidence' AND registry_id IS NOT NULL) AS registry_ids,
      CASE WHEN count(DISTINCT group_id) FILTER (WHERE status='evidence')=1
           THEN min(group_id) FILTER (WHERE status='evidence') END AS group_id,
      count(DISTINCT group_id) FILTER (WHERE status='evidence')>1 AS group_conflict,
      arg_max(legal_status, observed_on) FILTER (WHERE status='evidence' AND legal_status IS NOT NULL) AS legal_status,
      max(observed_on) FILTER (WHERE status='evidence' AND legal_status IS NOT NULL) AS legal_observed_on
    FROM matched_identity_signal GROUP BY 1
)
SELECT c.company_id,
       CASE WHEN o.verified_domains=1 THEN o.verified_domain
            WHEN coalesce(o.verified_domains,0)=0 AND o.proposed_domains=1 THEN o.proposed_domain END AS domain,
       CASE WHEN o.verified_domains=1 THEN o.verified_root
            WHEN coalesce(o.verified_domains,0)=0 AND o.proposed_domains=1 THEN o.proposed_root END AS registered_domain,
       CASE WHEN o.verified_domains=1 THEN 'evidence'
            WHEN o.verified_domains>1 OR o.proposed_domains>1 THEN 'conflict'
            WHEN o.proposed_domains=1 THEN 'inferred' ELSE 'missing' END AS status,
       coalesce(o.registry_ids,[]) AS registry_ids, o.group_id, coalesce(o.group_conflict,false) AS group_conflict,
       o.legal_status, o.legal_observed_on
FROM company c LEFT JOIN observed o USING(company_id);
