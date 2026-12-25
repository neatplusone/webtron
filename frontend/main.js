/* Webtron — Entry point, router & auth */

import { api, esc, updateActiveNav } from './lib.js';
import * as itemsList from './pages/items-list.js';
import * as itemDetail from './pages/item-detail.js';
import * as itemForm from './pages/item-form.js';
import * as groups from './pages/groups.js';
import * as notifications from './pages/notifications.js';
import * as settings from './pages/settings.js';
import * as autoRefresh from './pages/auto-refresh.js';

// ── Auth ─────────────────────────────────────────────────────────────────────

async function checkAuth() {
  try {
    const result = await api('/auth/check');
    if (result.auth_enabled) {
      document.getElementById('logout-btn').style.display = '';
    }
    return true;
  } catch (e) {
    return false;
  }
}

function showLoginGate() {
  document.getElementById('login-gate').style.display = '';
  document.getElementById('app-shell').style.display = 'none';
}

function hideLoginGate() {
  document.getElementById('login-gate').style.display = 'none';
  document.getElementById('app-shell').style.display = '';
}

async function handleLogin(e) {
  e.preventDefault();
  const password = document.getElementById('login-password').value;
  const errorEl = document.getElementById('login-error');
  errorEl.style.display = 'none';
  try {
    const result = await fetch(window.location.origin + '/auth/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ password }),
    });
    if (!result.ok) {
      const err = await result.json().catch(() => ({ detail: 'Login failed' }));
      errorEl.textContent = err.detail || 'Invalid password';
      errorEl.style.display = '';
      return false;
    }
    const data = await result.json();
    if (data.token) localStorage.setItem('webtron_token', data.token);
    if (data.auth_enabled !== false) {
      document.getElementById('logout-btn').style.display = '';
    }
    hideLoginGate();
    navigate();
  } catch (err) {
    errorEl.textContent = 'Connection error';
    errorEl.style.display = '';
  }
  return false;
}

async function handleLogout() {
  try { await api('/auth/logout', { method: 'POST' }); } catch (e) { /* ignore */ }
  localStorage.removeItem('webtron_token');
  document.getElementById('logout-btn').style.display = 'none';
  showLoginGate();
}

// ── Router ───────────────────────────────────────────────────────────────────

function getRoute() {
  const hash = location.hash.slice(1) || 'items';
  const parts = hash.split('/');
  return { path: parts[0], id: parts[1], action: parts[2] };
}

async function navigate() {
  if (window._currentChart) { window._currentChart.destroy(); window._currentChart = null; }
  // Lets async page renders notice they've been superseded by a later navigation.
  const gen = window._routeGen = (window._routeGen || 0) + 1;
  // Pages with live timers (auto-refresh) register a cleanup here.
  if (window._pageCleanup) { window._pageCleanup(); window._pageCleanup = null; }
  const { path, id, action } = getRoute();
  const app = document.getElementById('app');
  app.innerHTML = '<div class="loading-row"><span class="spinner"></span></div>';

  try {
    if (path === 'items' && !id)       await itemsList.render(app, { title: 'Items' });
    // #prices / #content are the route-backed mode filters of the items list.
    else if (path === 'prices')        await itemsList.render(app, { tracking_mode: 'price', title: 'Items' });
    else if (path === 'content')       await itemsList.render(app, { tracking_mode: 'content', title: 'Items' });
    else if (path === 'auto-refresh')  await autoRefresh.render(app, { view: id });
    else if (path === 'groups' && !id) await groups.renderList(app);
    else if (path === 'group' && id)   await groups.renderDetail(app, { id });
    else if (path === 'notifications') await notifications.render(app);
    else if (path === 'settings')      await settings.render(app);
    else if (path === 'item' && id && action === 'edit') await itemForm.render(app, { id });
    else if (path === 'item' && id)    await itemDetail.render(app, { id });
    else if (path === 'add')           await itemForm.render(app, { group_id: id || null });
    else                               await itemsList.render(app, { title: 'Items' });
  } catch (e) {
    if (gen !== window._routeGen) return; // a later navigation owns the page now
    app.innerHTML = `<div class="card"><div class="empty-state"><p>Error: ${esc(e.message)}</p><a href="#items" class="btn btn-secondary">Back to items</a></div></div>`;
  }

  if (gen === window._routeGen) updateActiveNav(path);
}

// ── Init ─────────────────────────────────────────────────────────────────────

window.addEventListener('hashchange', navigate);

window.addEventListener('load', async () => {
  const authed = await checkAuth();
  if (!authed) { showLoginGate(); return; }
  navigate();
});

// Attach login/logout handlers (replacing inline HTML attributes)
document.getElementById('login-form').addEventListener('submit', handleLogin);
document.getElementById('logout-btn').addEventListener('click', handleLogout);

// Expose globally for cross-module use
window.navigate = navigate;
window.showLoginGate = showLoginGate;
window.handleLogin = handleLogin;
window.handleLogout = handleLogout;
