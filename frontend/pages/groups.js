/* Webtron — Groups pages */

import { api, esc, fmtDate, truncate, toast, statusBadge, trackingModeBadge, relativeTime, checkWithProgress } from '../lib.js';

export async function renderList(app) {
  const [groups, items, summaries] = await Promise.all([
    api('/groups'),
    api('/items'),
    api('/items/price-summaries?since=' + encodeURIComponent(new Date(Date.now() - 30 * 86400000).toISOString())),
  ]);

  const stats = {};
  for (const g of groups) stats[g.id] = { count: 0, priceCount: 0, contentCount: 0, total: 0, diff30d: 0, currencies: new Set() };
  for (const item of items) {
    if (item.group_id && stats[item.group_id]) {
      stats[item.group_id].count++;
      if (item.tracking_mode === 'price' || !item.tracking_mode) stats[item.group_id].priceCount++;
      if (item.tracking_mode === 'content' || item.tracking_mode === 'image') stats[item.group_id].contentCount++;
      if (item.tracking_mode === 'price' && item.last_value !== null) {
        stats[item.group_id].total += parseFloat(item.last_value) || 0;
        if (item.last_extra?.currency) stats[item.group_id].currencies.add(item.last_extra.currency);
        const sm = summaries[item.id];
        if (sm && sm.diff != null) stats[item.group_id].diff30d += sm.diff;
      }
    }
  }

  app.innerHTML = `
    <div class="page-title" style="display:flex;align-items:center;gap:0.75rem;">Groups
      <button class="btn btn-small" onclick="createGroup()">+ New Group</button>
    </div>
    <div class="filter-bar">
      <button class="filter-btn active" onclick="filterGroups('all', this)">All</button>
      <button class="filter-btn" onclick="filterGroups('price', this)">Price</button>
      <button class="filter-btn" onclick="filterGroups('content', this)">Content</button>
    </div>
    ${!groups.length ? `<div class="card"><div class="empty-state"><p>No groups yet</p></div></div>` : `
    <div class="card">${groups.map(g => {
      const s = stats[g.id];
      const cur = [...s.currencies].join('/') || '';
      const pct = s.total - s.diff30d !== 0 ? (s.diff30d / (s.total - s.diff30d) * 100) : 0;
      let changeBadge = '';
      if (Math.abs(s.diff30d) >= 0.01) {
        const up = s.diff30d > 0;
        changeBadge = `<span class="price-change ${up ? 'up' : 'down'}">${up ? '\u2191' : '\u2193'} ${up ? '+' : ''}${s.diff30d.toFixed(2)} (${up ? '+' : ''}${pct.toFixed(1)}%) 30d</span>`;
      }
      return `
      <div class="item-card" data-has-price="${s.priceCount > 0}" data-has-content="${s.contentCount > 0}" data-total-count="${s.count}" data-price-count="${s.priceCount}" data-content-count="${s.contentCount}">
        <a href="#group/${g.id}" class="item-card-link" aria-label="${esc(g.name)}"></a>
        <div class="item-info">
          <div class="item-name">${esc(g.name)}</div>
          <div class="item-url group-item-count">${s.count} item${s.count !== 1 ? 's' : ''}</div>
        </div>
        <div class="item-meta">
          ${s.total > 0 ? `<div class="item-value">${s.total.toFixed(2)}${cur ? ` <span class="currency-code">${esc(cur)}</span>` : ''}</div>` : ''}
          ${changeBadge}
        </div>
        <div class="item-actions">
          <button class="menu-btn" aria-label="Actions for ${esc(g.name)}" aria-haspopup="true" aria-expanded="false" onclick="toggleMenu(this)">⋮</button>
          <div class="menu-dropdown">
            <button data-name="${esc(g.name)}" onclick="renameGroup(${g.id}, this.dataset.name); this.closest('.menu-dropdown').style.display='none'">Rename</button>
            <button onclick="deleteGroup(${g.id}); this.closest('.menu-dropdown').style.display='none'" class="menu-danger">Delete</button>
          </div>
        </div>
      </div>`;
    }).join('')}</div>`}`;
}

