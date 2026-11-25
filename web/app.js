const query = document.querySelector('#q');
const suggestions = document.querySelector('#ac');
const form = document.querySelector('#search-form');
const submit = document.querySelector('#go');
const banner = document.querySelector('#banner');
const progress = document.querySelector('.prog');
const message = document.querySelector('#msg');
let items = [];
let selected = -1;
let searchTimer;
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

function renderList(id, countId, rows) {
  const list = document.querySelector(id);
  document.querySelector(countId).textContent = `${rows.length} / 25`;
  list.replaceChildren();
  if (!rows.length) {
    const empty = document.createElement('div');
    empty.className = 'empty';
    empty.textContent = 'No qualifying companies yet.';
    list.append(empty);
    return;
  }
  rows.forEach(row => {
    const item = document.createElement('div');
    item.className = 'item' + (row.rank <= 3 ? ' top' : '');
    const rank = document.createElement('div');
    rank.className = 'rank';
    rank.textContent = row.rank;
    const content = document.createElement('div');
    const name = document.createElement('span');
    name.className = 'name';
    name.textContent = row.name;
    content.append(name);
    if (row.confidence === 'low') {
      const chip = document.createElement('span');
      chip.className = 'chip';
      chip.textContent = 'low confidence';
      content.append(chip);
    }
    const explanation = document.createElement('div');
    explanation.className = 'ex';
    explanation.textContent = row.explanation;
    const scorebar = document.createElement('div');
    scorebar.className = 'scorebar';
    const track = document.createElement('div');
    track.className = 'track';
    const bar = document.createElement('i');
    const score = Number(row.score) || 0;
    bar.style.width = `${Math.max(0, Math.min(100, score * 100))}%`;
    track.append(bar);
    const value = document.createElement('span');
    value.className = 'val';
    value.textContent = score.toFixed(3);
    scorebar.append(track, value);
    content.append(explanation, scorebar);
    item.append(rank, content);
    list.append(item);
  });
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
  renderList('#biz', '#bcount', data.business);
  renderList('#tal', '#tcount', data.talent);
  setBanner(data.blocker, data.status === 'error');
  if (data.status === 'running') {
    setTimeout(() => poll(id).catch(showError), 650);
  } else {
    submit.disabled = false;
    progress.hidden = true;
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
  const company = query.value.trim();
  if (!company) {
    query.focus();
    return;
  }
  ++searchVersion;
  hideSuggestions();
  submit.disabled = true;
  setBanner('');
  renderList('#biz', '#bcount', []);
  renderList('#tal', '#tcount', []);
  document.querySelector('#results-title').textContent = company;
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
