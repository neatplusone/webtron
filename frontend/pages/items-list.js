/* Webtron — Items list page */

import { api, esc, fmtDate, truncate, toast, statusBadge, trackingModeBadge, relativeTime, describeCron, checkWithProgress } from '../lib.js';

// Mode comes from the route (#items / #prices / #content); the rest survives re-renders
// (Check now, Pause, bulk moves) and navigation within the tab.
const _STATE_KEY = 'webtron_items_filters';
const _itemFilters = { mode: 'all', grouped: 'all', search: '', sort: 'checked-desc' };
const _MODE_HASH = { all: 'items', price: 'prices', content: 'content' };

function loadFilters() {
  try { Object.assign(_itemFilters, JSON.parse(sessionStorage.getItem(_STATE_KEY)) || {}); } catch (e) { /* ignore */ }
}

function saveFilters() {
  const { grouped, search, sort } = _itemFilters;
  try { sessionStorage.setItem(_STATE_KEY, JSON.stringify({ grouped, search, sort })); } catch (e) { /* ignore */ }
}

export async function render(app, opts = {}) {
  loadFilters();
  _itemFilters.mode = opts.tracking_mode || 'all';
  const params = new URLSearchParams();
  if (opts.has_alerts) params.set('has_alerts', 'true');
  const qs = params.toString();
  const [items, summaries, groups] = await Promise.all([
    api('/items' + (qs ? '?' + qs : '')),
    api('/items/price-summaries?since=' + encodeURIComponent(new Date(Date.now() - 30 * 86400000).toISOString())),
    api('/groups'),
  ]);

  const title = opts.title || 'All Items';
  const activeMode = opts.tracking_mode || 'all';

  if (!items.length) {
    app.innerHTML = `
      <div class="page-title">${esc(title)}</div>
      <div class="card"><div class="empty-state">
        <p>No items found</p>
        <a href="#add" class="btn">+ Add your first item</a>
      </div></div>`;
    return;
  }

  const activeCount = items.filter(i => i.active).length;
  const priceCount = items.filter(i => i.tracking_mode === 'price' || (!i.tracking_mode)).length;
  const contentCount = items.filter(i => i.tracking_mode === 'content' || i.tracking_mode === 'image').length;
  const groupedCount = items.filter(i => i.group_id).length;
  const ungroupedCount = items.length - groupedCount;

  app.innerHTML = `
    <div class="page-title" style="display:flex;align-items:center;gap:0.75rem;">${esc(title)}
      <button class="btn btn-secondary btn-small" onclick="recheckAll(this)" title="Checks every active item, whatever the filters show" ${activeCount ? '' : 'disabled'}>Recheck ${activeCount} active</button>
    </div>
    <div class="card">
      <div class="filter-bar" id="filter-bar-mode">
        <button class="filter-btn${activeMode === 'all' ? ' active' : ''}" onclick="filterItems('mode','all',this)">All (${items.length})</button>
        <button class="filter-btn${activeMode === 'price' ? ' active' : ''}" onclick="filterItems('mode','price',this)">Prices (${priceCount})</button>
        <button class="filter-btn${activeMode === 'content' ? ' active' : ''}" onclick="filterItems('mode','content',this)">Content (${contentCount})</button>
      </div>
      <div class="filter-bar" id="filter-bar-grouped">
        ${[['all', 'All'], ['grouped', `Grouped (${groupedCount})`], ['ungrouped', `Ungrouped (${ungroupedCount})`]].map(([v, label]) =>
          `<button class="filter-btn${_itemFilters.grouped === v ? ' active' : ''}" onclick="filterItems('grouped','${v}',this)">${label}</button>`).join('')}
      </div>
      <div class="search-sort-bar">
        <input type="search" id="item-search" placeholder="Search items..." aria-label="Search items" value="${esc(_itemFilters.search)}" oninput="searchItems(this.value)">
        <select id="item-sort" aria-label="Sort items" onchange="sortItems(this.value)"></select>
      </div>
      <label class="bulk-select-all" onclick="event.stopPropagation()"><input type="checkbox" onchange="toggleSelectAll(this)"><span class="check-box"></span> Select all</label>
      ${items.map(item => `
    <div class="item-card${item.active ? '' : ' paused'}" data-mode="${item.tracking_mode === 'content' || item.tracking_mode === 'image' ? 'content' : 'price'}" data-grouped="${item.group_id ? 'true' : 'false'}" data-name="${esc((item.name || item.url).toLowerCase())}" data-url="${esc(item.url.toLowerCase())}" data-value="${parseFloat(item.last_value) || 0}" data-checked="${item.last_checked_at || ''}" data-changed="${item.last_changed_at || ''}" data-created="${item.created_at || ''}" data-change="${summaries[item.id]?.pct_change || 0}" data-last-change="${item.last_pct_change ?? 0}">
      <a href="#item/${item.id}" class="item-card-link" aria-label="${esc(item.name || item.url)}"></a>
      <label class="item-check-wrap"><input type="checkbox" class="item-check" value="${item.id}" data-group-id="${esc(item.group_id || '')}" aria-label="Select ${esc(item.name || item.url)}" onchange="updateBulkBar()"><span class="check-box"></span></label>
      <div class="item-info">
        <div class="item-name">${esc(item.name || item.url)} ${trackingModeBadge(item)}</div>
        <div class="item-url">${esc(item.url)}</div>
        <div class="extractor-badge">${esc(item.fetcher_mode)}${item.last_extra?.extractor ? ` · ${esc(item.last_extra.extractor)}` : ''} · <span title="${esc(item.check_schedule || 'No schedule: checked only when you ask')}">${esc(item.active ? describeCron(item.check_schedule) : 'Paused')}</span></div>
      </div>
      <div class="item-meta">
        <div class="item-value">${item.tracking_mode === 'image' ? (item.last_extra?.image_similarity != null ? `Similarity: ${(item.last_extra.image_similarity * 100).toFixed(1)}%` : (item.last_value ? 'Screenshot captured' : '—')) : item.tracking_mode === 'content' ? (item.last_value ? esc(truncate(item.last_value.replace(/\n/g, ' '), 60)) : '—') : (item.last_value !== null ? esc(item.last_value) : '—')}${item.tracking_mode === 'price' && item.last_extra?.currency ? ` <span class="currency-code">${esc(item.last_extra.currency)}</span>` : ''}</div>
        ${item.tracking_mode === 'price' ? (() => { const s = summaries[item.id]; if (!s || s.pct_change == null || Math.abs(s.pct_change) < 0.01) return ''; const up = s.diff > 0; return `<span class="price-change ${up ? 'up' : 'down'}">${up ? '\u2191' : '\u2193'} ${up ? '+' : ''}${s.diff.toFixed(2)} (${up ? '+' : ''}${s.pct_change.toFixed(1)}%) 30d</span>`; })() : (item.last_changed_at ? `<span class="content-change-badge">Changed ${relativeTime(item.last_changed_at)}</span>` : '')}
        ${item.last_extra?.stock
          ? `<div class="item-stock">${esc(item.last_extra.stock)} in stock</div>`
          : item.last_extra?.availability
            ? `<div class="item-stock">${esc(item.last_extra.availability)}</div>`
            : ''}
        <div class="item-checked">${fmtDate(item.last_checked_at)}</div>
        ${statusBadge(item)}
      </div>
      <div class="item-actions">
        <button class="copy-api-btn" title="Copy API URL" aria-label="Copy API URL" onclick="copyApiUrl(${item.id}, this)"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg></button>
        <button class="menu-btn" aria-label="Actions for ${esc(item.name || item.url)}" aria-haspopup="true" aria-expanded="false" onclick="toggleMenu(this)">⋮</button>
        <div class="menu-dropdown">
          <a href="${esc(item.url)}" target="_blank" rel="noopener">Open link ↗</a>
          <button onclick="checkItem(${item.id}); this.closest('.menu-dropdown').style.display='none'">Check now</button>
          <button onclick="togglePause(${item.id}, ${item.active}); this.closest('.menu-dropdown').style.display='none'">${item.active ? 'Pause' : 'Resume'}</button>
          <a href="#item/${item.id}/edit">Edit</a>
          <button onclick="deleteItem(${item.id}); this.closest('.menu-dropdown').style.display='none'" class="menu-danger">Delete</button>
        </div>
      </div>
    </div>
  `).join('')}</div>
    <div class="bulk-bar" id="bulk-bar" style="display:none">
      <span id="bulk-count">0 selected</span>
      <button class="btn btn-small" onclick="checkSelected(this)">Check selected</button>
      <select id="bulk-group" class="bulk-select" aria-label="Group to move selected items to" onchange="bulkGroupChanged(this)">
        ${groups.length ? '' : '<option value="" selected>Choose group…</option>'}
        ${groups.map(g => `<option value="${g.id}">${esc(g.name)}</option>`).join('')}
        <option value="__new">+ New group…</option>
      </select>
      <button class="btn btn-small" id="bulk-move-btn" onclick="bulkSetGroup(document.getElementById('bulk-group').value)" ${!groups.length ? 'disabled' : ''}>Move to group</button>
      <button class="btn btn-secondary btn-small" id="bulk-remove-btn" onclick="bulkSetGroup(null)" disabled>Remove from group</button>
    </div>`;

  _lastBulkGroup = groups.length ? String(groups[0].id) : '';
  // Restore sort options for the mode, then apply filters and the selected sort.
  updateSortOptions(activeMode);
  applyItemFilters();
}

