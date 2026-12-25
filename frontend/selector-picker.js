/**
 * SelectorPicker — modal + iframe for visually picking CSS selectors.
 */
const SelectorPicker = {
  _overlay: null,
  _callback: null,

  open(url, callback) {
    this._callback = callback;
    this._createModal(url);
  },

  _createModal(url) {
    // Remove existing
    if (this._overlay) this._overlay.remove();

    this._overlay = document.createElement('div');
    this._overlay.className = 'modal-overlay';
    this._overlay.innerHTML = `
      <div class="modal" style="max-width:90vw;width:960px;max-height:90vh;display:flex;flex-direction:column;">
        <div class="modal-header">
          <span class="modal-title">Pick an element</span>
          <div style="display:flex;gap:0.5rem;align-items:center;">
            <span id="sp-preview" style="font-size:0.82rem;color:var(--text-mid);"></span>
            <button class="modal-close" id="sp-close">&times;</button>
          </div>
        </div>
        <div style="padding:0.75rem 1rem;border-bottom:1px solid var(--border);display:flex;gap:0.5rem;align-items:center;">
          <label style="font-size:0.78rem;font-weight:600;color:var(--text-mid);">Selector:</label>
          <input id="sp-selector" style="flex:1;padding:6px 10px;border:1px solid var(--border);border-radius:6px;font-family:monospace;font-size:0.82rem;" readonly>
          <button class="btn btn-small" id="sp-confirm">Use this</button>
        </div>
        <div style="flex:1;overflow:hidden;position:relative;">
          <!-- No allow-scripts: the proxied page's own scripts must never run in the
               webtron origin. allow-same-origin lets this parent inject the picker. -->
          <iframe id="sp-iframe" style="width:100%;height:100%;border:none;min-height:400px;"
            sandbox="allow-same-origin"></iframe>
          <div id="sp-loading" class="loading-row" style="position:absolute;inset:0;display:flex;align-items:center;justify-content:center;background:var(--card);">
            <span class="spinner"></span>
          </div>
        </div>
      </div>
    `;

    document.body.appendChild(this._overlay);

    document.getElementById('sp-close').addEventListener('click', () => this._close());
    document.getElementById('sp-confirm').addEventListener('click', () => this._confirm());
    this._overlay.addEventListener('click', (e) => {
      if (e.target === this._overlay) this._close();
    });

    this._loadUrl(url);
  },

  async _loadUrl(url) {
    try {
      const headers = {};
      const token = localStorage.getItem('webtron_token');
      if (token) headers['Authorization'] = 'Bearer ' + token;
      const resp = await fetch(API + '/proxy?url=' + encodeURIComponent(url), { headers });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.detail || resp.statusText);
      const iframe = document.getElementById('sp-iframe');

      iframe.srcdoc = data.html;
      iframe.onload = () => {
        document.getElementById('sp-loading').style.display = 'none';
        this._injectPicker(iframe);
      };
    } catch (e) {
      document.getElementById('sp-loading').innerHTML =
        `<span style="color:var(--red);">Failed to load: ${esc(e.message)}</span>`;
    }
  },

  _injectPicker(iframe) {
    try {
      const doc = iframe.contentDocument;
      if (!doc) return;

      // Inject highlight style
      const style = doc.createElement('style');
      style.textContent = `
        .__sp-hover { outline: 2px solid #e8440a !important; outline-offset: -1px; cursor: crosshair !important; }
        .__sp-selected { outline: 2px solid #1a8a4a !important; outline-offset: -1px; }
      `;
      doc.head.appendChild(style);

      let lastHovered = null;

      doc.addEventListener('mouseover', (e) => {
        if (lastHovered) lastHovered.classList.remove('__sp-hover');
        e.target.classList.add('__sp-hover');
        lastHovered = e.target;
      });

      doc.addEventListener('mouseout', (e) => {
        e.target.classList.remove('__sp-hover');
      });

      doc.addEventListener('click', (e) => {
        e.preventDefault();
        e.stopPropagation();

        // Remove previous selection
        doc.querySelectorAll('.__sp-selected').forEach(el => el.classList.remove('__sp-selected'));
        e.target.classList.add('__sp-selected');

        const selector = this._generateSelector(e.target);
        const text = e.target.textContent.trim().slice(0, 80);

        document.getElementById('sp-selector').value = selector;
        document.getElementById('sp-preview').textContent = `Value: "${text}"`;
      }, true);
    } catch (e) {
      // Cross-origin restriction — can't inject
      document.getElementById('sp-loading').innerHTML =
        '<span style="color:var(--text-mid);">Cannot inject picker (cross-origin)</span>';
    }
  },

  _generateSelector(el) {
    // Priority: id → data-* → aria-label → semantic tag+class → positional
    if (el.id) return `#${CSS.escape(el.id)}`;

    // data-* attributes
    for (const attr of el.attributes) {
      if (attr.name.startsWith('data-') && attr.name !== 'data-reactid') {
        return `[${attr.name}="${CSS.escape(attr.value)}"]`;
      }
    }

    // aria-label
    const aria = el.getAttribute('aria-label');
    if (aria) return `[aria-label="${CSS.escape(aria)}"]`;

    // Semantic tag + class
    const tag = el.tagName.toLowerCase();
    if (el.className && typeof el.className === 'string') {
      const classes = el.className.split(/\s+/)
        .filter(c => c && !c.startsWith('__sp-'))
        .slice(0, 2);
      if (classes.length) return `${tag}.${classes.map(c => CSS.escape(c)).join('.')}`;
    }

    // Positional (last resort)
    const parent = el.parentElement;
    if (parent) {
      const siblings = [...parent.children].filter(c => c.tagName === el.tagName);
      if (siblings.length > 1) {
        const idx = siblings.indexOf(el) + 1;
        const parentSel = this._generateSelector(parent);
        return `${parentSel} > ${tag}:nth-of-type(${idx})`;
      }
      const parentSel = this._generateSelector(parent);
      return `${parentSel} > ${tag}`;
    }

    return tag;
  },

  _confirm() {
    const selector = document.getElementById('sp-selector').value;
    const preview = document.getElementById('sp-preview').textContent;
    const value = preview.replace(/^Value: "/, '').replace(/"$/, '');
    if (this._callback && selector) {
      this._callback(selector, value);
    }
    this._close();
  },

  _close() {
    if (this._overlay) {
      this._overlay.remove();
      this._overlay = null;
    }
  },
};
