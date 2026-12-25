/* Webtron — Settings page */

import { api, esc, toast, downloadBlob, API, authHeaders } from '../lib.js';

export async function render(app) {
  app.innerHTML = `
    <div class="page-title">Settings</div>
    <div class="card" style="padding:1.25rem;">
      <h3 style="margin:0 0 0.5rem;">Full Backup (JSON)</h3>
      <p style="color:var(--text-mid);font-size:0.85rem;margin:0 0 1rem;">Export or import all items, groups, alert rules, digest configs, and snapshot history as a single JSON file.</p>
      <div style="display:flex;gap:0.75rem;align-items:center;flex-wrap:wrap;">
        <button class="btn btn-small" id="export-json-btn" onclick="exportJSON(this)">Export JSON</button>
        <label class="btn btn-secondary btn-small" style="cursor:pointer;">
          Choose file…
          <input type="file" accept=".json" id="import-json-file" style="display:none" onchange="document.getElementById('import-json-name').textContent=this.files[0]?.name||'No file chosen'">
        </label>
        <span id="import-json-name" style="font-size:0.8rem;color:var(--text-mid);">No file chosen</span>
        <button class="btn btn-small" id="import-json-btn" onclick="importJSON(this)">Import JSON</button>
      </div>
    </div>
    <div class="card" style="padding:1.25rem;margin-top:1rem;">
      <h3 style="margin:0 0 0.5rem;">Bulk URL Import</h3>
      <p style="color:var(--text-mid);font-size:0.85rem;margin:0 0 1rem;">Paste multiple URLs (one per line) to create items in bulk.</p>
      <textarea id="bulk-urls" rows="5" style="width:100%;padding:8px 12px;border:1px solid var(--border);border-radius:7px;font-family:inherit;font-size:0.85rem;margin-bottom:0.75rem;" placeholder="https://example.com/product-1&#10;https://example.com/product-2&#10;https://example.com/product-3"></textarea>
      <button class="btn btn-small" id="bulk-import-btn" onclick="bulkImportUrls(this)">Import URLs</button>
      <div id="bulk-import-result" class="import-result" role="status"></div>
    </div>
    <div class="card" style="padding:1.25rem;margin-top:1rem;">
      <h3 style="margin:0 0 0.5rem;">Snapshot History (CSV)</h3>
      <p style="color:var(--text-mid);font-size:0.85rem;margin:0 0 1rem;">Export or import snapshot data as CSV. Items are matched by URL on import.</p>
      <div style="display:flex;gap:0.75rem;align-items:center;flex-wrap:wrap;">
        <button class="btn btn-small" id="export-csv-btn" onclick="exportSnapshotsCSV(this)">Export CSV</button>
        <label class="btn btn-secondary btn-small" style="cursor:pointer;">
          Choose file…
          <input type="file" accept=".csv" id="import-csv-file" style="display:none" onchange="document.getElementById('import-csv-name').textContent=this.files[0]?.name||'No file chosen'">
        </label>
        <span id="import-csv-name" style="font-size:0.8rem;color:var(--text-mid);">No file chosen</span>
        <button class="btn btn-small" id="import-csv-btn" onclick="importSnapshotsCSV(this)">Import CSV</button>
      </div>
    </div>`;
}

async function exportJSON(btn) {
  btn.disabled = true;
  btn.textContent = 'Exporting…';
  try {
    const data = await api('/export');
    const date = new Date().toISOString().slice(0, 10);
    downloadBlob(JSON.stringify(data, null, 2), `webtron-export-${date}.json`, 'application/json');
    toast('Export downloaded', 'success');
  } catch (e) { toast(e.message, 'error'); }
  btn.disabled = false;
  btn.textContent = 'Export JSON';
}

