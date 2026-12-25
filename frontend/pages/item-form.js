/* Webtron — Item create/edit form */

import { api, esc, fmtDate, toast, SCHEDULE_PRESETS, WEEKDAYS, parseWeekdays, describeCron } from '../lib.js';

let alertRules = [];
let browserSteps = [];

const STEP_ACTIONS = [
  { value: 'click',    label: 'Click',       hasSelector: true,  hasValue: false },
  { value: 'type',     label: 'Type',        hasSelector: true,  hasValue: true  },
  { value: 'js',       label: 'Run JS',      hasSelector: false, hasValue: true  },
  { value: 'wait',     label: 'Wait (sec)',   hasSelector: false, hasValue: true  },
  { value: 'wait_for', label: 'Wait for',    hasSelector: true,  hasValue: false },
  { value: 'scroll',   label: 'Scroll down', hasSelector: false, hasValue: false },
  { value: 'press',    label: 'Press key',   hasSelector: false, hasValue: true  },
];

export async function render(app, { id, group_id } = {}) {
  let item = { url: '', name: '', fetcher_mode: 'http', tracking_mode: 'price', extractor_config: {}, check_schedule: '', active: true, alert_rules: [], digest_config: {}, group_id: null };
  const groups = await api('/groups');
  if (id) {
    item = await api(`/items/${id}`);
  } else if (group_id) {
    item.group_id = parseInt(group_id);
  }

  const ec = item.extractor_config || {};
  // Variant choice: kept as saved unless Auto-detect lists the variants again.
  _variantChoices = null;
  _savedVariant = { id: ec.variant_id, title: ec.variant_title, index: ec.variant_index };

  app.innerHTML = `
    <div class="card">
      <div class="tab-bar">
        <button class="tab-btn active" data-tab="general" onclick="switchFormTab('general')">General</button>
        <button class="tab-btn" data-tab="filtering" onclick="switchFormTab('filtering')">Filtering</button>
        <button class="tab-btn" data-tab="schedule" onclick="switchFormTab('schedule')">Schedule</button>
        <button class="tab-btn" data-tab="alerts" onclick="switchFormTab('alerts')">Alerts</button>
        <button class="tab-btn" data-tab="digest" onclick="switchFormTab('digest')">Digest</button>
      </div>

      <div class="tab-panel active" data-tab="general">
        <div class="form-section">
          <div class="form-group">
            <label>URL</label>
            <input id="f-url" value="${esc(item.url)}" placeholder="https://example.com/product">
          </div>

          <div class="form-row">
            <div class="form-group" style="flex:2">
              <label>Name</label>
              <input id="f-name" value="${esc(item.name)}" placeholder="Product name">
            </div>
            <div class="form-group" style="flex:1">
              <label>Group</label>
              <div class="custom-select" id="f-group-wrap">
                <button type="button" class="custom-select-btn" onclick="toggleCustomSelect(this)">
                  <span class="custom-select-label">${item.group_id ? esc(groups.find(g => g.id == item.group_id)?.name || 'None') : 'None'}</span>
                  <span class="custom-select-arrow">&#9662;</span>
                </button>
                <input type="hidden" id="f-group" value="${esc(item.group_id || '')}">
                <div class="custom-select-dropdown">
                  <div class="custom-select-option${!item.group_id ? ' selected' : ''}" data-value="" onclick="pickGroup(this)">None</div>
                  ${groups.map(g => `<div class="custom-select-option${item.group_id == g.id ? ' selected' : ''}" data-value="${g.id}" onclick="pickGroup(this)">${esc(g.name)}</div>`).join('')}
                  <div class="custom-select-divider"></div>
                  <div class="custom-select-option custom-select-create" onclick="createGroupInline(this)">+ New group</div>
                </div>
              </div>
            </div>
          </div>

          <div class="form-row">
            <div class="form-group">
              <label>Tracking Mode</label>
              <select id="f-tracking-mode" onchange="toggleTrackingMode()">
                <option value="price" ${item.tracking_mode === 'price' ? 'selected' : ''}>Price</option>
                <option value="content" ${item.tracking_mode === 'content' ? 'selected' : ''}>Content</option>
                <option value="image" ${item.tracking_mode === 'image' ? 'selected' : ''}>Image / Screenshot</option>
              </select>
            </div>
            <div class="form-group currency-field" style="display:${item.tracking_mode !== 'content' ? 'block' : 'none'}">
              <label>Currency code</label>
              <input id="f-currency" value="${esc(ec.currency_override || '')}" placeholder="e.g. CAD" maxlength="3" style="text-transform:uppercase">
            </div>
          </div>

          <div class="form-row">
            <div class="form-group">
              <label>Fetcher mode</label>
              <select id="f-mode" onchange="toggleBrowserSteps()">
                <option value="http" ${item.fetcher_mode === 'http' ? 'selected' : ''}>HTTP</option>
                <option value="playwright" ${item.fetcher_mode === 'playwright' ? 'selected' : ''}>Playwright</option>
                <option value="puppeteer" ${item.fetcher_mode === 'puppeteer' ? 'selected' : ''}>Puppeteer</option>
                <option value="selenium" ${item.fetcher_mode === 'selenium' ? 'selected' : ''}>Selenium</option>
                <option value="shopify" ${item.fetcher_mode === 'shopify' ? 'selected' : ''}>Shopify</option>
                <option value="woocommerce" ${item.fetcher_mode === 'woocommerce' ? 'selected' : ''}>WooCommerce</option>
              </select>
            </div>
            <div class="form-group">
              <label>&nbsp;</label>
              <button class="btn btn-secondary" onclick="detectExtractor()" style="width:100%">Auto-detect</button>
            </div>
          </div>
          <div id="screenshot-option" style="display:none">
            <label class="day-check" style="margin-top:0.5rem;"><input type="checkbox" id="f-take-screenshot" ${ec.take_screenshot ? 'checked' : ''}> Capture screenshot on each check</label>
            <div style="font-size:0.7rem;color:var(--text-dim);margin-top:3px;">Save a full-page screenshot alongside the text content. Requires a browser fetcher (Playwright, Puppeteer, or Selenium).</div>
          </div>
          <div id="detect-preview" class="detect-preview" style="display:none"></div>
        </div>

        <div class="form-section" id="extractor-section">
          <div class="form-title">Extractor</div>

          <div class="form-group">
            <label>Type</label>
            <select id="f-ext-type" onchange="toggleExtractorFields()">
              <option value="" ${!ec.type ? 'selected' : ''}>Auto (LD+JSON)</option>
              <option value="css_selector" ${ec.type === 'css_selector' ? 'selected' : ''}>CSS Selector</option>
              <option value="json_path" ${ec.type === 'json_path' ? 'selected' : ''}>JSON Path</option>
              <option value="jq" ${ec.type === 'jq' ? 'selected' : ''}>jq Filter</option>
              <option value="pdf" ${ec.type === 'pdf' ? 'selected' : ''}>PDF</option>
              <option value="shopify" ${ec.type === 'shopify' ? 'selected' : ''}>Shopify</option>
              <option value="woocommerce" ${ec.type === 'woocommerce' ? 'selected' : ''}>WooCommerce</option>
            </select>
          </div>

          <div id="css-fields" style="display:${ec.type === 'css_selector' ? 'block' : 'none'}">
            <div class="form-group">
              <label>CSS / XPath Selector</label>
              <div style="display:flex;gap:0.5rem;">
                <input id="f-selector" value="${esc(ec.selector || '')}" placeholder='.price or //div[@class="price"]' style="flex:1">
                <button class="btn btn-secondary btn-small" onclick="openSelectorPicker()">Pick</button>
              </div>
            </div>
            <div class="form-group">
              <label>Regex (optional)</label>
              <input id="f-regex" value="${esc(ec.regex || '')}" placeholder="([\\d.,]+)">
            </div>
            <div class="form-group stock-selector-field" style="display:${item.tracking_mode === 'price' ? 'block' : 'none'}">
              <label>Stock selector (optional)</label>
              <input id="f-stock-selector" value="${esc(ec.stock_selector || '')}" placeholder=".stock-count">
            </div>
          </div>

          <div id="json-fields" style="display:${ec.type === 'json_path' ? 'block' : 'none'}">
            <div class="form-group">
              <label>JSON Paths (comma-separated)</label>
              <input id="f-paths" value="${esc((ec.paths || []).join(', '))}" placeholder="product.variants.0.price">
            </div>
          </div>

          <div id="variant-fields" style="display:${ec.type === 'shopify' || ec.type === 'woocommerce' ? 'block' : 'none'}">
            <div class="form-group">
              <label>Variant</label>
              <select id="f-variant-index">
                ${ec.variant_id || ec.variant_index != null
                  ? `<option value="saved" selected>${esc(ec.variant_title || `Variant #${Number(ec.variant_index || 0) + 1}`)}${ec.variant_id ? '' : ' (re-detect to pin it by name)'}</option>`
                  : '<option value="saved" selected>Default (first variant)</option>'}
              </select>
              <div style="font-size:0.7rem;color:var(--text-dim);margin-top:3px;">Use Auto-detect to populate variant list</div>
            </div>
          </div>

          <div id="jq-fields" style="display:${ec.type === 'jq' ? 'block' : 'none'}">
            <div class="form-group">
              <label>jq filter expression</label>
              <input id="f-jq-filter" value="${esc(ec.filter || '')}" placeholder='.data[0].price or .[] | select(.active)'>
            </div>
          </div>

          <div id="pdf-fields" style="display:${ec.type === 'pdf' ? 'block' : 'none'}">
            <div class="form-group">
              <label>Page range (optional)</label>
              <input id="f-pdf-pages" value="${esc(ec.pages || '')}" placeholder="e.g. 1-5, or empty for all pages">
            </div>
          </div>

          <div id="browser-steps-section" style="display:${['playwright','puppeteer','selenium'].includes(item.fetcher_mode) ? 'block' : 'none'}">
            <div class="form-title">Browser Steps</div>
            <div style="font-size:0.7rem;color:var(--text-dim);margin-bottom:0.5rem;">Pre-fetch actions executed after page load (e.g. accept cookies, login, scroll).</div>
            <div id="browser-steps-list">${renderBrowserSteps(ec.browser_steps || [])}</div>
            <button class="btn btn-secondary btn-small" onclick="addBrowserStep()" style="margin-top:0.5rem">+ Add step</button>
          </div>
        </div>

        <div class="form-section">
          <div class="collapsible-header${ec.request_method || ec.request_headers || ec.proxy ? ' open' : ''}" onclick="this.classList.toggle('open');this.nextElementSibling.classList.toggle('open')">Advanced Fetch Settings</div>
          <div class="collapsible-body${ec.request_method || ec.request_headers || ec.proxy ? ' open' : ''}">
            <div class="form-row">
              <div class="form-group">
                <label>Request method</label>
                <select id="f-request-method" onchange="document.getElementById('f-request-body-wrap').style.display=['POST','PUT','PATCH'].includes(this.value)?'block':'none'">
                  ${['GET','POST','PUT','PATCH','DELETE'].map(m => `<option value="${m}" ${(ec.request_method || 'GET') === m ? 'selected' : ''}>${m}</option>`).join('')}
                </select>
              </div>
              <div class="form-group">
                <label>Proxy URL</label>
                <input id="f-proxy" value="${esc(ec.proxy || '')}" placeholder="socks5://host:port or http://host:port">
              </div>
            </div>
            <div class="form-group">
              <label>Custom headers (one per line: Key: Value)</label>
              <textarea id="f-request-headers" rows="3" placeholder="Authorization: Bearer token&#10;Accept: application/json">${esc(Object.entries(ec.request_headers || {}).map(([k,v]) => k + ': ' + v).join('\n'))}</textarea>
            </div>
            <div class="form-group" id="f-request-body-wrap" style="display:${['POST','PUT','PATCH'].includes(ec.request_method) ? 'block' : 'none'}">
              <label>Request body</label>
              <textarea id="f-request-body" rows="3" placeholder='{"key": "value"}'>${esc(ec.request_body || '')}</textarea>
            </div>
            <div class="form-group">
              <label>Max snapshots</label>
              <input id="f-max-snapshots" type="number" min="0" value="${esc(ec.max_snapshots || '')}" placeholder="Unlimited (0)">
              <div style="font-size:0.7rem;color:var(--text-dim);margin-top:3px;">Oldest snapshots beyond this limit are auto-deleted. Leave empty for unlimited.</div>
            </div>
          </div>
        </div>
      </div>

      <div class="tab-panel" data-tab="filtering">
        <div class="form-section">
          <div class="form-title">Filtering</div>
          <div class="form-group">
            <label>Remove elements (CSS selectors)</label>
            <textarea id="f-subtractive" rows="3" placeholder="nav&#10;footer&#10;.ads&#10;#cookie-banner">${esc((ec.subtractive_selectors || []).join('\n'))}</textarea>
            <div style="font-size:0.7rem;color:var(--text-dim);margin-top:3px;">One CSS selector per line. Matching elements are removed before text extraction.</div>
          </div>
          <div class="form-group">
            <label>Ignore text patterns</label>
            <textarea id="f-ignore-text" rows="3" placeholder="Last updated:&#10;/^\\d{1,2}:\\d{2}/&#10;Advertisement">${esc((ec.ignore_text || []).join('\n'))}</textarea>
            <div style="font-size:0.7rem;color:var(--text-dim);margin-top:3px;">One pattern per line. Lines containing pattern are excluded. Use /regex/ syntax for regex.</div>
          </div>
          <div class="form-group">
            <label>Text transformations</label>
            <div class="day-checks">
              <label class="day-check"><input type="checkbox" id="f-trim-ws" ${ec.trim_whitespace ? 'checked' : ''}> Trim whitespace</label>
              <label class="day-check"><input type="checkbox" id="f-remove-dupes" ${ec.remove_duplicates ? 'checked' : ''}> Remove duplicate lines</label>
              <label class="day-check"><input type="checkbox" id="f-sort-lines" ${ec.sort_lines ? 'checked' : ''}> Sort lines alphabetically</label>
            </div>
          </div>
        </div>
        <div class="form-section">
          <div class="form-title">Conditional Alerts</div>
          <div class="form-group">
            <label>Trigger text (one per line)</label>
            <textarea id="f-trigger-text" rows="3" placeholder="in stock&#10;available now">${esc((ec.trigger_text || []).join('\n'))}</textarea>
            <div style="font-size:0.7rem;color:var(--text-dim);margin-top:3px;">Only trigger alerts when ANY of these patterns appear in the new content.</div>
          </div>
          <div class="form-group">
            <label>Block text (one per line)</label>
            <textarea id="f-block-text" rows="3" placeholder="sold out&#10;unavailable">${esc((ec.text_should_not_be_present || []).join('\n'))}</textarea>
            <div style="font-size:0.7rem;color:var(--text-dim);margin-top:3px;">Always trigger alert when ANY of these patterns appear in the new content.</div>
          </div>
          <div class="form-group">
            <label>Change direction filter</label>
            <select id="f-filter-direction">
              <option value="" ${!ec.filter_direction ? 'selected' : ''}>Any change (default)</option>
              <option value="added" ${ec.filter_direction === 'added' ? 'selected' : ''}>Only when text is added</option>
              <option value="removed" ${ec.filter_direction === 'removed' ? 'selected' : ''}>Only when text is removed</option>
            </select>
          </div>
        </div>
      </div>

      <div class="tab-panel" data-tab="schedule">
        <div class="form-section">
          ${renderScheduleBuilder(item.check_schedule)}
        </div>
      </div>

      <div class="tab-panel" data-tab="alerts">
        <div class="form-section">
          <div id="alert-rules-builder">${renderAlertRulesBuilder(item.alert_rules || [])}</div>
        </div>
      </div>

      <div class="tab-panel" data-tab="digest">
        <div class="form-section">
          ${renderDigestConfig(item.digest_config || {})}
        </div>
      </div>

      <div class="form-actions">
        <button class="btn" onclick="saveItem(${id || 'null'})">${id ? 'Update' : 'Create'}</button>
        <a href="${id ? '#item/' + id : '#items'}" class="btn btn-secondary">Cancel</a>
      </div>
    </div>
  `;

  toggleTrackingMode();
}