// ── Filtering / Sorting / Search ─────────────────────────────────────────────

function filterItems(dimension, value, btn) {
  _itemFilters[dimension] = value;
  if (btn) {
    const bar = btn.closest('.filter-bar');
    bar.querySelectorAll('.filter-btn').forEach(b => b.classList.remove('active'));
    btn.classList.add('active');
  }
  if (dimension === 'mode') {
    // Keep the URL in step with the filter without re-rendering (no hashchange).
    history.replaceState(null, '', '#' + _MODE_HASH[value]);
    updateSortOptions(value);
  }
  saveFilters();
  applyItemFilters();
}

const _allSortOptions = [
  { value: 'checked-desc', label: 'Recently checked' },
  { value: 'recent-changed', label: 'Recently changed' },
  { value: 'recent-up', label: 'Recently increased', priceOnly: true },
  { value: 'recent-down', label: 'Recently decreased', priceOnly: true },
  { value: 'name-asc', label: 'Name A\u2192Z' },
  { value: 'name-desc', label: 'Name Z\u2192A' },
  { value: 'price-desc', label: 'Highest price', priceOnly: true },
  { value: 'price-asc', label: 'Lowest price', priceOnly: true },
  { value: 'change-desc', label: 'Biggest increase (30d)', priceOnly: true },
  { value: 'change-asc', label: 'Biggest decrease (30d)', priceOnly: true },
  { value: 'checked-asc', label: 'Least recently checked' },
  { value: 'created-desc', label: 'Newest' },
  { value: 'created-asc', label: 'Oldest' },
];

