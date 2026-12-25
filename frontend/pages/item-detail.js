/* Webtron — Item detail page (price + content views) */

import { api, esc, fmtDate, truncate, toast, statusBadge, trackingModeBadge, downloadBlob, API, relativeTime, hydrateAuthMedia, describeCron, untilTime } from '../lib.js';

export async function render(app, { id }) {
  const [item, snapshots, schedStatus] = await Promise.all([
    api(`/items/${id}`),
    api(`/items/${id}/snapshots?limit=200`),
    api('/schedule/status').catch(() => null),
  ]);
  const sched = schedStatus?.items.find(s => s.item_id === item.id);
  _scheduleLine = scheduleLine(item, sched);

  const hostname = new URL(item.url).hostname;
  let groupBit = '';
  if (item.group_id) {
    try {
      const group = await api(`/groups/${item.group_id}`);
      groupBit = ` · <a href="#group/${group.id}">${esc(group.name)}</a>`;
    } catch (e) { /* group may have been deleted */ }
  }
  if (item.tracking_mode === 'image') {
    await renderImageDetail(app, item, snapshots, hostname, groupBit);
  } else if (item.tracking_mode === 'content') {
    await renderContentDetail(app, item, snapshots, hostname, groupBit);
  } else {
    await renderPriceDetail(app, item, snapshots, hostname, groupBit);
  }
  hydrateAuthMedia(app);
}

let _scheduleLine = '';

const _STATE_TEXT = {
  manual: 'Manual only: checked when you press Check now',
  paused: 'Paused: not checked automatically',
  auto_paused: 'Auto-paused after repeated errors: resume to restart checks',
  invalid_schedule: 'Schedule is invalid, so it never runs',
  not_registered: 'Scheduled, but the scheduler has no job for it',
};

function scheduleLine(item, sched) {
  if (!sched) return '';
  if (sched.review) {
    return `<div class="schedule-line schedule-line-warn"><a href="#auto-refresh/attention">Weekday numbers in this schedule changed meaning: choose old or standard days</a></div>`;
  }
  const cls = sched.state === 'scheduled' ? '' : ' schedule-line-warn';
  const text = sched.state === 'scheduled'
    ? `Auto-refresh: ${describeCron(item.check_schedule)} \u00b7 next ${fmtDate(sched.next_run_at)} (${untilTime(sched.next_run_at)})`
    : _STATE_TEXT[sched.state] || sched.state;
  return `<div class="schedule-line${cls}"><a href="#auto-refresh">${esc(text)}</a></div>`;
}