// ── Form tab switching ───────────────────────────────────────────────────────

function switchFormTab(name) {
  document.querySelectorAll('.tab-panel').forEach(p => p.classList.remove('active'));
  document.querySelectorAll('.tab-btn').forEach(b => b.classList.remove('active'));
  const panel = document.querySelector(`.tab-panel[data-tab="${name}"]`);
  if (panel) panel.classList.add('active');
  const btn = document.querySelector(`.tab-btn[data-tab="${name}"]`);
  if (btn) btn.classList.add('active');
}

// ── Form field toggles ──────────────────────────────────────────────────────

let _lastTrackingMode = null;
let _variantChoices = null; // variants from the last Auto-detect
let _savedVariant = null;   // the item's saved variant, kept when not re-detected

function toggleTrackingMode() {
  const mode = document.getElementById('f-tracking-mode').value;
  const isContent = mode === 'content';
  const isImage = mode === 'image';
  const isPrice = mode === 'price';
  const modeChanged = _lastTrackingMode !== null && _lastTrackingMode !== mode;
  _lastTrackingMode = mode;

  document.getElementById('f-url').placeholder = isContent
    ? 'https://example.com/privacy-policy'
    : isImage ? 'https://example.com/page-to-monitor' : 'https://example.com/product';
  document.getElementById('f-name').placeholder = isContent
    ? 'Page name'
    : isImage ? 'Screenshot name' : 'Product name';

  // ── Fetcher options: hide price-specific fetchers in content/image mode ──
  const fetcherSelect = document.getElementById('f-mode');
  const priceFetchers = ['shopify', 'woocommerce'];
  priceFetchers.forEach(f => {
    const opt = fetcherSelect.querySelector(`option[value="${f}"]`);
    if (opt) opt.style.display = isPrice ? '' : 'none';
  });

  const extractorSection = document.getElementById('extractor-section');
  if (isImage) {
    // Image mode: force browser fetcher, hide extractor
    if (fetcherSelect.value === 'http' || priceFetchers.includes(fetcherSelect.value)) {
      fetcherSelect.value = 'playwright';
      toggleBrowserSteps();
    }
    if (extractorSection) extractorSection.style.display = 'none';
  } else {
    if (extractorSection) extractorSection.style.display = '';
    // Reset fetcher if currently on a price-specific one
    if (isContent && priceFetchers.includes(fetcherSelect.value)) {
      fetcherSelect.value = 'http';
      toggleBrowserSteps();
    }
  }

  // ── Extractor options: adapt based on tracking mode ──
  const extSelect = document.getElementById('f-ext-type');

  // Content mode extractors: Full page text (default) + CSS Selector
  const contentExtractors = ['content_text', 'css_selector'];
  // Price mode extractors: Auto (LD+JSON), CSS Selector, JSON Path, jq, PDF, Shopify, WooCommerce
  const priceExtractors = ['', 'css_selector', 'json_path', 'jq', 'pdf', 'shopify', 'woocommerce'];

  // Ensure "Full page text" option exists
  let fullPageOpt = extSelect.querySelector('option[value="content_text"]');
  if (!fullPageOpt) {
    fullPageOpt = document.createElement('option');
    fullPageOpt.value = 'content_text';
    fullPageOpt.textContent = 'Full page text';
    extSelect.insertBefore(fullPageOpt, extSelect.firstChild);
  }

  if (isContent) {
    // Show only content-relevant extractors
    extSelect.querySelectorAll('option').forEach(opt => {
      opt.style.display = contentExtractors.includes(opt.value) ? '' : 'none';
    });
    // Auto-reset to full page text when switching to content mode
    if (modeChanged || !contentExtractors.includes(extSelect.value)) {
      extSelect.value = 'content_text';
      toggleExtractorFields();
    }
  } else {
    // Price mode: hide full page text, show price extractors
    fullPageOpt.style.display = 'none';
    extSelect.querySelectorAll('option').forEach(opt => {
      if (opt.value === 'content_text') { opt.style.display = 'none'; return; }
      opt.style.display = priceExtractors.includes(opt.value) ? '' : 'none';
    });
    // Auto-reset to Auto (LD+JSON) when switching to price mode
    if (modeChanged && (extSelect.value === 'content_text' || !priceExtractors.includes(extSelect.value))) {
      extSelect.value = '';
      toggleExtractorFields();
    }
  }

  // ── Screenshot option: show in content mode with a browser fetcher ──
  const screenshotOpt = document.getElementById('screenshot-option');
  const browserFetchers = ['playwright', 'puppeteer', 'selenium'];
  if (screenshotOpt) {
    screenshotOpt.style.display = (isContent && browserFetchers.includes(fetcherSelect.value)) ? '' : 'none';
  }

  // ── Placeholders ──
  const selectorEl = document.getElementById('f-selector');
  const regexEl = document.getElementById('f-regex');
  const pathsEl = document.getElementById('f-paths');
  if (selectorEl) selectorEl.placeholder = isContent ? 'Optional — e.g. article, .post-body, main' : '.price';
  if (regexEl) regexEl.placeholder = isContent ? '' : '([\\d.,]+)';
  if (pathsEl) pathsEl.placeholder = isContent ? 'data.content' : 'product.variants.0.price';

  // ── Hide price-specific fields ──
  document.querySelectorAll('.stock-selector-field').forEach(el => {
    el.style.display = isPrice ? 'block' : 'none';
  });
  document.querySelectorAll('.currency-field').forEach(el => {
    el.style.display = isPrice ? 'block' : 'none';
  });

  document.querySelectorAll('.price-alert-event').forEach(el => {
    el.style.display = isPrice ? '' : 'none';
  });

  document.querySelectorAll('.price-alert-fields').forEach(el => {
    el.style.display = isPrice ? '' : 'none';
  });
}