export async function renderDetail(app, { id }) {
  const [group, items, summaries] = await Promise.all([
    api(`/groups/${id}`),
    api(`/items?group_id=${id}`),
    api('/items/price-summaries?since=' + encodeURIComponent(new Date(Date.now() - 30 * 86400000).toISOString())),
  ]);

  let totalCost = 0;
  let totalDiff30d = 0;
  let costCurrencies = new Set();
  let contentItemCount = 0;
  let recentlyChangedContent = 0;
  for (const item of items) {
    if (item.tracking_mode === 'price' && item.last_value !== null) {
      totalCost += parseFloat(item.last_value) || 0;
      if (item.last_extra?.currency) costCurrencies.add(item.last_extra.currency);
      const s = summaries[item.id];
      if (s && s.diff != null) totalDiff30d += s.diff;
    }
    if (item.tracking_mode === 'content' || item.tracking_mode === 'image') {
      contentItemCount++;
      if (item.last_changed_at) {
        const ago = Date.now() - new Date(item.last_changed_at).getTime();
        if (ago < 7 * 86400000) recentlyChangedContent++;
      }
    }
  }
  const cur = [...costCurrencies].join('/') || '';
  const totalPct = totalCost - totalDiff30d !== 0 ? (totalDiff30d / (totalCost - totalDiff30d) * 100) : 0;

  let changeBadge = '';
  if (Math.abs(totalDiff30d) >= 0.01) {
    const up = totalDiff30d > 0;
    changeBadge = `<span class="price-change ${up ? 'up' : 'down'}">${up ? '\u2191' : '\u2193'} ${up ? '+' : ''}${totalDiff30d.toFixed(2)} (${up ? '+' : ''}${totalPct.toFixed(1)}%) 30d</span>`;
  }

  app.innerHTML = `
    <div class="page-title" style="display:flex;align-items:center;gap:0.75rem;">
      ${esc(group.name)}
      <button class="btn btn-secondary btn-small" data-name="${esc(group.name)}" onclick="renameGroup(${group.id}, this.dataset.name)">Rename</button>
      <button class="btn btn-danger btn-small" onclick="deleteGroup(${group.id})">Delete</button>
      ${items.length ? `<button class="btn btn-secondary btn-small" onclick="recheckGroup(this, [${items.map(i => i.id).join(',')}])">Recheck ${items.length}</button>` : ''}
      <a href="#add/${group.id}" class="btn btn-small">+ Add Item</a>
    </div>
    ${totalCost > 0 || contentItemCount > 0 ? `
    <div class="card" style="margin-bottom:0.75rem;">
      <div class="form-section" style="display:flex;align-items:center;gap:1rem;flex-wrap:wrap;">
        ${totalCost > 0 ? `<div><span style="color:var(--text-dim);font-size:0.8rem;">Total cost</span><div style="font-size:1.3rem;font-weight:700;">${totalCost.toFixed(2)}${cur ? ` <span class="currency-code">${esc(cur)}</span>` : ''}</div></div>
        <div>${changeBadge}</div>` : ''}
        ${contentItemCount > 0 ? `<div><span style="color:var(--text-dim);font-size:0.8rem;">Content tracking</span><div style="font-size:0.85rem;font-weight:600;">${contentItemCount} item${contentItemCount !== 1 ? 's' : ''}${recentlyChangedContent > 0 ? ` · ${recentlyChangedContent} changed this week` : ''}</div></div>` : ''}
        <div style="color:var(--text-dim);font-size:0.8rem;">${items.length} item${items.length !== 1 ? 's' : ''} total</div>
      </div>
    </div>` : ''}
    ${!items.length ? `<div class="card"><div class="empty-state"><p>No items in this group</p><a href="#add/${group.id}" class="btn btn-secondary">+ Add Item</a></div></div>` : `
    <div class="card" id="group-items-card">
      <div class="search-sort-bar" style="justify-content:flex-end;">
        <select id="group-sort" onchange="sortGroupItems(this.value)">
          <option value="checked-desc" selected>Recently checked</option>
          <option value="changed-desc">Recently changed</option>
          <option value="name-asc">Name A\u2192Z</option>
          <option value="name-desc">Name Z\u2192A</option>
          ${totalCost > 0 ? `<option value="price-desc">Highest price</option>
          <option value="price-asc">Lowest price</option>
          <option value="change-desc">Biggest increase (30d)</option>
          <option value="change-asc">Biggest decrease (30d)</option>` : ''}
          <option value="checked-asc">Least recently checked</option>
        </select>
      </div>
      <label class="bulk-select-all" onclick="event.stopPropagation()"><input type="checkbox" onchange="toggleGroupSelectAll(this)"><span class="check-box"></span> Select all</label>
      ${items.map(item => `
    <div class="item-card" data-name="${esc((item.name || item.url).toLowerCase())}" data-value="${parseFloat(item.last_value) || 0}" data-checked="${item.last_checked_at || ''}" data-changed="${item.last_changed_at || ''}" data-change="${summaries[item.id]?.pct_change || 0}">
      <a href="#item/${item.id}" class="item-card-link" aria-label="${esc(item.name || item.url)}"></a>
      <label class="item-check-wrap"><input type="checkbox" class="item-check" value="${item.id}" aria-label="Select ${esc(item.name || item.url)}" onchange="updateGroupBulkBar()"><span class="check-box"></span></label>
      <div class="item-info">
        <div class="item-name">${esc(item.name || item.url)} ${trackingModeBadge(item)}</div>
        <div class="item-url">${esc(item.url)}</div>
      </div>
      <div class="item-meta">
        <div class="item-value">${item.tracking_mode === 'image' ? (item.last_extra?.image_similarity != null ? `Similarity: ${(item.last_extra.image_similarity * 100).toFixed(1)}%` : (item.last_value ? 'Screenshot captured' : '\u2014')) : item.tracking_mode === 'content' ? (item.last_value ? esc(truncate(item.last_value.replace(/\n/g, ' '), 60)) : '\u2014') : (item.last_value !== null ? esc(item.last_value) : '\u2014')}${item.tracking_mode === 'price' && item.last_extra?.currency ? ` <span class="currency-code">${esc(item.last_extra.currency)}</span>` : ''}</div>
        ${item.tracking_mode === 'price' ? (() => { const s = summaries[item.id]; if (!s || s.pct_change == null || Math.abs(s.pct_change) < 0.01) return ''; const up = s.diff > 0; return `<span class="price-change ${up ? 'up' : 'down'}">${up ? '\u2191' : '\u2193'} ${up ? '+' : ''}${s.diff.toFixed(2)} (${up ? '+' : ''}${s.pct_change.toFixed(1)}%) 30d</span>`; })() : (item.last_changed_at ? `<span class="content-change-badge">Changed ${relativeTime(item.last_changed_at)}</span>` : '')}
        <div class="item-checked">${fmtDate(item.last_checked_at)}</div>
        ${statusBadge(item)}
      </div>
    </div>`).join('')}</div>
    <div class="bulk-bar" id="bulk-bar" style="display:none">
      <span id="bulk-count">0 selected</span>
      <button class="btn btn-small" onclick="checkGroupSelected(this)">Check selected</button>
    </div>`}`;
}