async function renderPriceDetail(app, item, snapshots, hostname, groupBit) {
  const lastPrice = item.last_value ? parseFloat(item.last_value) : null;

  let changeBadge = '';
  const priceSnaps = snapshots
    .filter(s => s.fetch_status === 'ok' && s.extracted_value !== null)
    .reverse();
  if (priceSnaps.length >= 2) {
    const minP = Math.min(...priceSnaps.map(s => parseFloat(s.extracted_value)));
    if (lastPrice !== null) {
      const diff = lastPrice - minP;
      const pct = (diff / minP * 100);
      if (Math.abs(pct) < 0.3)
        changeBadge = '<span class="price-change same">At lowest</span>';
      else if (lastPrice > minP)
        changeBadge = `<span class="price-change up">\u2191 +${diff.toFixed(2)} (+${pct.toFixed(1)}%) vs lowest</span>`;
      else
        changeBadge = `<span class="price-change down">\u2193 ${Math.abs(diff).toFixed(2)} (-${Math.abs(pct).toFixed(1)}%) vs lowest</span>`;
    }
  }

  app.innerHTML = `
    <div class="card">
      <div class="product-header">
        <div class="product-info">
          <div class="product-name">${esc(item.name || item.url)} ${trackingModeBadge(item)}</div>
          <div class="product-shop"><a href="${esc(item.url)}" target="_blank" rel="noopener" class="hostname-link">${esc(hostname)}</a> · ${esc(item.fetcher_mode)}${item.last_extra?.extractor ? ` · ${esc(item.last_extra.extractor)}` : ''}${groupBit}</div>
          ${_scheduleLine}
        </div>
        <div class="price-block">
          <div class="current-price">${lastPrice !== null ? lastPrice.toFixed(2) : '—'}${item.last_extra?.currency ? ` <span class="currency-code">${esc(item.last_extra.currency)}</span>` : ''}</div>
          ${changeBadge}
          ${item.last_extra?.stock
            ? `<div class="stock-count">${esc(item.last_extra.stock)} in stock</div>`
            : item.last_extra?.availability
              ? `<div class="stock-count">${esc(item.last_extra.availability)}</div>`
              : ''}
        </div>
      </div>
      <div id="price-chart"></div>
    </div>

    <div style="margin-top:0.75rem; display:flex; gap:0.5rem; flex-wrap:wrap;">
      <button class="btn" onclick="checkItem(${item.id})">Check now</button>
      <button class="btn btn-secondary" onclick="togglePause(${item.id}, ${item.active})">${item.active ? 'Pause' : 'Resume'}</button>
      <a href="#item/${item.id}/edit" class="btn btn-secondary">Edit</a>
      <button class="btn btn-secondary" onclick="exportItemCSV(${item.id}, this)">Export CSV</button>
      <button class="btn btn-danger" onclick="deleteItem(${item.id})">Delete</button>
    </div>

    <div class="card" style="margin-top:0.75rem;">
      <div class="form-section">
        <div class="form-title" style="display:flex;align-items:center;gap:0.5rem;">Snapshot History
          ${snapshots.some(s => s.fetch_status !== 'ok')
            ? `<button class="btn btn-danger" style="font-size:0.75rem;padding:0.15rem 0.5rem;" onclick="deleteErrorSnapshots(${item.id})">Delete errors</button>`
            : ''}
        </div>
        <table class="snapshot-table">
          <thead><tr><th>Date</th><th>Value</th><th>Stock</th><th>Status</th></tr></thead>
          <tbody>
            ${snapshots.slice(0, 50).map((s, i, arr) => {
              let changeBit = '';
              const prev = arr[i + 1];
              if (prev && s.fetch_status === 'ok' && prev.fetch_status === 'ok'
                  && s.extracted_value != null && prev.extracted_value != null) {
                const cur = parseFloat(s.extracted_value);
                const old = parseFloat(prev.extracted_value);
                if (!isNaN(cur) && !isNaN(old) && cur !== old) {
                  const diff = cur - old;
                  const pct = (diff / old) * 100;
                  const cls = diff > 0 ? 'snap-up' : 'snap-down';
                  const sign = diff > 0 ? '+' : '';
                  changeBit = ` <span class="${cls}">${sign}${diff.toFixed(2)} (${sign}${pct.toFixed(2)}%)</span>`;
                }
              }
              return `<tr>
              <td>${fmtDate(s.fetched_at)}</td>
              <td>${esc(s.extracted_value || '—')}${changeBit}</td>
              <td>${esc(s.extracted_extra?.stock || s.extracted_extra?.availability || '—')}</td>
              <td>${s.fetch_status !== 'ok' && s.error_message
                ? `<span class="badge badge-error" title="${esc(s.error_message)}">${esc(s.fetch_status)}</span>`
                : `<span class="badge badge-${s.fetch_status === 'ok' ? 'stable' : 'error'}">${esc(s.fetch_status)}</span>`
              }</td>
            </tr>`;}).join('')}
            ${!snapshots.length ? '<tr><td colspan="4" class="loading-row">No snapshots yet</td></tr>' : ''}
          </tbody>
        </table>
      </div>
    </div>

    ${renderAlertSection(item)}
  `;

  // Initialize chart
  if (priceSnaps.length >= 2) {
    window._currentChart = new PriceChart('price-chart');
    const dailyMap = new Map();
    priceSnaps.forEach(s => {
      const date = s.fetched_at.split('T')[0];
      dailyMap.set(date, parseFloat(s.extracted_value));
    });
    const chartData = Array.from(dailyMap, ([date, price]) => ({ date, price }));
    window._currentChart.setData(chartData, item.last_extra?.currency);
  }
}