function toggleBrowserSteps() {
  const mode = document.getElementById('f-mode').value;
  const section = document.getElementById('browser-steps-section');
  const browserModes = ['playwright', 'puppeteer', 'selenium'];
  if (section) section.style.display = browserModes.includes(mode) ? 'block' : 'none';

  // Update screenshot option visibility (content mode + browser fetcher)
  const trackingMode = document.getElementById('f-tracking-mode').value;
  const screenshotOpt = document.getElementById('screenshot-option');
  if (screenshotOpt) {
    screenshotOpt.style.display = (trackingMode === 'content' && browserModes.includes(mode)) ? '' : 'none';
  }
}

function toggleExtractorFields() {
  const type = document.getElementById('f-ext-type').value;
  document.getElementById('css-fields').style.display = type === 'css_selector' ? 'block' : 'none';
  document.getElementById('json-fields').style.display = type === 'json_path' ? 'block' : 'none';
  document.getElementById('variant-fields').style.display = (type === 'shopify' || type === 'woocommerce') ? 'block' : 'none';
  document.getElementById('jq-fields').style.display = type === 'jq' ? 'block' : 'none';
  document.getElementById('pdf-fields').style.display = type === 'pdf' ? 'block' : 'none';
  // content_text: no fields needed — monitors full visible page text
}

