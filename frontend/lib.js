/* Webtron — shared utilities */

export const API = window.location.origin;

// ── API helper ───────────────────────────────────────────────────────────────
export async function api(path, opts = {}) {
  const url = API + path;
  const config = { headers: { 'Content-Type': 'application/json' }, ...opts };
  const token = localStorage.getItem('webtron_token');
  if (token) config.headers['Authorization'] = 'Bearer ' + token;
  if (config.body && typeof config.body === 'object') {
    config.body = JSON.stringify(config.body);
  }
  const resp = await fetch(url, config);
  if (!resp.ok) {
    if (resp.status === 401 && path !== '/auth/check' && path !== '/auth/login') {
      window.showLoginGate();
      throw new Error('Session expired');
    }
    const err = await resp.json().catch(() => ({ detail: resp.statusText }));
    throw new Error(err.detail || 'Request failed');
  }
  return resp.json();
}

// ── Toast notifications ──────────────────────────────────────────────────────
export function toast(msg, type = 'info') {
  const el = document.createElement('div');
  el.className = `toast ${type}`;
  el.textContent = msg;
  document.getElementById('toasts').appendChild(el);
  setTimeout(() => el.remove(), 3500);
}

// ── Escape HTML ──────────────────────────────────────────────────────────────
// Safe for both text and quoted attribute contexts (templates use it in title="…").
export function esc(s) {
  return String(s ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

// ── Auth-protected media (screenshots) ───────────────────────────────────────
// <img src> and <a href> can't send the bearer header, so fetch as blobs instead.
export function authHeaders() {
  const token = localStorage.getItem('webtron_token');
  return token ? { Authorization: 'Bearer ' + token } : {};
}

async function fetchAuthBlobUrl(path) {
  const resp = await fetch(API + path, { headers: authHeaders() });
  if (!resp.ok) throw new Error('Failed to load ' + path);
  return URL.createObjectURL(await resp.blob());
}

export function hydrateAuthMedia(root) {
  root.querySelectorAll('img[data-auth-src]').forEach(async img => {
    try { img.src = await fetchAuthBlobUrl(img.dataset.authSrc); } catch (e) { img.alt = e.message; }
  });
  root.querySelectorAll('a[data-auth-href]').forEach(a => {
    a.addEventListener('click', async ev => {
      ev.preventDefault();
      try { window.open(await fetchAuthBlobUrl(a.dataset.authHref), '_blank', 'noopener'); }
      catch (e) { toast(e.message, 'error'); }
    });
  });
}

export function truncate(s, max = 80) {
  if (!s || s.length <= max) return s || '';
  return s.slice(0, max) + '\u2026';
}

// ── Menu & dropdown helpers ──────────────────────────────────────────────────
let _menuCleanup = null;

function closeMenus() {
  if (_menuCleanup) { const fn = _menuCleanup; _menuCleanup = null; fn(); }
  document.querySelectorAll('.menu-dropdown').forEach(d => {
    d.style.display = 'none';
    d.classList.remove('menu-up');
    for (const k of ['position', 'top', 'left', 'right', 'bottom', 'marginTop', 'maxHeight', 'overflowY']) d.style[k] = '';
  });
  document.querySelectorAll('.menu-btn[aria-expanded="true"]').forEach(b => b.setAttribute('aria-expanded', 'false'));
  document.querySelectorAll('.item-card.menu-open').forEach(c => c.classList.remove('menu-open'));
}

// Place an open menu against the window, so a card's overflow:hidden can't clip it:
// below its button, or above when there isn't room below.
function placeMenu(btn, dropdown) {
  const b = btn.getBoundingClientRect();
  const h = dropdown.offsetHeight;
  const gap = 4, edge = 8;
  const below = window.innerHeight - edge - (b.bottom + gap);
  const above = b.top - gap - edge;
  // Below if it fits, else above if it fits, else the roomier side with a scrollbar.
  const up = h > below && (h <= above || above > below);
  const room = Math.max(0, up ? above : below);
  const height = Math.min(h, room);
  Object.assign(dropdown.style, {
    position: 'fixed', marginTop: '0', bottom: 'auto', left: 'auto',
    top: `${Math.max(edge, up ? b.top - gap - height : b.bottom + gap)}px`,
    right: `${Math.max(edge, window.innerWidth - b.right)}px`,
    maxHeight: h > room ? `${room}px` : '',
    overflowY: h > room ? 'auto' : '',
  });
}

export function toggleMenu(btn) {
  const dropdown = btn.nextElementSibling;
  const isOpen = dropdown.style.display === 'block';
  closeMenus();
  if (isOpen) return;
  dropdown.style.display = 'block';
  btn.setAttribute('aria-expanded', 'true');
  const card = btn.closest('.item-card');
  if (card) card.classList.add('menu-open');
  placeMenu(btn, dropdown);
  const onClick = () => closeMenus();
  const onKey = ev => {
    if (ev.key !== 'Escape') return;
    closeMenus();
    btn.focus();
  };
  // Defer so the click that opened the menu doesn't immediately close it.
  const timer = setTimeout(() => document.addEventListener('click', onClick));
  document.addEventListener('keydown', onKey);
  // A fixed-position menu would drift away from its button, so close it instead.
  const onMove = ev => {
    if (ev?.target instanceof Node && dropdown.contains(ev.target)) return; // scrolling the menu itself
    closeMenus();
  };
  window.addEventListener('scroll', onMove, true);
  window.addEventListener('resize', onMove);
  _menuCleanup = () => {
    clearTimeout(timer);
    document.removeEventListener('click', onClick);
    document.removeEventListener('keydown', onKey);
    window.removeEventListener('scroll', onMove, true);
    window.removeEventListener('resize', onMove);
  };
  dropdown.querySelector('a, button')?.focus();
}

export function isMenuOpen() {
  return [...document.querySelectorAll('.menu-dropdown')].some(d => d.style.display === 'block');
}

export function toggleCustomSelect(btn) {
  const dropdown = btn.nextElementSibling.nextElementSibling; // skip hidden input
  const isOpen = dropdown.style.display === 'block';
  document.querySelectorAll('.custom-select-dropdown').forEach(d => d.style.display = 'none');
  if (!isOpen) {
    dropdown.style.display = 'block';
    setTimeout(() => document.addEventListener('click', function close() {
      dropdown.style.display = 'none';
      document.removeEventListener('click', close);
    }, { once: true }));
  }
}

export function pickGroup(el) {
  const wrap = el.closest('.custom-select');
  wrap.querySelector('.custom-select-label').textContent = el.textContent;
  wrap.querySelector('input[type="hidden"]').value = el.dataset.value;
  wrap.querySelectorAll('.custom-select-option').forEach(o => o.classList.remove('selected'));
  el.classList.add('selected');
  wrap.querySelector('.custom-select-dropdown').style.display = 'none';
}

export async function createGroupInline(el) {
  const wrap = el.closest('.custom-select');
  wrap.querySelector('.custom-select-dropdown').style.display = 'none';
  const name = prompt('New group name:');
  if (!name?.trim()) return;
  try {
    const group = await api('/groups', { method: 'POST', body: { name: name.trim() } });
    const opt = document.createElement('div');
    opt.className = 'custom-select-option';
    opt.dataset.value = group.id;
    opt.textContent = name.trim();
    opt.setAttribute('onclick', 'pickGroup(this)');
    const divider = wrap.querySelector('.custom-select-divider');
    divider.parentNode.insertBefore(opt, divider);
    pickGroup(opt);
    toast('Group created', 'success');
  } catch (e) { toast(e.message, 'error'); }
}

// ── Formatting ───────────────────────────────────────────────────────────────
export function fmtDate(iso) {
  if (!iso) return '—';
  const d = new Date(iso);
  const Y = d.getFullYear();
  const M = String(d.getMonth() + 1).padStart(2, '0');
  const D = String(d.getDate()).padStart(2, '0');
  const h = String(d.getHours()).padStart(2, '0');
  const m = String(d.getMinutes()).padStart(2, '0');
  return `${Y}-${M}-${D} ${h}:${m}`;
}

// ── Relative time ───────────────────────────────────────────────────────────
export function relativeTime(iso) {
  if (!iso) return '';
  const diff = Date.now() - new Date(iso).getTime();
  if (diff < 0) return 'just now';
  const mins = Math.floor(diff / 60000);
  if (mins < 1) return 'just now';
  if (mins < 60) return `${mins}m ago`;
  const hrs = Math.floor(mins / 60);
  if (hrs < 24) return `${hrs}h ago`;
  const days = Math.floor(hrs / 24);
  if (days < 7) return `${days}d ago`;
  const weeks = Math.floor(days / 7);
  if (weeks < 5) return `${weeks}w ago`;
  const months = Math.floor(days / 30);
  return `${months}mo ago`;
}

// Future counterpart of relativeTime: "in 5m", "in 3h", "due now".
export function untilTime(iso) {
  if (!iso) return '';
  const diff = new Date(iso).getTime() - Date.now();
  if (diff <= 30000) return 'due now';
  const mins = Math.round(diff / 60000);
  if (mins < 60) return `in ${mins}m`;
  const hrs = Math.floor(mins / 60);
  if (hrs < 24) return `in ${hrs}h${mins % 60 ? ` ${mins % 60}m` : ''}`;
  return `in ${Math.floor(hrs / 24)}d`;
}

// ── Schedules ────────────────────────────────────────────────────────────────
// Cron runs in the server's timezone (see /schedule/status); weekdays use standard cron
// numbering (0/7 = Sunday), which the backend translates for APScheduler.
export const SCHEDULE_PRESETS = [
  { label: 'Every 15 min', cron: '*/15 * * * *' },
  { label: 'Every 30 min', cron: '*/30 * * * *' },
  { label: 'Every hour', cron: '0 * * * *' },
  { label: 'Every 6 hours', cron: '0 */6 * * *' },
  { label: 'Every 12 hours', cron: '0 */12 * * *' },
  { label: 'Daily at 09:00', cron: '0 9 * * *' },
];

export const WEEKDAYS = ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'];
const _DOW_NUM = ['sun', 'mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'];

// Parse a day-of-week field into a sorted list of names, or null if it's not a simple list.
// Numbers use standard cron (0 and 7 = Sunday) and are expanded before mapping, so 0-7 is every day.
export function parseWeekdays(field) {
  if (field === '*') return [...WEEKDAYS];
  const out = new Set();
  for (const part of field.toLowerCase().split(',')) {
    const m = part.match(/^([a-z]{3}|\d)(?:-([a-z]{3}|\d))?$/);
    if (!m) return null;
    const [a, b = a] = [m[1], m[2]];
    if (/^\d$/.test(a) && /^\d$/.test(b)) {
      if (+a > 7 || +b > 7 || +a > +b) return null;
      for (let n = +a; n <= +b; n++) out.add(_DOW_NUM[n]);
      continue;
    }
    const ia = WEEKDAYS.indexOf(a), ib = WEEKDAYS.indexOf(b);
    if (ia < 0 || ib < 0 || ia > ib) return null;
    for (let i = ia; i <= ib; i++) out.add(WEEKDAYS[i]);
  }
  return WEEKDAYS.filter(d => out.has(d));
}

const _cap = d => d[0].toUpperCase() + d.slice(1);

export function describeCron(expr) {
  const cron = (expr || '').trim();
  if (!cron) return 'Manual only';
  const preset = SCHEDULE_PRESETS.find(p => p.cron === cron);
  if (preset) return preset.label;
  const f = cron.split(/\s+/);
  if (f.length !== 5) return cron;
  const [mi, h, dom, mon, dow] = f;
  if (dom !== '*' || mon !== '*') return cron;
  let m;
  if (h === '*' && dow === '*' && (m = mi.match(/^\*\/(\d+)$/))) return `Every ${m[1]} min`;
  if (/^\d+$/.test(mi) && dow === '*') {
    if (h === '*') return `Hourly at :${mi.padStart(2, '0')}`;
    if ((m = h.match(/^\*\/(\d+)$/))) return `Every ${m[1]} hours`;
  }
  if (/^\d+$/.test(mi) && /^\d+$/.test(h)) {
    const time = `${h.padStart(2, '0')}:${mi.padStart(2, '0')}`;
    const days = parseWeekdays(dow);
    if (!days) return cron;
    if (days.length === 7) return `Daily at ${time}`;
    if (days.join() === 'mon,tue,wed,thu,fri') return `Weekdays at ${time}`;
    return `${days.map(_cap).join(', ')} at ${time}`;
  }
  return cron;
}

// ── Badges ───────────────────────────────────────────────────────────────────
export function statusBadge(item) {
  const errs = item.consecutive_errors || 0;
  if (!item.active) {
    return item.paused_reason === 'errors'
      ? `<span class="badge badge-error" title="Paused automatically after ${errs} failed checks in a row">Auto-paused</span>`
      : '<span class="badge badge-paused">Paused</span>';
  }
  if (!item.last_checked_at) return '<span class="badge badge-never">Never checked</span>';
  if (errs > 0) {
    const kept = item.last_value !== null ? '; showing the last good value' : '';
    return `<span class="badge badge-error" title="${errs} failed check${errs > 1 ? 's' : ''} in a row${kept}">Last check failed${errs > 1 ? ` \u00d7${errs}` : ''}</span>`;
  }
  if (item.last_value === null) return '<span class="badge badge-error">Error</span>';
  return '<span class="badge badge-stable">Stable</span>';
}

export function trackingModeBadge(item) {
  if (item.tracking_mode === 'content') {
    return '<span class="badge badge-content">Content</span>';
  }
  if (item.tracking_mode === 'image') {
    return '<span class="badge badge-content">Image</span>';
  }
  return '<span class="badge badge-price">Price</span>';
}

// ── Item actions ─────────────────────────────────────────────────────────────
export async function togglePause(id, currentActive) {
  try {
    await api(`/items/${id}`, { method: 'PATCH', body: { active: !currentActive } });
    toast(currentActive ? 'Item paused' : 'Item resumed', 'success');
    window.navigate();
  } catch (e) { toast(e.message, 'error'); }
}

export async function checkItem(id) {
  try {
    toast('Checking...', 'info');
    const diff = await api(`/items/${id}/check`, { method: 'POST' });
    if (diff.diff_type === 'error') {
      toast(diff.error_message || 'Check failed', 'error');
    } else {
      toast(diff.changed ? `Changed: ${diff.diff_type.replace(/_/g, ' ')}`
        : diff.diff_type === 'first_value' ? 'First value recorded' : 'No change',
        diff.changed ? 'success' : 'info');
    }
    window.navigate();
  } catch (e) {
    toast(e.message, 'error');
  }
}

// Check items in small batches so long runs show progress instead of a frozen button.
export async function checkWithProgress(btn, ids, { batchSize = 5 } = {}) {
  if (!ids.length) { toast('Nothing to check', 'info'); return; }
  const label = btn.textContent;
  btn.disabled = true;
  let done = 0, changed = 0, errors = 0;
  btn.textContent = `0/${ids.length} checked`;
  try {
    for (let i = 0; i < ids.length; i += batchSize) {
      const results = await api('/items/check-selected', { method: 'POST', body: { ids: ids.slice(i, i + batchSize) } });
      done += results.length;
      changed += results.filter(r => r.changed).length;
      errors += results.filter(r => r.diff_type === 'error' || r.error).length;
      btn.textContent = `${done}/${ids.length} checked`;
    }
  } catch (e) {
    toast(`Stopped after ${done} of ${ids.length}: ${e.message}`, 'error');
    btn.disabled = false;
    btn.textContent = label;
    return;
  }
  toast(`Done: ${done} checked, ${changed} changed, ${errors} error${errors === 1 ? '' : 's'}`,
    errors ? 'error' : changed ? 'success' : 'info');
  window.navigate();
}

export async function deleteItem(id) {
  if (!confirm('Delete this item and all its history?')) return;
  try {
    await api(`/items/${id}`, { method: 'DELETE' });
    toast('Item deleted', 'success');
    location.hash = 'items';
  } catch (e) {
    toast(e.message, 'error');
  }
}

export async function deleteErrorSnapshots(itemId) {
  if (!confirm('Delete all error snapshots for this item?')) return;
  try {
    const result = await api(`/items/${itemId}/snapshots/errors`, { method: 'DELETE' });
    toast(`Deleted ${result.deleted} error snapshot(s)`, 'success');
    window.navigate();
  } catch (e) {
    toast(e.message, 'error');
  }
}

// ── Nav highlighting ─────────────────────────────────────────────────────────
const _NAV_ALIASES = { group: 'groups', prices: 'items', content: 'items', item: 'items' };

export function updateActiveNav(path) {
  const active = _NAV_ALIASES[path] || path;
  document.querySelectorAll('.nav-link').forEach(link => {
    const nav = link.getAttribute('data-nav');
    if (nav === active) {
      link.classList.add('active');
    } else {
      link.classList.remove('active');
    }
  });
}

// ── Download helper ──────────────────────────────────────────────────────────
export function downloadBlob(content, filename, type) {
  const blob = new Blob([content], { type });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

// ── Expose all on window for inline handlers ─────────────────────────────────
Object.assign(window, {
  API, api, toast, esc, truncate, relativeTime,
  toggleMenu, toggleCustomSelect, pickGroup, createGroupInline,
  fmtDate, statusBadge, trackingModeBadge, untilTime, describeCron,
  togglePause, checkItem, deleteItem, deleteErrorSnapshots,
  updateActiveNav,
});
