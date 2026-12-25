/* Webtron — Auto-refresh page: which items are checked on a schedule, and which aren't */

import {
  api, esc, fmtDate, toast, trackingModeBadge, relativeTime, untilTime,
  describeCron, SCHEDULE_PRESETS, isMenuOpen, checkWithProgress,
} from '../lib.js';

const _STATE_KEY = 'webtron_autorefresh';
const VIEWS = ['scheduled', 'attention', 'manual'];
const SORTS = [
  { value: 'next-asc', label: 'Next run' },
  { value: 'ok-asc', label: 'Oldest successful check' },
  { value: 'errors-desc', label: 'Most failed checks' },
  { value: 'name-asc', label: 'Name A→Z' },
  { value: 'change-asc', label: 'Biggest decrease (30d)' },
  { value: 'change-desc', label: 'Biggest increase (30d)' },
];

const state = { view: 'scheduled', mode: 'price', search: '', sort: 'next-asc' };
let rows = [];
let status = null;
let _fetchSeq = 0; // bumped by every load; responses from older loads are dropped

function loadState() {
  try { Object.assign(state, JSON.parse(sessionStorage.getItem(_STATE_KEY)) || {}); } catch (e) { /* ignore */ }
}

function saveState() {
  const { mode, search, sort } = state;
  try { sessionStorage.setItem(_STATE_KEY, JSON.stringify({ mode, search, sort })); } catch (e) { /* ignore */ }
}

// ── Data ─────────────────────────────────────────────────────────────────────

async function fetchData() {
  const since = encodeURIComponent(new Date(Date.now() - 30 * 86400000).toISOString());
  const [items, st, summaries, groups] = await Promise.all([
    api('/items'),
    api('/schedule/status'),
    api('/items/price-summaries?since=' + since),
    api('/groups'),
  ]);
  return { items, st, summaries, groups };
}

function apply({ items, st, summaries, groups }) {
  status = st;
  const byId = Object.fromEntries(st.items.map(s => [s.item_id, s]));
  const groupNames = Object.fromEntries(groups.map(g => [g.id, g.name]));
  rows = items.map(item => {
    const s = byId[item.id] || { state: 'not_registered' };
    return { item, s, summary: summaries[item.id], group: groupNames[item.group_id] || '', view: classify(item, s) };
  });
}

function classify(item, s) {
  if (s.review) return 'attention'; // weekday meaning needs the user's choice
  if (s.state === 'scheduled') return item.consecutive_errors > 0 ? 'attention' : 'scheduled';
  if (s.state === 'manual' || s.state === 'paused') return 'manual';
  return 'attention'; // auto_paused, invalid_schedule, not_registered
}

const modeOf = item => (item.tracking_mode === 'content' || item.tracking_mode === 'image') ? 'content' : 'price';

function hostOf(url) {
  try { return new URL(url).hostname; } catch (e) { return url; }
}

function inMode(r) {
  return state.mode === 'all' || modeOf(r.item) === state.mode;
}

function visibleRows() {
  const q = state.search.toLowerCase().trim();
  const list = rows.filter(r => inMode(r) && r.view === state.view
    && (!q || (r.item.name || '').toLowerCase().includes(q) || r.item.url.toLowerCase().includes(q)
        || r.group.toLowerCase().includes(q)));
  const [field, dir] = state.sort.split('-');
  const sign = dir === 'desc' ? -1 : 1;
  const key = {
    next: r => r.s.next_run_at || '￿',
    ok: r => r.s.last_ok_at || '',
    errors: r => r.item.consecutive_errors || 0,
    name: r => (r.item.name || r.item.url).toLowerCase(),
    change: r => r.summary?.pct_change ?? 0,
  }[field] || (() => 0);
  return list.sort((a, b) => {
    const av = key(a), bv = key(b);
    const c = typeof av === 'number' ? av - bv : String(av).localeCompare(String(bv));
    return c * sign || (a.item.name || '').localeCompare(b.item.name || '');
  });
}

// ── Rendering ────────────────────────────────────────────────────────────────