// ── Schedule builder ─────────────────────────────────────────────────────────

function renderScheduleBuilder(schedule) {
  // Hydrate the day/time builder from a saved "M H * * days" cron so it shows what's stored.
  const f = (schedule || '').trim().split(/\s+/);
  const simple = f.length === 5 && /^\d+$/.test(f[0]) && /^\d+$/.test(f[1]) && f[2] === '*' && f[3] === '*';
  const days = simple ? (parseWeekdays(f[4]) || []) : [];
  const allDays = days.length === 7;
  const time = simple ? `${f[1].padStart(2, '0')}:${f[0].padStart(2, '0')}` : '09:00';

  return `
    <div class="form-group">
      <label for="f-schedule-preset">Quick presets</label>
      <select id="f-schedule-preset" onchange="applySchedulePreset()">
        <option value="" ${schedule && !SCHEDULE_PRESETS.some(p => p.cron === schedule) ? 'selected' : ''}>Custom</option>
        <option value="__manual" ${schedule ? '' : 'selected'}>Manual only (no automatic checks)</option>
        ${SCHEDULE_PRESETS.map(p => `<option value="${p.cron}" ${schedule === p.cron ? 'selected' : ''}>${p.label}</option>`).join('')}
      </select>
    </div>

    <div id="schedule-advanced">
      <div class="form-group">
        <label>Days</label>
        <div class="day-checks">
          ${WEEKDAYS.map(d =>
            `<label class="day-check"><input type="checkbox" class="day-cb" value="${d}" ${days.includes(d) && !allDays ? 'checked' : ''} onchange="buildCron()"> ${d[0].toUpperCase() + d.slice(1)}</label>`
          ).join('')}
        </div>
      </div>
      <div class="form-group">
        <label for="f-schedule-time">Time</label>
        <input type="time" id="f-schedule-time" value="${time}" onchange="buildCron()">
      </div>
      <div class="form-group">
        <label for="f-schedule">Cron expression</label>
        <input id="f-schedule" value="${esc(schedule)}" placeholder="*/30 * * * *" oninput="syncSchedulePreset(); describeSchedule()" aria-describedby="schedule-desc">
        <div class="form-hint" id="schedule-desc">${esc(describeScheduleText(schedule))}</div>
      </div>
      <button type="button" class="btn btn-secondary btn-small" onclick="previewSchedule()">Preview next runs</button>
      <div class="cron-preview" id="cron-preview"></div>
    </div>
  `;
}

function describeScheduleText(cron) {
  if (!(cron || '').trim()) return 'Empty: checked only when you press Check now. Times use the server\u2019s timezone; weekdays 0 and 7 are Sunday.';
  return describeCron(cron) + ' (server time)';
}

function describeSchedule() {
  const el = document.getElementById('schedule-desc');
  if (el) el.textContent = describeScheduleText(document.getElementById('f-schedule').value);
  document.getElementById('cron-preview').innerHTML = '';
}

function applySchedulePreset() {
  const val = document.getElementById('f-schedule-preset').value;
  if (val === '') return; // "Custom": keep whatever is typed below
  document.getElementById('f-schedule').value = val === '__manual' ? '' : val;
  document.querySelectorAll('.day-cb').forEach(cb => { cb.checked = false; });
  describeSchedule();
}

