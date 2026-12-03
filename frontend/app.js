/* Competitor Finder: search, render, filter, export. No dependencies, no inline code. */
"use strict";

const POLL_MS = 4000;
const POLL_LIMIT = 45;
const EXCLUSION_REASONS = {
  role_mismatch: "Different kind of business",
  market_mismatch: "Serves a different market",
  builds_on_target: "Builds on or resells this company's product",
  judge_cited_mismatch: "Evidence shows a different product",
  offering_mismatch: "No overlapping offering",
};
const PALETTE = ["#3157d5", "#1f8a5b", "#b35c1e", "#7b4fd1", "#c2410c", "#0e7490", "#a21caf", "#4d7c0f", "#be123c", "#1d4ed8"];

const $ = (selector) => document.querySelector(selector);
const el = (tag, props = {}, ...children) => {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value === undefined || value === null || value === false) continue;
    if (key === "class") node.className = value;
    else if (key === "text") node.textContent = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value === true ? "" : value);
  }
  for (const child of children.flat()) if (child !== null && child !== undefined && child !== false) node.append(child);
  return node;
};
const safeUrl = (url) => (/^https?:\/\//i.test(url || "") ? url : null);
const link = (url, label) => (safeUrl(url) ? el("a", { href: url, target: "_blank", rel: "noopener noreferrer", text: label }) : null);
const hostname = (url) => { try { return new URL(url).hostname.replace(/^www\./, ""); } catch { return url; } };
const plural = (n, word, many) => `${n} ${n === 1 ? word : many || `${word}s`}`;

const state = { query: "", report: null, lineFilter: new Set(), textFilter: "", pollTimer: null, polls: 0, requestId: 0 };

/* ---------------------------------------------------------------- suggestions */
let suggestTimer = null;
let suggestIndex = -1;
function setupSuggestions() {
  const input = $("#query");
  const list = $("#suggestions");
  const close = () => { list.hidden = true; input.setAttribute("aria-expanded", "false"); suggestIndex = -1; };
  input.addEventListener("input", () => {
    clearTimeout(suggestTimer);
    const value = input.value.trim();
    if (value.length < 2) return close();
    suggestTimer = setTimeout(async () => {
      try {
        const rows = await (await fetch(`/api/companies?q=${encodeURIComponent(value)}`)).json();
        if (!rows.length || input.value.trim() !== value) return close();
        list.replaceChildren(...rows.map((row, i) => el("li", {
          role: "option", id: `suggestion-${i}`, "aria-selected": "false",
          onmousedown: (event) => { event.preventDefault(); input.value = row.name; close(); search(row.name); },
        }, el("span", { text: row.name }), el("span", { class: "domain", text: row.domain || "" }))));
        list.hidden = false;
        input.setAttribute("aria-expanded", "true");
      } catch { close(); }
    }, 140);
  });
  input.addEventListener("keydown", (event) => {
    const items = [...list.children];
    if (list.hidden || !items.length) return;
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      suggestIndex = (suggestIndex + (event.key === "ArrowDown" ? 1 : -1) + items.length) % items.length;
      items.forEach((item, i) => item.setAttribute("aria-selected", String(i === suggestIndex)));
      input.setAttribute("aria-activedescendant", items[suggestIndex].id);
    } else if (event.key === "Enter" && suggestIndex >= 0) {
      event.preventDefault();
      input.value = items[suggestIndex].firstChild.textContent;
      close();
      search(input.value);
    } else if (event.key === "Escape") {
      close();
    }
  });
  input.addEventListener("blur", () => setTimeout(close, 100));
}

/* ---------------------------------------------------------------- search */
function setNotice(kind, message, spinning = false) {
  const box = $("#notice");
  if (!message) return box.replaceChildren();
  box.replaceChildren(el("div", { class: `notice ${kind}`, role: kind === "error" ? "alert" : "status" },
    spinning ? el("span", { class: "spinner", "aria-hidden": "true" }) : null, el("span", { text: message })));
}