async function renderContentDetail(app, item, snapshots, hostname, groupBit) {
  const okSnaps = snapshots.filter(s => s.fetch_status === 'ok' && s.extracted_value !== null);

  // Compute content change stats
  let changeCount = 0;
  for (let i = 0; i < okSnaps.length - 1; i++) {
    if (okSnaps[i].extracted_value !== okSnaps[i + 1].extracted_value) changeCount++;
  }
  const hasScreenshots = snapshots.some(s => s.screenshot_path);

  let diffData = null;
  try { diffData = await api(`/items/${item.id}/diff`); } catch (e) { /* handled below */ }

  app.innerHTML = `
    <div class="card">
      <div class="product-header">
        <div class="product-info">
          <div class="product-name">${esc(item.name || item.url)} ${trackingModeBadge(item)}</div>
          <div class="product-shop"><a href="${esc(item.url)}" target="_blank" rel="noopener" class="hostname-link">${esc(hostname)}</a> · ${esc(item.fetcher_mode)}${item.last_extra?.extractor ? ` · ${esc(item.last_extra.extractor)}` : ''}${groupBit}</div>
          ${_scheduleLine}
        </div>
        <div class="content-stats">
          <div style="text-align:right;">
            <div style="font-size:1.1rem;font-weight:700;">${changeCount} change${changeCount !== 1 ? 's' : ''}</div>
            <div style="font-size:0.75rem;color:var(--text-dim);">${okSnaps.length} snapshot${okSnaps.length !== 1 ? 's' : ''}${item.last_changed_at ? ` · last changed ${relativeTime(item.last_changed_at)}` : ''}</div>
          </div>
        </div>
      </div>
      <div class="form-section">
        <div class="form-title">Current Value</div>
        ${item.last_value !== null ? (() => {
          const lines = item.last_value.split('\n').length;
          const chars = item.last_value.length;
          return `<div class="content-summary">${chars.toLocaleString()} chars, ${lines} line${lines !== 1 ? 's' : ''} · <em>${esc(truncate(item.last_value.replace(/\\n/g, ' '), 100))}</em></div>
          <details>
            <summary style="font-size:0.78rem;color:var(--text-mid);cursor:pointer;margin-top:0.4rem;">Show full content</summary>
            <pre class="content-preview">${esc(item.last_value)}</pre>
          </details>`;
        })() : '<span style="color:var(--text-dim);">\u2014</span>'}
      </div>
      <div class="form-section">
        <div class="form-title">Content Diff</div>
        ${(item.extractor_config?.selector) ? `<div style="display:flex;gap:4px;margin-bottom:0.75rem;">
          <button class="range-btn active" id="diff-src-selector" onclick="switchDiffSource(${item.id},'selector')">Selector</button>
          <button class="range-btn" id="diff-src-full" onclick="switchDiffSource(${item.id},'full_page')">Full page</button>
        </div>` : ''}
        ${renderSnapshotPicker(okSnaps, diffData)}
        <div id="diff-container">${renderSideBySideDiff(diffData)}</div>
      </div>
      ${hasScreenshots ? `
      <div class="form-section">
        <div class="form-title">Latest Screenshot</div>
        ${(() => {
          const latestWithScreenshot = snapshots.find(s => s.screenshot_path);
          return latestWithScreenshot ? `<div style="text-align:center;"><img data-auth-src="/${esc(latestWithScreenshot.screenshot_path)}" alt="Page screenshot" style="max-width:100%;border:1px solid var(--border);border-radius:6px;"></div>` : '';
        })()}
      </div>` : ''}
    </div>

    <div style="margin-top:0.75rem; display:flex; gap:0.5rem; flex-wrap:wrap;">
      <button class="btn" onclick="checkItem(${item.id})">Check now</button>
      <button class="btn btn-secondary" onclick="togglePause(${item.id}, ${item.active})">${item.active ? 'Pause' : 'Resume'}</button>
      <a href="#item/${item.id}/edit" class="btn btn-secondary">Edit</a>
      <button class="btn btn-secondary" onclick="exportItemCSV(${item.id}, this)">Export CSV</button>
      <button class="btn btn-danger" onclick="deleteItem(${item.id})">Delete</button>
    </div>

    <div class="card" style="margin-top:0.75rem;">
      <div class="form-section">
        <div class="form-title" style="display:flex;align-items:center;gap:0.5rem;">Snapshot History
          ${snapshots.some(s => s.fetch_status !== 'ok')
            ? `<button class="btn btn-danger" style="font-size:0.75rem;padding:0.15rem 0.5rem;" onclick="deleteErrorSnapshots(${item.id})">Delete errors</button>`
            : ''}
        </div>
        <table class="snapshot-table">
          <thead><tr><th>Date</th><th>Changes</th>${hasScreenshots ? '<th>Screenshot</th>' : ''}<th>Status</th></tr></thead>
          <tbody>
            ${snapshots.slice(0, 50).map((s, i, arr) => {
              let changeBit = '';
              const prev = arr[i + 1];
              if (s.fetch_status === 'ok' && s.extracted_value != null) {
                if (prev && prev.fetch_status === 'ok' && prev.extracted_value != null) {
                  if (s.extracted_value === prev.extracted_value) {
                    changeBit = '<span style="color:var(--text-dim);font-size:0.78rem;">No change</span>';
                  } else {
                    const charDiff = s.extracted_value.length - prev.extracted_value.length;
                    const lineDiff = s.extracted_value.split('\n').length - prev.extracted_value.split('\n').length;
                    const parts = [];
                    if (charDiff !== 0) parts.push(`<span class="${charDiff > 0 ? 'snap-up' : 'snap-down'}">${charDiff > 0 ? '+' : ''}${charDiff} chars</span>`);
                    if (lineDiff !== 0) parts.push(`<span class="${lineDiff > 0 ? 'snap-up' : 'snap-down'}">${lineDiff > 0 ? '+' : ''}${lineDiff} lines</span>`);
                    changeBit = parts.join(', ') || '<span style="color:var(--text-mid);font-size:0.78rem;">Modified</span>';
                  }
                } else {
                  changeBit = '<span style="color:var(--text-dim);font-size:0.78rem;">Initial</span>';
                }
              }
              return `<tr>
              <td>${fmtDate(s.fetched_at)}</td>
              <td title="${esc(s.extracted_value || '')}">${changeBit || '—'}</td>
              ${hasScreenshots ? `<td>${s.screenshot_path ? `<a href="#" data-auth-href="/${esc(s.screenshot_path)}" style="color:var(--green);font-size:0.8rem;">View</a>` : '—'}</td>` : ''}
              <td>${s.fetch_status !== 'ok' && s.error_message
                ? `<span class="badge badge-error" title="${esc(s.error_message)}">${esc(s.fetch_status)}</span>`
                : `<span class="badge badge-${s.fetch_status === 'ok' ? 'stable' : 'error'}">${esc(s.fetch_status)}</span>`
              }</td>
            </tr>`;}).join('')}
            ${!snapshots.length ? `<tr><td colspan="${hasScreenshots ? 4 : 3}" class="loading-row">No snapshots yet</td></tr>` : ''}
          </tbody>
        </table>
      </div>
    </div>

    ${renderAlertSection(item)}
  `;

  setupDiffPicker(item.id);
}