async function importJSON(btn) {
  const file = document.getElementById('import-json-file').files[0];
  if (!file) { toast('Select a JSON file first', 'error'); return; }
  btn.disabled = true;
  btn.textContent = 'Importing…';
  try {
    const text = await file.text();
    const data = JSON.parse(text);
    const stats = await api('/import', { method: 'POST', body: data });
    const parts = [];
    if (stats.groups_created) parts.push(`${stats.groups_created} groups`);
    if (stats.items_created) parts.push(`${stats.items_created} items`);
    if (stats.snapshots_created) parts.push(`${stats.snapshots_created} snapshots`);
    if (stats.items_skipped) parts.push(`${stats.items_skipped} skipped`);
    toast(parts.length ? 'Imported: ' + parts.join(', ') : 'Nothing new to import', 'success');
  } catch (e) { toast(e.message, 'error'); }
  btn.disabled = false;
  btn.textContent = 'Import JSON';
}

async function exportSnapshotsCSV(btn) {
  btn.disabled = true;
  btn.textContent = 'Exporting…';
  try {
    const resp = await fetch(API + '/export/snapshots/csv', { headers: authHeaders() });
    if (!resp.ok) throw new Error('Export failed');
    const text = await resp.text();
    const date = new Date().toISOString().slice(0, 10);
    downloadBlob(text, `webtron-snapshots-${date}.csv`, 'text/csv');
    toast('CSV downloaded', 'success');
  } catch (e) { toast(e.message, 'error'); }
  btn.disabled = false;
  btn.textContent = 'Export CSV';
}

async function importSnapshotsCSV(btn) {
  const file = document.getElementById('import-csv-file').files[0];
  if (!file) { toast('Select a CSV file first', 'error'); return; }
  btn.disabled = true;
  btn.textContent = 'Importing…';
  try {
    const text = await file.text();
    const resp = await fetch(API + '/import/snapshots/csv', {
      method: 'POST',
      headers: { 'Content-Type': 'text/csv', ...authHeaders() },
      body: text,
    });
    if (!resp.ok) {
      const err = await resp.json().catch(() => ({ detail: resp.statusText }));
      throw new Error(err.detail || 'Import failed');
    }
    const stats = await resp.json();
    const parts = [];
    if (stats.snapshots_created) parts.push(`${stats.snapshots_created} snapshots`);
    if (stats.rows_skipped) parts.push(`${stats.rows_skipped} rows skipped`);
    toast(parts.length ? 'Imported: ' + parts.join(', ') : 'Nothing new to import', 'success');
  } catch (e) { toast(e.message, 'error'); }
  btn.disabled = false;
  btn.textContent = 'Import CSV';
}

async function bulkImportUrls(btn) {
  const textarea = document.getElementById('bulk-urls');
  const urls = textarea.value.trim();
  if (!urls) { toast('Paste some URLs first', 'error'); return; }
  btn.disabled = true;
  btn.textContent = 'Importing…';
  try {
    const stats = await api('/import/urls', { method: 'POST', body: { urls } });
    const parts = [];
    if (stats.created) parts.push(`${stats.created} created`);
    if (stats.skipped_duplicate) parts.push(`${stats.skipped_duplicate} already tracked`);
    if (stats.skipped_invalid) parts.push(`${stats.skipped_invalid} not valid http(s) URLs`);
    toast(parts.length ? parts.join(', ') : 'Nothing to import', stats.created ? 'success' : 'info');
    // Imported items have no schedule, so they are never checked automatically: say so.
    document.getElementById('bulk-import-result').innerHTML = stats.created
      ? `${esc(parts.join(', '))}. New items have no schedule and are only checked when you ask.
         <a href="#auto-refresh/manual">Set a schedule for them</a>`
      : esc(parts.join(', '));
    textarea.value = '';
  } catch (e) { toast(e.message, 'error'); }
  btn.disabled = false;
  btn.textContent = 'Import URLs';
}

// ── Expose for inline handlers ───────────────────────────────────────────────
Object.assign(window, {
  exportJSON, importJSON, exportSnapshotsCSV, importSnapshotsCSV, bulkImportUrls,
});
