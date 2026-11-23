const byId = (id) => document.getElementById(id);
const form = byId("search-form");
const company = byId("company");
const notice = byId("notice");
const choices = byId("choices");
const results = byId("results");
const submit = form.querySelector('button[type="submit"]');
let pending;

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function showNotice(message) {
  notice.textContent = message;
  notice.hidden = !message;
}

function chooseCompany(label, value, className) {
  const button = element("button", label, className);
  button.type = "button";
  button.addEventListener("click", () => {
    company.value = label;
    search(value);
  });
  return button;
}

function evidenceText(match) {
  if (match.evidence_type === "shared_hiring_demand") {
    const scopes = match.shared_scopes.map(({role_family, labor_market}) => role_family + " in " + labor_market);
    return "Dated hiring evidence · " + scopes.join(", ");
  }
  if (match.evidence_type === "inferred_talent_overlap") {
    return "Inferred from " + Object.values(match.shared_capabilities).flat().join(", ")
      + " · " + match.shared_listed_metros.join(", ");
  }
  const terms = match.shared_normalized_offerings?.length ? match.shared_normalized_offerings : match.shared_terms;
  return (terms || []).join(", ");
}

const factorNames = {
  offering: "Offerings", customers: "Customers", use_cases: "Use cases", markets: "Markets",
  industry: "Industry", business_model: "Business model", skills: "Skills", roles: "Roles",
  seniority: "Seniority", hiring_geography: "Hiring geography", demand: "Hiring demand",
  movement: "Employee movement", compensation: "Compensation",
};

function renderMatch(match) {
  const row = element("article", undefined, "result-row");
  const title = element("h4");
  title.append(chooseCompany(match.name, match.company_id, "candidate"));
  row.append(title);
  const evidence = evidenceText(match);
  if (evidence) row.append(element("p", evidence, "evidence"));
  const metrics = element("dl", undefined, "metrics");
  for (const [label, value] of [
    ["Relevance", match.score == null ? "—" : match.score.toFixed(1) + " / 100"],
    ["Coverage", match.evidence_coverage == null ? "—" : match.evidence_coverage.toFixed(1) + "%"],
  ]) {
    const item = element("div");
    item.append(element("dt", label), element("dd", value));
    metrics.append(item);
  }
  row.append(metrics);
  if (match.component_scores) {
    const details = element("details");
    details.append(element("summary", "Score breakdown"));
    const factors = element("ul", undefined, "factors");
    for (const [factor, {score, weight}] of Object.entries(match.component_scores)) {
      const description = score == null ? "Evidence unavailable" : score.toFixed(1) + " / 100";
      factors.append(element("li", (factorNames[factor] || factor) + " · " + description
        + " · weight " + Math.round(weight * 100) + "%"));
    }
    details.append(factors);
    row.append(details);
  }
  return row;
}

const emptyMessages = {
  insufficient_evidence: "There’s insufficient evidence for this list.",
  no_qualified_match: "No companies in the catalog met the matching criteria.",
  no_qualified_match_in_stored_results: "No talent peers found.",
};

function renderList(panel, matches, status) {
  byId(panel + "-count").textContent = matches.length;
  byId(panel + "-list").replaceChildren(...(matches.length ? matches.map(renderMatch)
    : [element("p", emptyMessages[status] || "No matches found.", "empty")]));
}

function renderResult(payload) {
  byId("result-heading").textContent = payload.company;
  byId("result-date").textContent = payload.as_of ? "Data as of " + payload.as_of : "";
  renderList("business", payload.explanations.direct_competitors, payload.status.direct_competitors);
  renderList("talent", payload.explanations.talent_peers, payload.status.talent_peers);
  results.hidden = false;
  showNotice(payload.company + " · " + payload.direct_competitors.length + " direct competitors and "
    + payload.talent_peers.length + " talent peers found.");
}

function renderError(payload) {
  const errors = {
    company_not_found: "Company not found in the catalog.",
    ambiguous_company: "Several companies match that name. Choose one below.",
    invalid_search: "Enter a valid company name.",
    snapshot_unavailable: "The company data could not be opened. Try again after rebuilding the snapshot.",
  };
  showNotice(errors[payload.error] || "The lookup could not be completed. Try again.");
  const options = payload.choices || (payload.suggestions || []).map((name) => ({name, id: name}));
  if (options.length) {
    choices.replaceChildren(...options.map(({name, id}) => chooseCompany(name, id)));
    choices.hidden = false;
  }
}

async function search(name) {
  pending?.abort();
  const request = new AbortController();
  pending = request;
  const params = new URLSearchParams({
    company: name.trim(),
  });
  submit.disabled = true;
  results.hidden = true;
  choices.hidden = true;
  showNotice("Searching…");
  try {
    const response = await fetch("/api/lookup?" + params, {signal: request.signal});
    const payload = await response.json();
    if (request.signal.aborted) return;
    if (response.ok) renderResult(payload);
    else renderError(payload);
  } catch (error) {
    if (!request.signal.aborted) renderError({});
  } finally {
    if (pending === request) submit.disabled = false;
  }
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  search(company.value);
});

byId("examples").addEventListener("click", (event) => {
  const name = event.target.dataset.company;
  if (name) {
    company.value = name;
    search(name);
  }
});