function buildCron() {
  const checked = [...document.querySelectorAll('.day-cb:checked')].map(c => c.value);
  const time = document.getElementById('f-schedule-time').value || '09:00';
  const [h, m] = time.split(':');
  const days = checked.length && checked.length < 7 ? checked.join(',') : '*';
  document.getElementById('f-schedule').value = `${parseInt(m)} ${parseInt(h)} * * ${days}`;
  syncSchedulePreset();
  describeSchedule();
}

function syncSchedulePreset() {
  const cron = document.getElementById('f-schedule').value.trim();
  const sel = document.getElementById('f-schedule-preset');
  sel.value = !cron ? '__manual' : SCHEDULE_PRESETS.some(p => p.cron === cron) ? cron : '';
}

async function previewSchedule() {
  const cron = document.getElementById('f-schedule').value.trim();
  const out = document.getElementById('cron-preview');
  if (!cron) { out.textContent = 'No schedule: this item is only checked when you ask.'; return; }
  try {
    const data = await api('/schedule/preview', { method: 'POST', body: { cron } });
    out.innerHTML = (data.next_runs || []).map(t => `<span class="next-run">${fmtDate(t)}</span>`).join('');
  } catch (e) {
    out.textContent = 'Invalid cron: ' + e.message;
  }
}

// ── Alert rules builder ──────────────────────────────────────────────────────

function renderAlertRulesBuilder(rules) {
  alertRules = [...rules];
  window.alertRules = alertRules;
  return `
    <div id="rules-list">${alertRules.map((r, i) => renderRuleCard(r, i)).join('')}</div>
    <button class="btn btn-secondary btn-small" onclick="addAlertRule()" style="margin-top:0.5rem">+ Add rule</button>
  `;
}

function renderRuleCard(rule, idx) {
  const conds = rule.conditions || {};
  return `
    <div class="rule-card">
      <div class="rule-info">
        <div class="form-row" style="margin-bottom:0.5rem">
          <div class="form-group">
            <label>Backend</label>
            <select onchange="setRuleBackend(${idx}, this.value)">
              <option value="ntfy" ${rule.backend === 'ntfy' ? 'selected' : ''}>ntfy</option>
              <option value="smtp" ${rule.backend === 'smtp' ? 'selected' : ''}>Email</option>
              <option value="webhook" ${rule.backend === 'webhook' ? 'selected' : ''}>Webhook</option>
              <option value="apprise" ${rule.backend === 'apprise' ? 'selected' : ''}>Apprise</option>
            </select>
          </div>
          ${renderDestFields(rule.backend, rule.config || {}, `rule-${idx}`, `alertRules[${idx}].config`)}
        </div>
        <div style="margin-bottom:0.5rem">
          <button type="button" class="btn btn-secondary btn-small" onclick="testDestination(alertRules[${idx}].backend, alertRules[${idx}].config, this)">Send test</button>
        </div>
        <div class="form-group">
          <label>Events</label>
          <div class="day-checks">
            ${['price_drop','price_rise','back_in_stock','content_changed'].map(ev => {
              const isPriceEvent = ev !== 'content_changed';
              return `<span class="${isPriceEvent ? 'price-alert-event' : ''}"><label class="day-check"><input type="checkbox" ${(conds.on || []).includes(ev) ? 'checked' : ''}
                onchange="toggleRuleEvent(${idx},'${ev}',this.checked)"> ${ev.replace(/_/g,' ')}</label></span>`;
            }).join('')}
          </div>
        </div>
        <div class="form-row price-alert-fields">
          <div class="form-group">
            <label>Price below</label>
            <input type="number" step="0.01" value="${esc(conds.price_below || '')}"
              onchange="alertRules[${idx}].conditions.price_below=this.value?parseFloat(this.value):undefined">
          </div>
          <div class="form-group">
            <label>Drop %</label>
            <input type="number" step="0.1" value="${esc(conds.price_drop_pct || '')}"
              onchange="alertRules[${idx}].conditions.price_drop_pct=this.value?parseFloat(this.value):undefined">
          </div>
        </div>
        <div class="form-group">
          <label>Title template</label>
          <input value="${esc(rule.config?.title_template || '')}"
            placeholder="[{alert_type}] {item_name}"
            onchange="alertRules[${idx}].config={...(alertRules[${idx}].config||{}),title_template:this.value}">
        </div>
        <div class="form-group">
          <label>Body template</label>
          <textarea rows="2" placeholder="{old_value} → {new_value} ({pct_change}%)&#10;{item_url}"
            onchange="alertRules[${idx}].config={...(alertRules[${idx}].config||{}),body_template:this.value}">${esc(rule.config?.body_template || '')}</textarea>
          <div class="template-help">Variables: {item_name}, {item_url}, {alert_type}, {old_value}, {new_value}, {pct_change}, {diff}</div>
        </div>
      </div>
      <button class="btn btn-danger btn-small" onclick="removeAlertRule(${idx})">x</button>
    </div>
  `;
}

// Where each backend sends to. Keys match the backends' config_schema on the server.
const DEST_FIELDS = {
  ntfy: [{ key: 'topic', label: 'Topic', required: true, placeholder: 'my-webtron-alerts' },
         { key: 'server', label: 'Server', type: 'url', placeholder: 'https://ntfy.sh' }],
  smtp: [{ key: 'to', label: 'Send to', type: 'email', required: true, placeholder: 'you@example.com' }],
  webhook: [{ key: 'url', label: 'URL', type: 'url', required: true, placeholder: 'https://example.com/hook' },
            { key: 'secret', label: 'HMAC secret', type: 'password' }],
  apprise: [{ key: 'url', label: 'Apprise URL', required: true, placeholder: 'discord://webhook_id/webhook_token' }],
};

function renderDestFields(backend, config, idPrefix, target) {
  return (DEST_FIELDS[backend] || []).map(f => `
    <div class="form-group">
      <label for="${idPrefix}-${f.key}">${esc(f.label)}${f.required ? ' *' : ''}</label>
      <input id="${idPrefix}-${f.key}" type="${f.type || 'text'}" value="${esc(config[f.key] || '')}"
        placeholder="${esc(f.placeholder || '')}" ${f.required ? 'required' : ''} autocomplete="off"
        oninput="${target}=Object.assign(${target}||{},{${f.key}:this.value.trim()})">
    </div>`).join('');
}

function missingDest(backend, config) {
  return (DEST_FIELDS[backend] || []).filter(f => f.required && !String((config || {})[f.key] || '').trim())
    .map(f => f.label);
}