function updateSortOptions(mode) {
  const select = document.getElementById('item-sort');
  if (!select) return;
  const options = _allSortOptions.filter(o => mode !== 'content' || !o.priceOnly);
  const current = options.some(o => o.value === _itemFilters.sort) ? _itemFilters.sort : 'checked-desc';
  select.innerHTML = options
    .map(o => `<option value="${o.value}"${o.value === current ? ' selected' : ''}>${o.label}</option>`)
    .join('');
  sortItems(current);
}

function searchItems(query) {
  _itemFilters.search = query;
  saveFilters();
  applyItemFilters();
}

function sortItems(sortKey) {
  _itemFilters.sort = sortKey;
  saveFilters();
  const container = document.querySelector('.card');
  if (!container) return;
  const cards = [...container.querySelectorAll('.item-card[data-mode]')];
  const bulkBar = container.querySelector('.bulk-bar');
  const [field, dir] = sortKey.split('-');
  const asc = dir === 'asc';

  if (field === 'recent') {
    const byRecent = (a, b) => (b.dataset.changed || '').localeCompare(a.dataset.changed || '');
    const match = c => {
      const justChanged = c.dataset.changed && c.dataset.changed === c.dataset.checked;
      if (dir === 'changed') return justChanged;
      const ch = parseFloat(c.dataset.lastChange) || 0;
      if (dir === 'up') return justChanged && ch > 0;
      if (dir === 'down') return justChanged && ch < 0;
      return false;
    };
    const changed = cards.filter(match).sort(byRecent);
    const rest = cards.filter(c => !match(c)).sort(byRecent);
    [changed, rest].flat().forEach(c => container.insertBefore(c, bulkBar));
    return;
  }

  cards.sort((a, b) => {
    let av, bv;
    if (field === 'name') { av = a.dataset.name; bv = b.dataset.name; return asc ? av.localeCompare(bv) : bv.localeCompare(av); }
    if (field === 'price' || field === 'value') { av = parseFloat(a.dataset.value) || 0; bv = parseFloat(b.dataset.value) || 0; }
    else if (field === 'checked') { av = a.dataset.checked; bv = b.dataset.checked; return asc ? av.localeCompare(bv) : bv.localeCompare(av); }
    else if (field === 'created') { av = a.dataset.created; bv = b.dataset.created; return asc ? av.localeCompare(bv) : bv.localeCompare(av); }
    else if (field === 'change') { av = parseFloat(a.dataset.change) || 0; bv = parseFloat(b.dataset.change) || 0; }
    else { return 0; }
    return asc ? av - bv : bv - av;
  });
  cards.forEach(c => container.insertBefore(c, bulkBar));
}

