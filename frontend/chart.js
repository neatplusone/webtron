/**
 * PriceChart — reusable canvas price chart.
 * Extracted from price_history_chart.html prototype.
 * Usage: const chart = new PriceChart('container-id'); chart.setData([{date, price}]);
 */
class PriceChart {
  constructor(containerId) {
    this.container = document.getElementById(containerId);
    if (!this.container) return;

    this.ACCENT = '#e8440a';
    this.PAD = { top: 14, right: 16, bottom: 64, left: 58 };
    this.allData = [];
    this.activeData = [];
    this.hoveredIdx = null;
    this.currency = '€';

    this._buildDOM();
    this._bindEvents();
  }

  _buildDOM() {
    this.container.innerHTML = `
      <div class="stats-row" id="${this._id('stats')}">
        <div class="stat">
          <div class="stat-label">Lowest price</div>
          <div class="stat-value best" id="${this._id('stat-low')}">—</div>
          <div class="stat-sub" id="${this._id('stat-low-date')}">—</div>
        </div>
        <div class="stat">
          <div class="stat-label">Highest price</div>
          <div class="stat-value worst" id="${this._id('stat-high')}">—</div>
          <div class="stat-sub" id="${this._id('stat-high-date')}">—</div>
        </div>
        <div class="stat">
          <div class="stat-label">Average</div>
          <div class="stat-value" id="${this._id('stat-avg')}">—</div>
          <div class="stat-sub">over period</div>
        </div>
        <div class="stat">
          <div class="stat-label">Data points</div>
          <div class="stat-value" id="${this._id('stat-count')}">—</div>
          <div class="stat-sub">days tracked</div>
        </div>
      </div>
      <div class="chart-section">
        <div class="chart-wrap" id="${this._id('wrap')}">
          <canvas id="${this._id('canvas')}"></canvas>
          <div class="tooltip-box" id="${this._id('tooltip')}">
            <div class="tt-date" id="${this._id('tt-date')}"></div>
            <div class="tt-price" id="${this._id('tt-price')}"></div>
          </div>
        </div>
      </div>
      <div class="chart-footer">
        <div class="range-btns" id="${this._id('range-btns')}">
          <button class="range-btn" data-days="30">1M</button>
          <button class="range-btn active" data-days="90">3M</button>
          <button class="range-btn" data-days="9999">All time</button>
        </div>
        <div class="updated" id="${this._id('updated')}">—</div>
      </div>
    `;

    this.canvas = document.getElementById(this._id('canvas'));
    this.ctx = this.canvas.getContext('2d');
    this.wrap = document.getElementById(this._id('wrap'));
    this.tooltip = document.getElementById(this._id('tooltip'));
  }

  _id(name) { return `chart-${this.container.id}-${name}`; }

  _bindEvents() {
    this.wrap.addEventListener('mousemove', (e) => {
      const rect = this.wrap.getBoundingClientRect();
      const mx = e.clientX - rect.left;
      const p = this._getPlot();
      const n = this.activeData.length;
      if (n < 2) return;
      this.hoveredIdx = Math.round(Math.max(0, Math.min(1, (mx - p.x) / p.w)) * (n - 1));
      this._draw();
    });

    this.wrap.addEventListener('mouseleave', () => {
      this.hoveredIdx = null;
      this._draw();
    });

    document.getElementById(this._id('range-btns')).addEventListener('click', (e) => {
      const btn = e.target.closest('.range-btn');
      if (!btn) return;
      document.getElementById(this._id('range-btns'))
        .querySelectorAll('.range-btn').forEach(b => b.classList.remove('active'));
      btn.classList.add('active');
      this.setRange(parseInt(btn.dataset.days));
    });

    this._resizeHandler = () => { this._setCanvasSize(); this._draw(); };
    window.addEventListener('resize', this._resizeHandler);
  }

  setData(data, currency) {
    if (currency) this.currency = currency;
    this.allData = data.map(d => ({
      date: d.date,
      price: typeof d.price === 'string' ? parseFloat(d.price) : d.price,
    })).filter(d => !isNaN(d.price));
    this.setRange(90);
  }

  setRange(days) {
    if (days >= 9999) {
      this.activeData = [...this.allData];
    } else {
      const cutoff = new Date();
      cutoff.setDate(cutoff.getDate() - days);
      this.activeData = this.allData.filter(d => new Date(d.date + 'T00:00:00') >= cutoff);
      if (this.activeData.length < 2) this.activeData = [...this.allData];
    }
    this.hoveredIdx = null;
    this._setCanvasSize();
    this._updateStats();
    this._draw();
  }