// ── Image detail view ───────────────────────────────────────────────────────

async function renderImageDetail(app, item, snapshots, hostname, groupBit) {
  const okSnaps = snapshots.filter(s => s.fetch_status === 'ok' && s.extracted_value);
  const similarity = item.last_extra?.image_similarity;
  const latestPath = item.last_value;

  app.innerHTML = `
    <div class="card">
      <div class="product-header">
        <div class="product-info">
          <div class="product-name">${esc(item.name || item.url)} ${trackingModeBadge(item)}</div>
          <div class="product-shop"><a href="${esc(item.url)}" target="_blank" rel="noopener" class="hostname-link">${esc(hostname)}</a> · ${esc(item.fetcher_mode)}${item.last_extra?.extractor ? ` · ${esc(item.last_extra.extractor)}` : ''}${groupBit}</div>
          ${_scheduleLine}
        </div>
        <div class="price-block">
          <div class="current-price" style="font-size:1.1rem;">${similarity != null ? `${(similarity * 100).toFixed(1)}%` : '—'}</div>
          <div style="font-size:0.75rem;color:var(--text-dim);">similarity</div>
        </div>
      </div>
      ${latestPath ? `
      <div class="form-section">
        <div class="form-title">Latest Screenshot</div>
        <div style="text-align:center;"><img data-auth-src="/${esc(latestPath)}" alt="Latest screenshot" style="max-width:100%;border:1px solid var(--border);border-radius:6px;"></div>
      </div>` : ''}
    </div>

    <div style="margin-top:0.75rem; display:flex; gap:0.5rem; flex-wrap:wrap;">
      <button class="btn" onclick="checkItem(${item.id})">Check now</button>
      <button class="btn btn-secondary" onclick="togglePause(${item.id}, ${item.active})">${item.active ? 'Pause' : 'Resume'}</button>
      <a href="#item/${item.id}/edit" class="btn btn-secondary">Edit</a>
      <button class="btn btn-secondary" onclick="exportItemCSV(${item.id}, this)">Export CSV</button>
      <button class="btn btn-danger" onclick="deleteItem(${item.id})">Delete</button>
    </div>

    <div class="card" style="margin-top:0.75rem;">
      <div class="form-section">
        <div class="form-title" style="display:flex;align-items:center;gap:0.5rem;">Snapshot History
          ${snapshots.some(s => s.fetch_status !== 'ok')
            ? `<button class="btn btn-danger" style="font-size:0.75rem;padding:0.15rem 0.5rem;" onclick="deleteErrorSnapshots(${item.id})">Delete errors</button>`
            : ''}
        </div>
        <table class="snapshot-table">
          <thead><tr><th>Date</th><th>Screenshot</th><th>Similarity</th><th>Status</th></tr></thead>
          <tbody>
            ${snapshots.slice(0, 50).map(s => {
              const sim = s.extracted_extra?.image_similarity;
              return `<tr>
              <td>${fmtDate(s.fetched_at)}</td>
              <td>${s.extracted_value ? `<a href="#" data-auth-href="/${esc(s.extracted_value)}" style="color:var(--green);font-size:0.8rem;">View screenshot</a>` : '—'}</td>
              <td>${sim != null ? `${(sim * 100).toFixed(1)}%` : '—'}</td>
              <td>${s.fetch_status !== 'ok' && s.error_message
                ? `<span class="badge badge-error" title="${esc(s.error_message)}">${esc(s.fetch_status)}</span>`
                : `<span class="badge badge-${s.fetch_status === 'ok' ? 'stable' : 'error'}">${esc(s.fetch_status)}</span>`
              }</td>
            </tr>`;}).join('')}
            ${!snapshots.length ? '<tr><td colspan="4" class="loading-row">No snapshots yet</td></tr>' : ''}
          </tbody>
        </table>
      </div>
    </div>

    ${renderAlertSection(item)}
  `;
}