function showSkeleton() {
  $("#overview").hidden = true;
  $("#results-section").hidden = false;
  $("#results").replaceChildren(...Array.from({ length: 6 }, () => el("li", { class: "skeleton", "aria-hidden": "true" })));
  $("#results-title").textContent = "Competitors";
  $("#results-meta").textContent = "";
  $("#line-filter").replaceChildren();
  $("#excluded").hidden = true;
}

async function search(query, { push = true } = {}) {
  query = (query || "").trim();
  if (!query) return;
  clearTimeout(state.pollTimer);
  state.query = query;
  state.polls = 0;
  state.lineFilter.clear();
  state.textFilter = "";
  $("#filter").value = "";
  $("#query").value = query;
  document.querySelector(".page").classList.add("compact");
  if (push) history.pushState({ q: query }, "", `?q=${encodeURIComponent(query)}`);
  document.title = `${query} competitors · Competitor Finder`;
  setNotice("", "");
  showSkeleton();
  await fetchReport(query);
}

async function fetchReport(query) {
  const id = ++state.requestId;
  let response, report;
  try {
    response = await fetch(`/api/search?q=${encodeURIComponent(query)}`);
    report = await response.json();
  } catch {
    if (id !== state.requestId) return;
    $("#results-section").hidden = true;
    return setNotice("error", "Could not reach the server. Check that it is running and try again.");
  }
  if (id !== state.requestId) return; // a newer search started
  if (!response.ok) {
    $("#results-section").hidden = true;
    return setNotice("error", report.error || "Search failed.");
  }
  const running = report.refinement === "running";
  if (running && state.polls < POLL_LIMIT) {
    state.polls += 1;
    state.pollTimer = setTimeout(() => fetchReport(query), POLL_MS);
  }
  if (report.cold_start) {
    $("#results-section").hidden = true;
    $("#overview").hidden = true;
    return setNotice("info", `${query} is not in the data yet. Researching it on the web and building its competitor list; this takes about a minute.`, true);
  }
  if (running) setNotice("info", "Showing results from stored evidence. Live web research is refining this list; it updates automatically.", true);
  else if (report.refinement === "failed") setNotice("warn", "Live research could not complete. Showing results from stored evidence.");
  else setNotice("", "");
  state.report = report;
  render();
}

/* ---------------------------------------------------------------- render */
function avatar(name) {
  let hash = 0;
  for (const ch of name) hash = (hash * 31 + ch.charCodeAt(0)) >>> 0;
  const node = el("span", { class: "avatar", "aria-hidden": "true", text: (name.match(/[A-Za-z0-9]/) || ["?"])[0].toUpperCase() });
  node.style.background = PALETTE[hash % PALETTE.length];
  return node;
}

function renderOverview(target) {
  const lines = [...new Set((target.offerings || []).map((o) => o.name).filter(Boolean))].slice(0, 12);
  const industries = (target.industries || []).slice(0, 8);
  const rows = [];
  if (industries.length) rows.push(el("dt", { text: "Industries" }), el("dd", {}, el("div", { class: "chips" }, industries.map((t) => el("span", { class: "chip", text: t })))));
  if (lines.length) rows.push(el("dt", { text: "Products analysed" }), el("dd", {}, el("div", { class: "chips" }, lines.map((t) => el("span", { class: "chip", text: t })))));
  const overview = $("#overview");
  overview.replaceChildren(
    el("div", { class: "overview-head" }, avatar(target.name),
      el("div", {}, el("h2", { text: target.name }),
        el("div", { class: "sub" }, target.domain ? link(`https://${target.domain}`, target.domain) : "No website on record"))),
    rows.length ? el("dl", { class: "overview-grid" }, rows) : null,
  );
  overview.hidden = false;
}

function lineFilterChips(results) {
  const counts = new Map();
  for (const row of results) for (const line of row.product_lines || []) counts.set(line.line, (counts.get(line.line) || 0) + 1);
  const box = $("#line-filter");
  if (counts.size < 2) return box.replaceChildren();
  const sorted = [...counts.entries()].sort((a, b) => b[1] - a[1]);
  box.replaceChildren(...sorted.map(([line, count]) => el("button", {
    type: "button", class: "chip", "aria-pressed": String(state.lineFilter.has(line)),
    onclick: () => { state.lineFilter.has(line) ? state.lineFilter.delete(line) : state.lineFilter.add(line); renderResults(); lineFilterChips(state.report.results); },
    text: `${line} · ${count}`,
  })));
}

