const query = document.querySelector('#q');
const suggestions = document.querySelector('#ac');
const form = document.querySelector('#search-form');
const submit = document.querySelector('#go');
const banner = document.querySelector('#banner');
const progress = document.querySelector('.prog');
const message = document.querySelector('#msg');
const resultLists = {
  business: {list: document.querySelector('#biz'), count: document.querySelector('#bcount')},
  talent: {list: document.querySelector('#tal'), count: document.querySelector('#tcount')}
};
const initialResultCount = 25;
const revealIntervalMs = 20_000;
let items = [];
let selected = -1;
let searchTimer;
let revealTimer;
let searchVersion = 0;

const verificationPanel = document.querySelector('#business-verification');
const verificationStatus = document.querySelector('#verification-status');
const verificationQuery = document.querySelector('#verification-query');
const verificationMore = document.querySelector('#verification-more');
const verificationPageSize = 25;
let verificationCandidates = [];
let verificationLimit = verificationPageSize;

function setVerification(audit) {
  verificationCandidates = audit?.candidates || [];
  verificationLimit = verificationPageSize;
  verificationStatus.value = 'excluded';
  verificationQuery.value = '';
  verificationPanel.open = false;
  verificationPanel.hidden = !audit;
  if (!audit) return;
  const {verified, rejected, unverified, scoped_only = 0} = audit.counts;
  document.querySelector('#verification-summary').textContent =
    `Business verification · ${verified} verified · ${scoped_only} scoped substitutes · ${rejected} rejected · ${unverified} unverified`;
}

function renderVerification() {
  if (!verificationPanel.open) return;
  const status = verificationStatus.value;
  const query = verificationQuery.value.trim().toLowerCase();
  const matches = verificationCandidates.filter(row =>
    (status === 'excluded' ? row.status !== 'verified' : row.status === status) &&
    row.name.toLowerCase().includes(query)
  );
  const list = document.querySelector('#verification-rows');
  list.replaceChildren();
  for (const row of matches.slice(0, verificationLimit)) {
    const item = document.createElement('li');
    const name = document.createElement('strong');
    name.textContent = row.name;
    item.append(name, document.createTextNode(` · ${row.status.replaceAll('_', ' ')}. ${row.explanation}`));
    for (const [index, source] of (row.source_urls || []).entries()) {
      if (!/^https?:\/\//i.test(source)) continue;
      const link = document.createElement('a');
      link.href = source;
      link.textContent = `Source ${index + 1}`;
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
      item.append(document.createTextNode(' '), link);
    }
    for (const lead of row.discovery_sources || []) {
      const label = lead.route.replaceAll('_', ' ');
      if (!lead.source_url || !/^https?:\/\//i.test(lead.source_url)) {
        item.append(document.createTextNode(` · ${label}`));
        continue;
      }
      const link = document.createElement('a');
      link.href = lead.source_url;
      link.textContent = label;
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
      item.append(document.createTextNode(' · '), link);
    }
    list.append(item);
  }
  document.querySelector('#verification-count').textContent =
    `Showing ${Math.min(matches.length, verificationLimit)} of ${matches.length} decisions.`;
  verificationMore.hidden = matches.length <= verificationLimit;
}

verificationPanel.addEventListener('toggle', renderVerification);
for (const field of [verificationStatus, verificationQuery]) {
  field.addEventListener('input', () => {
    verificationLimit = verificationPageSize;
    renderVerification();
  });
}
verificationMore.addEventListener('click', () => {
  verificationLimit += verificationPageSize;
  renderVerification();
});

const businessScopeControl = document.querySelector('#business-scope-control');
const businessScopeSelect = document.querySelector('#business-scope');
let businessScopes = [];
let overallBusiness = [];

function setBusinessScopes(scopes = []) {
  businessScopes = scopes;
  businessScopeSelect.replaceChildren(new Option('Company', ''));
  const labels = {business_unit: 'Business line', product: 'Product', feature: 'Feature'};
  for (const [index, scope] of scopes.entries()) {
    const type = labels[scope.kind] || 'Business line';
    businessScopeSelect.append(new Option(`${type} · ${scope.label} (${scope.count})`, String(index)));
  }
  businessScopeControl.hidden = !scopes.length;
}

businessScopeSelect.addEventListener('change', () => {
  const scope = businessScopeSelect.value === '' ? null : businessScopes[Number(businessScopeSelect.value)];
  renderList('business', scope ? scope.results : overallBusiness);
});

function hideSuggestions() {
  suggestions.hidden = true;
  query.setAttribute('aria-expanded', 'false');
  query.removeAttribute('aria-activedescendant');
  selected = -1;
}

function showSuggestions(list) {
  items = list;
  selected = -1;
  suggestions.replaceChildren();
  list.forEach((item, index) => {
    const option = document.createElement('div');
    option.id = `suggestion-${index}`;
    option.setAttribute('role', 'option');
    option.setAttribute('aria-selected', 'false');
    option.textContent = item.name;
    option.addEventListener('click', () => {
      query.value = item.name;
      hideSuggestions();
      query.focus();
    });
    suggestions.append(option);
  });
  suggestions.hidden = !list.length;
  query.setAttribute('aria-expanded', String(Boolean(list.length)));
}

function setBanner(text, isError = false) {
  banner.textContent = text || '';
  banner.classList.toggle('err', isError);
  banner.hidden = !text;
}

query.addEventListener('input', () => {
  clearTimeout(searchTimer);
  const version = ++searchVersion;
  const value = query.value.trim();
  hideSuggestions();
  if (!value) return;
  searchTimer = setTimeout(async () => {
    try {
      const response = await fetch('/api/search?q=' + encodeURIComponent(value));
      if (!response.ok) throw new Error('Search unavailable');
      const list = await response.json();
      if (version === searchVersion) showSuggestions(list);
    } catch {
      if (version === searchVersion) setBanner('Company search is unavailable. Please try again.', true);
    }
  }, 140);
});

query.addEventListener('keydown', event => {
  if (event.key === 'Escape') {
    hideSuggestions();
    return;
  }
  if (suggestions.hidden || !items.length) return;
  if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
    event.preventDefault();
    selected = (selected + (event.key === 'ArrowDown' ? 1 : items.length - 1)) % items.length;
    [...suggestions.children].forEach((child, index) => child.setAttribute('aria-selected', String(index === selected)));
    query.setAttribute('aria-activedescendant', `suggestion-${selected}`);
    suggestions.children[selected].scrollIntoView({block: 'nearest'});
  } else if (event.key === 'Enter' && selected >= 0) {
    event.preventDefault();
    query.value = items[selected].name;
    hideSuggestions();
  }
});

