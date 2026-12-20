/* Michael Yoto Maker — browser-side diagnostics breadcrumbs and error capture.
 *
 * Keeps only generic UI actions (view names + action names), counters and the
 * last few JavaScript errors in a small localStorage ring. Never records form
 * values, search text, card/book titles, library names or credentials.
 */
window.YM = window.YM || {};
(function (YM) {
  'use strict';

  const KEY = 'mym.diag.v1';
  const AUTO_KEY = 'mym.diag.auto.v1';
  const MAX_CRUMBS = 40;
  const MAX_ERRORS = 8;
  const AUTO_MIN_MS = 10 * 60 * 1000;

  const state = {
    crumbs: [],
    errors: [],
    stats: {},
    startedAt: Date.now(),
  };
  let loaded = false;

  function currentView() {
    try {
      return (document.body && document.body.dataset.view) || '';
    } catch (err) {
      return '';
    }
  }

  function load() {
    if (loaded) return;
    loaded = true;
    try {
      const raw = localStorage.getItem(KEY);
      if (!raw) return;
      const saved = JSON.parse(raw);
      if (!saved || typeof saved !== 'object') return;
      if (Array.isArray(saved.crumbs)) state.crumbs = saved.crumbs.slice(-MAX_CRUMBS);
      if (Array.isArray(saved.errors)) state.errors = saved.errors.slice(-MAX_ERRORS);
      if (saved.stats && typeof saved.stats === 'object') state.stats = saved.stats;
    } catch (err) { /* storage may be off or corrupt */ }
  }

  function save() {
    try {
      localStorage.setItem(KEY, JSON.stringify({
        crumbs: state.crumbs.slice(-MAX_CRUMBS),
        errors: state.errors.slice(-MAX_ERRORS),
        stats: state.stats,
      }));
    } catch (err) { /* storage quota / private mode */ }
  }

  function stat(key, add) {
    load();
    const k = String(key || '').slice(0, 40);
    if (!k) return;
    state.stats[k] = (Number(state.stats[k]) || 0) + (add == null ? 1 : Number(add) || 0);
    save();
  }

  function crumb(text) {
    load();
    const value = String(text || '').slice(0, 120);
    if (!value) return;
    state.crumbs.push({ at: Date.now(), text: value });
    if (state.crumbs.length > MAX_CRUMBS) state.crumbs = state.crumbs.slice(-MAX_CRUMBS);
    save();
  }

  function snapshot() {
    load();
    return {
      view: currentView(),
      userAgent: navigator.userAgent || '',
      viewport: (window.innerWidth || 0) + 'x' + (window.innerHeight || 0),
      crumbs: state.crumbs.slice(-MAX_CRUMBS),
      errors: state.errors.slice(-MAX_ERRORS),
      stats: Object.assign({}, state.stats),
    };
  }

  function maybeAutoSend(type, message) {
    try {
      const cfg = YM.Shell && YM.Shell.state && YM.Shell.state.config;
      const diag = cfg && cfg.diagnostics;
      if (!diag || !diag.enabled || !diag.relayConfigured) return;
      const now = Date.now();
      const last = Number(localStorage.getItem(AUTO_KEY) || 0);
      if (now - last < AUTO_MIN_MS) return;
      localStorage.setItem(AUTO_KEY, String(now));
      fetch('/api/diagnostics/send', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          category: 'bug',
          message: 'Browser ' + type + ': ' + String(message || '').slice(0, 1500),
          client: snapshot(),
          auto: true,
        }),
      }).catch(function () { /* never let reporting break the app */ });
    } catch (err) { /* ignore */ }
  }

  function recordError(type, message, stack) {
    load();
    const entry = {
      type: String(type || 'error').slice(0, 30),
      message: String(message || '').slice(0, 600),
      stack: String(stack || '').slice(0, 1200),
      view: currentView(),
      at: Date.now(),
    };
    state.errors.push(entry);
    if (state.errors.length > MAX_ERRORS) state.errors = state.errors.slice(-MAX_ERRORS);
    state.stats.js_errors = (Number(state.stats.js_errors) || 0) + 1;
    save();
    maybeAutoSend(entry.type, entry.message);
  }

  window.addEventListener('error', function (e) {
    if (!e || !e.message) return;
    recordError('error', e.message, e.error && e.error.stack);
  });
  window.addEventListener('unhandledrejection', function (e) {
    const reason = e && e.reason;
    if (!reason) return;
    const message = reason.message || String(reason);
    recordError('rejection', message, reason.stack);
  });
  document.addEventListener('click', function (e) {
    try {
      const el = e.target && e.target.closest
        ? e.target.closest('[data-act],[data-borrowed]') : null;
      if (!el) return;
      const act = el.dataset.act || el.dataset.borrowed || '';
      if (act) crumb('action ' + act + ' view=' + currentView());
    } catch (err) { /* ignore */ }
  }, true);
  window.addEventListener('hashchange', function () {
    setTimeout(function () { crumb('view ' + currentView()); }, 0);
  });

  YM.Diagnostics = {
    crumb: crumb,
    stat: stat,
    snapshot: snapshot,
    recordError: recordError,
  };

  setTimeout(function () { crumb('ready view=' + currentView()); }, 0);
})(window.YM);