// ── Group CRUD ───────────────────────────────────────────────────────────────

async function createGroup() {
  const name = prompt('Group name:');
  if (!name?.trim()) return;
  try {
    await api('/groups', { method: 'POST', body: { name: name.trim() } });
    window.navigate();
  } catch (e) { toast(e.message, 'error'); }
}

async function renameGroup(id, currentName) {
  const name = prompt('Rename group:', currentName);
  if (!name?.trim() || name.trim() === currentName) return;
  try {
    await api(`/groups/${id}`, { method: 'PATCH', body: { name: name.trim() } });
    window.navigate();
  } catch (e) { toast(e.message, 'error'); }
}

async function deleteGroup(id) {
  if (!confirm('Delete this group? Items will be ungrouped, not deleted.')) return;
  try {
    await api(`/groups/${id}`, { method: 'DELETE' });
    toast('Group deleted', 'success');
    location.hash = 'groups';
  } catch (e) { toast(e.message, 'error'); }
}

function filterGroups(mode, btn) {
  document.querySelectorAll('.filter-bar .filter-btn').forEach(b => b.classList.remove('active'));
  btn.classList.add('active');
  document.querySelectorAll('.card .item-card[data-has-price]').forEach(card => {
    if (mode === 'all') card.style.display = '';
    else if (mode === 'price') card.style.display = card.dataset.hasPrice === 'true' ? '' : 'none';
    else if (mode === 'content') card.style.display = card.dataset.hasContent === 'true' ? '' : 'none';
    const countEl = card.querySelector('.group-item-count');
    if (countEl) {
      const n = mode === 'price' ? +card.dataset.priceCount : mode === 'content' ? +card.dataset.contentCount : +card.dataset.totalCount;
      countEl.textContent = n + ' item' + (n !== 1 ? 's' : '');
    }
  });
}