// Keep the templates, drop the previous backend's destination so it can't be sent elsewhere.
function keepOnly(config, backend) {
  const destKeys = new Set(Object.values(DEST_FIELDS).flat().map(f => f.key));
  const own = new Set((DEST_FIELDS[backend] || []).map(f => f.key));
  return Object.fromEntries(Object.entries(config || {}).filter(([k]) => !destKeys.has(k) || own.has(k)));
}

function setRuleBackend(idx, backend) {
  const prev = alertRules[idx].backend;
  alertRules[idx].backend = backend;
  // webhook and apprise both use "url", but one's URL is never valid for the other.
  if (prev !== backend) alertRules[idx].config = keepOnly(alertRules[idx].config, null);
  document.getElementById('rules-list').innerHTML = alertRules.map((r, i) => renderRuleCard(r, i)).join('');
  toggleTrackingMode();
}

async function testDestination(backend, config, btn) {
  const missing = missingDest(backend, config);
  if (missing.length) { toast(`Fill in ${missing.join(', ')} first`, 'error'); return; }
  btn.disabled = true;
  const label = btn.textContent;
  btn.textContent = 'Sending…';
  try {
    const res = await api(`/backends/${backend}/test`, { method: 'POST', body: {
      config, item_name: document.getElementById('f-name')?.value || 'Webtron test',
      item_url: document.getElementById('f-url')?.value || '' } });
    if (res.ok) toast('Test notification sent', 'success');
    else toast('Test failed: ' + (res.error || 'unknown error'), 'error');
  } catch (e) {
    toast('Test failed: ' + e.message, 'error');
  } finally {
    btn.disabled = false;
    btn.textContent = label;
  }
}

function addAlertRule() {
  const mode = document.getElementById('f-tracking-mode').value;
  const defaultEvent = mode === 'content' ? 'content_changed' : 'price_drop';
  alertRules.push({ backend: 'ntfy', mode: 'threshold', config: {}, conditions: { on: [defaultEvent] } });
  document.getElementById('rules-list').innerHTML = alertRules.map((r, i) => renderRuleCard(r, i)).join('');
  toggleTrackingMode();
}

function removeAlertRule(idx) {
  alertRules.splice(idx, 1);
  document.getElementById('rules-list').innerHTML = alertRules.map((r, i) => renderRuleCard(r, i)).join('');
  toggleTrackingMode();
}

function toggleRuleEvent(idx, event, checked) {
  const conds = alertRules[idx].conditions;
  if (!conds.on) conds.on = [];
  if (checked && !conds.on.includes(event)) conds.on.push(event);
  if (!checked) conds.on = conds.on.filter(e => e !== event);
}

// ── Digest config ────────────────────────────────────────────────────────────

function renderDigestConfig(config) {
  window.digestDest = { ...(config.backend_config || {}) };
  return `
    <div class="form-group">
      <label class="day-check">
        <input type="checkbox" id="f-digest-enabled" ${config.enabled ? 'checked' : ''}>
        Enable digest
      </label>
    </div>
    <div class="form-row">
      <div class="form-group">
        <label>Frequency</label>
        <select id="f-digest-freq">
          <option value="weekly" ${config.frequency === 'weekly' ? 'selected' : ''}>Weekly</option>
          <option value="monthly" ${config.frequency === 'monthly' ? 'selected' : ''}>Monthly</option>
        </select>
      </div>
      <div class="form-group">
        <label>Day</label>
        <select id="f-digest-day">
          ${['monday','tuesday','wednesday','thursday','friday','saturday','sunday'].map(d =>
            `<option value="${d}" ${config.day === d ? 'selected' : ''}>${d}</option>`
          ).join('')}
        </select>
      </div>
      <div class="form-group">
        <label>Time</label>
        <input type="time" id="f-digest-time" value="${esc(config.time || '09:00')}">
      </div>
    </div>
    <div class="form-group">
      <label>Backend</label>
      <select id="f-digest-backend" onchange="setDigestBackend(this.value)">
        <option value="smtp" ${config.backend === 'smtp' ? 'selected' : ''}>Email</option>
        <option value="ntfy" ${config.backend === 'ntfy' ? 'selected' : ''}>ntfy</option>
        <option value="webhook" ${config.backend === 'webhook' ? 'selected' : ''}>Webhook</option>
        <option value="apprise" ${config.backend === 'apprise' ? 'selected' : ''}>Apprise</option>
      </select>
    </div>
    <div id="digest-dest">${renderDestFields(config.backend || 'smtp', window.digestDest, 'digest', 'window.digestDest')}</div>
    <button type="button" class="btn btn-secondary btn-small"
      onclick="testDestination(document.getElementById('f-digest-backend').value, window.digestDest, this)">Send test</button>
  `;
}

function setDigestBackend(backend) {
  window.digestDest = keepOnly(window.digestDest, null);
  document.getElementById('digest-dest').innerHTML =
    renderDestFields(backend, window.digestDest, 'digest', 'window.digestDest');
}

// ── Browser steps builder ────────────────────────────────────────────────────

function renderBrowserSteps(steps) {
  browserSteps = [...steps];
  window.browserSteps = browserSteps;
  if (!browserSteps.length) return '<div style="font-size:0.8rem;color:var(--text-dim);">No steps configured</div>';
  return browserSteps.map((s, i) => renderStepRow(s, i)).join('');
}

function renderStepRow(step, idx) {
  const actionDef = STEP_ACTIONS.find(a => a.value === step.action) || STEP_ACTIONS[0];
  return `
    <div class="step-row" data-idx="${idx}">
      <select class="step-action" onchange="updateStepAction(${idx}, this.value)">
        ${STEP_ACTIONS.map(a => `<option value="${a.value}" ${a.value === step.action ? 'selected' : ''}>${a.label}</option>`).join('')}
      </select>
      <input class="step-selector" placeholder="CSS selector" value="${esc(step.selector || '')}"
        style="display:${actionDef.hasSelector ? '' : 'none'}"
        onchange="browserSteps[${idx}].selector=this.value">
      <input class="step-value" placeholder="${step.action === 'wait' ? 'seconds' : step.action === 'js' ? 'JS code' : step.action === 'press' ? 'Key name' : 'value'}"
        value="${esc(step.value || '')}"
        style="display:${actionDef.hasValue ? '' : 'none'}"
        onchange="browserSteps[${idx}].value=this.value">
      <div class="step-btns">
        ${idx > 0 ? `<button class="btn btn-secondary btn-small" onclick="moveBrowserStep(${idx},-1)" title="Move up">&uarr;</button>` : ''}
        ${idx < browserSteps.length - 1 ? `<button class="btn btn-secondary btn-small" onclick="moveBrowserStep(${idx},1)" title="Move down">&darr;</button>` : ''}
        <button class="btn btn-danger btn-small" onclick="removeBrowserStep(${idx})">x</button>
      </div>
    </div>`;
}

