const select = (selector) => document.querySelector(selector);
const input = select("#company");
const results = select("#results");
const notice = select("#notice");
const choices = select("#choices");
const form = select("#search-form");
let active;

const labels = {
  text: "Profile text overlap",
  offering: "Shared offerings",
  industry: "Industry match",
  market: "Business market overlap",
  model: "Business model overlap",
  customer: "Customer segment overlap",
  hiring_role_market: "Dated role and market overlap",
  shared_feeders: "Common previous employers",
  capability: "Shared capabilities",
  listed_market: "Office location overlap",
};

function element(tag, text = "", className = "") {
  const node = document.createElement(tag);
  if (text) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function describe(row, synthetic) {
  const evidence = row.reasons;
  const join = (items) => items.join(", ");
  if (row.evidence_type === "inferred_business_overlap") {
    const lines = [];
    if (evidence.shared_offerings.length) lines.push("Shared offerings include " + join(evidence.shared_offerings) + ".");
    if (evidence.shared_keywords.length) lines.push("Overlapping profile terms include " + join(evidence.shared_keywords) + ".");
    if (evidence.stated_shared_markets.length) lines.push("Both report serving " + join(evidence.stated_shared_markets) + ".");
    else if (evidence.shared_office_metros.length) lines.push("Both list offices in " + join(evidence.shared_office_metros) + ".");
    else lines.push("Both operate in " + join(evidence.shared_countries) + ".");
    return lines.join(" ");
  }

  if (row.evidence_type === "profile_shared_sources") {
    const scope = [row.scope?.role, row.scope?.market].filter(Boolean).join(" · ");
    const sourceCount = evidence.shared_sources.length;
    const label = synthetic ? "Synthetic histories" : "Reported employment histories";
    return label + " link these companies through " + sourceCount + " shared previous " +
      (sourceCount === 1 ? "employer" : "employers") + (scope ? " (" + scope + ")" : "") + ".";
  }

  const scopes = evidence.start_scopes || evidence.announcement_scopes || [];
  if (scopes.length) {
    const locations = join(scopes.map(({role, market}) => role + " in " + market));
    if (row.evidence_type === "shared_feeders") return "Both have recorded hires from a common previous employer for " + locations + ".";
    if (row.evidence_type === "observed_starts") return "Both have recorded starts for " + locations + ".";
    return "Both posted dated hiring announcements for " + locations + ".";
  }
  const capabilities = [...new Set(Object.values(evidence.shared_capabilities).flat())];
  const markets = join(evidence.shared_office_metros);
  return "Inferred from shared " + join(capabilities) + " capabilities and offices in " + markets + ".";
}

function resultRow(row, synthetic) {
  const article = element("article", "", "result-row");
  const heading = element("h4");
  const button = element("button", row.name, "candidate");
  button.type = "button";
  button.addEventListener("click", () => search(row.name, row.company_id));
  heading.append(button);
  const metrics = element("dl", "", "metrics");
  const scores = [["Relevance", row.relevance.toFixed(1) + "/100"]];
  if (Number.isFinite(row.coverage)) scores.push(["Coverage", row.coverage.toFixed(1) + "%"]);
  if (row.support) scores.push(["Starts (company / peer)", row.support.company + " / " + row.support.peer]);
  for (const [label, value] of scores) {
    const group = element("div");
    group.append(element("dt", label), element("dd", value));
    metrics.append(group);
  }
  const details = element("details");
  const factors = element("ul", "", "factors");
  for (const [field, value] of Object.entries(row.factors || {})) {
    factors.append(element("li", labels[field] + " · " + (value === null ? "Evidence unavailable" : Math.round(value * 100) + "/100")));
  }
  article.append(heading, element("p", describe(row, synthetic), "evidence"), metrics);
  if (factors.childElementCount) {
    details.append(element("summary", "Score breakdown"), factors);
    article.append(details);
  }
  return article;
}

function renderList(prefix, rows, status, synthetic) {
  const list = select("#" + prefix + "-list");
  select("#" + prefix + "-count").textContent = rows.length;
  if (rows.length) {
    list.replaceChildren(...rows.map((row) => resultRow(row, synthetic)));
  } else {
    const message = status === "insufficient_evidence"
      ? "The catalog has too little evidence for this list."
      : "No matching companies were found with enough evidence.";
    list.replaceChildren(element("p", message, "empty"));
  }
}

function showNotice(message) {
  notice.textContent = message;
  notice.hidden = !message;
}

function showPanel(name) {
  document.querySelectorAll("[data-panel]").forEach((button) => {
    button.setAttribute("aria-pressed", String(button.dataset.panel === name));
  });
  document.querySelectorAll("[data-tab]").forEach((panel) => { panel.hidden = panel.id !== name; });
}

function scopeText(value) {
  if (!value) return "No supported scope";
  return [value.role || "All roles", value.market || "All markets", value.seniority || "All bands"].join(" · ");
}

function describeStatus(value) {
  const labels = {
    no_supported_scope: "No scope met the evidence requirements.",
    widened_scope: "Evidence uses a broader scope.",
    combined_market_not_materialized: "Candidate search covers these markets. The combined hiring bundle is unavailable.",
    insufficient_evidence: "This search has insufficient hiring evidence.",
    disabled: "Context is disabled. Baseline order is shown.",
    incompatible: "The bundle and candidate request versions do not match.",
    timeout: "Context missed the deadline. Baseline order is shown.",
    simulator_unavailable: "Candidate simulation requires the matching synthetic candidate file.",
    unavailable: "This request could not load the release.",
    empty: "No candidates match the required filters.",
  };
  return labels[value] || value;
}

function table(headers, rows) {
  const output = element("table");
  const head = output.createTHead().insertRow();
  for (const label of headers) head.append(element("th", label));
  const body = output.createTBody();
  for (const values of rows) {
    const row = body.insertRow();
    for (const value of values) row.append(element("td", String(value)));
  }
  const wrap = element("div", "", "table-wrap");
  wrap.append(output);
  return wrap;
}

function renderContext(bundle, catalog) {
  const panel = select("#hiring-context");
  panel.replaceChildren(element("h3", "Hiring context"), element("p", scopeText(bundle.scope_requested)));
  if (bundle.fallback_reason) panel.append(element("p", describeStatus(bundle.fallback_reason)));
  for (const [kind, family] of Object.entries(bundle.families || {})) {
    panel.append(element("h4", kind === "employer" ? "Previous employers" : kind === "title" ? "Previous titles" : "Skill pairs"));
    panel.append(element("p", scopeText(family.scope_used) + " · Supported observations " +
      Object.entries(family.support).map(([source, count]) => source + " " + count).join(" · "), "evidence"));
    panel.append(table(["Pattern", "Own obs.", "Direct peer obs.", "Talent peer obs.", "Market prevalence"],
      family.items.slice(0, 10).map((item) => [kind === "employer" ? item.name || catalog[item.key] || item.key : item.key,
        item.evidence_counts?.own ?? "—", item.evidence_counts?.competitor ?? "—", item.evidence_counts?.talent ?? "—",
        (100 * item.market_prevalence).toFixed(1) + "%"])));
  }
}

function renderRanking(result) {
  const panel = select("#candidate-ranking");
  panel.replaceChildren(element("h3", "Candidate ranking"));
  if (result.error) {
    panel.append(element("p", describeStatus(result.error)));
    return;
  }
  panel.append(element("p", result.candidate_window + " candidates ranked · up to " + result.max_boost +
    " boost points and " + result.max_rank_movement + " positions of movement."));
  if (!result.candidate_window || result.status !== "available") {
    panel.append(element("p", describeStatus(result.candidate_window ? result.status : "empty")));
  }
  const grid = element("div", "", "result-grid");
  for (const [field, heading] of [["baseline", "Baseline"], ["context", "With hiring context"]]) {
    const section = element("section");
    section.append(element("h4", heading));
    for (const item of result[field]) {
      const card = element("article", "", "ranking-row");
      card.append(element("strong", item.rank + ". " + item.title + " · " + item.candidate_id));
      card.append(element("p", (item.employer || "Unresolved employer") + " · Base " + item.base_score.toFixed(1) +
        (field === "context" ? " · Boost " + item.boost.toFixed(2) + " · Movement " + item.rank_movement : "")));
      for (const reason of item.reasons) card.append(element("p", reason.description + " " + scopeText(reason.scope), "evidence-chip"));
      section.append(card);
    }
    grid.append(section);
  }
  panel.append(grid);
}

function renderDiagnostics(bundle, ranking) {
  const panel = select("#diagnostics");
  panel.replaceChildren(element("h3", "Diagnostics"), table(["Item", "Value"], [
    ["Snapshot", bundle.snapshot_version || "Unavailable"], ["Source", bundle.evidence_source || "Unavailable"],
    ["Requested scope", scopeText(bundle.scope_requested)], ["Context status", bundle.status],
    ["Fallback", bundle.fallback_reason ? describeStatus(bundle.fallback_reason) : "Exact scope"],
    ["Ranking status", ranking.status || ranking.error || "Unavailable"],
    ...Object.entries(bundle.scope_used || {}).map(([family, used]) => [family + " scope", scopeText(used)]),
  ]));
}

document.querySelectorAll("[data-panel]").forEach((button) => {
  button.addEventListener("click", () => showPanel(button.dataset.panel));
});

async function search(name, lookup = name) {
  active?.abort();
  const controller = new AbortController();
  active = controller;
  input.value = name;
  choices.hidden = true;
  results.hidden = true;
  showNotice("Searching…");
  for (const id of ["hiring-context", "candidate-ranking", "diagnostics"]) {
    select("#" + id).replaceChildren(element("p", "Loading…"));
  }
  try {
    const role = select("#role").value.trim();
    const market = select("#market").value.trim();
    const seniority = select("#seniority").value;
    const windowMonths = select("#window").value;
    const target = select("#hiring-company").value.trim() || lookup;
    const query = new URLSearchParams({company: target, role, market});
    const response = await fetch("/v1/competitors?" + query, {signal: controller.signal});
    const data = await response.json();
    if (active !== controller) return;
    if (data.error === "ambiguous_company") {
      const buttons = data.choices.map((option) => {
        const button = element("button", [option.name, option.domain || "ID " + option.company_id].join(" · "));
        button.type = "button";
        button.addEventListener("click", () => {
          select("#hiring-company").value = "";
          search(option.name, option.company_id);
        });
        return button;
      });
      choices.replaceChildren(...buttons);
      choices.hidden = false;
      showNotice("Several companies share that name. Choose a company.");
    } else if (data.error === "company_not_found") {
      showNotice("No matching company in this catalog.");
    } else if (!response.ok) {
      showNotice("The lookup is unavailable. Try again.");
    } else {
      select("#result-heading").textContent = data.company.name;
      const synthetic = data.evidence_source === "synthetic";
      select("#result-date").textContent = "Evidence as of " + data.as_of +
        (synthetic ? " · Hiring histories are synthetic" : "") +
        (data.talent_scope_used ? " · Talent scope " + scopeText(data.talent_scope_used) : "");
      renderList("business", data.direct_competitors, data.status.direct_competitors, synthetic);
      renderList("talent", data.talent_peers, data.status.talent_peers, synthetic);
      showNotice("");
      results.hidden = false;
      const scoped = new URLSearchParams({company: data.company.company_id, role, market, seniority, window_months: windowMonths});
      const simulation = new URLSearchParams(scoped);
      simulation.set("skills", select("#skills").value.trim());
      simulation.set("enabled", String(select("#context-enabled").checked));
      simulation.set("expected_version", data.snapshot_version);
      simulation.set("expected_taxonomy", data.taxonomy_version);
      const read = (url) => fetch(url, {signal: controller.signal}).then((res) => res.json())
        .catch(() => ({error:"unavailable", status:"unavailable"}));
      const [bundle, ranking] = await Promise.all([read("/v1/hiring-context?" + scoped), read("/v1/simulate?" + simulation)]);
      if (active !== controller || controller.signal.aborted) return;
      const companies = Object.fromEntries([data.company, ...data.direct_competitors, ...data.talent_peers]
        .map((item) => [item.company_id, item.name]));
      if (bundle.error) bundle.fallback_reason = bundle.error;
      renderContext(bundle, companies);
      renderRanking(ranking);
      renderDiagnostics(bundle, ranking);
    }
  } catch (error) {
    if (active === controller && error.name !== "AbortError") showNotice("The lookup is unavailable. Try again.");
  }
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  if (input.value.trim()) search(input.value.trim());
});
document.querySelectorAll("#examples button").forEach((button) => {
  button.addEventListener("click", () => search(button.dataset.company));
});