function visibleResults() {
  const text = state.textFilter.toLowerCase();
  return (state.report.results || []).filter((row) => {
    if (text && !`${row.name} ${(row.brands || []).join(" ")} ${row.domain || ""}`.toLowerCase().includes(text)) return false;
    if (state.lineFilter.size && !(row.product_lines || []).some((l) => state.lineFilter.has(l.line))) return false;
    return true;
  });
}

function summaryLine(row) {
  const lines = [...new Set((row.product_lines || []).map((l) => l.line))];
  if (lines.length) return `Competes with ${lines.slice(0, 3).join(", ")}${lines.length > 3 ? ` and ${lines.length - 3} more` : ""}`;
  if (row.sources && row.sources.length) return `Named as an alternative by ${plural(row.sources.length, "independent source")}`;
  return "Overlapping offerings";
}

function detail(row) {
  const parts = [];
  const lines = row.product_lines || [];
  if (lines.length) {
    parts.push(el("div", {}, el("p", { class: "detail-title", text: `Product lines contested (${row.lines_covered} of ${row.lines_total})` }),
      el("div", { class: "chips" }, lines.map((l) => el("span", { class: "chip", text: l.their_offering && l.their_offering !== l.line ? `${l.line} ↔ ${l.their_offering}` : l.line })))));
  }
  const matches = (row.offering_matches || []).filter((m) => m.evidence.some((e) => e.quote));
  if (matches.length) {
    parts.push(el("div", {}, el("p", { class: "detail-title", text: "Evidence" }),
      el("ul", { class: "matches" }, matches.slice(0, 3).map((m) => el("li", { class: "match" },
        el("div", { class: "match-head" }, m.target_offering || "", el("span", { class: "arrow", text: "↔" }), m.candidate_offering || row.name),
        m.evidence.filter((e) => e.quote).map((e) => el("p", { class: "quote" },
          `${e.side === "target" ? state.report.target.name : (e.company || row.name)}: “${e.quote}”`, e.url ? link(e.url, "source") : null)))))));
  }
  if (row.judge && row.judge.shared_job && ["substitute", "partial_overlap"].includes(row.judge.verdict)) {
    parts.push(el("div", {}, el("p", { class: "detail-title", text: "Shared job" }), el("p", { class: "quote", text: `Both let the buyer ${row.judge.shared_job.replace(/\.$/, "")}.` })));
  }
  if (row.sources && row.sources.length) {
    parts.push(el("div", {}, el("p", { class: "detail-title", text: `Independent sources (${row.sources.length})` }),
      el("ul", { class: "sources" }, row.sources.map((url) => el("li", {}, link(url, hostname(url)))))));
  }
  if (!parts.length) parts.push(el("p", { class: "muted", text: row.explanation || "No further evidence recorded." }));
  return el("div", { class: "result-detail" }, parts);
}

function chevron() {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("class", "chevron");
  svg.setAttribute("viewBox", "0 0 20 20");
  svg.setAttribute("aria-hidden", "true");
  const path = document.createElementNS(ns, "path");
  path.setAttribute("d", "M5.2 7.7a.75.75 0 0 1 1.06.02L10 11.6l3.74-3.88a.75.75 0 1 1 1.08 1.04l-4.28 4.44a.75.75 0 0 1-1.08 0L5.18 8.76a.75.75 0 0 1 .02-1.06Z");
  svg.append(path);
  return svg;
}

