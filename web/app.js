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
  name.textContent = row.name;
  const score = document.createElement('span');
  score.className = 'score';
  score.textContent = `Score ${Number(row.score || 0).toFixed(3)}`;
  heading.append(name, score);
  content.append(heading);
  const explanation = document.createElement('p');
  explanation.className = 'ex';
  explanation.textContent = row.explanation || '';
  content.append(explanation);

  const features = row.features || {};
  const detailRows = track === 'business' ? [
    ['Shared offerings', formatItems(features.shared_offerings)],
    ['Offering overlap', formatScore(features.offering_overlap)],
    ['Customer compatibility', formatScore(features.customer_sim)],
    ['Market overlap', formatScore(features.market_overlap)],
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
    ['Cross-encoder relevance', formatScore(features.cross_encoder)]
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
  renderList('business', data.business);
  renderList('talent', data.talent);
  setBanner(data.blocker, data.status === 'error');
  if (data.status === 'running') {
    setTimeout(() => poll(id).catch(showError), 650);
  } else {
    submit.disabled = false;
    progress.hidden = true;
    scheduleAdditionalResults(data.additional);
  }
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