document.addEventListener('click', event => {
  if (!suggestions.contains(event.target) && event.target !== query) hideSuggestions();
});

function formatItems(items) {
  if (!Array.isArray(items) || !items.length) return null;
  return items.map(item => String(item).replace(/^\d+\.\d+\.\d+-pilot\//, '').replaceAll('_', ' ').replaceAll('-', ' ')).join(', ');
}

function formatScore(value) {
  return typeof value === 'number' && Number.isFinite(value) ? value.toFixed(3) : null;
}

function resultCard(track, row) {
  const item = document.createElement('div');
  item.className = 'item' + (row.rank <= 3 ? ' top' : '');
  const rank = document.createElement('div');
  rank.className = 'rank';
  rank.textContent = row.rank;
  const content = document.createElement('div');
  const heading = document.createElement('div');
  heading.className = 'item-heading';
  const name = document.createElement('span');
  name.className = 'name';
  const parent = track === 'business' ? row.features?.parent_company : null;
  const brands = row.features?.verified_brands?.join(', ') || row.name;
  name.textContent = parent ? `${parent} · ${brands}` : row.name;
  const score = document.createElement('span');
  score.className = 'score';
  score.textContent = track === 'business' && row.features?.portfolio_coverage != null
    ? `Documented offering coverage ${Math.round(row.score * 100)}%`
    : `Score ${Number(row.score || 0).toFixed(3)}`;
  heading.append(name, score);
  content.append(heading);
  const explanation = document.createElement('p');
  explanation.className = 'ex';
  explanation.textContent = row.explanation || '';
  content.append(explanation);

  const features = row.features || {};
  const relationshipLabels = {
    multi_line_competitor: 'Multi-line competitor',
    product_line_competitor: 'Product-line competitor',
    infrastructure_substitute: 'Infrastructure substitute',
    functional_substitute: 'Functional substitute',
    feature_overlap: 'Feature overlap'
  };
  const evidenceLabels = {
    first_party_product_evidence: 'First-party product evidence',
    product_evidence_and_competitor_disclosure: 'Product evidence and competitor disclosure'
  };
  const detailRows = track === 'business' ? [
    ['Relationship', relationshipLabels[features.relationship] || null],
    ['Evidence basis', evidenceLabels[features.relationship_evidence?.basis] || null],
    ['Buyer evidence', features.buyer_evidence || null],
    ['Shared offerings', formatItems(features.shared_offerings)],
    ['Business lines', features.business_lines?.map(line => line.label).join(', ') || null],
    ['Offering overlap', formatScore(features.offering_overlap)],
    ['Buyer type compatibility', formatScore(features.customer_sim)],
    ['Buyer segment overlap', formatScore(features.buyer_segment_overlap)],
    ['Market evidence', features.market_status || formatScore(features.market_overlap)],
    ['BM25 text match', formatScore(features.bm25)],
    ['Text similarity', formatScore(features.cosine)]
  ] : [
    ['Shared skills', formatItems(features.shared_skills)],
    ['Skill overlap', formatScore(features.skill_overlap)],
    ['Role mix similarity', formatScore(features.role_sim)],
    ['Seniority similarity', formatScore(features.seniority_sim)],
    ['Profile text similarity', formatScore(features.cosine)]
  ];
  detailRows.push(
    ['Dense similarity', formatScore(features.dense_cosine)],
    [track === 'business' ? 'Cross-encoder text relevance' : 'Cross-encoder relevance', formatScore(features.cross_encoder)]
  );
  const details = document.createElement('dl');
  details.className = 'details';
  detailRows.forEach(([label, value]) => {
    if (value === null) return;
    const detail = document.createElement('div');
    const term = document.createElement('dt');
    const description = document.createElement('dd');
    term.textContent = label;
    description.textContent = value;
    detail.append(term, description);
    details.append(detail);
  });
  content.append(details);
  if (track === 'business' && features.verified_offerings?.length) {
    const evidence = document.createElement('details');
    const summary = document.createElement('summary');
    summary.textContent = 'Verified products and sources';
    const pairs = document.createElement('ul');
    for (const pair of features.verified_offerings) {
      const line = document.createElement('li');
      for (const [index, product, url] of [
        [0, pair.input_product, pair.input_source_url],
        [1, pair.candidate_product, pair.candidate_source_url],
      ]) {
        if (index) line.append(document.createTextNode(' ↔ '));
        if (url && /^https?:\/\//i.test(url)) {
          const link = document.createElement('a');
          link.href = url;
          link.textContent = product || pair.offering;
          link.target = '_blank';
          link.rel = 'noopener noreferrer';
          line.append(link);
        } else {
          line.append(document.createTextNode(product || pair.offering));
        }
      }
      if (pair.documented_workloads?.length) {
        line.append(document.createTextNode(` · ${formatItems(pair.documented_workloads)}`));
        for (const [label, url] of [
          ['Target workload source', pair.input_workload_source_url],
          ['Candidate workload source', pair.candidate_workload_source_url]
        ]) {
          if (!url || !/^https?:\/\//i.test(url)) continue;
          const link = document.createElement('a');
          link.href = url;
          link.textContent = label;
          link.target = '_blank';
          link.rel = 'noopener noreferrer';
          line.append(document.createTextNode(' · '), link);
        }
      }
      pairs.append(line);
    }
    for (const url of features.relationship_evidence?.disclosure_urls || []) {
      if (!/^https?:\/\//i.test(url)) continue;
      const line = document.createElement('li');
      const link = document.createElement('a');
      link.href = url;
      link.textContent = 'Competitor disclosure';
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
      line.append(link);
      pairs.append(line);
    }
    evidence.append(summary, pairs);
    content.append(evidence);
  }
  item.append(rank, content);
  return item;
}

function updateCount(track, size) {
  const {count} = resultLists[track];
  const label = size > initialResultCount ? `${size} shown` : `${size} / ${initialResultCount}`;
  if (count.textContent !== label) count.textContent = label;
}

function renderList(track, rows) {
  const {list} = resultLists[track];
  updateCount(track, rows.length);
  if (rows.length) {
    list.replaceChildren(...rows.map(row => resultCard(track, row)));
  } else {
    const empty = document.createElement('div');
    empty.className = 'empty';
    empty.textContent = 'No qualifying companies yet.';
    list.replaceChildren(empty);
  }
}

function scheduleAdditionalResults(additional = {}) {
  const tracks = Object.keys(resultLists);
  const rounds = Math.max(...tracks.map(track => additional[track]?.length ?? 0));
  if (!rounds) return;

  let offset = 0;
  function revealNext() {
    for (const track of tracks) {
      const row = additional[track]?.[offset];
      if (row) {
        if (track === 'business') {
          overallBusiness.push(row);
          if (businessScopeSelect.value) continue;
        }
        resultLists[track].list.append(resultCard(track, row));
        updateCount(track, row.rank);
      }
    }
    if (++offset < rounds) revealTimer = setTimeout(revealNext, revealIntervalMs);
  }
  revealTimer = setTimeout(revealNext, revealIntervalMs);
}

async function poll(id) {
  const response = await fetch('/api/run?id=' + encodeURIComponent(id));
  if (!response.ok) throw new Error('Unable to load the search status.');
  const data = await response.json();
  document.querySelector('#pbar').style.width = `${Math.round((data.progress || 0) * 100)}%`;
  message.textContent = data.status === 'done' ? 'Search complete.'
    : data.status === 'incomplete' ? 'Search complete. At least one list has fewer than 25 qualifying matches.'
    : data.status === 'blocked' ? 'Search blocked.'
    : data.status === 'error' ? 'Search failed.' : 'Working — ' + (data.stage || 'searching');
  overallBusiness = [...data.business];
  renderList('business', overallBusiness);
  renderList('talent', data.talent);
  setBanner(data.blocker, data.status === 'error');
  if (data.status === 'running') {
    setTimeout(() => poll(id).catch(showError), 650);
  } else {
    submit.disabled = false;
    progress.hidden = true;
    setVerification(data.business_verification);
    setBusinessScopes(data.business_scopes);
    showTargetEvidence(data.target_evidence);
    scheduleAdditionalResults(data.additional);
  }
}

function showTargetEvidence(evidence) {
  const summary = document.querySelector('#target-evidence');
  if (!evidence) {
    summary.hidden = true;
    return;
  }
  const products = evidence.primary_products.length;
  const parts = [evidence.portfolio_status === 'documented'
    ? `Reviewed business lines documented across ${products} primary product(s).`
    : `Company-wide evidence is incomplete. ${products} primary product(s) documented.`];
  const missing = [...evidence.missing_business_lines, ...(evidence.missing_workflows || [])];
  if (missing.length) {
    parts.push(`Missing primary offering evidence for ${missing.map(line => line.replaceAll('-', ' ')).join(', ')}.`);
  }
  if (evidence.lookup_status === 'unavailable') {
    parts.push('The target lookup was unavailable. Current saved evidence remains usable.');
  } else if (evidence.lookup_status === 'no_evidence') {
    parts.push('The target lookup returned no additional usable evidence.');
  }
  if (evidence.scope.kind !== 'company' && evidence.scope.label) {
    parts.unshift(`Comparing ${evidence.scope.label}.`);
  }
  summary.textContent = parts.join(' ');
  summary.hidden = false;
}

function showError(error) {
  setBanner(error.message || 'The search could not be completed. Please try again.', true);
  message.textContent = 'Search unavailable.';
  submit.disabled = false;
  progress.hidden = true;
}

form.addEventListener('submit', async event => {
  event.preventDefault();
  if (submit.disabled) return;
  const company = query.value.trim();
  if (!company) {
    query.focus();
    return;
  }
  clearTimeout(revealTimer);
  ++searchVersion;
  hideSuggestions();
  submit.disabled = true;
  setBanner('');
  setVerification(null);
  setBusinessScopes();
  showTargetEvidence(null);
  overallBusiness = [];
  renderList('business', []);
  renderList('talent', []);
  document.querySelector('#results-title').textContent = `Results for ${company}`;
  progress.hidden = false;
  document.querySelector('#pbar').style.width = '0%';
  message.textContent = 'Starting search…';
  try {
    const response = await fetch('/api/find', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({company})
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || 'Unable to start search.');
    await poll(data.run_id);
  } catch (error) {
    showError(error);
  }
});