function resultItem(row) {
  const bar = el("span");
  bar.style.width = `${Math.max(2, Math.min(100, row.score))}%`;
  const item = el("li", { class: "result" });
  const toggle = () => {
    const open = item.classList.toggle("open");
    main.setAttribute("aria-expanded", String(open));
    if (open) item.append(detail(row)); else item.querySelector(".result-detail")?.remove();
  };
  const main = el("div", {
    class: "result-main", role: "button", tabindex: "0", "aria-expanded": "false",
    onclick: (event) => { if (!event.target.closest("a")) toggle(); },
    onkeydown: (event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); toggle(); } },
  },
  el("span", { class: "rank", text: String(row.rank) }),
  avatar(row.name),
  el("div", {},
    el("div", { class: "name-line" }, el("span", { class: "name", text: row.name }),
      row.domain ? link(`https://${row.domain}`, row.domain) : null,
      row.brands && row.brands.length ? el("span", { class: "brands", text: `incl. ${row.brands.join(", ")}` }) : null),
    el("div", { class: "why", text: summaryLine(row), title: summaryLine(row) })),
  el("div", { class: "strength", "aria-label": `Match strength ${Math.round(row.score)} out of 100` },
    el("div", { class: "strength-label" }, el("span", { text: "Match strength" }), el("span", { class: "strength-value", text: String(Math.round(row.score)) })),
    el("div", { class: "bar" }, bar)),
  chevron());
  item.append(main);
  return item;
}

function renderResults() {
  const rows = visibleResults();
  const total = (state.report.results || []).length;
  $("#results-meta").textContent = rows.length === total ? plural(total, "company", "companies") : `${rows.length} of ${total} shown`;
  $("#results").replaceChildren(...(rows.length ? rows.map(resultItem) : [el("li", { class: "empty", text: total ? "No competitors match this filter." : "No competitors found with enough evidence." })]));
}

function renderExcluded(rejected) {
  const box = $("#excluded");
  const rows = (rejected || []).filter((r) => EXCLUSION_REASONS[(r.reasons || [])[0]]);
  if (!rows.length) { box.hidden = true; return; }
  $("#excluded-summary").textContent = `${plural(rows.length, "company", "companies")} considered and excluded`;
  $("#excluded-list").replaceChildren(...rows.map((r) => el("li", {}, el("strong", { text: r.name }), ` — ${EXCLUSION_REASONS[r.reasons[0]]}`)));
  box.hidden = false;
}

function render() {
  const report = state.report;
  renderOverview(report.target);
  $("#results-section").hidden = false;
  $("#results-title").textContent = `Top competitors of ${report.target.name}`;
  lineFilterChips(report.results || []);
  renderResults();
  renderExcluded(report.rejected);
}

/* ---------------------------------------------------------------- export + share */
function exportCsv() {
  if (!state.report) return;
  const quote = (value) => `"${String(value ?? "").replace(/"/g, '""')}"`;
  const header = ["Rank", "Company", "Website", "Match strength", "Product lines contested", "Includes", "Independent sources"];
  const lines = visibleResults().map((row) => [row.rank, row.name, row.domain || "", Math.round(row.score),
    [...new Set((row.product_lines || []).map((l) => l.line))].join("; "), (row.brands || []).join("; "), (row.sources || []).join(" ")].map(quote).join(","));
  const blob = new Blob([[header.map(quote).join(","), ...lines].join("\n")], { type: "text/csv" });
  const anchor = el("a", { href: URL.createObjectURL(blob), download: `${state.report.target.name.replace(/[^\w-]+/g, "_")}_competitors.csv` });
  document.body.append(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(anchor.href);
}

async function copyLink(button) {
  try {
    await navigator.clipboard.writeText(location.href);
    button.textContent = "Copied";
  } catch {
    button.textContent = "Copy failed";
  }
  setTimeout(() => { button.textContent = "Copy link"; }, 1500);
}

/* ---------------------------------------------------------------- boot */
document.addEventListener("DOMContentLoaded", () => {
  setupSuggestions();
  $("#search-form").addEventListener("submit", (event) => { event.preventDefault(); $("#suggestions").hidden = true; search($("#query").value); });
  $("#filter").addEventListener("input", (event) => { state.textFilter = event.target.value.trim(); if (state.report) renderResults(); });
  $("#export").addEventListener("click", exportCsv);
  $("#copy-link").addEventListener("click", (event) => copyLink(event.currentTarget));
  window.addEventListener("popstate", () => {
    const q = new URLSearchParams(location.search).get("q");
    if (q) search(q, { push: false });
  });
  const initial = new URLSearchParams(location.search).get("q");
  if (initial) search(initial, { push: false }); else $("#query").focus();
});