  destroy() {
    window.removeEventListener('resize', this._resizeHandler);
    this.container.innerHTML = '';
  }

  // ── Internal methods (preserved from prototype) ──────────────────────────

  _getSize() {
    const r = this.wrap.getBoundingClientRect();
    return { w: Math.floor(r.width), h: 260 };
  }

  _setCanvasSize() {
    const { w, h } = this._getSize();
    const dpr = window.devicePixelRatio || 1;
    this.canvas.width = w * dpr;
    this.canvas.height = h * dpr;
    this.canvas.style.width = w + 'px';
    this.canvas.style.height = h + 'px';
    this.ctx.setTransform(1, 0, 0, 1, 0, 0);
    this.ctx.scale(dpr, dpr);
  }

  _getPlot() {
    const { w, h } = this._getSize();
    return { x: this.PAD.left, y: this.PAD.top, w: w - this.PAD.left - this.PAD.right, h: h - this.PAD.top - this.PAD.bottom };
  }

  _niceRange(min, max) {
    const span = max - min || 10;
    const rough = span / 5;
    const mag = Math.pow(10, Math.floor(Math.log10(rough)));
    const nice = [1,2,5,10].map(f => f * mag).find(s => s >= rough) || mag;
    const lo = Math.floor((min - span * 0.08) / nice) * nice;
    const hi = Math.ceil((max + span * 0.08) / nice) * nice;
    return { lo, hi, step: nice };
  }

  _toY(price, lo, hi, p) { return p.y + p.h * (1 - (price - lo) / (hi - lo)); }
  _toX(i, n, p) { return p.x + (n <= 1 ? 0 : (i / (n - 1)) * p.w); }

  _fmtStatDate(str) {
    const d = new Date(str + 'T00:00:00');
    const Y = d.getFullYear();
    const M = String(d.getMonth() + 1).padStart(2, '0');
    const D = String(d.getDate()).padStart(2, '0');
    return `${Y}-${M}-${D}`;
  }