// ── Side-by-side diff helpers ────────────────────────────────────────────────

function renderSnapshotPicker(okSnaps, diffData) {
  if (okSnaps.length < 2) return '';
  const oldId = diffData?.old_snapshot_id;
  const newId = diffData?.new_snapshot_id;
  return `
    <div class="diff-picker-row">
      <label class="diff-picker-label">Old:
        <select id="diff-old-snap" class="diff-picker-select">
          ${okSnaps.map(s => `<option value="${s.id}" ${s.id === oldId ? 'selected' : ''}>${fmtDate(s.fetched_at)}</option>`).join('')}
        </select>
      </label>
      <label class="diff-picker-label">New:
        <select id="diff-new-snap" class="diff-picker-select">
          ${okSnaps.map(s => `<option value="${s.id}" ${s.id === newId ? 'selected' : ''}>${fmtDate(s.fetched_at)}</option>`).join('')}
        </select>
      </label>
      <button class="btn btn-secondary btn-small" id="diff-compare-btn">Compare</button>
    </div>`;
}

function setupDiffPicker(itemId) {
  const btn = document.getElementById('diff-compare-btn');
  if (!btn) return;
  btn.addEventListener('click', async () => {
    const oldId = document.getElementById('diff-old-snap').value;
    const newId = document.getElementById('diff-new-snap').value;
    if (oldId === newId) { toast('Select two different snapshots', 'info'); return; }
    const container = document.getElementById('diff-container');
    container.innerHTML = '<div class="loading-row"><span class="spinner"></span></div>';
    try {
      const diff = await api(`/items/${itemId}/diff?old_snapshot_id=${oldId}&new_snapshot_id=${newId}`);
      container.innerHTML = renderSideBySideDiff(diff);
    } catch (e) {
      container.innerHTML = `<p style="font-size:0.82rem;color:var(--text-dim);">Error loading diff</p>`;
    }
  });
}