function applyItemFilters() {
  document.querySelectorAll('.card .item-card[data-mode]').forEach(card => {
    const modeMatch = _itemFilters.mode === 'all' || card.dataset.mode === _itemFilters.mode;
    const groupMatch = _itemFilters.grouped === 'all'
      || (_itemFilters.grouped === 'grouped' && card.dataset.grouped === 'true')
      || (_itemFilters.grouped === 'ungrouped' && card.dataset.grouped === 'false');
    const q = _itemFilters.search.toLowerCase().trim();
    const searchMatch = !q
      || (card.dataset.name && card.dataset.name.includes(q))
      || (card.dataset.url && card.dataset.url.includes(q));
    card.style.display = (modeMatch && groupMatch && searchMatch) ? '' : 'none';
  });
  const selectAll = document.querySelector('.bulk-select-all input[type="checkbox"]');
  if (selectAll) selectAll.checked = false;
  document.querySelectorAll('.item-card[data-mode]').forEach(card => {
    const cb = card.querySelector('.item-check');
    if (cb && card.style.display === 'none') cb.checked = false;
  });
  updateBulkBar();
}

// ── Bulk selection ───────────────────────────────────────────────────────────

function toggleSelectAll(el) {
  document.querySelectorAll('.item-card[data-mode]').forEach(card => {
    if (card.style.display === 'none') return;
    const cb = card.querySelector('.item-check');
    if (cb) cb.checked = el.checked;
  });
  updateBulkBar();
}

function updateBulkBar() {
  const checked = document.querySelectorAll('.item-check:checked');
  const bar = document.getElementById('bulk-bar');
  if (!bar) return;
  if (checked.length) {
    bar.style.display = '';
    document.getElementById('bulk-count').textContent = checked.length + ' selected';
    const anyInGroup = [...checked].some(cb => cb.dataset.groupId);
    const removeBtn = document.getElementById('bulk-remove-btn');
    if (removeBtn) removeBtn.disabled = !anyInGroup;
  } else {
    bar.style.display = 'none';
  }
}

async function bulkSetGroup(groupId) {
  const ids = [...document.querySelectorAll('.item-check:checked')].map(cb => cb.value);
  if (!ids.length) return;
  if (groupId === '__new') return;
  const gid = groupId ? parseInt(groupId) : null;
  try {
    await Promise.all(ids.map(id => api(`/items/${id}`, { method: 'PATCH', body: { group_id: gid } })));
    toast(`${ids.length} item${ids.length > 1 ? 's' : ''} updated`, 'success');
    window.navigate();
  } catch (e) { toast(e.message, 'error'); }
}

let _lastBulkGroup = '';

async function bulkGroupChanged(select) {
  const moveBtn = document.getElementById('bulk-move-btn');
  if (select.value !== '__new') {
    _lastBulkGroup = select.value;
    moveBtn.disabled = false;
    return;
  }
  const name = prompt('New group name:');
  if (!name?.trim()) {
    select.value = _lastBulkGroup;
    moveBtn.disabled = !_lastBulkGroup;
    return;
  }
  try {
    const group = await api('/groups', { method: 'POST', body: { name: name.trim() } });
    const opt = document.createElement('option');
    opt.value = group.id;
    opt.textContent = name.trim();
    select.insertBefore(opt, select.querySelector('option[value="__new"]'));
    select.value = String(group.id);
    _lastBulkGroup = select.value;
    moveBtn.disabled = false;
    toast('Group created', 'success');
  } catch (e) {
    select.value = _lastBulkGroup;
    toast(e.message, 'error');
  }
}

function copyApiUrl(id, btn) {
  const url = location.origin + '/items/' + id;
  navigator.clipboard.writeText(url).then(() => {
    btn.title = 'Copied!';
    btn.classList.add('copied');
    setTimeout(() => { btn.title = 'Copy API URL'; btn.classList.remove('copied'); }, 1500);
  });
}

async function checkSelected(btn) {
  const ids = [...document.querySelectorAll('.item-check:checked')].map(cb => parseInt(cb.value));
  await checkWithProgress(btn, ids);
}

async function recheckAll(btn) {
  const items = await api('/items?active=true');
  await checkWithProgress(btn, items.map(i => i.id));
}

// ── Expose for inline handlers ───────────────────────────────────────────────
Object.assign(window, {
  filterItems, searchItems, sortItems,
  toggleSelectAll, updateBulkBar, bulkSetGroup, bulkGroupChanged,
  copyApiUrl, checkSelected, recheckAll,
});