export async function render(app, { view } = {}) {
  const gen = window._routeGen;
  loadState();
  state.view = VIEWS.includes(view) ? view : 'scheduled';
  const seq = ++_fetchSeq;
  const data = await fetchData();
  // The user navigated away (or re-entered the page) while this was loading.
  if (gen !== window._routeGen || seq !== _fetchSeq) return;
  apply(data);

  app.innerHTML = `
    <div class="page-title">Auto-refresh</div>
    <div id="ar-summary"></div>
    <div class="card">
      <div class="filter-bar" id="ar-views" role="group" aria-label="Refresh status"></div>
      <div class="filter-bar" role="group" aria-label="Tracking mode">
        ${[['price', 'Prices'], ['content', 'Content'], ['all', 'All']].map(([v, label]) =>
          `<button class="filter-btn${state.mode === v ? ' active' : ''}" aria-pressed="${state.mode === v}" onclick="arSetMode('${v}', this)">${label}</button>`).join('')}
      </div>
      <div class="search-sort-bar">
        <input type="search" id="ar-search" placeholder="Search items or groups..." aria-label="Search" value="${esc(state.search)}" oninput="arSearch(this.value)">
        <select id="ar-sort" aria-label="Sort" onchange="arSort(this.value)">
          ${SORTS.map(o => `<option value="${o.value}"${o.value === state.sort ? ' selected' : ''}>${o.label}</option>`).join('')}
        </select>
      </div>
      <label class="bulk-select-all" onclick="event.stopPropagation()"><input type="checkbox" id="ar-select-all" onchange="arSelectAll(this)"><span class="check-box"></span> Select all</label>
      <div id="ar-list"></div>
      <div class="bulk-bar" id="ar-bulk" style="display:none">
        <span id="ar-bulk-count">0 selected</span>
        <select id="ar-bulk-schedule" class="bulk-select" aria-label="Schedule to apply">
          ${SCHEDULE_PRESETS.map(p => `<option value="${p.cron}"${p.cron === '0 * * * *' ? ' selected' : ''}>${p.label}</option>`).join('')}
          <option value="">Manual only</option>
        </select>
        <button class="btn btn-small" onclick="arBulkSchedule(this)">Set schedule</button>
        <button class="btn btn-secondary btn-small" onclick="arBulkActive(this, false)">Pause</button>
        <button class="btn btn-secondary btn-small" onclick="arBulkActive(this, true)">Resume</button>
        <button class="btn btn-secondary btn-small" onclick="arBulkCheck(this)">Check selected</button>
      </div>
    </div>`;

  renderAll();
  startTimers(gen);
}

function renderAll(keepSelected = []) {
  renderSummary();
  renderViews();
  renderList(keepSelected);
}