async function switchDiffSource(itemId, source) {
  document.getElementById('diff-src-selector')?.classList.toggle('active', source === 'selector');
  document.getElementById('diff-src-full')?.classList.toggle('active', source === 'full_page');
  const container = document.getElementById('diff-container');
  container.innerHTML = '<div class="loading-row"><span class="spinner"></span></div>';
  let url = `/items/${itemId}/diff`;
  const params = [];
  const oldSel = document.getElementById('diff-old-snap');
  const newSel = document.getElementById('diff-new-snap');
  if (oldSel && newSel) { params.push(`old_snapshot_id=${oldSel.value}`, `new_snapshot_id=${newSel.value}`); }
  if (source === 'full_page') params.push('source=full_page');
  if (params.length) url += '?' + params.join('&');
  try {
    const diff = await api(url);
    container.innerHTML = renderSideBySideDiff(diff);
  } catch (e) {
    container.innerHTML = '<p style="font-size:0.82rem;color:var(--text-dim);">Error loading diff</p>';
  }
}

function renderSideBySideDiff(diff) {
  if (!diff) return '<p style="font-size:0.82rem;color:var(--text-dim);">Could not load diff</p>';
  if (diff.diff_type === 'insufficient_data')
    return '<p style="font-size:0.82rem;color:var(--text-dim);">Need at least 2 snapshots to show diff</p>';
  if (!diff.changed)
    return '<p style="font-size:0.82rem;color:var(--text-dim);">No changes detected</p>';

  const rows = diff.side_by_side || [];
  const s = diff.summary || {};

  const parts = [];
  if (s.added)    parts.push(`<span class="diff-stat diff-stat-added">+${s.added} added</span>`);
  if (s.removed)  parts.push(`<span class="diff-stat diff-stat-removed">\u2212${s.removed} removed</span>`);
  if (s.modified) parts.push(`<span class="diff-stat diff-stat-modified">${s.modified} modified</span>`);
  const summaryHtml = parts.length ? `<div class="diff-summary">${parts.join(' ')}</div>` : '';

  const processed = collapsibleRows(rows);

  let tbody = '';
  for (const row of processed) {
    if (row._collapsed) {
      tbody += `<tr class="diff-collapse-row"><td colspan="4" class="diff-collapse-cell">\u2022\u2022\u2022 ${row._count} unchanged lines \u2022\u2022\u2022</td></tr>`;
      continue;
    }
    const ln = row.left_num ?? '';
    const rn = row.right_num ?? '';
    const lc = row.type === 'replace' && row.left_segments
      ? renderSegments(row.left_segments) : esc(row.left_text);
    const rc = row.type === 'replace' && row.right_segments
      ? renderSegments(row.right_segments) : esc(row.right_text);
    tbody += `<tr class="diff-row-${row.type}">
      <td class="diff-ln">${ln}</td><td class="diff-cell diff-cell-l">${lc}</td>
      <td class="diff-ln">${rn}</td><td class="diff-cell diff-cell-r">${rc}</td></tr>`;
  }

  const dateRow = (diff.old_snapshot_date && diff.new_snapshot_date)
    ? `<div class="diff-dates"><span>${fmtDate(diff.old_snapshot_date)}</span><span>${fmtDate(diff.new_snapshot_date)}</span></div>` : '';

  return `${summaryHtml}${dateRow}
    <div class="diff-view-sbs"><table class="diff-table">
      <thead><tr><th class="diff-ln-hdr">#</th><th class="diff-col-hdr">Old</th>
        <th class="diff-ln-hdr">#</th><th class="diff-col-hdr">New</th></tr></thead>
      <tbody>${tbody}</tbody>
    </table></div>`;
}

