/* Icon Lab — quick studio.
 *
 * One screen, three choices: Sources → Icons → Final.  Everything here is the
 * existing local Icon Lab API; this file deliberately stays small and quiet.
 * ↑/↓ or the wheel move between titles. Per-title stage/round/selection lives
 * in the project's persisted `quick` state, so returning picks up where you left.
 */
(function (YM) {
  'use strict';
  const esc = YM.esc || ((v) => String(v == null ? '' : v).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c])));
  const $ = (s, r) => (r || document).querySelector(s);
  const $$ = (s, r) => Array.from((r || document).querySelectorAll(s));
  const LAST_KEY = 'ym.iconLab.quick.lastProject';
  const BOOK_KEY = 'ym.iconLab.quick.lastBook';
  const IMPORT_DISMISS_KEY = 'ym.iconLab.importDismissed';
  const SLOTS = ['A', 'B', 'C', 'D'];
  const STAGES = [[1, 'Soft'], [2, 'Balanced'], [3, 'Crisp'], [4, 'Crisp+']];
  const Q = {
    host: null, root: null, projects: [], books: [], engine: null, selectedId: '', project: null,
    screen: 'books', book: '',
    loading: false, token: 0, pollTimer: null, pollSig: '', editor: null, notice: null,
    busy: false, warmBusy: false, query: '', wheelAt: 0, wheelSum: 0, prefer: '',
    queue: null, research: null, expanded: {}, queueBusy: false, refBusy: false,
    cropDrag: null, dragDepth: 0, globalPollSig: '', pollBusy: false,
    importBatch: null, features: {}, maxRefs: 16, publish: null,
  };

  function alive() { return !!(Q.root && Q.root.isConnected); }
  function saveLast(id) { try { localStorage.setItem(LAST_KEY, id); } catch (e) { /* local only */ } }
  function savedLast() { try { return localStorage.getItem(LAST_KEY) || ''; } catch (e) { return ''; } }
  function saveBook(name) { try { localStorage.setItem(BOOK_KEY, name || ''); } catch (e) { /* local only */ } }
  function savedBook() { try { return localStorage.getItem(BOOK_KEY) || ''; } catch (e) { return ''; } }
  function savedDismissedImport() { try { return localStorage.getItem(IMPORT_DISMISS_KEY) || ''; } catch (e) { return ''; } }
  function dismissImportBatch(id) { try { if (id) localStorage.setItem(IMPORT_DISMISS_KEY, id); else localStorage.removeItem(IMPORT_DISMISS_KEY); } catch (e) { /* local only */ } }
  const apiPath = (suffix) => '/api/iconlab/projects/' + encodeURIComponent(Q.selectedId) + suffix;
  async function api(url, opts) {
    opts = opts || {};
    if (opts.json !== undefined) {
      opts = Object.assign({}, opts, { body: JSON.stringify(opts.json || {}), headers: Object.assign({ 'Content-Type': 'application/json' }, opts.headers || {}) });
      delete opts.json;
    }
    const res = await fetch(url, Object.assign({ cache: 'no-store' }, opts));
    let data = null; const text = await res.text();
    try { data = text ? JSON.parse(text) : null; } catch (e) { /* plain error */ }
    if (!res.ok) { const err = new Error((data && data.error) || ('Request failed (' + res.status + ')')); err.status = res.status; throw err; }
    return data;
  }
  function patched(p, changes) { return api(apiPath('?quick=1'), { method: 'PATCH', json: { quick: changes } }); }
  function queueState() {
    return Q.queue || { selected: [], expanded: {}, books: [], totals: { selectedBooks: 0, chapterCount: 0, cached: 0, running: 0, queued: 0, paused: 0, waiting: 0 }, activeCount: 0, queueActiveCount: 0, activeJobs: [] };
  }
  function syncQueue(q) {
    if (!q || typeof q !== 'object') return;
    Q.queue = q;
  }
  function queueBook(collection) { return (queueState().books || []).find((b) => b.collection === collection) || null; }
  function selectedCollections() { return (queueState().selected || []).slice(); }
  function isHttpUrl(v) { return /^https?:\/\/\S+$/i.test(String(v || '').trim()); }
  function clampNumber(v, lo, hi) { return Math.max(lo, Math.min(hi, Number(v) || 0)); }
  let queueSaveChain = Promise.resolve();
  function saveQueueChanges(changes, rerenderMain) {
    // Saves are serialized so rapid tick-box clicks cannot race each other and
    // let an older, shorter selection list win on the server.
    const next = queueSaveChain.catch(() => {}).then(() => saveQueueChangesNow(changes, rerenderMain));
    queueSaveChain = next;
    return next;
  }
  async function saveQueueChangesNow(changes, rerenderMain) {
    try {
      const res = await api('/api/iconlab/queue', { method: 'POST', json: changes });
      syncQueue(res.queue);
      if (alive()) {
        renderSideList(); renderSideQueue();
        if (rerenderMain !== false && !Q.editor && Q.screen !== 'work') renderMain();
      }
      return res;
    } catch (err) { fail(err); return null; }
  }
  async function refreshQueueOnly() {
    try {
      const q = await api('/api/iconlab/queue');
      syncQueue(q);
      if (alive()) {
        renderSideList(); renderSideQueue();
        if (!Q.editor && Q.screen !== 'work') renderMain();
      }
    } catch (err) { /* progress refresh is optional */ }
  }
  function engineChipInfo() {
    const en = Q.engine || {}, st = en.state || 'idle_stopped';
    let cls = 'idle', txt = 'Idle';
    if (st === 'idle_warm') { cls = 'warm'; txt = 'Warm'; }
    else if (st === 'warming' || st === 'loading_model') { cls = 'busy'; txt = 'Warming'; }
    else if (st === 'running') { cls = 'busy'; txt = 'Working'; }
    else if (st === 'finishing') { cls = 'busy'; txt = 'Stopping'; }
    else if (st === 'queued') { cls = 'busy'; txt = 'Queued'; }
    else if (st === 'error') { cls = 'err'; txt = 'Error'; }
    return { cls: cls, txt: txt, title: (en.message || 'Local engine') + (en.imageEngineLabel ? ' · ' + en.imageEngineLabel : '') };
  }
  function updateEngineChip() {
    if (!Q.root) return;
    const el = $('.qlab-engine', Q.root); if (!el) return;
    const info = engineChipInfo();
    el.className = 'qlab-engine ' + info.cls;
    el.title = info.title;
    el.innerHTML = '<i></i>' + esc(info.txt);
  }
  function patchSummary(p) {
    const idx = Q.projects.findIndex((x) => x.id === p.id);
    if (idx < 0) return;
    const row = Q.projects[idx];
    row.title = p.title; row.collection = p.collection || ''; row.quickStep = (p.quick || {}).step || 'sources';
    row.quickRound = (p.quick || {}).round || 0; row.winnerCandidateId = (p.winner || {}).candidateId || '';
    row.acceptedWinnerCandidateId = ((p.acceptedWinner || {}).candidateId === row.winnerCandidateId) ? row.winnerCandidateId : '';
    row.state = p.state; row.rawCount = (p.raws || []).length;
    row.acceptedCurrent = !!row.acceptedWinnerCandidateId;
    const ap = (p.applies || []).slice(-1)[0] || {};
    row.liveApplied = !!(ap.status === 'applied' && !ap.rolledBackAt);
    row.liveReuse = p.liveReuse && !row.acceptedCurrent ? p.liveReuse : null;
    row.libraryVerified = !!((p.library || {}).verified);
    row.cardId = (p.library || {}).cardId || '';
    if (row.winnerCandidateId) row.coverUrl = '/api/iconlab/projects/' + encodeURIComponent(p.id) + '/asset/' + encodeURIComponent(row.winnerCandidateId);
  }
  function applyProject(p, keepEditor) {
    Q.project = p; Q.loading = false; Q.notice = Q.notice && Q.notice.keep ? Q.notice : null;
    if (!keepEditor) Q.editor = null;
    patchSummary(p);
    renderAll();
  }

  /* ------------------------------------------------------------------ */
  /* load + navigate                                                    */
  /* ------------------------------------------------------------------ */

  async function loadIndex() {
    if (!alive()) return;
    renderSide(); renderMain();
    try {
      const data = await api('/api/iconlab');
      if (!alive()) return;
      Q.projects = data.projects || []; Q.books = data.books || []; Q.engine = data.engine || null;
      Q.maxRefs = Number(data.maxInputReferences) || Q.maxRefs || 16;
      Q.research = data.research || null; Q.features = data.features || {};
      Q.publish = data.publish || null;
      let batch = data.importBatch || null;
      if (batch && batch.id === savedDismissedImport() && batch.status !== 'running') batch = null;
      Q.importBatch = batch;
      syncQueue(data.queue || null);
      Q.globalPollSig = '';
      // The Pixel icons entry always opens on the book chooser. Previous work
      // is one click away via Continue (or the book's expanded chapters).
      Q.screen = 'books'; Q.selectedId = ''; Q.project = null; Q.loading = false;
      const sb = savedBook();
      Q.book = booksLive().some((b) => b.collection === sb) ? sb : '';
      renderAll();
      schedulePoll();
    } catch (err) { notice(err.message || String(err)); }
  }

  async function selectProject(id) {
    if (!id) return;
    const row = Q.projects.find((p) => p.id === id);
    if (row) { Q.book = row.collection || 'Other'; saveBook(Q.book); }
    Q.screen = 'work';
    const changing = id !== Q.selectedId;
    Q.selectedId = id; saveLast(id); Q.notice = null;
    if (changing) { Q.editor = null; Q.loading = true; Q.project = null; }
    const token = ++Q.token;
    if (changing) { renderSide(); renderMain(); }
    try {
      const data = await api(apiPath('?quick=1'));
      if (!alive() || token !== Q.token) return;
      applyProject(data.project);
      schedulePoll();
    } catch (err) {
      if (!alive() || token !== Q.token) return;
      Q.loading = false; notice(err.message || String(err));
    }
  }

  async function refreshProject() {
    if (!Q.selectedId) return null;
    const token = Q.token;
    try {
      const data = await api(apiPath('?quick=1'));
      if (!alive() || token !== Q.token) return null;
      applyProject(data.project, true);
      schedulePoll();
      return data.project;
    } catch (err) { notice(err.message || String(err)); return null; }
  }

  function navigate(delta) {
    if (Q.screen !== 'work' || !Q.project || Q.editor) return;
    const rows = chaptersForBook(Q.project.collection || 'Other');
    if (!rows.length) return;
    let i = rows.findIndex((p) => p.id === Q.selectedId);
    if (i < 0) i = 0;
    const next = (i + delta + rows.length) % rows.length;
    if (rows[next].id !== Q.selectedId) selectProject(rows[next].id);
  }

  function selectBook(collection) {
    if (!collection) return;
    Q.book = collection; saveBook(collection); Q.screen = 'chapters'; Q.selectedId = ''; Q.project = null;
    Q.loading = false; Q.editor = null; Q.notice = null; Q.token++; renderAll();
  }

  /* ------------------------------------------------------------------ */
  /* compact shared pieces                                              */
  /* ------------------------------------------------------------------ */

  function notice(text, kind) { Q.notice = text ? { text: text, kind: kind || 'err' } : null; renderNotice(); }
  function renderNotice() {
    const el = $('#qlabNotice', Q.root); if (!el) return;
    el.innerHTML = Q.notice ? '<div class="qlab-notice ' + esc(Q.notice.kind || '') + '"><span>' + esc(Q.notice.text) + '</span><button type="button" data-q="dismiss-notice" aria-label="Dismiss">×</button></div>' : '';
  }
  function fail(err, insideEditor) {
    const text = err && err.message ? err.message : String(err || 'Something went wrong');
    if (insideEditor && Q.editor) { Q.editor.error = text; renderOverlay(); }
    else { notice(text); try { if (YM.toast) YM.toast(text, 'err', 3500); } catch (e) { /* optional */ } }
  }
  function stepOf(p) { return ((p.quick || {}).step) || 'sources'; }
  function activeJob(p) { return (p.activeJobs || [])[0] || null; }
  function winnerCounts() {
    let chosen = 0, accepted = 0; const pending = [];
    Q.projects.forEach((p) => {
      if (!p.winnerCandidateId) return;
      chosen++;
      if (p.acceptedWinnerCandidateId === p.winnerCandidateId) accepted++; else pending.push(p.id);
    });
    return { chosen: chosen, accepted: accepted, pending: pending };
  }
  function chapterNumber(p) {
    const title = String(p.title || '');
    let m = title.match(/\u00b7\s*(\d+)\s*\u00b7/);
    if (m) return Number(m[1]);
    m = String(p.id || '').match(/-(\d+)$/);
    return m ? Number(m[1]) : 0;
  }
  function chapterSort(a, b) {
    // A collection can hold two distinct physical cards (for example the
    // 7-part and 20-part Red Fern editions). Keep each card's chapters
    // together and in track order rather than interleaving their part numbers.
    const ac = String(a.cardId || ''), bc = String(b.cardId || '');
    if (ac !== bc) return ac.localeCompare(bc);
    const an = chapterNumber(a), bn = chapterNumber(b);
    if (an && bn && an !== bn) return an - bn;
    const ax = String(a.id), bx = String(b.id);
    let am = ax.match(/ch-(\d+)-(\d+)$/), bm = bx.match(/ch-(\d+)-(\d+)$/);
    if (am || bm) return Number((am || [])[2] || 0) - Number((bm || [])[2] || 0);
    am = ax.match(/-(\d+)$/); bm = bx.match(/-(\d+)$/);
    if (am && bm) return Number(am[1]) - Number(bm[1]);
    if (am) return -1; if (bm) return 1;
    return String(a.title || '').localeCompare(String(b.title || ''));
  }
  function chaptersForBook(collection) {
    return Q.projects.filter((p) => (p.collection || 'Other') === collection).slice().sort(chapterSort);
  }
  function shortChapter(p, bookTitle) {
    let t = String(p.title || '');
    const b = String(bookTitle || '').trim();
    if (b && t.toLowerCase().startsWith(b.toLowerCase())) {
      t = t.slice(b.length).replace(/^\s*(?:[-—:·]|versus|vs\.?)?\s*/i, '');
    }
    return t || p.title || '';
  }
  function displayTitle(p, bookTitle) {
    let t = shortChapter(p, bookTitle);
    // Generated chapter projects carry a date/code prefix for provenance.
    // Keep that identifier as a tooltip, not as the human-facing chapter name.
    t = t.replace(/^[A-Z0-9]+(?:-[A-Z0-9]+)*-\d{8}\s*\u00b7\s*\d+\s*\u00b7\s*/i, '');
    const part = t.match(/\(part\s+(\d+)\)\s*$/i);
    if (part) t = 'Part ' + part[1];
    return t || shortChapter(p, bookTitle);
  }
  function chapterState(p) {
    if (p.liveApplied) return { key: 'live', label: 'On Yoto card' };
    if (hasLiveReuse(p)) return { key: 'live', label: 'On Yoto card \u00b7 reused icon' };
    if (p.acceptedCurrent || (p.winnerCandidateId && p.acceptedWinnerCandidateId === p.winnerCandidateId)) {
      return (p.libraryVerified && p.cardId) ? { key: 'ready', label: 'Ready to publish' } : { key: 'waiting', label: 'Card not live yet' };
    }
    if (p.winnerCandidateId) return { key: 'chosen', label: 'Choice not saved yet' };
    return { key: 'todo', label: 'No icon chosen yet' };
  }
  function publishCounts() {
    return Object.assign({ total: Q.projects.length, onCards: 0, readyToPublish: 0, needsLiveCard: 0, liveReused: 0, chosenNotAccepted: 0, needsIcon: 0 }, (Q.publish || {}).counts || {});
  }
  function hasLiveReuse(p) { return !!(p.liveReuse && p.liveReuse.sourceProjectId); }
  function booksLive() {
    return (Q.books || []).map((b) => {
      const rows = Q.projects.filter((p) => (p.collection || 'Other') === b.collection);
      const chosen = rows.filter((p) => p.winnerCandidateId).length;
      const accepted = rows.filter((p) => p.winnerCandidateId && p.acceptedWinnerCandidateId === p.winnerCandidateId).length;
      const liveCount = rows.filter((p) => p.liveApplied || hasLiveReuse(p)).length;
      const readyCount = rows.filter((p) => p.acceptedCurrent && p.libraryVerified && !p.liveApplied).length;
      const waitingCount = rows.filter((p) => p.acceptedCurrent && !p.libraryVerified && !p.liveApplied).length;
      return Object.assign({}, b, { chapterCount: rows.length, chosenCount: chosen, acceptedCount: accepted, liveCount: liveCount, readyCount: readyCount, waitingCount: waitingCount });
    });
  }
  function bookInfo(collection) {
    return booksLive().find((b) => b.collection === collection) || { title: collection || 'Book', collection: collection || '', author: '', chapterCount: 0, chosenCount: 0, coverUrl: '' };
  }
  function normTitle(v) { return String(v || '').toLowerCase().normalize('NFKD').replace(/[^a-z0-9]/g, ''); }
  function bookForCard(card) {
    const books = booksLive(), id = card.cardId || '', nt = normTitle(card.title);
    for (const b of books) if ((b.cardIds || []).includes(id)) return b;
    for (const b of books) {
      const bt = normTitle(b.title);
      if (bt && bt === nt) return b;
      if (b.title.startsWith('Dr. Seuss') && nt.startsWith('drseuss')) return b;
      if (b.title.includes('Cat Ninja: Wanted') && nt.includes('catninja') && nt.includes('wanted')) return b;
    }
    return null;
  }
  function jobIsActive(j) { return !!(j && ['queued', 'loading_model', 'running', 'finishing'].includes(j.status)); }
  function effectiveStep(p) {
    const job = activeJob(p); if (job) return 'sources';
    const s = stepOf(p);
    if (!p.winner && s === 'final') return 'icons';
    return s;
  }
  function roundNumbers(p) { return Array.from(new Set((p.raws || []).map((r) => Number(r.round) || 1))).sort((a, b) => b - a); }
  function roundRaws(p, rnd) {
    const out = {};
    (p.raws || []).filter((r) => (Number(r.round) || 1) === Number(rnd)).forEach((r) => {
      const old = out[r.slot];
      if (!old || (Number(r.version) || 1) > (Number(old.version) || 1)) out[r.slot] = r;
    });
    return out;
  }
  function renderNoticeOnly() { renderNotice(); }

  /* ------------------------------------------------------------------ */
  /* sidebar                                                            */
  /* ------------------------------------------------------------------ */

  function renderSide() {
    if (!alive()) return;
    const el = $('#qlabSide', Q.root); if (!el) return;
    const eng = engineChipInfo();
    const books = booksLive();
    el.innerHTML = '<div class="qlab-brand"><b>Icon Lab</b><span class="qlab-engine ' + eng.cls + '" title="' + esc(eng.title) + '"><i></i>' + esc(eng.txt) + '</span></div>' +
      '<input class="qlab-search" id="qlabSearch" type="search" placeholder="Find a book…" value="' + esc(Q.query) + '" autocomplete="off" spellcheck="false" aria-label="Find a book">' +
      '<div class="qlab-count">' + books.length + ' book' + (books.length === 1 ? '' : 's') + '</div>' +
      '<div class="qlab-list" id="qlabList"></div>' +
      '<div class="qlab-sidequeue" id="qlabSideQueue"></div>';
    renderSideList();
    renderSideQueue();
  }
  function renderSideList() {
    const el = $('#qlabList', Q.root); if (!el) return;
    const q = Q.query.trim().toLowerCase();
    const books = booksLive().filter((b) => {
      if (!q) return true;
      const chapters = chaptersForBook(b.collection).map((p) => p.title).join(' ');
      return [b.title, b.author, b.collection, chapters].join(' ').toLowerCase().includes(q);
    });
    if (!books.length) { el.innerHTML = '<div class="qlab-sidenone">No match</div>'; return; }
    el.innerHTML = books.map((b) => {
      const active = b.collection === Q.book;
      const cover = b.coverUrl ? '<img src="' + esc(b.coverUrl) + '" alt="">' : '<span class="qlab-booknoimg">' + esc((b.title || '?').slice(0, 1)) + '</span>';
      const allLive = b.chapterCount > 0 && b.liveCount === b.chapterCount;
      const status = allLive ? 'All on Yoto' : (b.waitingCount ? b.waitingCount + ' ready · card not live' : (b.readyCount ? b.readyCount + ' ready to publish' : b.liveCount + ' of ' + b.chapterCount + ' on Yoto'));
      return '<button type="button" class="qlab-bookitem' + (active ? ' on' : '') + '" data-q="select-book" data-collection="' + esc(b.collection) + '" title="' + esc(b.title) + '"><span class="qlab-bookthumb">' + cover + '</span><span class="qlab-booktext"><b>' + esc(b.title) + '</b><small class="' + (allLive ? 'good' : (b.waitingCount ? 'waiting' : '')) + '">' + esc(status) + '</small><span class="qlab-bookprog"><i style="width:' + Math.round((b.liveCount / Math.max(1, b.chapterCount)) * 100) + '%"></i></span></span></button>';
    }).join('');
  }
  function renderSideQueue() {
    const el = $('#qlabSideQueue', Q.root); if (!el) return;
    el.innerHTML = '<button type="button" class="qlab-pickbook" data-q="open-library"><span>＋</span> Add books from Yoto library</button>' +
      '<div class="qlab-sidefoot">Adding a book only imports it. No icon jobs start automatically.</div>';
  }

  /* ------------------------------------------------------------------ */
  /* header + jobs                                                      */
  /* ------------------------------------------------------------------ */

  function toolsHtml() {
    const wc = winnerCounts();
    const note = Q.project ? '<button type="button" class="qlab-winnersbtn qlab-notebtn" data-q="open-project-note" title="Notes saved for this chapter — no milestone needed">Notes</button>' : '';
    const ready = publishCounts().readyToPublish || 0;
    return '<div class="qlab-headtools">' + note +
      (ready ? '<button type="button" class="qlab-primary qlab-publishbtn" data-q="open-publish">Publish ready icons (' + ready + ')…</button>' : '') +
      '<button type="button" class="qlab-winnersbtn" data-q="open-winners" title="Saved icon choices"><span>Saved choices</span><b>' + wc.accepted + '</b></button>' +
      (wc.pending.length ? '<button type="button" class="qlab-acceptbtn" data-q="accept-winners">Save choices (' + wc.pending.length + ')</button>' : '') + '</div>';
  }

  function queueBarHtml() {
    const q = queueState(), t = q.totals || {}, active = (q.activeJobs || [])[0];
    const parts = [];
    if (t.selectedBooks) {
      parts.push(t.cached + ' of ' + t.chapterCount + ' ready');
      if (t.waiting) parts.push(t.waiting + ' to load');
      if (t.running) parts.push(t.running + ' running');
      if (t.queued) parts.push(t.queued + ' queued');
      if (t.paused) parts.push(t.paused + ' paused');
    } else parts.push('tick books in the sidebar, then load them together');
    let now = '';
    if (active) now = ' · ' + (active.progress && active.progress.label ? active.progress.label : (active.title || 'Working')) + (active.title && active.progress && active.progress.label ? ' — ' + active.title : '');
    else if (q.queueActiveCount > 0) now = ' · preparing the next chapter';
    return '<div class="qlab-queuebar" aria-live="polite"><div class="qlab-queueinfo"><b>Book queue</b><span>' + esc(parts.join(' · ')) + esc(now) + '</span></div><div class="qlab-queueactions">' +
      '<button type="button" class="qlab-primary" data-q="queue-start"' + ((!t.selectedBooks || Q.queueBusy) ? ' disabled' : '') + '>' + (Q.queueBusy ? 'Preparing…' : (t.paused && !t.running && !t.queued ? 'Resume selected' : 'Load selected' + (t.selectedBooks ? ' (' + t.selectedBooks + ')' : ''))) + '</button>' +
      (q.queueActiveCount > 0 ? '<button type="button" class="qlab-back danger" data-q="queue-pause">Pause queue</button>' : '') +
      '</div></div>';
  }

  function importBatchBannerHtml() {
    const b = Q.importBatch; if (!b) return '';
    // Successful imports are already reflected in the book list. Keep the
    // banner for live progress and real failures only; never leave an old
    // "queued N jobs" receipt sitting at the top of the studio.
    if (b.status !== 'running' && b.status !== 'error' && b.status !== 'interrupted') return '';
    const running = b.status === 'running';
    const total = Number(b.total || 0), processed = Number(b.processed || 0);
    const added = Number(b.added || 0), failed = Number(b.failed || 0);
    let title, detail, cls, pct;
    if (running) {
      cls = 'running';
      title = 'Adding books from Yoto library';
      if (b.phase === 'queueing') {
        pct = 100;
        detail = processed + ' of ' + total + ' titles checked · ' + added + ' book' + (added === 1 ? '' : 's') + ' added. Preparing saved-book research and the processing queue…';
      } else {
        pct = Math.round((processed / Math.max(1, total)) * 100);
        detail = processed + ' of ' + total + ' titles processed' + (b.currentTitle ? ' · ' + b.currentTitle : '') + (failed ? ' · ' + failed + ' need attention' : '');
      }
    } else if (b.status === 'interrupted') {
      cls = 'err'; pct = 100;
      title = 'Book import paused when the app closed';
      detail = added + ' book' + (added === 1 ? ' was' : 's were') + ' added; ' + Math.max(0, total - processed) + ' title' + (Math.max(0, total - processed) === 1 ? ' was' : 's were') + ' not checked. Select them again to finish.';
    } else if (b.status === 'error') {
      cls = 'err'; pct = 100;
      title = 'Book import stopped'; detail = b.error || 'Something went wrong while adding the selected books.';
    } else {
      cls = (failed || b.queueError) ? 'warn' : 'good'; pct = 100;
      title = 'Books added to Icon Lab';
      detail = 'Added ' + added + ' book' + (added === 1 ? '' : 's')
        + (Number(b.already || 0) ? ' · ' + b.already + ' already in the lab' : '')
        + (failed ? ' · ' + failed + ' failed' : '')
        + (b.queueQueued ? ' · queued ' + b.queueQueued + ' chapter source job' + (b.queueQueued === 1 ? '' : 's') + ' (research → four source images; choose a favourite later)' : '')
        + (b.queueAlreadyFull ? ' · ' + b.queueAlreadyFull + ' already cached' : '')
        + (b.queueError ? ' · queue needs attention: ' + b.queueError : '')
        + (b.lastError && !b.queueError ? ' · ' + b.lastError : '');
    }
    return '<div class="qlab-importbar ' + cls + '" aria-live="polite"><div class="qlab-importinfo"><b>' + esc(title) + '</b><span>' + esc(detail) + '</span>' +
      (running ? '<div class="qlab-importprog"><i style="width:' + pct + '%"></i></div>' : '') +
      '</div>' + (running ? '' : '<button type="button" data-q="dismiss-import" aria-label="Dismiss import status">×</button>') + '</div>';
  }

  function booksLandingHtml() {
    const books = booksLive();
    const last = Q.projects.find((p) => p.id === savedLast());
    const counts = publishCounts();
    const onCards = counts.onCards + counts.liveReused;
    const cards = books.map((b) => {
      const pct = Math.round((b.liveCount / Math.max(1, b.chapterCount)) * 100);
      const allLive = b.chapterCount > 0 && b.liveCount === b.chapterCount;
      const waiting = b.waitingCount > 0;
      const status = allLive ? (b.chapterCount + ' of ' + b.chapterCount + ' on Yoto cards')
        : (waiting ? (b.waitingCount + ' icon' + (b.waitingCount === 1 ? '' : 's') + ' saved · card not live yet')
          : (b.readyCount ? (b.readyCount + ' ready to publish') : (b.liveCount + ' of ' + b.chapterCount + ' on Yoto cards')));
      return '<button type="button" class="qlab-bookcard ' + (allLive ? 'is-live' : (waiting ? 'is-waiting' : (b.readyCount ? 'is-ready' : ''))) + '" data-q="select-book" data-collection="' + esc(b.collection) + '" data-state="' + (allLive ? 'live' : (waiting ? 'waiting' : (b.readyCount ? 'ready' : 'draft'))) + '"><div class="qlab-bookcover">' + (b.coverUrl ? '<img class="' + (b.coverIsIcon ? 'pixel' : '') + '" src="' + esc(b.coverUrl) + '" alt="">' : '<span>' + esc((b.title || '?').slice(0, 1)) + '</span>') + '<em>' + b.liveCount + ' / ' + b.chapterCount + ' on Yoto</em></div><div class="qlab-bookcardbody"><b>' + esc(b.title) + '</b><small>' + esc(b.author || 'Yoto book') + '</small><div class="qlab-bookprog"><i style="width:' + pct + '%"></i></div><span class="qlab-bookstatus">' + esc(status) + '</span></div></button>';
    }).join('');
    const readyGroups = (Q.publish || {}).readyGroups || [];
    const needsGroups = (Q.publish || {}).needsLiveCardGroups || [];
    let calls = '';
    if (counts.readyToPublish) {
      calls += '<div class="qlab-readycall"><span><b>' + counts.readyToPublish + ' accepted icon' + (counts.readyToPublish === 1 ? ' is' : 's are') + ' ready to publish.</b> Only linked Yoto cards will change, with a backup first.</span><button type="button" class="qlab-primary" data-q="open-publish">Review &amp; publish…</button></div>';
    }
    if (needsGroups.length) calls += '<div class="qlab-tasklist">' + needsGroups.map((g) => '<button type="button" class="qlab-task" data-q="select-book" data-collection="' + esc(g.collection) + '"><span class="qlab-taskicon">!</span><span><b>' + esc(g.collection) + ' · ' + g.count + ' icon' + (g.count === 1 ? '' : 's') + ' waiting</b><em>Saved on the local draft card. No live Yoto card exists for these icons yet, so nothing was sent.</em></span><i>View chapters →</i></button>').join('') + '</div>';
    return '<div class="qlab-head"><div class="qlab-heading"><div class="qlab-col">Icon Lab · Overview</div><h1>Your icons, at a glance</h1></div>' + toolsHtml() + '</div><div id="qlabNotice"></div>' +
      '<div class="qlab-booksview">' + importBatchBannerHtml() +
      '<div class="qlab-overview" aria-label="Publication summary">' +
        '<div class="qlab-stat good"><span>On Yoto cards</span><b>' + onCards + '</b><em>' + counts.onCards + ' saved choices + ' + counts.liveReused + ' reused placements</em></div>' +
        '<div class="qlab-stat ' + (counts.readyToPublish ? 'ready' : 'quiet') + '"><span>Ready to publish</span><b>' + counts.readyToPublish + '</b><em>accepted and linked to a live card</em></div>' +
        '<div class="qlab-stat ' + (counts.needsLiveCard ? 'warn' : 'quiet') + '"><span>Card not live yet</span><b>' + counts.needsLiveCard + '</b><em>saved icons waiting for a real card</em></div>' +
        '<div class="qlab-engnote' + ((Q.engine || {}).state === 'running' || (Q.engine || {}).state === 'warming' || (Q.engine || {}).state === 'loading_model' ? ' busy' : '') + '"><i></i><span>' + ((Q.engine || {}).state === 'running' ? 'An icon job is running because you confirmed it.' : 'No generation is running. Nothing starts from browsing or adding a card.') + '</span></div>' +
      '</div>' + calls +
      '<div class="qlab-booksintro"><span>Choose a book to inspect its chapters, review choices, or edit an icon.</span>' + (last ? '<button type="button" class="qlab-back" data-q="continue-last" data-id="' + esc(last.id) + '">Continue · ' + esc(displayTitle(last, last.collection)) + ' →</button>' : '') + '</div>' +
      (books.length ? '<div class="qlab-bookgrid">' + cards + '</div>' : '<div class="qlab-empty-state"><p>No books in Icon Lab yet.</p></div>') +
      '<button type="button" class="qlab-addbook" data-q="open-library"><span>＋</span><b>Add books from Yoto library</b><small>Imports locally only. It never starts image generation.</small></button></div>';
  }

  function bookOverviewHtml() {
    const b = bookInfo(Q.book), rows = chaptersForBook(Q.book);
    const first = rows.find((p) => !(p.liveApplied || hasLiveReuse(p))) || rows[0];
    const pct = Math.round((b.liveCount / Math.max(1, rows.length)) * 100);
    const groups = new Map();
    rows.forEach((p) => { const k = p.cardId || ''; if (!groups.has(k)) groups.set(k, []); groups.get(k).push(p); });
    const multiple = groups.size > 1;
    const groupsHtml = Array.from(groups.entries()).map(([cid, list]) => {
      const cards = list.map((p) => {
        const st = chapterState(p);
        return '<button type="button" class="qlab-chaptercard st-' + st.key + '" data-q="select-project" data-id="' + esc(p.id) + '" data-state="' + st.key + '"><div class="qlab-chapterart">' + (p.coverUrl ? '<img class="' + (p.coverIsIcon ? 'pixel' : '') + '" src="' + esc(p.coverUrl) + '" alt="" loading="lazy">' : '<span>' + esc((displayTitle(p, b.title) || '?').slice(0, 1)) + '</span>') + '<em class="qlab-cardstate st-' + st.key + '">' + esc(st.label) + '</em></div><div class="qlab-chaptertitle"><b title="' + esc(p.title) + '">' + esc(displayTitle(p, b.title)) + '</b><small class="qlab-cstate st-' + st.key + '">' + esc(st.label) + '</small></div></button>';
      }).join('');
      const head = multiple ? '<div class="qlab-cardgrouphead"><b>Card ' + esc(cid || list[0].id) + '</b><span>' + list.length + ' chapters</span></div>' : '';
      return '<section class="qlab-cardgroup">' + head + '<div class="qlab-chaptergrid">' + cards + '</div></section>';
    }).join('');
    const bannerBits = [esc(b.author || 'Yoto book'), rows.length + ' chapters'];
    if (b.readyCount) bannerBits.push(b.readyCount + ' ready to publish');
    if (b.waitingCount) bannerBits.push(b.waitingCount + ' saved · no live card yet');
    if (multiple) bannerBits.push(groups.size + ' actual cards');
    return '<div class="qlab-head"><button type="button" class="qlab-back" data-q="books">← Books</button><div class="qlab-heading"><div class="qlab-col">' + esc(b.author || 'Yoto book') + '</div><h1 title="' + esc(b.title) + '">' + esc(b.title) + '</h1></div>' + toolsHtml() + '</div><div id="qlabNotice"></div>' +
      '<div class="qlab-bookoverview"><div class="qlab-bookbanner"><div class="qlab-bookbannerart">' + (b.coverUrl ? '<img src="' + esc(b.coverUrl) + '" alt="">' : '') + '</div><div class="qlab-bookbannertext"><b>' + b.liveCount + ' of ' + rows.length + ' icons on Yoto cards</b><span>' + bannerBits.join(' · ') + '</span><div class="qlab-bookprog big"><i style="width:' + pct + '%"></i></div></div>' + (first ? '<button type="button" class="qlab-primary" data-q="select-project" data-id="' + esc(first.id) + '">' + (b.liveCount === rows.length ? 'Review ' : 'Continue · ') + esc(displayTitle(first, b.title)) + ' →</button>' : '') + '</div>' + groupsHtml + '</div>';
  }

  function renderMain() {
    if (!alive()) return;
    const root = $('#qlabMain', Q.root); if (!root) return;
    if (Q.screen === 'books') { root.innerHTML = booksLandingHtml(); renderNotice(); return; }
    if (Q.screen === 'chapters') { root.innerHTML = bookOverviewHtml(); renderNotice(); return; }
    if (Q.loading || !Q.project) {
      root.innerHTML = '<div class="qlab-loading"><span class="qlab-spin"></span>Loading…</div>';
      return;
    }
    const p = Q.project, step = effectiveStep(p), rows = chaptersForBook(p.collection || 'Other');
    const idx = rows.findIndex((x) => x.id === p.id);
    const book = bookInfo(p.collection || 'Other');
    const tabs = [['sources', 'Sources'], ['icons', 'Icons'], ['final', 'Final']];
    root.innerHTML = '<div class="qlab-head">' +
      '<div class="qlab-nav"><button type="button" data-q="prev" title="Previous chapter (↑)" aria-label="Previous chapter">↑</button><span>' + (idx + 1) + ' / ' + rows.length + '</span><button type="button" data-q="next" title="Next chapter (↓)" aria-label="Next chapter">↓</button></div>' +
      '<div class="qlab-heading"><div class="qlab-col">' + esc(book.title || p.collection || '') + '</div><h1 title="' + esc(p.title) + '">' + esc(displayTitle(p, book.title || p.collection || '')) + '</h1></div>' +
      toolsHtml() + '</div>' +
      '<div class="qlab-steps" role="tablist" aria-label="Icon workflow">' + tabs.map((t, i) => '<button type="button" role="tab" aria-selected="' + (step === t[0]) + '" class="qlab-step' + (step === t[0] ? ' on' : '') + '" data-q="step" data-step="' + t[0] + '"><i>' + (i + 1) + '</i>' + t[1] + '</button>').join('') + '</div>' +
      '<div id="qlabNotice"></div>' + jobStrip(p) +
      '<div class="qlab-body" id="qlabBody">' + (step === 'sources' ? sourcesHtml(p) : step === 'icons' ? iconsHtml(p) : finalHtml(p)) + '</div>' +
      '';
    renderNotice();
  }

  function jobStrip(p) {
    const active = activeJob(p) || (jobIsActive(p.latestJob) ? p.latestJob : null);
    if (active) {
      const pr = active.progress || {}; const refine = active.kind === 'refine';
      const label = refine ? 'Reworking source' : ('Making sources ' + (pr.completed || 0) + '/' + (pr.total || 4));
      return '<div class="qlab-job"><span class="qlab-spin"></span><b>' + esc(label) + '</b><span class="qlab-jobmsg">' + esc(pr.label || active.statusLabel || '') + '</span><button type="button" class="qlab-mini danger" data-q="cancel-job" data-id="' + esc(active.id) + '">Cancel</button></div>';
    }
    const j = p.latestJob;
    if (j && j.resumable && ['canceled', 'interrupted', 'error'].includes(j.status)) {
      return '<div class="qlab-job err"><b>' + (j.status === 'error' ? 'Generation failed' : 'Paused') + '</b><span class="qlab-jobmsg" title="' + esc(j.error || '') + '">' + esc((j.error || 'Job stopped before finishing').slice(0, 170)) + '</span><button type="button" class="qlab-mini" data-q="resume-job" data-id="' + esc(j.id) + '">Resume</button></div>';
    }
    return '';
  }

  /* ------------------------------------------------------------------ */
  /* stage 1 — source images                                            */
  /* ------------------------------------------------------------------ */

  function shortRefName(r) {
    const kind = String(r.kind || '');
    if (kind === 'saved page') return 'Story page';
    if (kind === 'Yoto library book cover') return 'Book cover';
    if (kind === 'saved reference art') return 'Official / web art';
    const name = String(r.filename || 'Reference').replace(/\.[a-z0-9]+$/i, '');
    return name.length > 18 ? name.slice(0, 16) + '…' : name;
  }
  function storyContextHtml(p) {
    const c = p.storyContext || {};
    if (!c.preparedAt) return '';
    if (!c.available || (!c.matchedJob && !c.hasSavedPage)) {
      return '<div class="qlab-context none"><span class="qlab-ctxbadge off">Title only</span><b>No saved transcript, story page or research matched this chapter.</b><em>Add a reference below to ground the picture.</em></div>';
    }
    const facts = [];
    if (c.hasTranscript) facts.push('audio transcript');
    if (c.hasSavedPage) facts.push('saved story page');
    const artCount = (p.references || []).filter((r) => r.origin === 'saved-research').length;
    if (artCount) facts.push(artCount + ' saved art ref' + (artCount === 1 ? '' : 's'));
    const text = c.mainIdea || c.summary || c.sourceKind || 'Saved research matched.';
    const tip = [c.summary || '', c.evidence ? 'Evidence: ' + c.evidence : ''].filter(Boolean).join('\n');
    return '<div class="qlab-context" title="' + esc(tip) + '"><span class="qlab-ctxbadge' + (c.groundedBrief ? '' : ' off') + '">' + (c.groundedBrief ? 'Story-grounded' : 'Research matched') + '</span><b>' + esc(text) + '</b><em>' + esc(facts.join(' · ') || c.sourceKind || 'saved research') + '</em></div>';
  }
  function refsHtml(p) {
    const refs = p.references || [];
    const active = refs.filter((r) => r.active !== false).length;
    const cards = refs.map((r) => {
      const paused = r.active === false;
      const title = [r.filename, r.kind, r.note, r.autoPausedReason].filter(Boolean).join('\n');
      return '<div class="qlab-ref' + (paused ? ' paused' : '') + '" title="' + esc(title) + '">' +
        '<button type="button" class="qlab-refthumb" data-q="open-ref-crop" data-id="' + esc(r.id) + '" title="Crop, zoom, move or turn this reference into a source / pixel icon"><img src="' + esc(r.url) + '" alt="" loading="lazy">' + (paused ? '<span>paused</span>' : '') + '</button>' +
        '<div class="qlab-refinfo"><b>' + esc(shortRefName(r)) + '</b><label class="qlab-refuse"><input type="checkbox" data-ref-active="' + esc(r.id) + '"' + (paused ? '' : ' checked') + '><span>' + (paused ? 'Use' : 'In use') + '</span></label></div></div>';
    }).join('');
    const maxRefs = Number(Q.maxRefs) || 16;
    const over = active > maxRefs;
    return '<div class="qlab-reftray' + (over ? ' over' : '') + '">' +
      '<div class="qlab-refhead"><b>References</b><span class="qlab-refhint">Drop an image, paste (Ctrl+V), or <button type="button" data-q="choose-ref-files">browse</button> · <button type="button" data-q="add-ref-url">image URL</button></span><em class="' + (over ? 'warn' : '') + '">' + active + ' active' + (over ? ' · ' + maxRefs + ' max used' : '') + '</em></div>' +
      '<div class="qlab-refstrip">' + (cards || '<span class="qlab-refnone">No reference images yet — add one above, then make a source or pixel icon from it.</span>') + '</div></div>';
  }

  function sourcesHtml(p) {
    const quick = p.quick || {}, rounds = roundNumbers(p), rnd = Number(quick.round) || (rounds[0] || 0);
    const bySlot = roundRaws(p, rnd), job = activeJob(p), busyStarting = job && job.kind === 'starters';
    const count = Object.keys(bySlot).length;
    let top = '<div class="qlab-bar"><div class="qlab-barpair">';
    if (rounds.length > 1) {
      top += '<label class="qlab-sets"><span>Set</span><select data-q="round">' + rounds.map((r) => {
        const oldStyle = (p.raws || []).some((x) => Number(x.round) === Number(r) && x.generation && x.generation.pipeline === 'old-fashioned');
        return '<option value="' + r + '"' + (r === rnd ? ' selected' : '') + '>Set ' + r + (oldStyle ? ' · Old-fashioned' : '') + ' · ' + Object.keys(roundRaws(p, r)).length + ' images</option>';
      }).join('') + '</select></label>';
    }
    top += '</div><div class="qlab-bartools">';
    if (!busyStarting) top += '<button type="button" class="qlab-mini qlab-generate" data-q="new-sources" title="Starts a local image-generation job after you confirm">＋ Generate new sources…</button>';
    top += '</div></div>';
    const cards = SLOTS.map((slot) => {
      const r = bySlot[slot];
      if (!r) return '<div class="qlab-source qlab-empty"><div class="qlab-emptyletter">' + slot + '</div><span>' + (busyStarting ? 'Waiting…' : 'Empty') + '</span></div>';
      const sel = quick.sourceWinnerId === r.id;
      const hasNote = !!(r.feedback || '').trim();
      return '<article class="qlab-source' + (sel ? ' selected' : '') + '" data-source="' + esc(r.id) + '">' +
        '<button type="button" class="qlab-art" data-q="select-source" data-id="' + esc(r.id) + '" aria-pressed="' + sel + '" title="Choose source ' + slot + '">' +
        '<img src="' + esc(r.url) + '" alt="Source ' + slot + '">' +
        '<span class="qlab-letter">' + slot + '</span>' + (sel ? '<span class="qlab-chosen">✓ chosen</span>' : '') + '</button>' +
        '<div class="qlab-cardfoot"><span class="qlab-ver">' + slot + ' · v' + esc(r.version || 1) + (r.origin === 'archive-round2' ? ' <em>archived</em>' : '') + '</span><span class="qlab-cardbtns">' +
        '<button type="button" class="qlab-mini' + (hasNote ? ' hasnote' : '') + '" data-q="open-note" data-id="' + esc(r.id) + '" title="' + (hasNote ? 'Edit saved notes' : 'Add a note') + '">Notes' + (hasNote ? ' •' : '') + '</button>' +
        '<button type="button" class="qlab-mini danger" data-q="reject-raw" data-id="' + esc(r.id) + '" title="Reject and let the model try again">Reject</button>' +
        '<button type="button" class="qlab-mini" data-q="open-rework-source" data-id="' + esc(r.id) + '">Rework with notes</button></span></div></article>';
    }).join('');
    const chosen = (p.raws || []).find((r) => r.id === quick.sourceWinnerId);
    const go = '<div class="qlab-actionbar"><span class="qlab-pickmsg">' + (chosen ? 'Source ' + esc(chosen.slot) + ' chosen' : (count ? 'Click a source to choose it' : 'No source art yet')) + '</span><button type="button" class="qlab-primary" data-q="make-icons"' + ((!chosen || job) ? ' disabled' : '') + '>Make icon options →</button></div>';
    return top + storyContextHtml(p) + refsHtml(p) + '<input type="file" id="qlabRefFile" accept="image/*" multiple hidden>' + '<div class="qlab-grid">' + cards + '</div>' + go;
  }

  /* ------------------------------------------------------------------ */
  /* stage 2 — four icon options                                        */
  /* ------------------------------------------------------------------ */

  function shortNotice(c) {
    const q = (c.qcNotices || [])[0];
    if (q) { const k = q.kind || ''; if (k === 'curator-regression') return '⚠ eyes lost — not signed off'; return '⚠ ' + String(q.title || q.text || '').slice(0, 46); }
    if ((c.warnings || []).length) return '⚠ darkens details — check it';
    return '';
  }
  function iconsHtml(p) {
    const quick = p.quick || {}, raw = (p.raws || []).find((r) => r.id === quick.sourceWinnerId);
    if (!raw) return '<div class="qlab-empty-state"><button type="button" class="qlab-back" data-q="step" data-step="sources">← Choose a source</button></div>';
    const palette = quick.palette === 'vivid' ? 'vivid' : 'classic';
    const opts = STAGES.map(([stage, label]) => ({ stage, label, c: (p.candidates || []).find((c) => c.kind === 'ladder' && !c.cropBox && c.rawId === raw.id && c.palette === palette && Number(c.stage) === stage) }));
    if (!opts.some((o) => o.c)) return '<div class="qlab-empty-state"><p>No icons for this source yet.</p><button type="button" class="qlab-primary" data-q="make-icons">Make icon options →</button></div>';
    const top = '<div class="qlab-bar"><button type="button" class="qlab-back" data-q="step" data-step="sources">← Source ' + esc(raw.slot) + '</button><div class="qlab-paltoggle" role="group" aria-label="Palette"><button type="button" data-q="palette" data-val="classic" class="' + (palette === 'classic' ? 'on' : '') + '">Classic</button><button type="button" data-q="palette" data-val="vivid" class="' + (palette === 'vivid' ? 'on' : '') + '">Vivid</button></div></div>';
    const cards = opts.map((o) => {
      if (!o.c) return '<div class="qlab-icard qlab-empty"><span>' + esc(o.label) + '</span></div>';
      const c = o.c, warning = shortNotice(c);
      const tip = (c.qcNotices || []).map((n) => n.text).concat(c.warnings || []).join(' ');
      return '<article class="qlab-icard' + (o.stage === 3 ? ' startpick' : '') + (c.rejectedAt ? ' wasrejected' : '') + '" data-candidate="' + esc(c.id) + '">' +
        '<button type="button" class="qlab-iconmain" data-q="pick-icon" data-id="' + esc(c.id) + '" title="Choose ' + esc(o.label) + ' as the icon">' +
        '<div class="qlab-pixstage"><img class="qlab-pix" src="' + esc(c.url) + '" alt="' + esc(o.label) + ' icon" width="16" height="16">' + (c.rejectedAt ? '<span class="qlab-rejectedtag">REJECTED · retrying</span>' : (o.stage === 3 ? '<span class="qlab-starttag">START HERE</span>' : '')) + '</div>' +
        '<div class="qlab-icontitle">' + esc(o.label) + '</div>' +
        (warning ? '<div class="qlab-warnline" title="' + esc(tip) + '">' + esc(warning) + '</div>' : '') +
        '<div class="qlab-actual"><span class="warm"><img src="' + esc(c.url) + '" width="16" height="16" alt=""></span><span class="light"><img src="' + esc(c.url) + '" width="16" height="16" alt=""></span><span class="dark"><img src="' + esc(c.url) + '" width="16" height="16" alt=""></span><em>1×</em></div>' +
        '</button><div class="qlab-icardactions"><button type="button" class="qlab-mini danger" data-q="reject-icon" data-id="' + esc(c.id) + '">Reject</button><button type="button" class="qlab-mini qlab-rework" data-q="open-rework-icon" data-id="' + esc(c.id) + '">Rework with notes</button></div></article>';
    }).join('');
    return top + '<div class="qlab-igrid">' + cards + '</div><div class="qlab-actionbar"><span class="qlab-pickmsg">Click an icon to send it to Final</span></div>';
  }

  /* ------------------------------------------------------------------ */
  /* stage 3 — final card                                               */
  /* ------------------------------------------------------------------ */

  function originalUrl(p) { const o = p.original || {}; return o.url || ''; }
  function finalHtml(p) {
    const winner = p.winner || {}, c = (p.candidates || []).find((x) => x.id === winner.candidateId);
    const kept = p.finalDecision && ['keep_original', 'blocked'].includes(p.finalDecision.kind);
    const applies = p.applies || [], last = applies.length ? applies[applies.length - 1] : null;
    const applied = !!(last && last.status === 'applied' && !last.rolledBackAt);
    if (!c) {
      return '<div class="qlab-empty-state"><p>' + (kept ? 'Original kept.' : 'No final icon chosen yet.') + '</p>' + (kept ? '<button type="button" class="qlab-back" data-q="reopen">Reopen</button>' : '<button type="button" class="qlab-back" data-q="step" data-step="icons">← Pick an icon</button>') + '</div>';
    }
    const lib = p.library || {}, old = originalUrl(p), title = displayTitle(p, p.collection || ''), shortStage = c.stageLabel === 'Crisp+ / ink emphasis' ? 'Crisp+' : (c.stageLabel || 'Final');
    const newCard = '<div class="qlab-ywrap"><div class="qlab-ycard new"><div class="qlab-yart"><div class="qlab-yscreen"><img src="' + esc(c.url) + '" width="16" height="16" alt="New 16 by 16 icon at actual size"></div><div class="qlab-ytext"><b>' + esc(title) + '</b><span>NEW ICON · 1×</span></div></div><div class="qlab-yfoot"><span>' + esc(lib.cardTitle || p.collection || 'YOTO') + '</span><i>Y</i></div></div><em>New card</em></div>';
    const oldCard = '<div class="qlab-ywrap"><div class="qlab-ycard old">' + (old ? '<div class="qlab-yart"><div class="qlab-yscreen"><img src="' + esc(old) + '" width="16" height="16" alt="Original 16 by 16 icon at actual size"></div><div class="qlab-ytext"><b>' + esc(title) + '</b><span>ORIGINAL · 1×</span></div></div>' : '<div class="qlab-noold">No original snapshot</div>') + '<div class="qlab-yfoot"><span>' + esc(lib.cardTitle || p.collection || 'YOTO') + '</span><i>Y</i></div></div><em>Original</em></div>';
    const notes = (c.qcNotices || []).map((n) => n.kind === 'curator-regression' ? 'Eyes check: this crisp option lost the boy’s eyes.' : (n.text || '')).concat(c.warnings || []);
    let actions = '<button type="button" class="qlab-back" data-q="step" data-step="icons">← Pick another icon</button><button type="button" class="qlab-back" data-q="open-rework-icon" data-id="' + esc(c.id) + '">Rework with notes</button><button type="button" class="qlab-back danger" data-q="reject-icon" data-id="' + esc(c.id) + '">Reject icon</button><span class="qlab-grow"></span>';
    if (applied) {
      const hasBackup = last && last.backupId && (p.backups || []).some((b) => b.id === last.backupId);
      actions += '<span class="qlab-status good">' + (last.source === 'live-verification' ? 'Verified on the Yoto card' : 'Applied on Yoto') + '</span>' +
        (hasBackup ? '<button type="button" class="qlab-primary danger" data-q="rollback">Restore previous icon</button>' : '');
    } else if (p.acceptedWinner && p.acceptedWinner.candidateId === c.id) {
      actions += lib.verified ? '<button type="button" class="qlab-primary" data-q="open-publish">Publish accepted icons…</button>'
        : '<span class="qlab-status">Saved · waiting for a live Yoto card</span>';
    } else if (p.approval && p.approval.approvedAt) {
      actions += '<button type="button" class="qlab-back" data-q="reopen-approval">Cancel</button><button type="button" class="qlab-primary" data-q="apply">Replace on Yoto</button>';
    } else if (p.replaceAuthorized && lib.verified) {
      actions += '<button type="button" class="qlab-primary" data-q="open-approve">Replace on Yoto…</button>';
    } else if (p.replaceAuthorized) {
      actions += '<span class="qlab-status">Link card in Yoto Library to replace</span>';
    } else {
      actions += '<span class="qlab-status">Original stays on Yoto</span>';
    }
    if (!applied && !p.approval) {
      actions += kept ? '<button type="button" class="qlab-mini" data-q="reopen">Reopen</button>' : '<button type="button" class="qlab-mini" data-q="keep-original">Keep original</button>';
    }
    return '<div class="qlab-final"><div class="qlab-finalleft"><div class="qlab-bigpix"><img src="' + esc(c.url) + '" alt="Chosen final icon enlarged" width="16" height="16"></div><div class="qlab-finalcaption"><b>' + esc(shortStage) + '</b><span>' + esc(c.palette === 'vivid' ? 'Vivid' : 'Classic') + '</span>' + (kept ? '<em>Original kept</em>' : (applied ? '<em class="good">Applied</em>' : '')) + '</div>' + (notes.length ? '<div class="qlab-finalwarn" title="' + esc(notes.join(' ')) + '">⚠ ' + esc(notes[0].slice(0, 88)) + '</div>' : '') + '</div>' +
      '<div class="qlab-finalright"><div class="qlab-ycards">' + oldCard + '<div class="qlab-yarrow">→</div>' + newCard + '</div><p class="qlab-realnote">Actual 16×16 on the card display.</p></div></div>' +
      '<div class="qlab-actionbar qlab-finalbar">' + actions + '</div>';
  }

  /* ------------------------------------------------------------------ */
  /* tiny note / rework / approval dialog                               */
  /* ------------------------------------------------------------------ */

  function openEditor(ed) {
    Q.editor = Object.assign({ error: '' }, ed); renderOverlay();
    const ta = $('#qlabEditorText', Q.root);
    if (ta) { ta.focus(); try { ta.setSelectionRange(ta.value.length, ta.value.length); } catch (e) { /* ignore */ } }
    else { const inp = $('#qlabConfirmTitle', Q.root) || $('#qlabRefUrl', Q.root); if (inp) inp.focus(); }
  }
  function closeEditor() { Q.editor = null; Q.cropDrag = null; renderOverlay(); if (Q.project && alive()) renderMain(); }
  function currentCropRef() {
    const ed = Q.editor;
    if (!ed || ed.mode !== 'crop' || !Q.project) return null;
    return (Q.project.references || []).find((r) => r.id === ed.refId) || null;
  }
  function paintCropPreview() {
    const ed = Q.editor, ref = currentCropRef(); if (!ed || !ref) return;
    const stage = $('#qlabCropStage', Q.root), img = $('#qlabCropImg', Q.root); if (!stage || !img) return;
    const iw = Number(img.naturalWidth || (ref.dimensions || [])[0] || 1);
    const ih = Number(img.naturalHeight || (ref.dimensions || [])[1] || 1);
    const f = ed.focus || { x: 0.5, y: 0.5, size: 1 };
    const W = stage.clientWidth || 340;
    const side = Math.max(1, Math.min(iw, ih) * clampNumber(f.size, 0.15, 1));
    const scale = W / side;
    const sx = clampNumber(f.x * iw - side / 2, 0, Math.max(0, iw - side));
    const sy = clampNumber(f.y * ih - side / 2, 0, Math.max(0, ih - side));
    img.style.width = (iw * scale) + 'px'; img.style.height = (ih * scale) + 'px';
    img.style.left = (-sx * scale) + 'px'; img.style.top = (-sy * scale) + 'px';
    const zv = $('#qlabCropZoomVal', Q.root), xv = $('#qlabCropXVal', Q.root), yv = $('#qlabCropYVal', Q.root);
    if (zv) zv.textContent = Math.round(f.size * 100) + '%';
    if (xv) xv.textContent = Math.round(f.x * 100) + '%';
    if (yv) yv.textContent = Math.round(f.y * 100) + '%';
  }
  function syncCropControls() {
    const ed = Q.editor; if (!ed || ed.mode !== 'crop') return;
    const z = $('#qlabCropZoom', Q.root), x = $('#qlabCropX', Q.root), y = $('#qlabCropY', Q.root);
    if (z) z.value = String(ed.focus.size); if (x) x.value = String(ed.focus.x); if (y) y.value = String(ed.focus.y);
    paintCropPreview();
  }
  function readCropFocus() {
    const ed = Q.editor; if (!ed || ed.mode !== 'crop') return null;
    const z = $('#qlabCropZoom', Q.root), x = $('#qlabCropX', Q.root), y = $('#qlabCropY', Q.root);
    if (z && x && y) ed.focus = { x: clampNumber(x.value, 0, 1), y: clampNumber(y.value, 0, 1), size: clampNumber(z.value, 0.15, 1) };
    return ed.focus;
  }
  function renderOverlay() {
    const el = $('#qlabOverlay', Q.root); if (!el) return;
    const ed = Q.editor;
    if (!ed) { el.innerHTML = ''; return; }
    let body = '', buttons = '';
    if (ed.mode === 'note' || ed.mode === 'project-note' || ed.mode === 'rework-source' || ed.mode === 'rework-icon') {
      const plain = ed.mode === 'note' || ed.mode === 'project-note';
      const placeholder = ed.mode === 'note' ? 'Note for yourself…' : (ed.mode === 'project-note' ? 'Notes for this chapter — saved as you go, no milestone needed…' : 'What should change? Keep the eyes, less ink, brighter cake…');
      const action = ed.mode === 'note' ? 'save-note' : (ed.mode === 'project-note' ? 'save-project-note' : 'submit-rework');
      buttons = '<button type="button" class="qlab-primary" data-q="' + action + '">' + (plain ? 'Save note' : 'Start rework job') + '</button><button type="button" class="qlab-back" data-q="editor-close">Cancel</button>';
      body = '<textarea id="qlabEditorText" class="qlab-textarea" rows="3" placeholder="' + esc(placeholder) + '">' + esc(ed.text || '') + '</textarea>' + (ed.sub ? '<div class="qlab-dialogsub">' + esc(ed.sub) + '</div>' : '');
    } else if (ed.mode === 'publish') {
      const pc = publishCounts(), groups = (Q.publish || {}).readyGroups || [];
      body = '<div class="qlab-publishsummary"><b>Only these live Yoto chapters will change</b><p>Accepted 16×16 icons are uploaded as-is. Titles, audio, order, covers and every other card stay untouched. The old card state and icon are backed up for rollback.</p>' +
        (groups.length ? '<div class="qlab-publishgroups">' + groups.map((g) => '<div><span><b>' + esc(g.collection) + '</b><small>' + esc((g.cardIds || []).join(', ')) + '</small></span><em>' + g.count + ' icon' + (g.count === 1 ? '' : 's') + '</em></div>').join('') + '</div>' : '<div class="qlab-winnone">No accepted icons are waiting for publication.</div>') +
        '<label class="qlab-check"><input type="checkbox" id="qlabConfirmPublish"> I understand this replaces the current icon on ' + pc.readyToPublish + ' live Yoto chapter' + (pc.readyToPublish === 1 ? '' : 's') + '.</label></div>';
      buttons = '<button type="button" class="qlab-back" data-q="editor-close">Not now</button><button type="button" id="qlabPublishGo" class="qlab-primary" data-q="publish-confirm" disabled>Publish ' + pc.readyToPublish + ' icon' + (pc.readyToPublish === 1 ? '' : 's') + ' to Yoto</button>';
    } else if (ed.mode === 'confirm-sources') {
      const chapter = Q.project ? displayTitle(Q.project, (bookInfo(Q.project.collection || 'Other') || {}).title || '') : '';
      body = '<div class="qlab-confirmtext"><b>Start one image-generation job?</b><p>This asks the local model to make new source illustrations for <strong>' + esc(chapter) + '</strong>. It can use the GPU and take several minutes.</p><p>Only this chapter starts. Nothing else in the studio will be queued.</p></div>';
      buttons = '<button type="button" class="qlab-back" data-q="editor-close">Cancel — start nothing</button><button type="button" class="qlab-primary" data-q="confirm-new-sources">Start generation for this chapter</button>';
    } else if (ed.mode === 'approve') {
      const title = (Q.project && Q.project.title) || '';
      body = '<label class="qlab-check"><input type="checkbox" id="qlabConfirmSize"> I checked old vs new at actual card size.</label><label class="qlab-confirmlabel">Type the exact title <code>' + esc(title) + '</code></label><input class="qlab-input" id="qlabConfirmTitle" autocomplete="off" spellcheck="false" placeholder="' + esc(title) + '">';
      buttons = '<button type="button" class="qlab-primary" data-q="approve-submit">Approve replacement</button><button type="button" class="qlab-back" data-q="editor-close">Cancel</button>';
    } else if (ed.mode === 'winners') {
      const board = ed.board || { winners: [], pendingCount: 0 };
      const groups = new Map();
      (board.winners || []).forEach((w) => { const k = w.collection || 'Other'; if (!groups.has(k)) groups.set(k, []); groups.get(k).push(w); });
      body = groups.size ? '<div class="qlab-winnerslist">' + Array.from(groups.entries()).map(([collection, rows]) => '<div class="qlab-wingroup"><div class="qlab-winglabel">' + esc(collection) + '</div>' + rows.map((w) => {
        const c = w.chosen, label = c.stageLabel === 'Crisp+ / ink emphasis' ? 'Crisp+' : (c.stageLabel || 'Icon');
        return '<div class="qlab-winrow"><img src="' + esc(c.url) + '" alt=""><div class="qlab-wintitle"><b>' + esc(w.title) + '</b><small>' + esc(label) + ' · ' + esc(c.palette === 'vivid' ? 'Vivid' : 'Classic') + '</small></div><span class="qlab-winstatus ' + (w.accepted ? 'ok' : 'pending') + '">' + (w.accepted ? 'Saved ✓' : 'Chosen') + '</span></div>';
      }).join('') + '</div>').join('') + '</div>' : '<div class="qlab-winnone">No winners chosen yet. Click an icon on the Icons step to choose one.</div>';
      buttons = (board.pendingCount > 0 ? '<button type="button" class="qlab-primary" data-q="accept-winners">Save choices (' + board.pendingCount + ')</button>' : '') + '<button type="button" class="qlab-back" data-q="editor-close">Close</button>';
    } else if (ed.mode === 'library') {
      const stats = librarySelectionStats(ed);
      body = '<input class="qlab-input qlab-libsearch" id="qlabLibSearch" type="search" autocomplete="off" spellcheck="false" placeholder="Search your Yoto library by book or author…" value="' + esc(ed.query || '') + '">' +
        '<div class="qlab-libtools"><button type="button" class="qlab-back" data-q="library-select-all"' + (ed.batchBusy || !stats.visibleAddable ? ' disabled' : '') + '>Select all</button><button type="button" class="qlab-back" data-q="library-unselect-all"' + (ed.batchBusy || !stats.selected ? ' disabled' : '') + '>Unselect all</button><span id="qlabLibCount">' + esc(librarySummary(ed)) + '</span></div>' +
        '<div class="qlab-librows" id="qlabLibRows">' + libraryRowsHtml(ed) + '</div>' +
        '<div class="qlab-libnote"><b>Import only.</b> Selected books are added to Icon Lab with their chapters, covers and original-icon snapshots. <b>No source images, icons or model jobs start.</b> You choose when to generate from a chapter later, and publication is always a separate confirmation.</div>';
      buttons = '<button type="button" class="qlab-back" data-q="editor-close">Close</button><button type="button" id="qlabLibAddBtn" class="qlab-primary" data-q="library-batch-add"' + (ed.batchBusy || !stats.selected ? ' disabled' : '') + '>' + esc(libraryAddLabel(ed)) + '</button>';
    } else if (ed.mode === 'refurl') {
      body = '<div class="qlab-dialogsub">Paste a direct image address (right-click an image → Copy image address), or copy the image itself and press Ctrl+V on the Sources screen.</div><input class="qlab-input" id="qlabRefUrl" type="url" autocomplete="off" spellcheck="false" placeholder="https://…/picture.jpg" value="' + esc(ed.url || '') + '">';
      buttons = '<button type="button" class="qlab-primary" data-q="refurl-submit">Add image</button><button type="button" class="qlab-back" data-q="editor-close">Cancel</button>';
    } else if (ed.mode === 'crop') {
      const ref = currentCropRef(), f = ed.focus || { x: 0.5, y: 0.5, size: 1 };
      if (ref) {
        body = '<div class="qlab-cropwrap"><div class="qlab-cropstage" id="qlabCropStage"><img id="qlabCropImg" src="' + esc(ref.url) + '" alt="" draggable="false"></div>' +
          '<div class="qlab-cropmeta"><b>Drag the picture to move</b><span>Scroll or use the sliders to zoom</span></div>' +
          '<label class="qlab-cropslider"><span>Zoom</span><input type="range" id="qlabCropZoom" min="0.15" max="1" step="0.01" value="' + f.size + '"><output id="qlabCropZoomVal">' + Math.round(f.size * 100) + '%</output></label>' +
          '<label class="qlab-cropslider"><span>Move across</span><input type="range" id="qlabCropX" min="0" max="1" step="0.005" value="' + f.x + '"><output id="qlabCropXVal">' + Math.round(f.x * 100) + '%</output></label>' +
          '<label class="qlab-cropslider"><span>Move down</span><input type="range" id="qlabCropY" min="0" max="1" step="0.005" value="' + f.y + '"><output id="qlabCropYVal">' + Math.round(f.y * 100) + '%</output></label></div>' +
          '<div class="qlab-dialogsub">Saving stores this crop on the reference and uses it for generation. “Use crop as source” adds it as a local source; “Make pixel icon” also builds Soft / Balanced / Crisp / Crisp+ options and opens them.</div>';
        buttons = '<button type="button" class="qlab-back" data-q="crop-save">Save crop</button><button type="button" class="qlab-back" data-q="crop-as-source">Use crop as source</button><button type="button" class="qlab-primary" data-q="crop-as-icon">Make pixel icon</button>';
      } else { body = '<div class="qlab-winnone">That reference is no longer available. Close this dialog and choose another.</div>'; buttons = '<button type="button" class="qlab-back" data-q="editor-close">Close</button>'; }
    }
    const cls = ed.mode === 'winners' ? ' winners' : (ed.mode === 'library' ? ' library' : (ed.mode === 'crop' ? ' crop' : ''));
    el.innerHTML = '<div class="qlab-overlay" data-q="overlay"><div class="qlab-dialog' + cls + '" role="dialog" aria-modal="true" aria-label="' + esc(ed.title) + '"><div class="qlab-dialoghead"><b>' + esc(ed.title) + '</b><button type="button" data-q="editor-close" aria-label="Close">×</button></div>' + body + (ed.error ? '<div class="qlab-dialogerr">' + esc(ed.error) + '</div>' : '') + '<div class="qlab-dialogfoot">' + buttons + '</div></div></div>';
    if (ed.mode === 'crop') { paintCropPreview(); requestAnimationFrame(() => { if (Q.editor && Q.editor.mode === 'crop') paintCropPreview(); }); }
    if (ed.mode === 'library' && !ed.loading) updateLibraryChrome(ed);
  }

  function filteredLibraryCards(ed) {
    const cards = (ed && ed.cards) || [], q = String((ed && ed.query) || '').trim().toLowerCase();
    return cards.filter((c) => !q || [c.title, c.author, c.cardId].join(' ').toLowerCase().includes(q))
      .sort((a, b) => String(a.title || '').localeCompare(String(b.title || '')));
  }
  function librarySelectionStats(ed) {
    const cards = (ed && ed.cards) || [];
    const existing = new Map(cards.map((c) => [c.cardId, !!bookForCard(c)]));
    const selected = (ed && ed.selected || []).filter((id) => existing.has(id) && !existing.get(id));
    const set = new Set(selected);
    const visibleNew = filteredLibraryCards(ed).filter((c) => !existing.get(c.cardId));
    const selectedVisible = visibleNew.filter((c) => set.has(c.cardId)).length;
    return { selected: selected.length, visibleAddable: visibleNew.length, hidden: selected.length - selectedVisible };
  }
  function librarySummary(ed) {
    const s = librarySelectionStats(ed);
    const bits = [s.selected + ' selected'];
    bits.push(s.visibleAddable + ' addable' + (String(ed.query || '').trim() ? ' shown' : ''));
    if (s.hidden) bits.push(s.hidden + ' selected outside this search');
    return bits.join(' · ');
  }
  function libraryAddLabel(ed) {
    if (ed.batchBusy) return ed.batchText || 'Adding…';
    const n = librarySelectionStats(ed).selected;
    return n ? 'Add ' + n + ' book' + (n === 1 ? '' : 's') + ' to Icon Lab' : 'Add books to Icon Lab';
  }
  function libraryRowsHtml(ed) {
    if (ed.loading) return '<div class="qlab-winnone"><span class="qlab-spin"></span> Loading your Yoto library…</div>';
    if (ed.error) return '<div class="qlab-winnone">' + esc(ed.error) + '</div>';
    const rows = filteredLibraryCards(ed);
    if (!rows.length) return '<div class="qlab-winnone">No books match that search.</div>';
    const selected = new Set(ed.selected || []);
    return rows.map((c) => {
      const existing = bookForCard(c), checked = selected.has(c.cardId);
      const check = existing
        ? '<span class="qlab-libcheck disabled" aria-hidden="true"></span>'
        : '<label class="qlab-libcheck" title="Select this book"><input type="checkbox" data-lib-card="' + esc(c.cardId) + '"' + (checked ? ' checked' : '') + '><span></span></label>';
      const action = existing
        ? '<button type="button" class="qlab-mini ok" data-q="library-open" data-collection="' + esc(existing.collection) + '">In Icon Lab · Open</button>'
        : '<span class="qlab-libnew">Ready to add</span>';
      return '<div class="qlab-librow' + (existing ? ' existing' : '') + '">' + check +
        '<div class="qlab-libinfo"><b>' + esc(c.title || c.cardId) + '</b><small>' + esc(c.author || 'Yoto book') + ' · ' + esc(c.cardId) + '</small></div>' + action + '</div>';
    }).join('');
  }
  function updateLibraryChrome(ed) {
    if (!Q.root || !ed) return;
    const stats = librarySelectionStats(ed);
    const count = $('#qlabLibCount', Q.root); if (count) count.textContent = librarySummary(ed);
    const addBtn = $('#qlabLibAddBtn', Q.root);
    if (addBtn) { addBtn.disabled = !!ed.batchBusy || !stats.selected; addBtn.textContent = libraryAddLabel(ed); }
    const selAll = $('[data-q="library-select-all"]', Q.root);
    if (selAll) selAll.disabled = !!ed.batchBusy || !stats.visibleAddable;
    const unAll = $('[data-q="library-unselect-all"]', Q.root);
    if (unAll) unAll.disabled = !!ed.batchBusy || !stats.selected;
  }

  async function legacyBatchImport(ed, ids) {
    // Compatibility for a browser tab opened against an older still-running
    // server process: use the original single-card endpoint sequentially.
    const errors = [];
    let added = 0, already = 0;
    try {
      for (let i = 0; i < ids.length; i++) {
        ed.batchBusy = true; ed.batchText = 'Adding ' + (i + 1) + ' of ' + ids.length + '…';
        if (Q.editor === ed) updateLibraryChrome(ed);
        const card = (ed.cards || []).find((c) => c.cardId === ids[i]) || {};
        try {
          const res = await api('/api/iconlab/library/import', { method: 'POST', json: { cardId: ids[i] } });
          Q.projects = res.projects || Q.projects; Q.books = res.books || Q.books;
          if (res.already) already++;
          else added++;
        } catch (err) { errors.push((card.title || ids[i]) + ': ' + (err.message || String(err))); }
      }
      ed.batchBusy = false; ed.batchText = '';
      Q.editor = null; Q.screen = 'books'; Q.book = ''; Q.selectedId = ''; Q.project = null; Q.loading = false; Q.token++;
      Q.notice = { kind: errors.length ? 'err' : 'good', keep: true,
        text: 'Added ' + added + ' book' + (added === 1 ? '' : 's') + ' to Icon Lab.'
          + (already ? ' ' + already + ' already present.' : '')
          + (errors.length ? ' ' + errors.length + ' failed: ' + errors[0] : '')
          + ' No model jobs were started.' };
      renderAll(); renderNotice();
    } catch (err) {
      ed.batchBusy = false; ed.batchText = '';
      if (Q.editor === ed) fail(err, true);
    }
  }

  /* ------------------------------------------------------------------ */
  /* polling only while an explicit job is active                       */
  /* ------------------------------------------------------------------ */

  function schedulePoll() {
    if (Q.pollTimer) { clearTimeout(Q.pollTimer); Q.pollTimer = null; }
    if (!alive()) return;
    const p = Q.project || null;
    const busy = (p && (jobIsActive(activeJob(p)) || jobIsActive(p.latestJob)))
      || Number((Q.queue || {}).activeCount || 0) > 0
      || !!(Q.importBatch && Q.importBatch.status === 'running')
      || ((Q.engine || {}).state === 'warming');
    if (!busy) return;
    Q.pollTimer = setTimeout(pollTick, 1100);
  }
  function projectPollSig(p) {
    p = p || {};
    return JSON.stringify([p.state, p.updatedAt,
      (p.activeJobs || []).map((j) => [j.id, j.status, j.updatedAt, j.progress && j.progress.completed, j.progress && j.progress.label]),
      p.latestJob && [p.latestJob.id, p.latestJob.status, p.latestJob.updatedAt, p.quick && p.quick.step, p.quick && p.quick.sourceWinnerId],
      (p.raws || []).map((r) => [r.id, r.shortlisted, (r.feedback || '').length]),
      (p.references || []).map((r) => [r.id, r.active, r.focus && [r.focus.x, r.focus.y, r.focus.size]]),
      (p.storyContext || {}).preparedAt, (p.candidates || []).length]);
  }
  async function pollTick() {
    Q.pollTimer = null; if (!alive()) return;
    try {
      const idx = await api('/api/iconlab');
      if (!alive()) return;
      const nextEng = idx.engine || Q.engine || {};
      const esig = JSON.stringify([nextEng.state, nextEng.keepWarm, nextEng.activeJob, nextEng.message]);
      const q = idx.queue || Q.queue || {};
      let batch = idx.importBatch || null;
      if (batch && batch.id === savedDismissedImport() && batch.status !== 'running') batch = null;
      const bsig = batch ? [batch.id, batch.status, batch.phase, batch.processed, batch.total, batch.added,
        batch.already, batch.failed, batch.currentTitle, batch.queueQueued, batch.queueNew,
        batch.queueError, batch.error, batch.updatedAt] : null;
      const gsig = JSON.stringify([esig, q.activeCount, q.queueActiveCount, q.updatedAt, idx.publish || null,
        bsig, idx.features || null,
        (q.books || []).map((b) => [b.collection, b.cached, b.running, b.queued, b.paused, b.waiting]),
        (idx.projects || []).map((p) => [p.id, p.rawCount, p.hasFullSourceSet, p.quickStep, p.quickRound, p.winnerCandidateId, p.liveApplied, p.libraryVerified])]);
      if (gsig !== Q.globalPollSig) {
        Q.globalPollSig = gsig; Q.engSig = esig;
        Q.engine = nextEng; Q.projects = idx.projects || Q.projects; Q.books = idx.books || Q.books;
        Q.publish = idx.publish || Q.publish;
        Q.research = idx.research || Q.research; Q.features = idx.features || Q.features || {};
        Q.importBatch = batch; syncQueue(q);
        if (Q.root) {
          updateEngineChip(); renderSideList(); renderSideQueue();
          if (!Q.editor && Q.screen !== 'work') renderMain();
        }
      }
      if (!Q.selectedId || Q.screen !== 'work' || !Q.project) { schedulePoll(); return; }
      const data = await api(apiPath('?quick=1'));
      if (!alive()) return;
      const p = data.project, old = Q.project || {};
      const sig = projectPollSig(p);
      const prevSig = Q.pollSig || projectPollSig(old);
      if (sig !== prevSig) {
        Q.pollSig = sig;
        if (!Q.editor) applyProject(p, true); else { Q.project = p; patchSummary(p); }
      }
    } catch (e) { /* hand-off between worker ticks */ }
    if (alive()) schedulePoll();
  }

  async function setWarm(checked) {
    if (Q.warmBusy) return;
    Q.warmBusy = true;
    const prev = Object.assign({}, Q.engine || {});
    Q.engine = Object.assign({}, prev, { keepWarm: checked });
    if (checked && prev.state === 'idle_stopped') Q.engine.state = 'warming';
    if (!checked && ['idle_warm', 'warming'].includes(prev.state)) Q.engine.state = 'idle_stopped';
    renderAll();
    try {
      const res = await api('/api/iconlab/warm', { method: 'POST', json: { keepWarm: checked } });
      Q.engine = res.engine || Q.engine; Q.engSig = '';
      Q.warmBusy = false;
      renderAll();
      if ((Q.engine || {}).state === 'warming') schedulePoll();
    } catch (err) {
      Q.warmBusy = false; Q.engine = prev; renderAll(); fail(err);
    }
  }

  async function openLibrary() {
    openEditor({ mode: 'library', title: 'Add books from Yoto library', loading: true, cards: [], query: '', error: '', addingId: '',
      selected: [], batchBusy: false, batchText: '' });
    const ed = Q.editor;
    try {
      const data = await api('/api/yoto/cards');
      if (!Q.editor || Q.editor !== ed) return;
      ed.cards = data.cards || []; ed.loading = false; renderOverlay();
      const inp = $('#qlabLibSearch', Q.root); if (inp) inp.focus();
    } catch (err) {
      if (!Q.editor || Q.editor !== ed) return;
      ed.loading = false; ed.error = 'Could not load Yoto library: ' + (err.message || String(err)); renderOverlay();
    }
  }

  async function autofillBook(collection) {
    if (!collection) return;
    try {
      const res = await api('/api/iconlab/books/autofill', { method: 'POST', json: { collection: collection } });
      if (!alive()) return;
      Q.projects = res.projects || Q.projects; Q.engine = res.engine || Q.engine; Q.engSig = '';
      syncQueue(res.queue);
      const n = Number(res.queued || 0), cached = Number(res.alreadyFull || 0), errs = (res.errors || []).length;
      if (n > 0) Q.notice = { kind: errs ? 'err' : 'good', keep: true, text: res.autoIcons
        ? 'Queued ' + n + ' chapter full-pipeline job' + (n === 1 ? '' : 's') + ' (research → four source images → pixel icon options), one at a time.' + (cached ? ' ' + cached + ' already cached.' : '') + (errs ? ' ' + errs + ' need' + (errs === 1 ? 's' : '') + ' attention.' : '')
        : 'Queued ' + n + ' chapter source set' + (n === 1 ? '' : 's') + ' (four images each), one at a time. Pick a favourite when you return, then Make icon options.' + (cached ? ' ' + cached + ' already cached.' : '') + (errs ? ' ' + errs + ' need' + (errs === 1 ? 's' : '') + ' attention.' : '') };
      else if (Number(res.autoIconsMade || 0) > 0) Q.notice = { kind: 'good', keep: true, text: 'Made pixel icon options for ' + res.autoIconsMade + ' cached chapter' + (res.autoIconsMade === 1 ? '' : 's') + ' — ready on Icons.' };
      else if (errs) Q.notice = { kind: 'err', keep: true, text: 'Could not load ' + errs + ' chapter' + (errs === 1 ? '' : 's') + ' for this book. ' + (res.errors[0].error || '') };
      updateEngineChip(); renderSideList(); renderSideQueue();
      if (Q.screen === 'chapters' && Q.book === collection) { renderMain(); renderNotice(); }
      schedulePoll();
    } catch (err) { /* Book data remains usable if an optional fill cannot start. */ }
  }

  /* ------------------------------------------------------------------ */
  /* events                                                             */
  /* ------------------------------------------------------------------ */

  async function uploadReferenceFiles(fileList, sourceLabel) {
    const files = Array.from(fileList || []).filter((f) => f && (String(f.type || '').startsWith('image/') || /\.(png|jpe?g|webp|gif|bmp|tiff?)$/i.test(f.name || '')));
    if (!files.length) { notice('No image was found in that paste or drop. Copy the image itself, or paste a direct image address.'); return; }
    if (Q.refBusy) return;
    Q.refBusy = true;
    let last = null, added = 0;
    const errs = [];
    for (const f of files) {
      let name = f.name || ('pasted-image-' + Date.now() + '.png');
      if (!/\.[a-z0-9]{2,5}$/i.test(name)) name += (f.type === 'image/jpeg' ? '.jpg' : '.png');
      try {
        const res = await api('/api/iconlab/projects/' + encodeURIComponent(Q.selectedId) + '/references', {
          method: 'POST',
          headers: {
            'X-Iconlab-Filename': encodeURIComponent(name),
            'X-Iconlab-Role': 'character_likeness',
            'X-Iconlab-Importance': 'inspiration_only',
            'X-Iconlab-Note': encodeURIComponent(sourceLabel || 'Added from the web for this chapter'),
          },
          body: f,
        });
        last = res.project; added++;
      } catch (err) { errs.push(name + ': ' + (err.message || String(err))); }
    }
    Q.refBusy = false;
    if (last && Q.selectedId) {
      const active = (last.references || []).filter((r) => r.active !== false).length;
      const maxRefs = Number(Q.maxRefs) || 16;
      Q.notice = { kind: errs.length ? 'err' : 'good', keep: true,
        text: (added ? 'Added ' + added + ' reference image' + (added === 1 ? '' : 's') + '. ' : 'No image was added. ')
          + (active > maxRefs ? active + ' references are active, but a generation uses at most ' + maxRefs + ' — pause ' + (active - maxRefs) + ' above before New set of 4.' : 'Use Crop / zoom to choose the part, or New set of 4 to generate from active references.')
          + (errs.length ? ' ' + errs.join(' · ') : '') };
      if (Q.editor) Q.editor = null;
      applyProject(last, true); renderNotice();
      refreshQueueOnly();
      schedulePoll();
    } else if (errs.length) { notice(errs.join(' · ')); }
  }

  async function addReferenceUrl(url, fromEditor) {
    if (!isHttpUrl(url)) {
      const err = new Error('Paste a direct http(s) image address (for example https://…/picture.jpg).');
      if (fromEditor && Q.editor) fail(err, true); else fail(err);
      return;
    }
    try {
      const res = await api(apiPath('/references/url'), { method: 'POST', json: { url: String(url).trim(), note: 'Added from a web address' } });
      Q.editor = null;
      applyProject(res.project, true);
      const active = (res.project.references || []).filter((r) => r.active !== false).length;
      const maxRefs = Number(Q.maxRefs) || 16;
      Q.notice = { kind: 'good', keep: true, text: 'Added the web image as a local reference. ' + (active > maxRefs ? active + ' active — pause ' + (active - maxRefs) + ', because a generation uses at most ' + maxRefs + '.' : 'Use Crop / zoom on it, or New set of 4 to generate from active references.') };
      renderNotice(); refreshQueueOnly();
    } catch (err) {
      if (fromEditor && Q.editor) fail(err, true); else fail(err);
    }
  }

  async function patchReferenceActive(rid, checked) {
    try {
      const res = await api(apiPath('/references/' + encodeURIComponent(rid)), { method: 'PATCH', json: { active: !!checked } });
      applyProject(res.project, true);
      const active = (res.project.references || []).filter((r) => r.active !== false).length;
      const maxRefs = Number(Q.maxRefs) || 16;
      if (active > maxRefs) notice(active + ' references are active, but a generation uses at most ' + maxRefs + '. Pause ' + (active - maxRefs) + ' before generating.');
      else Q.notice = null;
      renderNotice(); refreshQueueOnly();
    } catch (err) { fail(err); renderAll(); }
  }

  async function cropAction(mode) {
    const ed = Q.editor; if (!ed || ed.mode !== 'crop' || Q.busy) return;
    const focus = readCropFocus(), rid = ed.refId;
    Q.busy = true; ed.error = '';
    try {
      const a = await api(apiPath('/references/' + encodeURIComponent(rid)), { method: 'PATCH', json: { focus: focus } });
      if (mode === 'save') {
        Q.editor = null; Q.busy = false; Q.pollSig = '';
        applyProject(a.project, true);
        Q.notice = { kind: 'good', keep: true, text: 'Crop and zoom saved on the reference.' }; renderNotice();
        return;
      }
      const b = await api(apiPath('/references/' + encodeURIComponent(rid) + '/crop-source'), { method: 'POST', json: { mode: mode === 'pixel' ? 'pixel' : 'source' } });
      Q.editor = null; Q.busy = false; Q.pollSig = '';
      applyProject(b.project, true);
      Q.notice = { kind: 'good', keep: true, text: mode === 'pixel'
        ? 'Pixel icon options are ready for that crop. Click one to send it to Final.'
        : 'A new source set was made from the cropped reference. It is selected — use Make icon options when ready.' };
      renderNotice(); refreshQueueOnly();
    } catch (err) {
      Q.busy = false;
      if (Q.editor) fail(err, true); else fail(err);
    }
  }

  async function action(name, el) {
    const p = Q.project;
    if (!p && !['dismiss-notice', 'dismiss-import', 'prev', 'next', 'select-project', 'select-book', 'books', 'continue-last', 'open-library', 'library-add', 'library-open', 'library-select-all', 'library-unselect-all', 'library-batch-add', 'open-winners', 'accept-winners', 'open-publish', 'publish-confirm', 'select-all-books', 'unselect-all-books', 'toggle-book-expand', 'queue-start', 'queue-pause'].includes(name)) return;
    switch (name) {
      case 'dismiss-notice': notice(''); return;
      case 'prev': navigate(-1); return;
      case 'next': navigate(1); return;
      case 'select-project': await selectProject(el.dataset.id); return;
      case 'select-book': selectBook(el.dataset.collection); return;
      case 'books': Q.screen = 'books'; Q.selectedId = ''; Q.project = null; Q.loading = false; Q.editor = null; Q.token++; renderAll(); return;
      case 'continue-last': await selectProject(el.dataset.id); return;
      case 'select-all-books': { await saveQueueChanges({ selected: booksLive().map((b) => b.collection) }); return; }
      case 'unselect-all-books': { await saveQueueChanges({ selected: [] }); return; }
      case 'toggle-book-expand': {
        const col = el.dataset.collection; if (!col) return;
        const next = !Q.expanded[col]; Q.expanded[col] = next; renderSideList();
        await saveQueueChanges({ expanded: { [col]: next } }, false);
        return;
      }
      case 'queue-start': {
        if (Q.queueBusy) return;
        const t = queueState().totals || {};
        if (!t.selectedBooks) { notice('Tick at least one book in the sidebar first.'); return; }
        Q.queueBusy = true; Q.notice = null; renderSideQueue(); if (Q.screen !== 'work') renderMain(); renderNotice();
        try {
          const res = await api('/api/iconlab/queue/start', { method: 'POST', json: {} });
          Q.queueBusy = false; Q.projects = res.projects || Q.projects; Q.engine = res.engine || Q.engine; Q.engSig = '';
          syncQueue(res.queue); Q.globalPollSig = '';
          const errs = (res.errors || []).length;
          let msg;
          if (res.queued > 0) msg = res.autoIcons
            ? 'Queued ' + res.queued + ' chapter full-pipeline job' + (res.queued === 1 ? '' : 's') + ': research → four source images → pixel icon options, one at a time in the background.'
              + (res.alreadyFull ? ' ' + res.alreadyFull + ' already cached.' : '') + (errs ? ' ' + errs + ' need attention.' : '')
            : 'Queued ' + res.queued + ' chapter source set' + (res.queued === 1 ? '' : 's') + ' (four images each), one at a time in the background. Return later, choose a favourite, then Make icon options.'
              + (res.alreadyFull ? ' ' + res.alreadyFull + ' already cached.' : '') + (errs ? ' ' + errs + ' need attention.' : '');
          else if (res.autoIconsMade > 0) msg = 'Made pixel icon options for ' + res.autoIconsMade + ' cached chapter' + (res.autoIconsMade === 1 ? '' : 's') + ' — ready on Icons.';
          else if (res.alreadyFull && !errs) msg = 'All selected chapters already have four cached source images' + (res.autoIcons ? ' and icon options' : '') + ' — they open instantly.';
          else if (res.alreadyRunning) msg = 'The selected chapters are already being generated.';
          else msg = 'Nothing new to queue.';
          Q.notice = { kind: errs ? 'err' : 'good', keep: true, text: msg + (errs && res.errors.length ? ' ' + res.errors[0].error : '') };
          renderAll(); renderNotice(); schedulePoll();
        } catch (err) {
          Q.queueBusy = false; fail(err);
          if (alive()) { renderSideQueue(); if (Q.screen !== 'work') renderMain(); }
        }
        return;
      }
      case 'queue-pause': {
        try {
          const res = await api('/api/iconlab/queue/pause', { method: 'POST', json: {} });
          Q.projects = res.projects || Q.projects; Q.engine = res.engine || Q.engine; Q.engSig = '';
          syncQueue(res.queue); Q.globalPollSig = '';
          Q.notice = { kind: 'good', keep: true, text: res.paused ? 'Paused ' + res.paused + ' queued job' + (res.paused === 1 ? '' : 's') + '. Finished images are kept; Load selected will resume where it stopped.' : 'Nothing from the book queue is active.' };
          if (Q.project && Q.selectedId) await refreshProject();
          renderAll(); renderNotice(); schedulePoll();
        } catch (err) { fail(err); }
        return;
      }
      case 'open-library': await openLibrary(); return;
      case 'library-select-all': {
        const ed = Q.editor; if (!ed || ed.mode !== 'library' || ed.loading || ed.batchBusy) return;
        const ids = (ed.selected || []).slice(), seen = new Set(ids);
        for (const c of filteredLibraryCards(ed)) {
          if (!bookForCard(c) && !seen.has(c.cardId)) { ids.push(c.cardId); seen.add(c.cardId); }
        }
        ed.selected = ids; renderOverlay(); return;
      }
      case 'library-unselect-all': {
        const ed = Q.editor; if (!ed || ed.mode !== 'library' || ed.loading || ed.batchBusy) return;
        ed.selected = []; renderOverlay(); return;
      }
      case 'library-batch-add': {
        const ed = Q.editor; if (!ed || ed.mode !== 'library' || ed.batchBusy) return;
        const ids = (ed.selected || []).filter((id) => {
          const c = (ed.cards || []).find((x) => x.cardId === id); return c && !bookForCard(c);
        });
        if (!ids.length) return;
        ed.batchBusy = true; ed.batchText = 'Starting…'; ed.error = ''; renderOverlay();
        try {
          let res;
          try {
            res = await api('/api/iconlab/library/import-batch', { method: 'POST', json: { cardIds: ids } });
          } catch (err) {
            if (err.status === 404) { await legacyBatchImport(ed, ids); return; }
            throw err;
          }
          Q.importBatch = res.batch || null; dismissImportBatch('');
          Q.editor = null; Q.screen = 'books'; Q.book = ''; Q.selectedId = ''; Q.project = null; Q.loading = false; Q.token++;
          Q.notice = null; renderAll(); schedulePoll();
        } catch (err) {
          ed.batchBusy = false; ed.batchText = ''; fail(err, true);
        }
        return;
      }
      case 'dismiss-import': {
        if (!Q.importBatch || Q.importBatch.status === 'running') return;
        dismissImportBatch(Q.importBatch.id); Q.importBatch = null;
        if (Q.screen !== 'work') renderMain();
        schedulePoll(); return;
      }
      case 'library-open': { const col = el.dataset.collection; Q.editor = null; selectBook(col); return; }
      case 'library-add': {
        const id = el.dataset.id, ed = Q.editor; if (!ed || ed.addingId) return;
        ed.addingId = id; ed.error = ''; renderOverlay();
        try {
          const res = await api('/api/iconlab/library/import', { method: 'POST', json: { cardId: id } });
          Q.projects = res.projects || Q.projects; Q.books = res.books || Q.books;
          Q.editor = null; Q.book = res.book.collection; saveBook(Q.book); Q.screen = 'chapters'; Q.selectedId = ''; Q.project = null; Q.loading = false;
          Q.notice = { kind: 'good', text: res.already ? 'That book is already in Icon Lab.' : ('Added “' + res.book.title + '” · ' + res.book.chapterCount + ' chapters. No jobs were started.') };
          renderAll();
        } catch (err) { if (Q.editor) Q.editor.addingId = ''; fail(err, true); }
        return;
      }
      case 'step': { const st = el.dataset.step; applyProject((await patched(p, { step: st })).project, true); return; }
      case 'select-source': { if (activeJob(p)) return; applyProject((await patched(p, { step: 'sources', sourceWinnerId: el.dataset.id })).project, true); return; }
      case 'palette': { applyProject((await patched(p, { palette: el.dataset.val })).project, true); return; }
      case 'open-winners': { const board = await api('/api/iconlab/winners'); openEditor({ mode: 'winners', title: 'Saved icon choices', board: board }); return; }
      case 'accept-winners': {
        const ids = winnerCounts().pending; if (!ids.length) { closeEditor(); return; }
        const res = await api('/api/iconlab/winners/accept', { method: 'POST', json: { projectIds: ids } });
        const msg = 'Saved ' + res.acceptedNow + ' icon choice' + (res.acceptedNow === 1 ? '' : 's') + ' locally. This did not publish or start a job.';
        Q.editor = null;
        await refreshProject();
        if (res.projects) Q.projects = res.projects;
        Q.notice = { kind: 'good', text: msg };
        renderAll();
        return;
      }
      case 'make-icons': {
        if (Q.busy) return; const rawId = (p.quick || {}).sourceWinnerId; if (!rawId) return; Q.busy = true;
        const btn = el; if (btn) { btn.disabled = true; btn.textContent = 'Making…'; }
        try {
          const a = await api(apiPath('/raws/' + encodeURIComponent(rawId) + '/shortlist'), { method: 'POST', json: { confirm: true } });
          const b = await patched(a.project, { step: 'icons', sourceWinnerId: rawId });
          Q.notice = null; applyProject(b.project, true);
        } catch (err) { fail(err); renderMain(); }
        finally { Q.busy = false; } return;
      }
      case 'pick-icon': { applyProject((await api(apiPath('/winner'), { method: 'POST', json: { candidateId: el.dataset.id } })).project, true); return; }
      case 'new-sources': {
        if (Q.busy || jobIsActive(activeJob(p))) return;
        openEditor({ mode: 'confirm-sources', title: 'Start image generation?' }); return;
      }
      case 'confirm-new-sources': {
        if (Q.busy) return; Q.busy = true; if (el) el.disabled = true;
        Q.editor = null; renderOverlay();
        try {
          try {
            const ctx = await api(apiPath('/context'), { method: 'POST', json: { refresh: false } });
            if (ctx.project) Q.project = ctx.project;
          } catch (ctxErr) { /* existing brief/references remain usable */ }
          await api(apiPath('/jobs'), { method: 'POST', json: { kind: 'starters', guidance: '' } });
          Q.notice = { kind: 'good', keep: true, text: 'Started one image-generation job for this chapter only.' };
          await refreshProject(); Q.pollSig = ''; schedulePoll();
        } catch (err) { fail(err); renderMain(); } finally { Q.busy = false; } return;
      }
      case 'cancel-job': { const r = await api('/api/iconlab/jobs/' + encodeURIComponent(el.dataset.id) + '/cancel', { method: 'POST', json: {} }); if (r.engine) { Q.engine = r.engine; Q.engSig = ''; } await refreshProject(); schedulePoll(); return; }
      case 'resume-job': { const r = await api('/api/iconlab/jobs/' + encodeURIComponent(el.dataset.id) + '/resume', { method: 'POST', json: {} }); if (r.engine) { Q.engine = r.engine; Q.engSig = ''; } await refreshProject(); schedulePoll(); return; }
      case 'open-project-note': openEditor({ mode: 'project-note', title: 'Notes · ' + (p.title || 'Chapter'), text: p.notes || '', sub: 'Saved immediately for this chapter. Continue from any step later.' }); return;
      case 'save-project-note': {
        const val = (($('#qlabEditorText', Q.root) || {}).value || '').trim();
        try {
          const a = await api(apiPath(''), { method: 'PATCH', json: { notes: val } });
          Q.editor = null; applyProject(a.project, true);
          Q.notice = { kind: 'good', keep: true, text: 'Chapter notes saved.' }; renderNotice();
        } catch (err) { fail(err, true); }
        return;
      }
      case 'choose-ref-files': { const inp = $('#qlabRefFile', Q.root); if (inp) inp.click(); return; }
      case 'add-ref-url': openEditor({ mode: 'refurl', title: 'Add image from a web address', url: '' }); return;
      case 'refurl-submit': { const inp = $('#qlabRefUrl', Q.root); await addReferenceUrl(inp ? inp.value : '', true); return; }
      case 'open-ref-crop': {
        const ref = (p.references || []).find((x) => x.id === el.dataset.id); if (!ref) return;
        Q.editor = { mode: 'crop', refId: ref.id, focus: Object.assign({ x: 0.5, y: 0.5, size: 1 }, ref.focus || {}), title: 'Crop / zoom · ' + shortRefName(ref), error: '' };
        renderOverlay(); return;
      }
      case 'crop-save': await cropAction('save'); return;
      case 'crop-as-source': await cropAction('source'); return;
      case 'crop-as-icon': await cropAction('pixel'); return;
      case 'open-note': { const r = p.raws.find((x) => x.id === el.dataset.id); if (r) openEditor({ mode: 'note', rawId: r.id, title: 'Notes · Source ' + r.slot, text: r.feedback || '' }); return; }
      case 'open-rework-source': { const r = p.raws.find((x) => x.id === el.dataset.id); if (r) openEditor({ mode: 'rework-source', rawId: r.id, title: 'Rework with notes · Source ' + r.slot, text: r.feedback || '', sub: 'Your note guides one new version. The current source is kept.' }); return; }
      case 'open-rework-icon': { const c = p.candidates.find((x) => x.id === el.dataset.id); if (c) { const label = c.stageLabel === 'Crisp+ / ink emphasis' ? 'Crisp+' : c.stageLabel; openEditor({ mode: 'rework-icon', rawId: c.rawId, candidateId: c.id, title: 'Rework with notes · ' + label, text: '', sub: 'Tell the local model what to change. The current source and icons stay saved.' }); } return; }
      case 'reject-raw': {
        if (Q.busy || activeJob(p)) return; const r = p.raws.find((x) => x.id === el.dataset.id); if (!r) return; Q.busy = true;
        try {
          const res = await api(apiPath('/raws/' + encodeURIComponent(r.id)), { method: 'PATCH', json: { mark: 'reject' } });
          Q.notice = { kind: 'good', keep: true, text: 'Marked rejected. No new job was started; the image is kept in history. Use Generate new sources when you want another set.' };
          if (res.project) applyProject(res.project, true); else await refreshProject();
          renderAll(); schedulePoll();
        } catch (err) { fail(err); renderAll(); } finally { Q.busy = false; } return;
      }
      case 'reject-icon': {
        if (Q.busy || activeJob(p)) return; const c = p.candidates.find((x) => x.id === el.dataset.id); if (!c) return; Q.busy = true;
        const label = c.stageLabel === 'Crisp+ / ink emphasis' ? 'Crisp+' : (c.stageLabel || 'pixel');
        try {
          const res = await api(apiPath('/candidates/' + encodeURIComponent(c.id)), { method: 'PATCH', json: { rejected: true } });
          Q.notice = { kind: 'good', keep: true, text: 'Marked ' + label + ' rejected. No new job was started; the previous art is kept. Use Rework with notes if you want the model to try again.' };
          if (res.project) applyProject(res.project, true); else await refreshProject();
          renderAll(); schedulePoll();
        } catch (err) { fail(err); renderAll(); } finally { Q.busy = false; } return;
      }
      case 'editor-close': closeEditor(); return;
      case 'save-note': {
        const ed = Q.editor; const val = ($('#qlabEditorText', Q.root) || {}).value || '';
        try { const a = await api(apiPath('/raws/' + encodeURIComponent(ed.rawId)), { method: 'PATCH', json: { feedback: val.trim() } }); Q.editor = null; applyProject(a.project, true); } catch (err) { fail(err, true); } return;
      }
      case 'submit-rework': {
        const ed = Q.editor; const note = (($('#qlabEditorText', Q.root) || {}).value || '').trim();
        if (!note) { ed.error = 'Add a note first.'; renderOverlay(); return; }
        let feedback = note;
        if (ed.mode === 'rework-icon') { const c = p.candidates.find((x) => x.id === ed.candidateId) || {}; feedback = 'Rework the ' + (c.stageLabel === 'Crisp+ / ink emphasis' ? 'Crisp+' : (c.stageLabel || 'pixel')) + ' (' + (c.palette === 'vivid' ? 'Vivid' : 'Classic') + ') option. Feedback: ' + note; }
        if (ed.mode === 'rework-source') { const r = p.raws.find((x) => x.id === ed.rawId); if (r && note !== (r.feedback || '').trim()) { try { await api(apiPath('/raws/' + encodeURIComponent(ed.rawId)), { method: 'PATCH', json: { feedback: note } }); } catch (err) { fail(err, true); return; } } }
        try { await api(apiPath('/jobs'), { method: 'POST', json: { kind: 'refine', rawId: ed.rawId, feedback: feedback } }); Q.editor = null; Q.busy = false; await refreshProject(); Q.pollSig = ''; schedulePoll(); }
        catch (err) { fail(err, true); } return;
      }
      case 'open-publish': {
        const board = await api('/api/iconlab/publish'); Q.publish = board;
        if (!board.counts || !board.counts.readyToPublish) { notice('No accepted icons are waiting to publish.', 'good'); return; }
        openEditor({ mode: 'publish', title: 'Publish accepted icons to Yoto?' }); return;
      }
      case 'publish-confirm': {
        const chk = $('#qlabConfirmPublish', Q.root);
        if (!chk || !chk.checked) { notice('Tick the confirmation first. Nothing was sent.'); return; }
        const ids = ((Q.publish || {}).readyProjectIds || []).slice();
        if (!ids.length) { closeEditor(); return; }
        const btn = $('#qlabPublishGo', Q.root);
        if (btn) { btn.disabled = true; btn.textContent = 'Publishing ' + ids.length + ' icons…'; }
        try {
          const res = await api('/api/iconlab/publish/apply', { method: 'POST', json: { projectIds: ids, confirm: true } });
          Q.publish = res.publish || Q.publish; Q.editor = null;
          const errs = res.errors || [];
          const summary = 'Published ' + res.appliedCount + ' accepted icon' + (res.appliedCount === 1 ? '' : 's') + ' to Yoto. Old icons were backed up for rollback.'
            + (errs.length ? ' ' + errs.length + ' could not be published: ' + errs[0].error : '');
          await loadIndex();
          Q.notice = { kind: errs.length ? 'err' : 'good', keep: true, text: summary };
          renderAll();
        } catch (err) { fail(err, true); }
        return;
      }
      case 'open-approve': openEditor({ mode: 'approve', title: 'Replace on Yoto?' }); return;
      case 'approve-submit': {
        const chk = $('#qlabConfirmSize', Q.root), inp = $('#qlabConfirmTitle', Q.root);
        try { const a = await api(apiPath('/approve'), { method: 'POST', json: { candidateId: (p.winner || {}).candidateId || '', confirmTitle: inp ? inp.value : '', confirmCardSize: !!(chk && chk.checked) } }); Q.editor = null; applyProject(a.project, true); } catch (err) { fail(err, true); } return;
      }
      case 'reopen-approval': { try { Q.editor = null; applyProject((await api(apiPath('/reopen'), { method: 'POST', json: {} })).project, true); } catch (err) { fail(err); } return; }
      case 'apply': { try { applyProject((await api(apiPath('/apply'), { method: 'POST', json: {} })).project, true); } catch (err) { fail(err); } return; }
      case 'rollback': { try { applyProject((await api(apiPath('/rollback'), { method: 'POST', json: {} })).project, true); } catch (err) { fail(err); } return; }
      case 'keep-original': { try { applyProject((await api(apiPath('/decision'), { method: 'POST', json: { kind: 'keep_original', reason: 'Kept original from Final card' } })).project, true); } catch (err) { fail(err); } return; }
      case 'reopen': { try { applyProject((await api(apiPath('/reopen'), { method: 'POST', json: {} })).project, true); } catch (err) { fail(err); } return; }
      default: return;
    }
  }

  function onClick(e) {
    if (!Q.root) return;
    if (e.target && e.target.classList && e.target.classList.contains('qlab-overlay')) { closeEditor(); return; }
    const el = e.target && e.target.closest ? e.target.closest('[data-q]') : null;
    // Form controls inside a dialog (checkboxes, range sliders, text fields)
    // have no data-q of their own.  Never mistake the outer data-q="overlay"
    // for an action or preventDefault their native interaction.
    if (!el || !Q.root.contains(el) || el.classList.contains('qlab-overlay')) return;
    e.preventDefault();
    action(el.dataset.q, el).catch((err) => fail(err));
  }
  function onChange(e) {
    const t = e.target; if (!t) return;
    if (t.id === 'qlabRefFile') {
      const files = Array.from(t.files || []); t.value = '';
      if (Q.project) uploadReferenceFiles(files, 'Added from a file on this PC');
      return;
    }
    if (t.id === 'qlabKeepWarm') { setWarm(t.checked).catch((err) => fail(err)); return; }
    if (t.id === 'qlabConfirmPublish') {
      const btn = $('#qlabPublishGo', Q.root);
      if (btn) btn.disabled = !t.checked;
      return;
    }
    if (t.dataset && t.dataset.selectBook !== undefined) {
      const col = t.dataset.selectBook, set = selectedCollections(), i = set.indexOf(col);
      if (t.checked && i < 0) set.push(col);
      if (!t.checked && i >= 0) set.splice(i, 1);
      const q = Object.assign({}, queueState(), { selected: set });
      Q.queue = q;
      saveQueueChanges({ selected: set });
      return;
    }
    if (t.dataset && t.dataset.libCard !== undefined) {
      const ed = Q.editor; if (!ed || ed.mode !== 'library' || ed.batchBusy) return;
      const set = new Set(ed.selected || []);
      if (t.checked) set.add(t.dataset.libCard); else set.delete(t.dataset.libCard);
      ed.selected = Array.from(set); updateLibraryChrome(ed);
      return;
    }
    if (!Q.project) return;
    if (t.dataset && t.dataset.refActive) { patchReferenceActive(t.dataset.refActive, t.checked); return; }
    if (t.dataset.q === 'round') {
      const rnd = Number(t.value);
      patched(Q.project, { step: 'sources', round: rnd, sourceWinnerId: '' }).then((a) => applyProject(a.project, true)).catch((err) => fail(err));
    }
  }
  function onInput(e) {
    const t = e.target; if (!t) return;
    if (t.id === 'qlabSearch') { Q.query = t.value || ''; renderSideList(); }
    else if (t.id === 'qlabLibSearch' && Q.editor && Q.editor.mode === 'library') {
      Q.editor.query = t.value || '';
      const rows = $('#qlabLibRows', Q.root); if (rows) rows.innerHTML = libraryRowsHtml(Q.editor);
      updateLibraryChrome(Q.editor);
    }
    else if (Q.editor && Q.editor.mode === 'crop' && ['qlabCropZoom', 'qlabCropX', 'qlabCropY'].includes(t.id)) {
      readCropFocus(); paintCropPreview();
    }
  }
  function onRootKeyDown(e) {
    if (e.target && e.target.dataset && e.target.dataset.q === 'select-source' && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); action('select-source', e.target).catch((err) => fail(err)); }
    if (Q.editor && Q.editor.mode === 'refurl' && e.target && e.target.id === 'qlabRefUrl' && e.key === 'Enter') { e.preventDefault(); action('refurl-submit', e.target).catch((err) => fail(err, true)); }
  }
  function onDocKey(e) {
    if (!Q.root || !Q.root.isConnected) return;
    if (Q.editor) {
      if (e.key === 'Escape') { e.preventDefault(); e.stopImmediatePropagation(); closeEditor(); }
      else if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
        const mode = Q.editor.mode;
        let act = '';
        if (mode === 'approve') act = 'approve-submit';
        else if (mode === 'note') act = 'save-note';
        else if (mode === 'project-note') act = 'save-project-note';
        else if (mode === 'rework-source' || mode === 'rework-icon') act = 'submit-rework';
        else if (mode === 'refurl') act = 'refurl-submit';
        if (act) { e.preventDefault(); action(act, Q.root).catch((err) => fail(err, true)); }
      }
      return;
    }
    if (e.defaultPrevented || e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return;
    if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return;
    const t = e.target; const tag = (t && t.tagName) || '';
    if (/^(INPUT|TEXTAREA|SELECT)$/.test(tag) || (t && t.isContentEditable)) return;
    e.preventDefault(); e.stopPropagation();
    navigate(e.key === 'ArrowDown' ? 1 : -1);
  }
  function onWheel(e) {
    if (Q.editor) {
      if (Q.editor.mode === 'crop' && e.target && e.target.closest && e.target.closest('#qlabCropStage')) {
        e.preventDefault();
        const f = Q.editor.focus || { x: 0.5, y: 0.5, size: 1 };
        f.size = clampNumber(f.size + (e.deltaY < 0 ? 0.04 : -0.04), 0.15, 1);
        const zi = $('#qlabCropZoom', Q.root); if (zi) zi.value = String(f.size);
        paintCropPreview();
      }
      return;
    }
    if (!Q.project) return;
    const t = e.target; if (t && t.closest && t.closest('input,textarea,select')) return;
    if (Math.abs(e.deltaY) <= Math.abs(e.deltaX) || Math.abs(e.deltaY) < 1) return;
    e.preventDefault();
    const now = Date.now();
    if (now < Q.wheelAt) return;
    Q.wheelSum += e.deltaY;
    if (Math.abs(Q.wheelSum) < 28) return;
    const dir = Q.wheelSum > 0 ? 1 : -1; Q.wheelSum = 0; Q.wheelAt = now + 420;
    navigate(dir);
  }

  function canDropReference() {
    return !!(Q.root && Q.root.isConnected && Q.screen === 'work' && Q.project && !Q.editor && effectiveStep(Q.project) === 'sources');
  }
  function onDragEnter(e) {
    if (!canDropReference()) return;
    e.preventDefault(); Q.dragDepth += 1; Q.root.classList.add('qlab-dropping');
  }
  function onDragOver(e) {
    if (!canDropReference()) return;
    e.preventDefault();
    try { if (e.dataTransfer) e.dataTransfer.dropEffect = 'copy'; } catch (err) { /* ignore */ }
  }
  function onDragLeave(e) {
    if (!Q.root) return;
    Q.dragDepth = Math.max(0, Q.dragDepth - 1);
    if (Q.dragDepth === 0) Q.root.classList.remove('qlab-dropping');
  }
  function onDrop(e) {
    if (!canDropReference()) return;
    e.preventDefault(); Q.dragDepth = 0; Q.root.classList.remove('qlab-dropping');
    const dt = e.dataTransfer; if (!dt) return;
    const files = Array.from(dt.files || []);
    if (files.length) { uploadReferenceFiles(files, 'Dropped into Icon Lab from the web or this PC'); return; }
    const html = dt.getData('text/html') || '';
    const srcMatch = html.match(/<img[^>]+src=["']([^"']+)["']/i);
    const uri = String(dt.getData('text/uri-list') || dt.getData('text/plain') || '').trim().split(/\r?\n/).find((line) => line && !line.startsWith('#'));
    const url = srcMatch ? srcMatch[1] : uri;
    if (url && isHttpUrl(url)) addReferenceUrl(url, false);
    else notice('That drop had no image file or image address. Drag the picture itself, or use image URL / paste it.');
  }
  function onPaste(e) {
    if (!canDropReference()) return;
    const t = e.target, tag = (t && t.tagName) || '';
    if (/^(INPUT|TEXTAREA|SELECT)$/.test(tag) || (t && t.isContentEditable)) return;
    const cd = e.clipboardData; if (!cd) return;
    let files = Array.from(cd.files || []).filter((f) => String(f.type || '').startsWith('image/'));
    if (!files.length && cd.items) {
      for (const item of Array.from(cd.items)) {
        if (item.kind === 'file' && String(item.type || '').startsWith('image/')) {
          const f = item.getAsFile(); if (f) files.push(f);
        }
      }
    }
    if (files.length) { e.preventDefault(); uploadReferenceFiles(files, 'Pasted from the clipboard'); return; }
    const text = String(cd.getData('text/plain') || '').trim();
    if (isHttpUrl(text)) { e.preventDefault(); addReferenceUrl(text, false); }
  }
  function onPointerDown(e) {
    const ed = Q.editor; if (!ed || ed.mode !== 'crop') return;
    const stage = e.target && e.target.closest ? e.target.closest('#qlabCropStage') : null; if (!stage) return;
    const ref = currentCropRef(); if (!ref) return;
    e.preventDefault();
    const iw = Number((ref.dimensions || [])[0]) || 1, ih = Number((ref.dimensions || [])[1]) || 1;
    Q.cropDrag = { startX: e.clientX, startY: e.clientY, focus: { x: ed.focus.x, y: ed.focus.y, size: ed.focus.size }, iw: iw, ih: ih, W: stage.clientWidth || 340 };
    try { stage.setPointerCapture(e.pointerId); } catch (err) { /* ignore */ }
  }
  function onPointerMove(e) {
    const d = Q.cropDrag, ed = Q.editor; if (!d || !ed || ed.mode !== 'crop') return;
    const side = Math.min(d.iw, d.ih) * d.focus.size;
    ed.focus.x = clampNumber(d.focus.x - ((e.clientX - d.startX) / d.W) * (side / d.iw), 0, 1);
    ed.focus.y = clampNumber(d.focus.y - ((e.clientY - d.startY) / d.W) * (side / d.ih), 0, 1);
    const xi = $('#qlabCropX', Q.root), yi = $('#qlabCropY', Q.root);
    if (xi) xi.value = String(ed.focus.x); if (yi) yi.value = String(ed.focus.y);
    paintCropPreview();
  }
  function onPointerUp() { Q.cropDrag = null; }

  /* ------------------------------------------------------------------ */
  /* mount                                                              */
  /* ------------------------------------------------------------------ */

  function mount(host, opts) {
    opts = opts || {};
    if (!host) return;
    if (Q.root && Q.host === host && Q.root.parentNode === host) return;
    unmount();
    Q.host = host; Q.prefer = opts.preferProject || '';
    const root = document.createElement('div'); root.className = 'qlab';
    root.innerHTML = '<aside class="qlab-side" id="qlabSide"></aside><main class="qlab-main" id="qlabMain"></main><div id="qlabOverlay"></div>';
    host.appendChild(root); Q.root = root;
    root.addEventListener('click', onClick); root.addEventListener('change', onChange); root.addEventListener('input', onInput); root.addEventListener('keydown', onRootKeyDown); root.addEventListener('wheel', onWheel, { passive: false });
    root.addEventListener('dragenter', onDragEnter); root.addEventListener('dragover', onDragOver); root.addEventListener('dragleave', onDragLeave); root.addEventListener('drop', onDrop);
    root.addEventListener('pointerdown', onPointerDown);
    document.addEventListener('keydown', onDocKey, true);
    document.addEventListener('pointermove', onPointerMove);
    document.addEventListener('pointerup', onPointerUp);
    document.addEventListener('paste', onPaste);
    renderAll(); loadIndex();
  }
  function unmount() {
    document.removeEventListener('keydown', onDocKey, true);
    document.removeEventListener('pointermove', onPointerMove);
    document.removeEventListener('pointerup', onPointerUp);
    document.removeEventListener('paste', onPaste);
    if (Q.pollTimer) { clearTimeout(Q.pollTimer); Q.pollTimer = null; }
    if (Q.root && Q.root.parentNode) Q.root.parentNode.removeChild(Q.root);
    Q.root = null; Q.host = null; Q.projects = []; Q.books = []; Q.engine = null; Q.selectedId = ''; Q.project = null;
    Q.queue = null; Q.research = null; Q.expanded = {}; Q.queueBusy = false; Q.refBusy = false; Q.cropDrag = null; Q.dragDepth = 0; Q.globalPollSig = ''; Q.pollBusy = false; Q.importBatch = null; Q.features = {};
    Q.screen = 'books'; Q.book = '';
    Q.loading = false; Q.token++; Q.pollSig = ''; Q.engSig = ''; Q.editor = null; Q.notice = null; Q.busy = false; Q.warmBusy = false; Q.query = ''; Q.wheelAt = 0; Q.wheelSum = 0; Q.publish = null;
  }
  function renderAll() {
    if (!alive()) return;
    renderSide(); renderMain(); renderOverlay();
  }

  YM.IconLab = { mount, unmount, isMounted: () => !!(Q.root && Q.root.isConnected), _state: () => Q };
})(window.YM);