  _draw() {
    const { w, h } = this._getSize();
    const ctx = this.ctx;
    ctx.clearRect(0, 0, w, h);

    const data = this.activeData;
    const n = data.length;
    if (n < 2) return;

    const prices = data.map(d => d.price);
    const { lo, hi, step } = this._niceRange(Math.min(...prices), Math.max(...prices));
    const p = this._getPlot();

    // Y axis
    ctx.font = '500 11px Inter, sans-serif';
    ctx.textBaseline = 'middle';
    for (let v = lo; v <= hi + 0.001; v += step) {
      const y = this._toY(v, lo, hi, p);
      if (y < p.y - 1 || y > p.y + p.h + 1) continue;

      ctx.beginPath();
      ctx.setLineDash([]);
      ctx.moveTo(p.x, y);
      ctx.lineTo(p.x + p.w, y);
      ctx.strokeStyle = 'rgba(0,0,0,0.055)';
      ctx.lineWidth = 1;
      ctx.stroke();

      ctx.fillStyle = '#aaa';
      ctx.textAlign = 'right';
      ctx.fillText(v.toFixed(0) + ' ' + this.currency, p.x - 8, y);
    }

    // X axis
    const tickCount = Math.min(n, 7);
    const tickIdxs = Array.from({ length: tickCount }, (_, t) =>
      Math.round(t * (n - 1) / (tickCount - 1))
    );

    ctx.font = '500 10.5px Inter, sans-serif';
    ctx.textAlign = 'right';
    ctx.textBaseline = 'middle';

    tickIdxs.forEach(i => {
      const x = this._toX(i, n, p);
      const baseY = p.y + p.h;

      ctx.beginPath();
      ctx.setLineDash([]);
      ctx.moveTo(x, baseY);
      ctx.lineTo(x, baseY + 4);
      ctx.strokeStyle = 'rgba(0,0,0,0.15)';
      ctx.lineWidth = 1;
      ctx.stroke();

      ctx.save();
      ctx.translate(x, baseY + 8);
      ctx.rotate(-Math.PI / 4);
      ctx.fillStyle = '#aaa';
      ctx.fillText(data[i].date, 0, 0);
      ctx.restore();
    });

    // Area gradient
    const grad = ctx.createLinearGradient(0, p.y, 0, p.y + p.h);
    grad.addColorStop(0, 'rgba(232,68,10,0.13)');
    grad.addColorStop(1, 'rgba(232,68,10,0.0)');

    ctx.beginPath();
    ctx.setLineDash([]);
    data.forEach((d, i) => {
      const x = this._toX(i, n, p), y = this._toY(d.price, lo, hi, p);
      i === 0 ? ctx.moveTo(x, y) : ctx.lineTo(x, y);
    });
    ctx.lineTo(this._toX(n - 1, n, p), p.y + p.h);
    ctx.lineTo(p.x, p.y + p.h);
    ctx.closePath();
    ctx.fillStyle = grad;
    ctx.fill();

    // Line
    ctx.beginPath();
    ctx.setLineDash([]);
    data.forEach((d, i) => {
      const x = this._toX(i, n, p), y = this._toY(d.price, lo, hi, p);
      i === 0 ? ctx.moveTo(x, y) : ctx.lineTo(x, y);
    });
    ctx.strokeStyle = this.ACCENT;
    ctx.lineWidth = 2;
    ctx.lineJoin = 'round';
    ctx.lineCap = 'round';
    ctx.stroke();

    // Hover overlay
    if (this.hoveredIdx !== null && this.hoveredIdx < n) {
      const d = data[this.hoveredIdx];
      const x = this._toX(this.hoveredIdx, n, p);
      const y = this._toY(d.price, lo, hi, p);

      ctx.beginPath();
      ctx.setLineDash([4, 4]);
      ctx.moveTo(x, p.y);
      ctx.lineTo(x, p.y + p.h);
      ctx.strokeStyle = 'rgba(0,0,0,0.18)';
      ctx.lineWidth = 1;
      ctx.stroke();
      ctx.setLineDash([]);

      ctx.beginPath();
      ctx.arc(x, y, 8, 0, Math.PI * 2);
      ctx.fillStyle = 'rgba(232,68,10,0.14)';
      ctx.fill();

      ctx.beginPath();
      ctx.arc(x, y, 4.5, 0, Math.PI * 2);
      ctx.fillStyle = '#fff';
      ctx.fill();
      ctx.beginPath();
      ctx.arc(x, y, 3.5, 0, Math.PI * 2);
      ctx.fillStyle = this.ACCENT;
      ctx.fill();

      const totalW = this._getSize().w;
      const ttW = 130;
      let ttX = x;
      if (ttX - ttW / 2 < this.PAD.left + 4) ttX = this.PAD.left + ttW / 2 + 4;
      if (ttX + ttW / 2 > totalW - this.PAD.right - 4) ttX = totalW - this.PAD.right - ttW / 2 - 4;

      this.tooltip.style.left = ttX + 'px';
      this.tooltip.style.top = ((y > p.y + 60 ? y - 58 : y + 12)) + 'px';
      document.getElementById(this._id('tt-date')).textContent = d.date;
      document.getElementById(this._id('tt-price')).textContent = d.price.toFixed(2) + ' ' + this.currency;
      this.tooltip.classList.add('visible');
    } else {
      this.tooltip.classList.remove('visible');
    }
  }

  _updateStats() {
    const data = this.activeData;
    if (!data.length) return;
    const prices = data.map(d => d.price);
    const minP = Math.min(...prices);
    const maxP = Math.max(...prices);
    const avg = prices.reduce((a, b) => a + b, 0) / prices.length;
    const last = prices[prices.length - 1];
    const loIdx = prices.indexOf(minP);
    const hiIdx = prices.indexOf(maxP);
    const c = this.currency;

    document.getElementById(this._id('stat-low')).textContent = minP.toFixed(2) + ' ' + c;
    document.getElementById(this._id('stat-low-date')).textContent = this._fmtStatDate(data[loIdx].date);
    document.getElementById(this._id('stat-high')).textContent = maxP.toFixed(2) + ' ' + c;
    document.getElementById(this._id('stat-high-date')).textContent = this._fmtStatDate(data[hiIdx].date);
    document.getElementById(this._id('stat-avg')).textContent = avg.toFixed(2) + ' ' + c;
    document.getElementById(this._id('stat-count')).textContent = data.length;
    document.getElementById(this._id('updated')).textContent =
      'Last checked: ' + data[data.length - 1].date;
  }
}
