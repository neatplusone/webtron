/* Webtron — Notifications page */

import { api, esc, trackingModeBadge } from '../lib.js';

export const BACKEND_LABELS = { ntfy: 'ntfy', smtp: 'Email', webhook: 'Webhook', apprise: 'Apprise' };
export const EVENT_LABELS = {
  price_drop: 'price drop', price_rise: 'price rise',
  back_in_stock: 'back in stock', content_changed: 'content changed',
};

export async function render(app) {
  const allItems = await api('/items');

  if (!allItems.length) {
    app.innerHTML = `
      <div class="page-title">Notifications</div>
      <div class="card"><div class="empty-state">
        <p>No items yet</p>
        <a href="#add" class="btn">+ Add your first item</a>
      </div></div>`;
    return;
  }

  let filter = 'all';

  function filtered() {
    if (filter === 'with') return allItems.filter(i => i.alert_rules?.length);
    if (filter === 'without') return allItems.filter(i => !i.alert_rules?.length);
    return allItems;
  }

  function rulesSummary(item) {
    const rules = item.alert_rules || [];
    if (!rules.length) {
      const digest = item.digest_config;
      if (digest?.enabled) {
        return `<div class="notif-digest">Digest: ${esc(digest.frequency || 'weekly')}</div>`;
      }
      return '<div class="notif-none">No rules</div>';
    }
    const parts = rules.map(r => {
      const backend = BACKEND_LABELS[r.backend] || r.backend;
      const events = (r.conditions?.on || []).map(e => EVENT_LABELS[e] || e).join(', ');
      let conds = '';
      if (r.conditions?.price_below) conds += ` &middot; below ${esc(r.conditions.price_below)}`;
      if (r.conditions?.price_drop_pct) conds += ` &middot; drop &gt;${esc(r.conditions.price_drop_pct)}%`;
      return `<div class="notif-rule">
        <span class="notif-backend">${esc(backend)}</span>
        <span class="notif-events">${esc(events)}${conds}</span>
      </div>`;
    });
    const digest = item.digest_config;
    if (digest?.enabled) {
      parts.push(`<div class="notif-digest">Digest: ${esc(digest.frequency || 'weekly')}</div>`);
    }
    return parts.join('');
  }

  function renderList() {
    const items = filtered();
    const withCount = allItems.filter(i => i.alert_rules?.length).length;
    const withoutCount = allItems.length - withCount;

    app.innerHTML = `
      <div class="page-title">Notifications</div>
      <div class="filter-bar">
        <button class="filter-btn ${filter === 'all' ? 'active' : ''}" onclick="setNotifFilter('all')">All (${allItems.length})</button>
        <button class="filter-btn ${filter === 'with' ? 'active' : ''}" onclick="setNotifFilter('with')">With rules (${withCount})</button>
        <button class="filter-btn ${filter === 'without' ? 'active' : ''}" onclick="setNotifFilter('without')">Without rules (${withoutCount})</button>
      </div>
      ${items.length ? `<div class="card">${items.map(item => `
        <div class="item-card">
          <a href="#item/${item.id}" class="item-card-link"></a>
          <div class="item-info">
            <div class="item-name">${esc(item.name || item.url)} ${trackingModeBadge(item)}</div>
            <div class="item-url">${esc(item.url)}</div>
          </div>
          <div class="notif-rules">${rulesSummary(item)}</div>
        </div>
      `).join('')}</div>`
      : '<div class="card"><div class="empty-state"><p>No items match this filter</p></div></div>'}`;
  }

  window.setNotifFilter = function(f) {
    filter = f;
    renderList();
  };

  renderList();
}