function renderSummary() {
  const el = document.getElementById('ar-summary');
  if (!el) return;
  const modeRows = rows.filter(inMode);
  const scheduled = modeRows.filter(r => r.s.state === 'scheduled');
  const attention = modeRows.filter(r => r.view === 'attention').length;
  const next = scheduled.filter(r => r.s.next_run_at).sort((a, b) => a.s.next_run_at.localeCompare(b.s.next_run_at))[0];
  const browserTz = Intl.DateTimeFormat().resolvedOptions().timeZone;
  const parts = [`<strong>${scheduled.length}</strong> on a schedule`];
  if (next) parts.push(`next check <span data-until="${esc(next.s.next_run_at)}">${untilTime(next.s.next_run_at)}</span> (${esc(next.item.name || hostOf(next.item.url))})`);
  if (attention) parts.push(`<a href="#auto-refresh/attention">${attention} need${attention === 1 ? 's' : ''} attention</a>`);
  el.innerHTML = `
    ${status.scheduler_running ? '' : `<div class="ar-banner ar-banner-error" role="alert">The scheduler isn't running, so nothing is checked automatically. Check the server log and restart Webtron.</div>`}
    <div class="ar-summary">${parts.join(' · ')}</div>
    ${status.timezone && status.timezone !== browserTz
      ? `<div class="ar-tz">Schedules run in server time (${esc(status.timezone)}). Times below are in your local time (${esc(browserTz)}).</div>`
      : ''}`;
}

function renderViews() {
  const bar = document.getElementById('ar-views');
  if (!bar) return;
  const count = v => rows.filter(r => inMode(r) && r.view === v).length;
  const labels = { scheduled: 'Scheduled', attention: 'Needs attention', manual: 'Manual only' };
  bar.innerHTML = VIEWS.map(v => {
    const n = count(v);
    const warn = v === 'attention' && n ? ' filter-btn-warn' : '';
    return `<button class="filter-btn${state.view === v ? ' active' : ''}${warn}" aria-pressed="${state.view === v}" onclick="arSetView('${v}')">${labels[v]} (${n})</button>`;
  }).join('');
}

const STATE_BADGE = {
  scheduled: '<span class="badge badge-stable">Scheduled</span>',
  manual: '<span class="badge badge-never">Manual only</span>',
  paused: '<span class="badge badge-paused">Paused</span>',
  auto_paused: '<span class="badge badge-error">Auto-paused</span>',
  invalid_schedule: '<span class="badge badge-error">Invalid schedule</span>',
  not_registered: '<span class="badge badge-error">Not running</span>',
};

function reasonText(r) {
  const { item, s } = r;
  const n = item.consecutive_errors || 0;
  if (s.review && !item.check_schedule) return 'Off until you choose its weekdays';
  switch (s.state) {
    case 'scheduled':
      return n ? `${describeCron(item.check_schedule)} · last ${n > 1 ? `${n} checks` : 'check'} failed` : describeCron(item.check_schedule);
    case 'auto_paused': return `Paused automatically after ${n} failed checks`;
    case 'invalid_schedule': return `Schedule "${item.check_schedule}" is invalid: ${s.schedule_error || 'cannot be parsed'}`;
    case 'not_registered': return status.scheduler_running ? 'Has a schedule, but no job is registered' : 'Scheduler is not running';
    case 'paused': return item.check_schedule ? `Paused · was ${describeCron(item.check_schedule)}` : 'Paused, no schedule';
    default: return 'No schedule: checked only when you ask';
  }
}

function reviewHtml(r) {
  const { item, s } = r;
  const rv = s.review;
  const keep = rv.legacy
    ? `<button class="btn btn-secondary btn-small" onclick="arResolve(${item.id}, 'kept_legacy', this)">Keep ${esc(describeCron(rv.legacy))}</button>`
    : `<button class="btn btn-secondary btn-small" onclick="arResolve(${item.id}, 'kept_legacy', this)">Keep it off</button>`;
  const use = rv.standard
    ? `<button class="btn btn-small" onclick="arResolve(${item.id}, 'used_standard', this)">Use ${esc(describeCron(rv.standard))}</button>`
    : '';
  const now = rv.legacy
    ? `Until you choose, it keeps running on the old days.`
    : `The old scheduler rejected it, so it is off until you choose.`;
  return `<div class="ar-review">
    <div>Weekday numbers in <code>${esc(rv.original)}</code> now follow standard cron (0 and 7 are Sunday, 1 is Monday). ${now}</div>
    <div class="ar-review-actions">${keep}${use}</div>
  </div>`;
}

function valueHtml(item, summary) {
  if (modeOf(item) === 'content') {
    return item.last_changed_at ? `<span class="content-change-badge">Changed ${relativeTime(item.last_changed_at)}</span>` : '';
  }
  const value = item.last_value !== null ? esc(item.last_value) : '—';
  const cur = item.last_extra?.currency ? ` <span class="currency-code">${esc(item.last_extra.currency)}</span>` : '';
  let change = '';
  if (summary && summary.pct_change != null && Math.abs(summary.pct_change) >= 0.01) {
    const up = summary.diff > 0;
    change = `<span class="price-change ${up ? 'up' : 'down'}">${up ? '↑ +' : '↓ '}${summary.diff.toFixed(2)} (${up ? '+' : ''}${summary.pct_change.toFixed(1)}%) 30d</span>`;
  }
  return `<div class="item-value">${value}${cur}</div>${change}`;
}

function rowHtml(r) {
  const { item, s } = r;
  const name = item.name || item.url;
  const host = hostOf(item.url);
  const failing = s.state === 'scheduled' && item.consecutive_errors > 0;
  const n = item.consecutive_errors || 0;
  const badge = failing
    ? `<span class="badge badge-error" title="Still scheduled; showing the last good value">Last check failed${n > 1 ? ` ×${n}` : ''}</span>`
    : STATE_BADGE[s.state] || '';
  const reviewBadge = s.review ? '<span class="badge badge-paused">Check weekdays</span>' : '';
  const lastOk = s.last_ok_at && s.last_ok_at !== item.last_checked_at && n > 0
    ? `<div class="item-checked">Last success ${relativeTime(s.last_ok_at)}</div>` : '';
  return `
    <div class="item-card ar-row${item.active ? '' : ' paused'}" data-id="${item.id}">
      <a href="#item/${item.id}" class="item-card-link" aria-label="${esc(name)}"></a>
      <label class="item-check-wrap"><input type="checkbox" class="item-check ar-check" value="${item.id}" aria-label="Select ${esc(name)}" onchange="arUpdateBulk()"><span class="check-box"></span></label>
      <div class="item-info">
        <div class="item-name">${esc(name)} ${trackingModeBadge(item)}</div>
        <div class="item-url">${esc(host)}${r.group ? ` · ${esc(r.group)}` : ''}</div>
        <div class="ar-reason" title="${esc(item.check_schedule || 'No cron expression')}">${esc(reasonText(r))}</div>
        ${s.review ? reviewHtml(r) : ''}
      </div>
      <div class="item-meta">
        ${valueHtml(item, r.summary)}
        ${s.next_run_at ? `<div class="ar-next" title="${esc(fmtDate(s.next_run_at))}">Next <span data-until="${esc(s.next_run_at)}">${untilTime(s.next_run_at)}</span></div>` : ''}
        <div class="item-checked" title="${esc(fmtDate(item.last_checked_at))}">${item.last_checked_at ? `Checked ${relativeTime(item.last_checked_at)}` : 'Never checked'}</div>
        ${lastOk}
        ${reviewBadge}
        ${badge}
      </div>
      <div class="item-actions">
        <button class="menu-btn" aria-label="Actions for ${esc(name)}" aria-haspopup="true" aria-expanded="false" onclick="toggleMenu(this)">⋮</button>
        <div class="menu-dropdown">
          <a href="${esc(item.url)}" target="_blank" rel="noopener">Open link ↗</a>
          <button onclick="checkItem(${item.id})">Check now</button>
          <button onclick="togglePause(${item.id}, ${item.active})">${item.active ? 'Pause' : 'Resume'}</button>
          <a href="#item/${item.id}/edit">Edit schedule</a>
        </div>
      </div>
    </div>`;
}

function emptyHtml() {
  const any = rows.some(inMode);
  if (!any) {
    return `<div class="empty-state"><p>No ${state.mode === 'all' ? '' : state.mode === 'price' ? 'price ' : 'content '}items yet</p><a href="#add" class="btn">+ Add item</a></div>`;
  }
  if (state.search.trim()) return '<div class="empty-state"><p>No items match your search</p></div>';
  if (state.view === 'scheduled') {
    return `<div class="empty-state">
      <p>${state.mode === 'price' ? 'No prices refresh' : 'Nothing refreshes'} automatically yet</p>
      <a href="#auto-refresh/manual" class="btn">Choose items to schedule</a>
      <a href="#add" class="btn btn-secondary">+ Add item</a>
    </div>`;
  }
  if (state.view === 'attention') return '<div class="empty-state"><p>Nothing needs attention: every scheduled item is running and its last check worked.</p></div>';
  return '<div class="empty-state"><p>Every item is on a schedule.</p></div>';
}

function renderList(keepSelected = []) {
  const el = document.getElementById('ar-list');
  if (!el) return;
  const list = visibleRows();
  el.innerHTML = list.length ? list.map(rowHtml).join('') : emptyHtml();
  const keep = new Set(keepSelected.map(String));
  el.querySelectorAll('.ar-check').forEach(cb => { cb.checked = keep.has(cb.value); });
  const all = document.getElementById('ar-select-all');
  if (all) all.checked = false;
  arUpdateBulk();
}

// ── Live updates ─────────────────────────────────────────────────────────────

function busy() {
  return selectedIds().length || isMenuOpen() || document.activeElement?.closest?.('.bulk-bar');
}

function startTimers(gen) {
  const tick = setInterval(() => {
    document.querySelectorAll('#app [data-until]').forEach(el => { el.textContent = untilTime(el.dataset.until); });
  }, 30000);
  const refresh = setInterval(async () => {
    if (document.hidden || busy()) return;
    const seq = ++_fetchSeq;
    try {
      const data = await fetchData();
      // Drop the result if we left the page, a bulk action reloaded meanwhile, or the
      // user started selecting while it was in flight.
      if (gen !== window._routeGen || seq !== _fetchSeq || busy()) return;
      apply(data);
      renderAll();
    } catch (e) { /* keep showing the last data; the next tick retries */ }
  }, 60000);
  window._pageCleanup = () => { clearInterval(tick); clearInterval(refresh); };
}

async function reload(keepSelected = [], gen = window._routeGen) {
  if (gen !== window._routeGen) return; // started on a page we've since left
  const seq = ++_fetchSeq;
  const data = await fetchData();
  if (gen !== window._routeGen || seq !== _fetchSeq) return;
  apply(data);
  renderAll(keepSelected);
}

// ── Handlers ─────────────────────────────────────────────────────────────────

function selectedIds() {
  return [...document.querySelectorAll('.ar-check:checked')].map(cb => parseInt(cb.value));
}

function arSetView(view) {
  state.view = view;
  history.replaceState(null, '', '#auto-refresh/' + view);
  renderViews();
  renderList();
}

function arSetMode(mode, btn) {
  state.mode = mode;
  saveState();
  btn.parentElement.querySelectorAll('.filter-btn').forEach(b => {
    b.classList.toggle('active', b === btn);
    b.setAttribute('aria-pressed', String(b === btn));
  });
  renderAll();
}

function arSearch(q) {
  state.search = q;
  saveState();
  renderList(selectedIds());
}

function arSort(sort) {
  state.sort = sort;
  saveState();
  renderList(selectedIds());
}

function arSelectAll(el) {
  document.querySelectorAll('.ar-check').forEach(cb => { cb.checked = el.checked; });
  arUpdateBulk();
}

function arUpdateBulk() {
  const n = selectedIds().length;
  const bar = document.getElementById('ar-bulk');
  if (!bar) return;
  bar.style.display = n ? '' : 'none';
  document.getElementById('ar-bulk-count').textContent = `${n} selected`;
}

// PATCH each selected item; report per-item failures and keep those selected.
async function patchSelected(btn, body, message) {
  const ids = selectedIds();
  if (!ids.length) return;
  const gen = window._routeGen;
  const label = btn.textContent;
  btn.disabled = true;
  btn.textContent = 'Saving…';
  const results = await Promise.allSettled(ids.map(id => api(`/items/${id}`, { method: 'PATCH', body })));
  const failed = ids.filter((_, i) => results[i].status === 'rejected');
  const ok = ids.length - failed.length;
  btn.disabled = false;
  btn.textContent = label;
  if (failed.length) {
    const first = results.find(r => r.status === 'rejected').reason?.message || 'Request failed';
    toast(`${message(ok)} ${failed.length} of ${ids.length} failed: ${first}`, 'error');
  } else {
    toast(message(ok), 'success');
  }
  await reload(failed, gen);
  return ids.filter(id => !failed.includes(id));
}

async function arBulkSchedule(btn) {
  const cron = document.getElementById('ar-bulk-schedule').value;
  const plural = n => `${n} item${n === 1 ? '' : 's'}`;
  await patchSelected(btn, { check_schedule: cron },
    ok => cron ? `${plural(ok)} set to ${describeCron(cron)}.` : `${plural(ok)} set to manual only.`);
}

async function arBulkActive(btn, active) {
  const ids = selectedIds();
  const unscheduled = rows.filter(r => ids.includes(r.item.id) && !r.item.check_schedule).length;
  const done = await patchSelected(btn, { active },
    ok => `${active ? 'Resumed' : 'Paused'} ${ok} item${ok === 1 ? '' : 's'}.`);
  if (active && done?.length && unscheduled) {
    toast(`${unscheduled} of them ha${unscheduled === 1 ? 's' : 've'} no schedule and will only be checked when you ask. Use Set schedule.`, 'info');
  }
}

async function arResolve(id, choice, btn) {
  const gen = window._routeGen;
  btn.closest('.ar-review').querySelectorAll('button').forEach(b => { b.disabled = true; });
  let item;
  try {
    item = await api(`/items/${id}`, { method: 'PATCH', body: { schedule_review: choice } });
  } catch (e) {
    toast(e.message, 'error');
    btn.closest('.ar-review')?.querySelectorAll('button').forEach(b => { b.disabled = false; });
    return;
  }
  toast(item.check_schedule ? `Schedule set: ${describeCron(item.check_schedule)}` : 'Schedule left off', 'success');
  // The choice is saved: drop the prompt now, so a failed refresh can't offer it again.
  btn.closest('.ar-review')?.remove();
  const row = rows.find(r => r.item.id === id);
  if (row) {
    // Until the refresh lands, show the saved choice; the old next-run time no longer applies.
    row.item = item;
    row.s = { ...row.s, review: null, next_run_at: null,
              // Same order as /schedule/status: paused first, then no schedule.
              state: !item.active ? row.s.state : item.check_schedule ? 'scheduled' : 'manual' };
    row.view = classify(row.item, row.s);
    renderAll(selectedIds());
  }
  try {
    await reload([], gen);
  } catch (e) {
    toast(`Saved, but the list didn't refresh: ${e.message}`, 'error');
  }
}

async function arBulkCheck(btn) {
  await checkWithProgress(btn, selectedIds());
}

Object.assign(window, {
  arSetView, arSetMode, arSearch, arSort, arSelectAll, arUpdateBulk,
  arBulkSchedule, arBulkActive, arBulkCheck, arResolve,
});