function updateStepAction(idx, action) {
  browserSteps[idx].action = action;
  browserSteps[idx].selector = '';
  browserSteps[idx].value = '';
  document.getElementById('browser-steps-list').innerHTML = browserSteps.map((s, i) => renderStepRow(s, i)).join('');
}

function addBrowserStep() {
  browserSteps.push({ action: 'click', selector: '', value: '' });
  document.getElementById('browser-steps-list').innerHTML = browserSteps.map((s, i) => renderStepRow(s, i)).join('');
}

function removeBrowserStep(idx) {
  browserSteps.splice(idx, 1);
  document.getElementById('browser-steps-list').innerHTML =
    browserSteps.length ? browserSteps.map((s, i) => renderStepRow(s, i)).join('') : '<div style="font-size:0.8rem;color:var(--text-dim);">No steps configured</div>';
}

function moveBrowserStep(idx, dir) {
  const newIdx = idx + dir;
  if (newIdx < 0 || newIdx >= browserSteps.length) return;
  [browserSteps[idx], browserSteps[newIdx]] = [browserSteps[newIdx], browserSteps[idx]];
  document.getElementById('browser-steps-list').innerHTML = browserSteps.map((s, i) => renderStepRow(s, i)).join('');
}

// ── Save item ────────────────────────────────────────────────────────────────

async function saveItem(id) {
  const extTypeRaw = document.getElementById('f-ext-type').value;
  // 'content_text' is a UI-only option meaning "no extractor, use full page text"
  const extType = extTypeRaw === 'content_text' ? '' : extTypeRaw;
  const extConfig = { type: extType || undefined };

  if (extType === 'css_selector') {
    extConfig.selector = document.getElementById('f-selector').value;
    const regex = document.getElementById('f-regex').value;
    if (regex) extConfig.regex = regex;
    const stockSel = document.getElementById('f-stock-selector')?.value;
    if (stockSel) extConfig.stock_selector = stockSel;
  } else if (extType === 'json_path') {
    extConfig.paths = document.getElementById('f-paths').value.split(',').map(s => s.trim()).filter(Boolean);
  } else if (extType === 'shopify' || extType === 'woocommerce') {
    const raw = document.getElementById('f-variant-index').value;
    const vi = parseInt(raw);
    const choice = raw !== 'saved' ? _variantChoices?.[vi] : null;
    if (choice) {
      // Pin by id (and keep the name), so a reordered variant list can't switch SKUs.
      if (choice.id != null) {
        extConfig.variant_id = String(choice.id);
        extConfig.variant_title = choice.title || '';
      }
      if (vi > 0) extConfig.variant_index = vi;
    } else if (_savedVariant) {
      if (_savedVariant.id) extConfig.variant_id = String(_savedVariant.id);
      if (_savedVariant.title) extConfig.variant_title = _savedVariant.title;
      if (_savedVariant.index > 0) extConfig.variant_index = _savedVariant.index;
    }
  } else if (extType === 'jq') {
    extConfig.filter = document.getElementById('f-jq-filter').value;
  } else if (extType === 'pdf') {
    const pages = document.getElementById('f-pdf-pages').value.trim();
    if (pages) extConfig.pages = pages;
  }
  const currency = document.getElementById('f-currency').value.trim().toUpperCase();
  if (currency) extConfig.currency_override = currency;

  const takeScreenshot = document.getElementById('f-take-screenshot');
  if (takeScreenshot && takeScreenshot.checked) extConfig.take_screenshot = true;

  const subtractive = document.getElementById('f-subtractive').value.split('\n').map(s => s.trim()).filter(Boolean);
  if (subtractive.length) extConfig.subtractive_selectors = subtractive;
  const ignoreText = document.getElementById('f-ignore-text').value.split('\n').map(s => s.trim()).filter(Boolean);
  if (ignoreText.length) extConfig.ignore_text = ignoreText;

  if (document.getElementById('f-trim-ws').checked) extConfig.trim_whitespace = true;
  if (document.getElementById('f-remove-dupes').checked) extConfig.remove_duplicates = true;
  if (document.getElementById('f-sort-lines').checked) extConfig.sort_lines = true;

  const triggerText = document.getElementById('f-trigger-text').value.split('\n').map(s => s.trim()).filter(Boolean);
  if (triggerText.length) extConfig.trigger_text = triggerText;
  const blockText = document.getElementById('f-block-text').value.split('\n').map(s => s.trim()).filter(Boolean);
  if (blockText.length) extConfig.text_should_not_be_present = blockText;

  const filterDir = document.getElementById('f-filter-direction').value;
  if (filterDir) extConfig.filter_direction = filterDir;

  const reqMethod = document.getElementById('f-request-method').value;
  if (reqMethod && reqMethod !== 'GET') extConfig.request_method = reqMethod;
  const reqHeadersRaw = document.getElementById('f-request-headers').value.trim();
  if (reqHeadersRaw) {
    const headers = {};
    reqHeadersRaw.split('\n').forEach(line => {
      const idx = line.indexOf(':');
      if (idx > 0) headers[line.slice(0, idx).trim()] = line.slice(idx + 1).trim();
    });
    extConfig.request_headers = headers;
  }
  const reqBody = document.getElementById('f-request-body').value.trim();
  if (reqBody) extConfig.request_body = reqBody;
  const proxyUrl = document.getElementById('f-proxy').value.trim();
  if (proxyUrl) extConfig.proxy = proxyUrl;
  const maxSnaps = document.getElementById('f-max-snapshots').value;
  if (maxSnaps) extConfig.max_snapshots = parseInt(maxSnaps);

  const browserModes = ['playwright', 'puppeteer', 'selenium'];
  if (browserModes.includes(document.getElementById('f-mode').value) && browserSteps.length) {
    document.querySelectorAll('.step-row').forEach((row, i) => {
      if (browserSteps[i]) {
        const selInput = row.querySelector('.step-selector');
        const valInput = row.querySelector('.step-value');
        if (selInput) browserSteps[i].selector = selInput.value;
        if (valInput) browserSteps[i].value = valInput.value;
      }
    });
    extConfig.browser_steps = browserSteps.filter(s => s.action);
  }

  const digestEnabled = document.getElementById('f-digest-enabled').checked;
  const digestBackend = document.getElementById('f-digest-backend').value;
  // An alert with nowhere to go is saved fine but can never arrive, so stop here instead.
  const problems = alertRules.map((r, i) => {
    const missing = missingDest(r.backend, r.config);
    return missing.length ? `Alert rule ${i + 1}: fill in ${missing.join(', ')}` : '';
  }).filter(Boolean);
  if (digestEnabled) {
    const missing = missingDest(digestBackend, window.digestDest);
    if (missing.length) problems.push(`Digest: fill in ${missing.join(', ')}`);
  }
  if (problems.length) {
    const tab = problems[0].startsWith('Digest') ? 'digest' : 'alerts';
    document.querySelector(`.tab-btn[data-tab="${tab}"]`)?.click();
    toast(problems.join('; '), 'error');
    return;
  }
  const body = {
    url: document.getElementById('f-url').value,
    name: document.getElementById('f-name').value,
    fetcher_mode: document.getElementById('f-mode').value,
    tracking_mode: document.getElementById('f-tracking-mode').value,
    extractor_config: extConfig,
    check_schedule: document.getElementById('f-schedule').value.trim(),
    group_id: document.getElementById('f-group').value ? parseInt(document.getElementById('f-group').value) : null,
    alert_rules: alertRules,
    digest_config: {
      enabled: digestEnabled,
      frequency: document.getElementById('f-digest-freq').value,
      day: document.getElementById('f-digest-day').value,
      time: document.getElementById('f-digest-time').value,
      backend: digestBackend,
      backend_config: Object.fromEntries(Object.entries(keepOnly(window.digestDest, digestBackend))
        .filter(([, v]) => v !== '' && v != null)),
    },
  };

  // Editing must not resume a paused item; only new items start active.
  if (!id) body.active = true;

  try {
    if (id) {
      await api(`/items/${id}`, { method: 'PATCH', body });
      toast('Item updated', 'success');
      location.hash = `item/${id}`;
    } else {
      const item = await api('/items', { method: 'POST', body });
      toast('Item created', 'success');
      location.hash = `item/${item.id}`;
    }
  } catch (e) {
    toast(e.message, 'error');
  }
}