function renderSegments(segs) {
  return segs.map(s => {
    const t = esc(s.text);
    return s.hl ? `<span class="diff-char-hl">${t}</span>` : t;
  }).join('');
}

function collapsibleRows(rows) {
  const out = [];
  let equal = [];
  function flush() {
    if (equal.length <= 6) { out.push(...equal); }
    else {
      out.push(...equal.slice(0, 3));
      out.push({ _collapsed: true, _count: equal.length - 6 });
      out.push(...equal.slice(-3));
    }
    equal = [];
  }
  for (const r of rows) {
    if (r.type === 'equal') { equal.push(r); }
    else { if (equal.length) flush(); out.push(r); }
  }
  if (equal.length) flush();
  return out;
}

function renderAlertSection(item) {
  const rules = item.alert_rules || [];
  return `
    <div class="card" style="margin-top:0.75rem;">
      <div class="form-section">
        <div class="form-title">Alert Rules</div>
        ${rules.length ? rules.map((r, i) => `
          <div class="rule-card">
            <div class="rule-info">
              <div class="rule-backend">${esc(r.backend)}</div>
              <div class="rule-conditions">
                Events: ${(r.conditions?.on || []).join(', ')}
                ${r.conditions?.price_below ? ' · Below ' + r.conditions.price_below : ''}
                ${r.conditions?.price_drop_pct ? ' · Drop >' + r.conditions.price_drop_pct + '%' : ''}
              </div>
            </div>
          </div>
        `).join('') : '<p style="font-size:0.82rem;color:var(--text-dim);">No alert rules configured</p>'}
      </div>
    </div>
  `;
}

// ── Export CSV (also used from detail page) ──────────────────────────────────
export async function exportItemCSV(itemId, btn) {
  btn.disabled = true;
  btn.textContent = 'Exporting…';
  try {
    const token = localStorage.getItem('webtron_token');
    const resp = await fetch(API + '/export/snapshots/csv?item_id=' + itemId,
      { headers: token ? { 'Authorization': 'Bearer ' + token } : {} });
    if (!resp.ok) throw new Error('Export failed');
    const text = await resp.text();
    const date = new Date().toISOString().slice(0, 10);
    downloadBlob(text, `webtron-item-${itemId}-${date}.csv`, 'text/csv');
    toast('CSV downloaded', 'success');
  } catch (e) { toast(e.message, 'error'); }
  btn.disabled = false;
  btn.textContent = 'Export CSV';
}

// ── Expose for inline handlers ───────────────────────────────────────────────
Object.assign(window, {
  switchDiffSource, exportItemCSV,
});