// ── Group sorting ────────────────────────────────────────────────────────────

function sortGroupItems(sortKey) {
  const container = document.getElementById('group-items-card');
  if (!container) return;
  const cards = [...container.querySelectorAll('.item-card[data-name]')];
  const bulkBar = document.getElementById('bulk-bar');
  const [field, dir] = sortKey.split('-');
  const asc = dir === 'asc';

  cards.sort((a, b) => {
    let av, bv;
    if (field === 'name') { av = a.dataset.name; bv = b.dataset.name; return asc ? av.localeCompare(bv) : bv.localeCompare(av); }
    if (field === 'price' || field === 'value') { av = parseFloat(a.dataset.value) || 0; bv = parseFloat(b.dataset.value) || 0; }
    else if (field === 'checked') { av = a.dataset.checked; bv = b.dataset.checked; return asc ? av.localeCompare(bv) : bv.localeCompare(av); }
    else if (field === 'changed') { av = a.dataset.changed || ''; bv = b.dataset.changed || ''; return asc ? av.localeCompare(bv) : bv.localeCompare(av); }
    else if (field === 'change') { av = parseFloat(a.dataset.change) || 0; bv = parseFloat(b.dataset.change) || 0; }
    else { return 0; }
    return asc ? av - bv : bv - av;
  });
  cards.forEach(c => container.appendChild(c));
}

// ── Group check actions ──────────────────────────────────────────────────────

async function recheckGroup(btn, ids) {
  await checkWithProgress(btn, ids);
}

function toggleGroupSelectAll(el) {
  document.querySelectorAll('.item-card .item-check').forEach(cb => { cb.checked = el.checked; });
  updateGroupBulkBar();
}

function updateGroupBulkBar() {
  const checked = document.querySelectorAll('.item-check:checked');
  const bar = document.getElementById('bulk-bar');
  if (!bar) return;
  if (checked.length) {
    bar.style.display = '';
    document.getElementById('bulk-count').textContent = checked.length + ' selected';
  } else {
    bar.style.display = 'none';
  }
}

async function checkGroupSelected(btn) {
  const ids = [...document.querySelectorAll('.item-check:checked')].map(cb => parseInt(cb.value));
  await checkWithProgress(btn, ids);
}

// ── Expose for inline handlers ───────────────────────────────────────────────
Object.assign(window, {
  createGroup, renameGroup, deleteGroup, filterGroups, sortGroupItems,
  recheckGroup, toggleGroupSelectAll, updateGroupBulkBar, checkGroupSelected,
});