// ── Detect & Selector picker ─────────────────────────────────────────────────

async function detectExtractor() {
  const url = document.getElementById('f-url').value;
  if (!url) { toast('Enter a URL first', 'error'); return; }

  toast('Detecting...', 'info');
  try {
    const tempItem = await api('/items', { method: 'POST', body: { url, name: 'Detection temp' } });
    const result = await api(`/items/${tempItem.id}/detect`, { method: 'POST' });
    await api(`/items/${tempItem.id}`, { method: 'DELETE' });

    document.getElementById('f-mode').value = result.fetcher_mode || 'http';
    if (result.extractor_config?.type) {
      document.getElementById('f-ext-type').value = result.extractor_config.type;
      toggleExtractorFields();
    }
    const nameField = document.getElementById('f-name');
    if (result.page_title && (!nameField.value || nameField.value === 'Detection temp')) {
      nameField.value = result.page_title;
    }
    const currencyField = document.getElementById('f-currency');
    if (result.sample_currency && !currencyField.value) {
      currencyField.value = result.sample_currency;
    }
    // The saved variant is gone from the shop: keep it selected (checks will fail and say
    // so) rather than quietly switching to another variant; picking one is up to the user.
    const savedGone = !!(_savedVariant?.id && result.variants?.length &&
      !result.variants.some(v => String(v.id) === String(_savedVariant.id)));
    if (result.variants && (result.variants.length > 1 || savedGone)) {
      const sel = document.getElementById('f-variant-index');
      const urlField = document.getElementById('f-url').value;
      const variantParam = new URL(urlField, 'https://x').searchParams.get('variant');
      _variantChoices = result.variants;
      // Preselect the saved variant, else the one in the URL (?variant=), else the first.
      const wanted = _savedVariant?.id ? String(_savedVariant.id) : variantParam;
      const savedIdx = Number(_savedVariant?.index) || 0;
      let matchIdx = !wanted && savedIdx < result.variants.length ? savedIdx : 0;
      sel.innerHTML = result.variants.map((v, i) => {
        const isMatch = wanted && String(v.id) === wanted;
        if (isMatch) matchIdx = i;
        return `<option value="${i}" ${isMatch ? 'selected' : ''}>${esc(v.title)}${v.price ? ' — ' + esc(v.price) : ''}${result.sample_currency ? ' ' + esc(result.sample_currency) : ''}</option>`;
      }).join('');
      sel.value = matchIdx;
      if (savedGone) {
        sel.insertAdjacentHTML('afterbegin',
          `<option value="saved">${esc(_savedVariant.title || `Variant ${_savedVariant.id}`)} — no longer listed</option>`);
        sel.value = 'saved';
        matchIdx = -1;
        toast('The saved variant is no longer listed by the shop. Pick another one to keep tracking.', 'error');
      }
      sel.onchange = function() {
        const v = result.variants[this.value];
        if (v) {
          const preview = document.getElementById('detect-preview');
          let html = `<span class="detect-label">Preview:</span> <strong>${esc(v.price || '—')}</strong>`;
          if (result.sample_currency) html += ` <span class="currency-code">${esc(result.sample_currency)}</span>`;
          preview.innerHTML = html;
          preview.style.display = '';
        }
      };
      const initV = result.variants[matchIdx];
      if (initV) {
        result.sample_value = initV.price;
      } else if (savedGone) {
        result.sample_value = null; // don't preview another variant's price
      }
    }
    const preview = document.getElementById('detect-preview');
    if (result.sample_value) {
      let html = `<span class="detect-label">Preview:</span> <strong>${esc(result.sample_value)}</strong>`;
      if (result.sample_currency) html += ` <span class="currency-code">${esc(result.sample_currency)}</span>`;
      if (result.sample_stock) html += ` · ${esc(result.sample_stock)} in stock`;
      preview.innerHTML = html;
      preview.style.display = '';
      toast('Detected!', 'success');
    } else {
      preview.style.display = 'none';
      toast(result.note || 'Detection complete', 'info');
    }
  } catch (e) {
    toast(e.message, 'error');
  }
}

function openSelectorPicker() {
  const url = document.getElementById('f-url').value;
  if (!url) { toast('Enter a URL first', 'error'); return; }
  if (typeof SelectorPicker !== 'undefined') {
    SelectorPicker.open(url, (selector, value) => {
      document.getElementById('f-selector').value = selector;
      toast(`Selected: ${value}`, 'success');
    });
  }
}

// ── Expose for inline handlers ───────────────────────────────────────────────
Object.assign(window, {
  switchFormTab, toggleTrackingMode, toggleBrowserSteps, toggleExtractorFields,
  applySchedulePreset, buildCron, previewSchedule, describeSchedule, syncSchedulePreset,
  alertRules, addAlertRule, removeAlertRule, toggleRuleEvent, setRuleBackend, testDestination, setDigestBackend,
  addBrowserStep, removeBrowserStep, moveBrowserStep, updateStepAction,
  saveItem, detectExtractor, openSelectorPicker,
  browserSteps,
});
