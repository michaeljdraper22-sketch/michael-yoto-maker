/* Michael Yoto Maker — the app around the editor.
 *
 * One nav rail, one route per job in the card-making journey:
 *
 *   Home        what needs doing next
 *   Yoto Library   the cards actually in the Yoto account
 *   My Cards    everything made on this PC
 *   Downloads   the pipeline queue
 *   Discover    search catalogues and files
 *   Sheet Studio   the sticker-sheet designer
 *
 * scripts.css owns the visual language; this file owns the data and routing.
 */
(function (YM) {
  'use strict';

  const $ = YM.$;
  const esc = YM.esc;

  const ACTIVE = ['queued', 'fetching', 'downloading', 'downloaded', 'preparing', 'publishing'];

  const STATUS = {
    queued: { label: 'Queued', kind: 'warn' },
    fetching: { label: 'Fetching torrent', kind: 'warn' },
    downloading: { label: 'Downloading', kind: 'warn' },
    downloaded: { label: 'Preparing audio', kind: 'warn' },
    preparing: { label: 'Preparing audio', kind: 'warn' },
    publishing: { label: 'Publishing', kind: 'warn' },
    ready: { label: 'Ready to publish', kind: 'blue' },
    published: { label: 'In Yoto', kind: 'good' },
    paused: { label: 'Paused', kind: '' },
    error: { label: 'Needs attention', kind: 'bad' },
    cancelled: { label: 'Cancelled', kind: '' },
  };

  const state = {
    view: 'home',
    param: null,
    options: {},
    config: null,
    static: false,
    jobs: [],
    jobsError: '',
    jobsSig: '',
    yotoCards: null,
    yotoLoading: false,
    yotoError: null,
    // cardId -> local job; rebuilt whenever either side of the join changes.
    links: null,
    poll: 0,
    loaded: false,
  };

  /* ------------------------------------------------------------------ */
  /* plumbing                                                           */
  /* ------------------------------------------------------------------ */

  function api(path, opts) {
    return fetch(path, Object.assign({ headers: { 'Content-Type': 'application/json' } }, opts))
      .then(async (res) => {
        const text = await res.text();
        let data = {};
        try { data = text ? JSON.parse(text) : {}; } catch (e) { data = { error: text.slice(0, 240) }; }
        if (!res.ok) {
          const err = new Error(data.error || ('Request failed (' + res.status + ')'));
          err.status = res.status;
          throw err;
        }
        return data;
      });
  }

  function fmtDur(seconds) {
    const s = Math.round(Number(seconds) || 0);
    if (!s) return '';
    const h = Math.floor(s / 3600);
    const m = Math.round((s % 3600) / 60);
    if (h) return `${h}h ${String(m).padStart(2, '0')}m`;
    return `${m}m`;
  }

  function fmtBytes(bytes) {
    const n = Number(bytes) || 0;
    if (!n) return '—';
    if (n >= 1073741824) return (n / 1073741824).toFixed(n > 10737418240 ? 0 : 1) + ' GB';
    if (n >= 1048576) return Math.round(n / 1048576) + ' MB';
    return Math.round(n / 1024) + ' KB';
  }

  function relDate(iso) {
    if (!iso) return '';
    const t = Date.parse(iso);
    if (!t) return '';
    const diff = Date.now() - t;
    const min = Math.round(diff / 60000);
    if (min < 1) return 'just now';
    if (min < 60) return `${min}m ago`;
    const hours = Math.round(min / 60);
    if (hours < 24) return `${hours}h ago`;
    const days = Math.round(hours / 24);
    if (days < 14) return `${days}d ago`;
    return new Date(t).toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
  }

  function statusOf(job) {
    return STATUS[job.status] || { label: job.status || 'Unknown', kind: '' };
  }

  function isActive(job) {
    return ACTIVE.includes(job.status);
  }

  function jobCover(job, cls, blank) {
    if (job.coverUrl) {
      return `<img class="${cls}" src="${esc(job.coverUrl)}" alt="" loading="lazy">`;
    }
    const initial = esc((job.title || '?').trim().slice(0, 1).toUpperCase() || '?');
    return `<div class="${cls} ${blank || 'blank'}">${initial}</div>`;
  }

  function yotoCover(card, cls, blank) {
    if (card.cover) {
      return `<img class="${cls}" src="${esc(card.cover)}" alt="" loading="lazy"
        onerror="this.style.display='none';this.nextElementSibling&&this.nextElementSibling.classList.remove('hidden')">`;
    }
    const initial = esc((card.title || '?').trim().slice(0, 1).toUpperCase() || '?');
    return `<div class="${cls} ${blank || 'blank'}">${initial}</div>`;
  }

  function normTitle(value) {
    return String(value || '').toLowerCase().replace(/\s+/g, ' ').trim();
  }

  // Yoto's list endpoint has no contentId, and most older publishes never
  // stored the five-character cardId. Title and length are stable enough to
  // recover the link; ambiguity is skipped rather than guessed.
  function buildLinks() {
    const map = new Map();
    const jobs = state.jobs || [];
    const cards = state.yotoCards || [];
    const used = new Set();

    // 1. The cardId saved at publish time (newest jobs have it).
    for (const card of cards) {
      const job = jobs.find((j) =>
        (j.cards || []).some((c) => c.cardId === card.cardId));
      if (job) {
        map.set(card.cardId, job);
        used.add(job.id);
      }
    }

    const published = jobs.filter((j) => j.status === 'published');

    // 2. A multi-card job names its parts "Title — Card 1 of 2".
    for (const card of cards) {
      if (map.has(card.cardId)) continue;
      const m = String(card.title || '').match(/^(.*?)\s+—\s+Card\s+(\d+)\s+of\s+(\d+)$/);
      if (!m) continue;
      const job = published.find((j) => !used.has(j.id)
        && normTitle(j.title) === normTitle(m[1])
        && (j.cards || []).length === Number(m[3])
        && (j.cards || []).some((c) => c.index === Number(m[2])));
      if (job) {
        map.set(card.cardId, job);
        used.add(job.id);
      }
    }

    // 3. Exact title. A duplicated title needs the duration to break the tie.
    for (const card of cards) {
      if (map.has(card.cardId)) continue;
      let cands = published.filter((j) => !used.has(j.id)
        && normTitle(j.title) === normTitle(card.title));
      if (cands.length > 1) {
        cands = cands.filter((j) => card.duration
          && Math.abs((Number(j.duration) || 0) - Number(card.duration)) <= 2);
      }
      if (cands.length === 1) {
        map.set(card.cardId, cands[0]);
        used.add(cands[0].id);
      }
    }

    // 4. A card renamed in the Yoto app still has its exact length.
    for (const card of cards) {
      if (map.has(card.cardId) || !card.duration) continue;
      const cands = published.filter((j) => !used.has(j.id)
        && (Number(j.duration) || 0)
        && Math.abs(Number(j.duration) - Number(card.duration)) <= 2);
      if (cands.length === 1) {
        map.set(card.cardId, cands[0]);
        used.add(cands[0].id);
      }
    }

    state.links = map;
    return map;
  }

  function localJobForCard(cardId) {
    if (!cardId) return null;
    const map = state.links || buildLinks();
    return map.get(cardId) || null;
  }

  function yotoCard(cardId) {
    return (state.yotoCards || []).find((c) => c.cardId === cardId) || null;
  }

  function updateRail() {
    const yotoCount = $('#railYotoCount');
    if (yotoCount) yotoCount.textContent = state.yotoCards ? String(state.yotoCards.length) : '';
    const cardsCount = $('#railCardsCount');
    if (cardsCount) cardsCount.textContent = state.jobs.length ? String(state.jobs.length) : '';
    const activeCount = state.jobs.filter(isActive).length;
    const badge = $('#railActiveCount');
    if (badge) {
      badge.textContent = activeCount ? String(activeCount) : '';
      badge.classList.toggle('on', activeCount > 0);
    }
    const yoto = state.config && state.config.yoto;
    const chip = $('#railYoto');
    const text = $('#railYotoText');
    if (chip) {
      const connected = !!(yoto && yoto.connected);
      chip.classList.toggle('on', connected);
      chip.classList.toggle('off', !!yoto && !connected);
      chip.title = connected
        ? `Connected as ${yoto.email || 'your Yoto account'}`
        : 'Yoto is not connected — press to sign in';
    }
    if (text) {
      text.textContent = state.static
        ? 'Designer only'
        : (yoto && yoto.connected
          ? (yoto.email || 'Connected')
          : (yoto ? 'Not connected' : 'Checking Yoto…'));
    }
    const studio = $('#railStudioState');
    if (studio) {
      const state = YM.App && YM.App.S;
      const sheets = state && (Array.isArray(state.sheets) && state.sheets.length ? state.sheets : [state.project]);
      studio.textContent = sheets && sheets.some((p) => p && p.cards && p.cards.some((c) => YM.hasContent(c)))
        ? 'Draft' : '';
    }
  }

  function dispatch(name, detail) {
    document.dispatchEvent(new CustomEvent(name, { detail }));
  }

  /* ------------------------------------------------------------------ */
  /* data                                                               */
  /* ------------------------------------------------------------------ */

  async function loadConfig() {
    try {
      state.config = await api('/api/config');
      state.static = false;
      document.body.classList.remove('static-build');
      updateRail();
      dispatch('ym:config', state.config);
      if (state.config.yoto && state.config.yoto.connected && state.yotoCards === null) {
        loadYoto();
      }
    } catch (err) {
      state.config = null;
      state.static = true;
      document.body.classList.add('static-build');
      document.querySelectorAll('[data-nav="yoto"],[data-nav="cards"],[data-nav="downloads"],[data-nav="discover"],[data-nav="borrowed"]')
        .forEach((el) => el.classList.add('hidden'));
      if ($('#railYotoText')) $('#railYotoText').textContent = 'Designer only';
      updateRail();
      dispatch('ym:config', null);
    }
  }

  async function loadJobs() {
    try {
      const data = await api('/api/jobs');
      state.jobs = data.jobs || [];
      state.jobsError = '';
      state.links = null;
      const sig = state.jobs.map((j) => [
        j.id, j.status, Math.round((Number(j.progress) || 0) * 1000),
        j.stage || '', j.title || '', j.author || '', j.coverStamp || 0,
        (j.cards || []).length, (j.tracks || []).length,
      ].join('|')).join('\u0001');
      updateRail();
      if (sig !== state.jobsSig) {
        state.jobsSig = sig;
        dispatch('ym:jobs', state.jobs);
      }
    } catch (err) {
      state.jobsError = err.message || 'Could not load downloads.';
      state.jobs = [];
      state.links = null;
      updateRail();
      dispatch('ym:jobs', state.jobs);
    }
  }

  async function loadYoto(force) {
    if (state.static) return;
    state.yotoLoading = true;
    try {
      const data = await api('/api/yoto/cards' + (force ? '?refresh=1' : ''));
      state.yotoCards = data.cards || [];
      state.yotoError = null;
    } catch (err) {
      state.yotoError = err;
      state.yotoCards = [];
    }
    state.yotoLoading = false;
    state.links = null;
    updateRail();
    dispatch('ym:yoto', { cards: state.yotoCards, error: state.yotoError });
  }

  function startPolling() {
    if (state.poll) clearInterval(state.poll);
    state.poll = setInterval(() => {
      if (document.hidden) return;
      loadJobs();
    }, 4000);
  }

  let yotoConnectWatch = null;
  let yotoConnectToastShown = false;

  function isLocalAppOrigin(origin) {
    try {
      const u = new URL(origin);
      return (u.protocol === 'http:' || u.protocol === 'https:') &&
        (u.hostname === 'localhost' || u.hostname === '127.0.0.1') &&
        u.port === location.port;
    } catch (e) {
      return false;
    }
  }

  function yotoSessionKey(y) {
    return `${y && y.connected ? 1 : 0}:${Number((y && y.connectedAt) || 0)}`;
  }

  async function refreshAfterYotoConnect() {
    await loadConfig();
    await loadYoto(true);
    // The Discover/Settings module keeps its own config copy.
    if (YM.Library && YM.Library.refreshConfig) {
      try { await YM.Library.refreshConfig(); } catch (e) { /* Shell config is already fresh */ }
    }
    const y = state.config && state.config.yoto;
    if (y && y.connected && !yotoConnectToastShown) {
      yotoConnectToastShown = true;
      YM.toast(`Connected to Yoto${y.email ? ' as ' + y.email : ''}`, 'good', 3600);
    }
  }

  function stopYotoConnectWatch() {
    if (!yotoConnectWatch) return;
    if (yotoConnectWatch.timer) clearInterval(yotoConnectWatch.timer);
    window.removeEventListener('focus', yotoConnectWatch.onFocus);
    document.removeEventListener('visibilitychange', yotoConnectWatch.onFocus);
    yotoConnectWatch = null;
  }

  function startYotoConnectWatch(beforeKey) {
    stopYotoConnectWatch();
    const watch = { timer: null, onFocus: null, started: Date.now(), beforeKey };
    const check = async () => {
      if (yotoConnectWatch !== watch) return;
      if (Date.now() - watch.started > 10 * 60 * 1000) {
        stopYotoConnectWatch();
        return;
      }
      try {
        const status = await api('/api/yoto/status');
        if (yotoConnectWatch !== watch) return;
        if (status.connected && yotoSessionKey(status) !== watch.beforeKey) {
          stopYotoConnectWatch();
          await refreshAfterYotoConnect();
        }
      } catch (e) { /* keep waiting; the callback will still land */ }
    };
    watch.onFocus = () => { if (!document.hidden) check(); };
    yotoConnectWatch = watch;
    watch.timer = setInterval(check, 1500);
    window.addEventListener('focus', watch.onFocus);
    document.addEventListener('visibilitychange', watch.onFocus);
  }

  async function connectYoto() {
    // Open the tab synchronously on the click. Calling window.open after an
    // await is what popup blockers reject, which makes Connect look dead.
    let popup = null;
    try { popup = window.open('about:blank', 'yoto-auth'); } catch (e) { popup = null; }
    if (popup) {
      try {
        popup.document.title = 'Connecting to Yoto…';
        popup.document.body.style.cssText = 'margin:0;min-height:100vh;display:grid;place-items:center;background:#0e1014;color:#e9ecf1;font:15px "Segoe UI",system-ui,sans-serif';
        popup.document.body.textContent = 'Opening Yoto sign-in…';
      } catch (e) { /* about:blank is writable; ignore odd browsers */ }
    }
    try {
      const before = state.config && state.config.yoto ? state.config.yoto : {};
      const beforeKey = yotoSessionKey(before);
      yotoConnectToastShown = false;
      const data = await api('/api/yoto/connect', { method: 'POST', body: '{}' });
      if (!popup || popup.closed) {
        // Popup blocked: do the round trip in this tab. The callback page
        // returns to the app once the token is stored.
        YM.toast('Opening Yoto sign-in in this tab…', '', 3200);
        window.location.href = data.url;
        return;
      }
      popup.location.href = data.url;
      try { popup.focus(); } catch (e) { /* nicety only */ }
      YM.toast('Finish signing in to Yoto in the new tab', '', 4200);
      startYotoConnectWatch(beforeKey);
    } catch (err) {
      try { if (popup && !popup.closed) popup.close(); } catch (e) { /* ignore */ }
      YM.toast(err.message || 'Could not start Yoto sign-in.', 'err', 5200);
    }
  }

  /* ------------------------------------------------------------------ */
  /* dialogs                                                            */
  /* ------------------------------------------------------------------ */

  function confirmDialog(opts) {
    return new Promise((resolve) => {
      let settled = false;
      const done = (value) => {
        if (settled) return;
        settled = true;
        modal.close();
        resolve(value);
      };
      const modal = YM.UI.modal({
        title: opts.title || 'Are you sure?',
        subtitle: opts.subtitle || '',
        body: opts.body || '',
        footer: `<button class="btn ${opts.danger ? 'danger' : 'primary'}" id="ymConfirm">${esc(opts.confirm || 'Continue')}</button>
                 <button class="btn" data-close>Cancel</button>`,
        onClose: () => done(false),
      });
      const btn = modal.root.querySelector('#ymConfirm');
      if (btn) btn.addEventListener('click', () => done(true));
    });
  }

  /* ------------------------------------------------------------------ */
  /* home                                                               */
  /* ------------------------------------------------------------------ */

  function greeting() {
    const hour = new Date().getHours();
    if (hour < 12) return 'Good morning';
    if (hour < 18) return 'Good afternoon';
    return 'Good evening';
  }

  const ICONS = {
    search: '<svg viewBox="0 0 24 24"><circle cx="11" cy="11" r="6.4" fill="none" stroke="currentColor" stroke-width="1.9"/><path d="m16 16 4 4" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"/></svg>',
    cloud: '<svg viewBox="0 0 24 24"><path d="M7.5 18.5h9.8a3.7 3.7 0 0 0 .5-7.37 5.6 5.6 0 0 0-10.9-1.4A4.3 4.3 0 0 0 7.5 18.5Z" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round"/></svg>',
    cards: '<svg viewBox="0 0 24 24"><rect x="4.5" y="3.5" width="15" height="17" rx="2.4" fill="none" stroke="currentColor" stroke-width="1.8"/><path d="M8 8h8M8 11.5h8M8 15h5" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>',
    grid: '<svg viewBox="0 0 24 24"><rect x="3.5" y="4.5" width="17" height="15" rx="2.4" fill="none" stroke="currentColor" stroke-width="1.8"/><path d="M3.5 9.5h17M9.5 9.5v10" fill="none" stroke="currentColor" stroke-width="1.8"/></svg>',
    upload: '<svg viewBox="0 0 24 24"><path d="M12 16V4m0 0L7.5 8.5M12 4l4.5 4.5M4 16v2.5A1.5 1.5 0 0 0 5.5 20h13a1.5 1.5 0 0 0 1.5-1.5V16" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"/></svg>',
    art: '<svg viewBox="0 0 24 24"><rect x="3.5" y="4.5" width="17" height="15" rx="2.4" fill="none" stroke="currentColor" stroke-width="1.8"/><circle cx="9" cy="10" r="1.7" fill="currentColor"/><path d="m5 18 5-5 3.5 3.5L16.5 13l2.8 3" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"/></svg>',
    arrow: '<svg viewBox="0 0 24 24"><path d="M5 12h13M13 6.5 18.5 12 13 17.5" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"/></svg>',
  };

  function statClick(view, filter) {
    return `data-go="${view}"${filter ? ` data-filter="${filter}"` : ''}`;
  }

  function renderHome() {
    const box = $('#viewHome');
    if (!box) return;
    const jobs = state.jobs;
    const ready = jobs.filter((j) => j.status === 'ready');
    const active = jobs.filter(isActive);
    const published = jobs.filter((j) => j.status === 'published');
    const cards = state.yotoCards || [];
    const missing = cards.filter((c) => !c.cover);
    const totalBytes = jobs.reduce((n, j) => n + (Number(j.size) || 0), 0);
    const yoto = state.config && state.config.yoto;
    const next = jobs
      .filter((j) => isActive(j) || j.status === 'ready' || j.status === 'error')
      .slice(0, 5);

    const yotoStat = state.yotoLoading && state.yotoCards === null
      ? '…'
      : (state.yotoCards ? cards.length : '—');

    const quick = state.static ? `
      <a class="action-tile primary" href="#/studio">${ICONS.grid}<span class="stack">Open Sheet Studio<span class="sub">Design a sticker sheet</span></span></a>
    ` : `
      <button class="action-tile primary" data-go="discover">${ICONS.search}<span class="stack">Find audio<span class="sub">Audiobooks, video, files</span></span></button>
      <button class="action-tile" data-go="yoto">${ICONS.cloud}<span class="stack">Yoto Library<span class="sub">Browse your cards</span></span></button>
      <button class="action-tile" data-go="cards">${ICONS.cards}<span class="stack">My Cards<span class="sub">Continue building</span></span></button>
      <button class="action-tile" data-review-icons="1">${ICONS.art}<span class="stack">Pixel icons<span class="sub">Review art vs. sources</span></span></button>
      <button class="action-tile" data-go="studio">${ICONS.grid}<span class="stack">Sheet Studio<span class="sub">Design print-ready stickers</span></span></button>
    `;

    const connect = !state.static && yoto && !yoto.connected ? `
      <div class="callout" style="margin-bottom:18px">
        <div class="ic">${ICONS.cloud}</div>
        <div><b>Connect your Yoto account</b>
          <p>Publishing cards and seeing your real library both need a one-time sign-in.</p></div>
        <button class="btn primary" data-connect="yoto">Connect Yoto</button>
      </div>` : '';

    const continueRows = next.length ? next.map((job) => {
      const st = statusOf(job);
      const pct = Math.round((Number(job.progress) || 0) * 100);
      const showBar = isActive(job) || job.status === 'error';
      const detail = job.stage && job.stage !== st.label ? ' · ' + job.stage : '';
      return `<div class="continue-row" data-go="cards" data-id="${esc(job.id)}">
        ${jobCover(job, 'cover-thumb')}
        <div class="continue-main">
          <div class="continue-title">${esc(job.title || 'Untitled card')}</div>
          <div class="continue-sub">${esc(st.label)}${esc(detail)}</div>
        </div>
        <div class="continue-side">
          ${showBar ? `<div class="mini-bar"><i style="width:${pct}%"></i></div><span class="mini-pct">${pct}%</span>` : ''}
          <span class="badge ${st.kind}">${esc(st.label)}</span>
        </div>
      </div>`;
    }).join('') : `<div class="empty tight" style="border:0;background:none">
        <div class="ic">${ICONS.cards}</div>
        <h3>No cards yet</h3>
        <p>Find an audiobook or add files, and the card appears here with its progress.</p>
        <button class="btn primary" data-go="discover">Find something to make</button>
      </div>`;

    const artRows = missing.slice(0, 4).map((card) => `
      <div class="continue-row" data-go="yoto" data-id="${esc(card.cardId)}">
        <div class="cover-thumb wide blank" style="display:grid;place-items:center;font-size:16px">${esc((card.title || '?').slice(0, 1).toUpperCase())}</div>
        <div class="continue-main">
          <div class="continue-title">${esc(card.title)}</div>
          <div class="continue-sub">No cover art · ${fmtDur(card.duration) || 'duration unknown'}</div>
        </div>
        <div class="continue-side"><span class="btn tiny">Add cover</span></div>
      </div>`).join('');

    const yotoRecent = cards.slice(0, 6);
    const coverTiles = yotoRecent.length ? yotoRecent.map((card) => `
      <div class="cover-tile" data-go="yoto" data-id="${esc(card.cardId)}" title="${esc(card.title)}">
        ${card.cover
          ? `<img src="${esc(card.cover)}" alt="" loading="lazy">`
          : `<div class="cover-tile blank" style="position:absolute;inset:0;border:0">
               <span class="ct-title">${esc(card.title)}</span>
               <span style="font-weight:600;opacity:.7">No cover</span>
             </div>`}
        <span class="cap">${esc(card.title)}</span>
      </div>`).join('') : `<div class="empty tight" style="grid-column:1/-1;border:0;background:none">
        <p>${state.static ? 'The Yoto library needs the local app.' : 'Connect Yoto to see the cards in your account.'}</p>
      </div>`;

    box.innerHTML = `
      <div class="page">
        <div class="home-hero">
          <div class="home-hero-inner">
            <div>
              <div class="home-greet">${state.static ? 'Sheet designer' : greeting()}</div>
              <h1>${state.static ? 'Let’s print something.' : 'What are we making today?'}</h1>
              <p>${state.static
                ? 'This is the static designer build. Run the desktop app to search audio, download and publish cards.'
                : 'Search for audio, build the card, give it art, and publish it to your Yoto. Everything lives here.'}</p>
            </div>
            <div class="home-actions">${quick}</div>
          </div>
        </div>

        ${connect}

        <div class="stat-row">
          <div class="stat click" ${state.static ? '' : statClick('yoto')}>
            <span class="k">Yoto library</span>
            <span class="v">${yotoStat}<small>cards</small></span>
            <span class="n">${state.yotoError ? 'Needs a reconnect' : 'In your Yoto account'}</span>
          </div>
          <div class="stat click ${ready.length ? 'warn' : ''}" ${state.static ? '' : statClick('cards', 'ready')}>
            <span class="k">Ready to publish</span>
            <span class="v">${ready.length}<small>cards</small></span>
            <span class="n">${ready.length ? 'Built and waiting' : 'Nothing waiting'}</span>
          </div>
          <div class="stat click" ${state.static ? '' : statClick('downloads')}>
            <span class="k">Downloads</span>
            <span class="v">${active.length}<small>active</small></span>
            <span class="n">${jobs.length} cards on this PC</span>
          </div>
          <div class="stat click" ${state.static ? '' : statClick('downloads')}>
            <span class="k">Prepared audio</span>
            <span class="v">${fmtBytes(totalBytes)}</span>
            <span class="n">${published.length} published to Yoto</span>
          </div>
        </div>

        <div class="home-grid">
          <div class="home-col">
            <div class="panel">
              <div class="panel-head"><h2>Pick up where you left off</h2>
                <button class="linkbtn" data-go="cards">All my cards</button></div>
              <div class="panel-body flush">${continueRows}</div>
            </div>

            <div class="panel">
              <div class="panel-head"><h2>Recently in your Yoto library</h2>
                <button class="linkbtn" data-go="yoto">Open library</button></div>
              <div class="cover-strip">${coverTiles}</div>
            </div>
          </div>

          <div class="home-col">
            <div class="panel">
              <div class="panel-head"><h2>Covers to add</h2>
                <span class="badge ${missing.length ? 'warn' : 'good'}">${state.yotoCards ? missing.length : '—'} missing</span></div>
              <div class="panel-body flush">
                ${artRows || `<div class="empty tight" style="border:0;background:none">
                  <p>${state.yotoCards && !missing.length ? 'Every card in your library has artwork. Nice.' : 'Cover art from Yoto cards will show up here.'}</p>
                </div>`}
                ${missing.length > 4 ? `<div style="padding:11px 16px;border-top:1px solid var(--line-soft)">
                  <button class="linkbtn" data-go="yoto" data-filter="missing">See all ${missing.length} cards without art</button></div>` : ''}
              </div>
            </div>

            <div class="panel">
              <div class="panel-head"><h2>Pipeline</h2>
                <button class="linkbtn" data-go="downloads">Downloads</button></div>
              <div class="panel-body">
                <div class="sidebox" style="border:0;background:none;padding:0">
                  <div class="kv"><span>Downloading now</span><span>${active.length}</span></div>
                  <div class="kv"><span>Ready to publish</span><span>${ready.length}</span></div>
                  <div class="kv"><span>Published</span><span>${published.length}</span></div>
                  <div class="kv"><span>Needs attention</span><span>${jobs.filter((j) => j.status === 'error').length}</span></div>
                </div>
              </div>
            </div>

            ${!state.static ? `<div class="sidebox">
              <h3>Quick tip</h3>
              <p>Every card in <b>My Cards</b> can be renamed, given a new cover, and given 16×16 chapter icons. Published cards update in place, so the physical card stays paired.</p>
            </div>` : ''}
          </div>
        </div>
      </div>`;
  }

  /* ------------------------------------------------------------------ */
  /* routing                                                            */
  /* ------------------------------------------------------------------ */

  const TITLES = {
    home: 'Home', yoto: 'Yoto Library', cards: 'My Cards',
    discover: 'Discover', borrowed: 'Borrowed', downloads: 'Downloads',
    studio: 'Sheet Studio', coverlab: 'Cover Art Lab', coverupgrade: 'Cover Upgrader',
  };

  function viewEl(name) {
    return document.querySelector(`.view[data-view="${name}"]`);
  }

  function setNav(name) {
    document.querySelectorAll('.rail-item[data-nav]').forEach((el) => {
      el.classList.toggle('active', el.dataset.nav === name);
    });
  }

  function parseHash() {
    const raw = String(location.hash || '').replace(/^#\/?/, '');
    if (!raw) return { view: 'home', param: null };
    const [view, ...rest] = raw.split('/');
    return { view: view || 'home', param: rest.join('/') || null };
  }

  function route() {
    const parsed = parseHash();
    const view = TITLES[parsed.view] ? parsed.view : 'home';
    if (state.view === 'discover' && view !== 'discover' && YM.Library && YM.Library.suspend) {
      YM.Library.suspend();
    }
    state.view = view;
    state.param = parsed.param;
    document.body.dataset.view = view;
    document.querySelectorAll('.view').forEach((el) => {
      el.classList.toggle('active', el.dataset.view === view);
    });
    setNav(view);
    document.title = (TITLES[view] || 'Home') + ' — Michael Yoto Maker';
    const box = viewEl(view);
    if (box) box.scrollTop = 0;

    if (view === 'home') renderHome();
    else if (view === 'yoto' && YM.YotoLibrary) YM.YotoLibrary.show(parsed.param);
    else if (view === 'cards' && YM.Cards) YM.Cards.show(parsed.param);
    else if (view === 'downloads' && YM.Downloads) YM.Downloads.show();
    else if (view === 'borrowed' && YM.Library) YM.Library.showBorrowed();
    else if (view === 'discover' && YM.Library) YM.Library.open();
    else if (view === 'coverlab' && YM.CoverLab) YM.CoverLab.show(parsed.param);
    else if (view === 'coverupgrade' && YM.CoverUpgrade) YM.CoverUpgrade.show(parsed.param);
    else if (view === 'studio') {
      if (YM.App && YM.App.activateStudio) YM.App.activateStudio();
      setTimeout(() => window.dispatchEvent(new Event('resize')), 40);
    }
    if (state.options.scrollDetail) state.options.scrollDetail = false;
  }

  function go(view, param, options) {
    state.options = options || {};
    const hash = '#/' + view + (param ? '/' + encodeURIComponent(param) : '');
    if (location.hash === hash) route();
    else location.hash = hash;
  }

  /* ------------------------------------------------------------------ */
  /* events                                                             */
  /* ------------------------------------------------------------------ */

  function onNavClick(event) {
    const settings = event.target.closest('[data-nav="settings"]');
    if (settings) {
      event.preventDefault();
      if (state.static) {
        YM.toast('Settings need the local app.', '', 2600);
        return;
      }
      const open = async () => {
        if (YM.Library.refreshConfig) {
          try { await YM.Library.refreshConfig(); } catch (e) { /* the dialog shows empty fields */ }
        }
        if (YM.Library.openSettings) YM.Library.openSettings();
      };
      open();
      return;
    }
    const item = event.target.closest('[data-nav]');
    if (!item) return;
    const view = item.dataset.nav;
    if (view === 'studio') {
      go('studio');
      return;
    }
    go(view);
  }

  function onHomeClick(event) {
    const connect = event.target.closest('[data-connect="yoto"]');
    if (connect) { connectYoto(); return; }
    const review = event.target.closest('[data-review-icons]');
    if (review) {
      if (YM.IconReview) YM.IconReview.open();
      else YM.toast('The pixel icon review library did not load.', 'err');
      return;
    }
    const goEl = event.target.closest('[data-go]');
    if (!goEl) return;
    const view = goEl.dataset.go;
    const id = goEl.dataset.id || null;
    const filter = goEl.dataset.filter || null;
    go(view, id, filter ? { filter } : {});
  }

  function bind() {
    const rail = $('#navRail');
    if (rail) rail.addEventListener('click', onNavClick);
    const yotoChip = $('#railYoto');
    if (yotoChip) {
      yotoChip.addEventListener('click', () => {
        if (state.config && state.config.yoto && !state.config.yoto.connected) connectYoto();
        else go('yoto');
      });
    }
    const home = $('#viewHome');
    if (home) home.addEventListener('click', onHomeClick);
    const back = $('#btnStudioHome');
    if (back) back.addEventListener('click', () => go('home'));
    window.addEventListener('hashchange', route);
    document.addEventListener('ym:jobs', () => {
      updateRail();
      if (state.view === 'home') {
        const box = viewEl('home');
        const top = box ? box.scrollTop : 0;
        renderHome();
        if (box) box.scrollTop = top;
      }
    });
    document.addEventListener('ym:yoto', () => {
      updateRail();
      if (state.view === 'home') {
        const box = viewEl('home');
        const top = box ? box.scrollTop : 0;
        renderHome();
        if (box) box.scrollTop = top;
      }
    });
    document.addEventListener('ym:config', () => {
      updateRail();
      if (state.view === 'home') renderHome();
    });
    // The OAuth callback page (same origin) tells us the moment the new token
    // lands, instead of relying on guessed refresh timers.
    window.addEventListener('message', (e) => {
      if (!isLocalAppOrigin(e.origin)) return;
      if (!e.data || e.data.type !== 'ym-yoto-connected') return;
      stopYotoConnectWatch();
      refreshAfterYotoConnect();
    });
  }

  async function init() {
    bind();
    // Let every module finish its own DOMContentLoaded hook before the first
    // route paints a view that depends on it.
    await new Promise((resolve) => setTimeout(resolve, 0));
    await loadConfig();
    await loadJobs();
    state.loaded = true;
    if (location.hash) route();
    else {
      // A deep link to the icon studio is an editor entry point.
      if (new URLSearchParams(location.search).get('icons')) {
        location.hash = '#/studio';
        route();
      } else {
        route();
      }
    }
    // Deep link: /?iconreview opens the staged icon review straight away.
    if (new URLSearchParams(location.search).get('iconreview') && YM.IconReview) {
      setTimeout(() => YM.IconReview.open(), 0);
    }
    startPolling();
  }

  YM.Shell = {
    state,
    api, go, route, connectYoto, confirmDialog,
    loadJobs, loadYoto, loadConfig,
    fmtDur, fmtBytes, relDate, statusOf, isActive,
    jobCover, yotoCover, localJobForCard, yotoCard, updateRail,
    renderHome,
  };

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})(window.YM);
