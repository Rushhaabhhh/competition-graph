const input = document.querySelector("input");
const button = document.querySelector("button");
const statusLine = document.querySelector('[role="status"]');
const results = document.querySelector("#results");
const ids = new Map();
let current = null;
function add(parent, tag, text) {
  const node = document.createElement(tag);
  node.textContent = text;
  parent.append(node);
  return node;
}
async function get(url) {
  const response = await fetch(url);
  if (!response.ok) throw new Error("Request failed. Please retry.");
  return response.json();
}
function source(parent, record) {
  if (!/^https?:\/\//i.test(record.url)) return;
  const line = add(parent, "p", (record.quote || "") + " ");
  const link = add(line, "a", "Source");
  link.href = record.url;
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  if (record.observed_on) add(line, "span", " · observed " + record.observed_on);
}
function score(value) { return value == null ? "Unknown" : value.toFixed(2) + "/100"; }
const scopeLabels = {
  segment: "Product and segment assessment",
  provisional: "Provisional company assessment",
  tentative: "Tentative company assessment",
  overall: "Overall company assessment"
};
function render() {
  results.replaceChildren();
  if (!current) return;
  const profile = current.profile;
  if (profile) {
    add(results, "p", profile.name + " · " + profile.portfolio_basis);
    const reference = profile.portfolio_reference;
    if (reference) {
      const evidence = add(results, "details", "");
      add(evidence, "summary", "Portfolio reference and weighting");
      add(evidence, "p", profile.weight_assumption);
      for (const segment of reference.segments || []) add(evidence, "p", segment.name + " · weight " + (segment.weight ?? 1));
      source(evidence, {url: reference.source_url, quote: reference.quote, observed_on: reference.observed_on});
    }
  }
  const rows = current.results;
  if (!rows.length) add(results, "p", "We found no candidates with enough overlap in the available company data. Try again later as new sources are added.");
  const labels = {
    functionality: "Product/service functionality", workflow: "Customer workflow",
    buyer: "Customer segments", substitution: "Competitive substitution",
    compatibility: "API, deployment and migration compatibility"
  };
  let leadSection = null;
  for (const row of rows) {
    if (row.fallback) {
      if (!leadSection) {
        leadSection = add(results, "section", "");
        add(leadSection, "h2", "Unverified leads");
      }
      const item = add(leadSection, "article", "");
      add(item, "h3", row.position + ". " + row.name);
      add(item, "p", row.reason);
      if (row.sources.length) {
        const details = add(item, "details", "");
        add(details, "summary", "Sources");
        for (const proof of row.sources) source(details, proof);
      }
      continue;
    }
    const item = add(results, "article", "");
    add(item, "h2", row.position + ". " + row.name);
    add(item, "p", scopeLabels[row.ranking_scope] + " · ranking score " + score(row.ranking_score));
    add(item, "p", "Observed strength · documented offerings " + score(row.documented_scope_strength) + " · overall company " + score(row.overall_company_strength));
    add(item, "p", "Overall relationship · " + row.relationship);
    if (row.ranking_basis === "portfolio_reference") add(item, "p", "Ranking basis · cited portfolio reference. Documented lower-bound score " + score(row.documented_lower_bound) + " within researched offerings.");
    else add(item, "p", "Documented lower-bound score · researched offerings only");
    add(item, "p", "Evidence confidence " + score(row.evidence_confidence) + " · evidence coverage " + row.evidence_coverage.toFixed(1) + "%");
    add(item, "p", row.reason);
    add(item, "p", "Focal portfolio researched · " + (row.portfolio_completeness == null ? "Unknown" : row.portfolio_completeness.toFixed(1) + "% of cited reference") + " · estimated reference overlap " + (row.portfolio_overlap == null ? "Unknown" : row.portfolio_overlap.toFixed(1) + "%") + " · documented offering overlap " + row.documented_portfolio_overlap.toFixed(1) + "%");
    if (row.strength_bounds) add(item, "p", "Supported score range " + row.strength_bounds.lower.toFixed(2) + "–" + row.strength_bounds.upper.toFixed(2) + "/100");
    if (row.parent_company) add(item, "p", "Parent: " + row.parent_company);
    if (row.brands?.length) add(item, "p", "Includes brands: " + row.brands.join(", "));
    const signals = add(item, "details", "");
    add(signals, "summary", "Comparison scores and missing evidence");
    for (const [name, value] of Object.entries(row.metrics || {})) add(signals, "p", labels[name] + " · " + score(value));
    if (row.unknown_fields?.length) add(signals, "p", "Unknown: " + row.unknown_fields.map(s => s.replaceAll("_", " ")).join(", "));
    add(signals, "p", row.weight_assumption);
    for (const [name, segment] of Object.entries(row.segments || {})) {
      const ranked = current.segment_rankings?.[name]?.find(candidate => candidate.id === row.id);
      add(signals, "p", name + " · " + segment.relationship + " · " + score(segment.competitive_strength) + (ranked ? " · segment rank " + ranked.rank : ""));
    }
    add(signals, "p", "Evidence confidence is a heuristic of source support and completeness; it is not a probability that the match is correct.");
    const details = add(item, "details", "");
    add(details, "summary", "Matching products and evidence");
    for (const pair of row.product_matches || []) {
      add(details, "h3", pair.target_product + " ↔ " + pair.candidate_product);
      add(details, "p", pair.category + " · " + pair.relationship);
      add(details, "p", "Category match " + score(pair.category_match == null ? null : pair.category_match * 100) + " · classification only, not product equivalence");
      add(details, "p", "Functional overlap " + score(pair.functional_overlap == null ? null : pair.functional_overlap * 100) + " · shared capabilities across the full weighted rubric");
      add(details, "p", "Competitive substitutability " + score(pair.competitive_substitutability == null ? null : pair.competitive_substitutability * 100));
      if (pair.category_gate?.cross_category) add(details, "p", "Explicit cross-category relationship: " + pair.category_gate.explanation);
      if (pair.target_business_unit || pair.candidate_business_unit) add(details, "p", (pair.target_business_unit || current.target) + " ↔ " + (pair.candidate_business_unit || row.name));
      if (pair.shared_tasks?.length) add(details, "p", "Shared tasks · " + pair.shared_tasks.map(task => task.replaceAll("_", " ")).join(", "));
      add(details, "p", "Critical capabilities evidenced " + (100 * pair.critical_capability_coverage).toFixed(0) + "% · matched " + (100 * pair.critical_capability_match).toFixed(0) + "%");
      add(details, "p", pair.substitution_basis);
      for (const limitation of pair.limitations || []) add(details, "p", limitation);
      for (const facet of pair.capability_comparison || []) add(details, "p", facet.name.replaceAll("_", " ") + ": " + (facet.target.join(", ") || "unknown") + " ↔ " + (facet.candidate.join(", ") || "unknown"));
      for (const proof of [...pair.sources, ...(pair.attribute_sources || [])]) source(details, proof);
    }
  }
  if (current.diagnostics) {
    const diagnostic = add(results, "details", "");
    add(diagnostic, "summary", "Calculation details");
    add(diagnostic, "p", current.cache_hit ? "Cached calculation" : "Fresh calculation");
    for (const [field, value] of Object.entries(current.diagnostics)) {
      if (field !== "fresh_requested") add(diagnostic, "p", field.replaceAll("_", " ") + " · " + (value ?? "Unknown"));
    }
  }
  if (current.unverified_candidates?.length) {
    const leads = add(results, "details", "");
    add(leads, "summary", current.unverified_candidates.length + " discovery leads awaiting product evidence");
    add(leads, "p", "These names do not count as ranked competitors. Rejected candidates are excluded.");
    for (const lead of current.unverified_candidates.slice(0, 50)) add(leads, "p", lead.name + " · " + lead.reason);
  }
}
get("/api/companies").then(rows => {
  const duplicates = new Set(), seen = new Set();
  rows.forEach(({name}) => { if (seen.has(name)) duplicates.add(name); seen.add(name); });
  for (const {id, name} of rows) {
    const label = duplicates.has(name) ? name + " (" + id + ")" : name;
    add(document.querySelector("datalist"), "option", label).value = label;
    ids.set(label, id);
  }
  button.disabled = false;
  statusLine.textContent = rows.length + " companies available.";
}).catch(error => { statusLine.textContent = error.message; });
document.querySelector("form").addEventListener("submit", async event => {
  event.preventDefault();
  current = null;
  results.replaceChildren();
  const name = input.value.trim();
  const id = ids.get(name) ?? [...ids].find(([label]) => label.toLowerCase() === name.toLowerCase())?.[1];
  if (!id) { statusLine.textContent = "Select a company from the directory."; return; }
  button.disabled = true;
  statusLine.textContent = "Finding candidates and comparing documented offerings…";
  try {
    const fresh = new URLSearchParams(window.location.search).get("fresh") === "1";
    current = await get("/api/search?id=" + encodeURIComponent(id) + (fresh ? "&fresh=1" : ""));
    const evidenceCount = current.evidence_ranked_count ?? current.results.length;
    statusLine.textContent = current.target + " · " + evidenceCount + " product matches · " + current.verified_count + " with direct product evidence" + (current.fallback_count ? " · " + current.fallback_count + " unverified leads" : "") + (current.cache_hit ? " · cached" : "");
    render();
    if (current.errors.length) add(results, "p", "Provider issues: " + current.errors.join(", "));
  } catch (error) { statusLine.textContent = error.message; }
  finally { button.disabled = false; }
});
