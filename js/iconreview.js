/* Michael Yoto Maker — pixel icon review library.
 *
 * The icon studio's second mode: every staged 16x16 icon in the icon foundry
 * library, shown next to the picture-book page or chapter summary that
 * explains it. Icons have short codes — book letter + icon number, a1, a2,
 * b1, b2 — so you can say "improve b3" and we both know exactly which one.
 *
 * This view is read-only. It reads /api/icons/library and lazily fetches one
 * book's detail at a time; the server owns the files and code assignments.
 */
(function (YM) {
  'use strict';

  const $ = YM.$;
  const $$ = YM.$$;
  const esc = YM.esc;
  const clamp = YM.clamp;

  const SIZE_KEY = 'ym.iconReview.iconSize';
  const MIN_ICON = 32;
  const MAX_ICON = 320;
  const DEFAULT_ICON = 64;
  const LB_MIN = 64;
  const LB_MAX = 640;
  const CHANGE_ZOOM_KEY = 'ym.iconReview.changeZoom';
  const CHANGE_SLOT_IDS = ['original', 'a', 'b', 'c', 'd'];

  let S = null;
  let standaloneModal = null;

  /* ------------------------------------------------------------------ */
  /* lifecycle                                                          */
  /* ------------------------------------------------------------------ */

  function loadSize() {
    try {
      const n = Number(localStorage.getItem(SIZE_KEY));
      if (n >= MIN_ICON && n <= MAX_ICON) return Math.round(n);
    } catch (e) { /* storage may be unavailable */ }
    return DEFAULT_ICON;
  }

  function saveSize(n) {
    try { localStorage.setItem(SIZE_KEY, String(n)); } catch (e) { /* ignore */ }
  }

  function loadChangeZoom() {
    const out = {};
    try {
      const raw = JSON.parse(localStorage.getItem(CHANGE_ZOOM_KEY) || '{}');
      if (raw && typeof raw === 'object') {
        Object.keys(raw).forEach((code) => {
          const n = Number(raw[code]);
          if (Number.isFinite(n) && n >= MIN_ICON && n <= MAX_ICON) out[code] = Math.round(n);
        });
      }
    } catch (e) { /* storage may be unavailable */ }
    return out;
  }

  function saveChangeZoom() {
    if (!S) return;
    try { localStorage.setItem(CHANGE_ZOOM_KEY, JSON.stringify(S.changeZoom || {})); } catch (e) { /* ignore */ }
  }

  /**
   * Mount the review library inside `host`. Safe to call again for the same
   * host (switching studio modes keeps the selected book, search and zoom).
   */
  function mount(host, opts) {
    opts = opts || {};
    if (!host) return;
    if (S && S.root && S.root.parentNode === host) return;
    unmount();

    // Pixel icons / “Review art vs. sources” is now the focused Icon Lab
    // workspace, not the old multi-purpose library browser.  The archived
    // library and potential-changes screens remain in this file only as an
    // explicit compatibility API (opts.mode = 'library' | 'changes'); no
    // normal button opens them, so old Scrooge / Unfortunate Events batches
    // can never leak into (or be mistaken for) the active design studio.
    const canLab = !!(YM.IconLab && typeof YM.IconLab.mount === 'function');
    const legacyExplicit = opts.mode === 'library' || opts.mode === 'changes';
    if (canLab && !legacyExplicit) {
      const labHost = document.createElement('div');
      labHost.className = 'icr-lab-only';
      labHost.id = 'icrLabOnlyHost';
      host.appendChild(labHost);
      S = { host, root: labHost, mainEl: null, preferJob: opts.preferJob || '', mode: 'lab',
            searchTimer: null, noteTimers: null, light: null, rlight: null, prompt: null };
      document.addEventListener('keydown', onDocKey, true);
      YM.IconLab.mount(labHost, { preferProject: opts.preferProject || opts.preferJob || '', standalone: true });
      return;
    }

    const explicitModes = ['library', 'changes', 'lab'];
    const startMode = explicitModes.includes(opts.mode)
      ? (opts.mode === 'lab' && !canLab ? 'library' : opts.mode)
      : (canLab ? 'lab' : (opts.preferJob ? 'library' : 'auto'));
    S = {
      host,
      root: null,
      mainEl: null,
      preferJob: opts.preferJob || '',
      index: null,
      books: [],
      book: null,
      cache: new Map(),
      query: '',
      pagesOnly: false,
      iconSize: loadSize(),
      view: 'all',
      selectedJob: '',
      token: 0,
      searchTimer: null,
      light: null,
      mode: startMode,
      review: null,
      reviewLoaded: false,
      reviewLoading: false,
      batch: null,
      section: 'all',
      changeZoom: loadChangeZoom(),
      rlight: null,
      decisions: {},
      decisionToken: {},
      decisionSaving: {},
      noteTimers: new Map(),
      prompt: null,
    };

    const root = document.createElement('div');
    root.className = 'icr';
    root.innerHTML = `
      <div class="icr-bar">
        <div class="icr-modes" role="tablist" aria-label="Icon review mode">
          <button type="button" class="icr-mode" id="icrModeLibrary" data-icr="mode-library" role="tab" aria-selected="false">Icon library</button>
          <button type="button" class="icr-mode" id="icrModeChanges" data-icr="mode-changes" role="tab" aria-selected="false">Potential changes <span class="icr-modecount" id="icrChangeCount"></span></button>
          <button type="button" class="icr-mode icr-modelab" id="icrModeLab" data-icr="mode-lab" role="tab" aria-selected="false">Icon Lab <span class="icr-modelabtag">Design studio</span></button>
        </div>
        <div class="icr-searchbox">
          <svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="11" cy="11" r="6.4" fill="none" stroke="currentColor" stroke-width="1.9"/><path d="m16 16 4 4" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"/></svg>
          <input id="icrSearch" type="search" autocomplete="off" spellcheck="false"
            placeholder="Search books, or type a code and press Enter (a1, b2)…"
            aria-label="Search books or jump to an icon code">
          <button type="button" class="icr-searchclear hidden" id="icrClear" data-icr="clear-search" title="Clear search" aria-label="Clear search">×</button>
        </div>
        <span class="icr-jumpmsg" id="icrJumpMsg" role="status"></span>
        <div class="icr-zoomctl" role="group" aria-label="Icon size">
          <span class="icr-zlabel" id="icrZoomLabel">Icon size</span>
          <button type="button" class="icr-zbtn" data-icr="zoom-out" title="Smaller icons">−</button>
          <input type="range" id="icrSize" min="${MIN_ICON}" max="${MAX_ICON}" step="8"
            value="${S.iconSize}" aria-label="Size of every icon in pixels">
          <button type="button" class="icr-zbtn" data-icr="zoom-in" title="Larger icons">+</button>
          <output class="icr-zval" id="icrSizeVal">${S.iconSize} px</output>
          <button type="button" class="icr-zreset" data-icr="zoom-reset" title="Reset icon size to ${DEFAULT_ICON}px">Reset</button>
        </div>
      </div>
      <div class="icr-body">
        <aside class="icr-side" aria-label="Books and review sections">
          <div class="icr-side-head">
            <span class="icr-side-title"><span id="icrSideTitle">Books</span> <span class="icr-count" id="icrBookCount"></span></span>
            <label class="icr-pagesonly" id="icrPagesOnlyWrap" title="Only books that have picture-book page images">
              <input type="checkbox" id="icrPagesOnly"> Pages only
            </label>
          </div>
          <div class="icr-booklist" id="icrBookList" role="listbox" aria-label="Books"></div>
        </aside>
        <section class="icr-main" id="icrMain" aria-live="polite"></section>
      </div>
      <div class="icr-lab-host hidden" id="icrLabHost"></div>
      <div class="icr-lightbox hidden" id="icrLightbox" role="dialog" aria-modal="true" aria-label="Icon comparison"></div>
      <div class="icr-promptdlg hidden" id="icrPromptDlg" role="dialog" aria-modal="true" aria-label="Rework prompt"></div>`;
    host.appendChild(root);
    S.root = root;
    S.mainEl = $('#icrMain', root);
    root.style.setProperty('--icr-icon', S.iconSize + 'px');

    root.addEventListener('click', onRootClick);
    root.addEventListener('input', onRootInput);
    root.addEventListener('change', onRootChange);
    root.addEventListener('keydown', onRootKeyDown);
    document.addEventListener('keydown', onDocKey, true);
    syncModeChrome();
    setBookCount();
    loadLibrary();
    loadReviews();
  }

  function unmount() {
    document.removeEventListener('keydown', onDocKey, true);
    const owner = S;
    if (owner) {
      if (YM.IconLab && typeof YM.IconLab.unmount === 'function') {
        try { YM.IconLab.unmount(); } catch (e) { /* keep old review cleanup running */ }
      }
      if (owner.searchTimer) clearTimeout(owner.searchTimer);
      if (owner.noteTimers) {
        owner.noteTimers.forEach((timer, code) => {
          clearTimeout(timer);
          sendDecision(owner, code, decisionPayload(owner, code));
        });
        owner.noteTimers.clear();
      }
      if (owner.root && owner.root.parentNode) owner.root.parentNode.removeChild(owner.root);
    }
    S = null;
  }

  function isMounted() {
    return !!(S && S.root && S.root.isConnected);
  }

  /**
   * Open Icon Lab as its own focused modal. Used by every Pixel icons /
   * Review art vs. sources entry point (Home, My Cards, Yoto Library and the
   * icon studio).  It mounts only the project workflow — never the legacy
   * staged-icon browser or old potential-change batches.
   */
  function openStandalone(opts) {
    opts = opts || {};
    if (!YM.UI || !YM.UI.modal) return null;
    if (standaloneModal) {
      try { standaloneModal.close(); } catch (e) { /* already gone */ }
      standaloneModal = null;
    }
    const m = YM.UI.modal({
      title: 'Icon Lab',
      subtitle: 'See what is on Yoto · publish ready icons · edit safely',
      wide: true,
      dismissable: true,
      body: `<div class="px-studio px-review-standalone"><div class="px-reviewpane" id="pxReviewPane"></div></div>`,
      footer: `<span class="px-foot-note">Pick a book · then ↑ ↓ or scroll between chapters · your place is saved</span>
        <button class="btn" data-close>Close</button>`,
      onClose: () => {
        if (standaloneModal === m) standaloneModal = null;
        unmount();
      },
    });
    if (m.backdrop) m.backdrop.classList.add('px-backdrop');
    m.root.classList.add('px-modal', 'px-reviewing');
    standaloneModal = m;
    const host = m.root.querySelector('#pxReviewPane');
    if (host) mount(host, { preferProject: opts.preferProject || opts.preferJob || '', preferJob: opts.preferJob || '' });
    return m;
  }

  /* ------------------------------------------------------------------ */
  /* data                                                               */
  /* ------------------------------------------------------------------ */

  async function fetchJson(url) {
    const res = await fetch(url, { cache: 'no-store' });
    let data = null;
    try { data = await res.json(); } catch (e) { /* not JSON */ }
    if (!res.ok) throw new Error((data && data.error) || `Request failed (${res.status})`);
    return data;
  }

  function reviewAvailable(owner) {
    return !!(owner && owner.review && owner.review.available
      && Array.isArray(owner.review.batches) && owner.review.batches.length);
  }

  async function loadLibrary() {
    if (!S || S.index) return;
    const owner = S;
    if (owner.mode === 'library' || owner.mode === 'auto') {
      setMain(stateHtml('Loading the icon library…', 'Reading every book and icon code.'));
    }
    setBookCount();
    try {
      let data;
      try {
        data = await fetchJson('/api/icons/library/gallery');
      } catch (galleryErr) {
        // Older server: fall back to the book index and open one book.
        data = await fetchJson('/api/icons/library');
        data.noGallery = true;
      }
      if (S !== owner) return;
      owner.index = data;
      owner.books = Array.isArray(data.books) ? data.books : [];
      if (!owner.books.length) {
        setBookCount();
        if (owner.mode === 'library' || (owner.mode === 'auto' && owner.reviewLoaded && !reviewAvailable(owner))) {
          setBookListMessage('No books');
          setMain(unavailableHtml(data));
        }
        return;
      }
      const hasIcons = owner.books.some((b) => Array.isArray(b.icons));
      const preferred = owner.preferJob && owner.books.find((b) => b.job === owner.preferJob);
      if (owner.mode === 'auto' && owner.reviewLoaded) {
        owner.mode = reviewAvailable(owner) ? 'changes' : 'library';
        syncModeChrome();
      }
      if (owner.mode === 'library') {
        renderBookList();
        if (!hasIcons || data.noGallery) {
          // Compatibility path for an older server without /gallery.
          await selectBook((preferred || owner.books[0]).job);
        } else if (preferred) {
          await selectBook(preferred.job);
        } else {
          selectAll();
        }
      } else if (owner.mode === 'changes') {
        renderChangeList();
        setBookCount();
        if (!owner.rlight && !S.light) renderChanges();
      }
    } catch (err) {
      if (S !== owner) return;
      if (owner.mode === 'library' || (owner.mode === 'auto' && !reviewAvailable(owner))) {
        setBookListMessage('Could not load');
        setMain(errorHtml(err && err.message ? err.message : 'Could not load the icon library.'));
      }
    }
  }

  async function loadReviews() {
    if (!S || S.reviewLoaded || S.reviewLoading) return;
    const owner = S;
    owner.reviewLoading = true;
    try {
      const data = await fetchJson('/api/icons/library/reviews');
      if (S !== owner) return;
      owner.review = (data && Array.isArray(data.batches)) ? data : { available: false, batches: [] };
      owner.reviewLoaded = true;
      owner.reviewLoading = false;
      owner.batch = owner.review.batches[0] || null;
      owner.decisions = {};
      if (owner.batch && owner.batch.decisions && typeof owner.batch.decisions === 'object') {
        Object.keys(owner.batch.decisions).forEach((code) => {
          const rec = owner.batch.decisions[code];
          if (rec && typeof rec === 'object') owner.decisions[code] = Object.assign({}, rec);
        });
      }
      updateChangeCount();
      if (owner.mode === 'auto') {
        if (owner.batch) {
          owner.mode = 'changes';
          syncModeChrome();
          renderChangeList();
          setBookCount();
          renderChanges();
        } else {
          owner.mode = 'library';
          syncModeChrome();
          renderBookList(true);
          if (owner.index) {
            if (owner.books.length) {
              if (owner.view === 'book' && owner.selectedJob) selectBook(owner.selectedJob);
              else selectAll();
            } else {
              setMain(unavailableHtml(owner.index));
            }
          }
        }
      } else if (owner.mode === 'changes') {
        if (owner.batch) {
          renderChangeList();
          setBookCount();
          renderChanges();
        } else {
          setMode('library');
          setJumpMsg('No staged change review batches yet.', '');
        }
      }
    } catch (err) {
      if (S !== owner) return;
      owner.reviewLoaded = true;
      owner.reviewLoading = false;
      owner.review = { available: false, batches: [] };
      if (owner.mode === 'auto' || owner.mode === 'changes') {
        setMode('library');
        setJumpMsg('Could not load potential changes.', 'bad');
      }
    }
  }

  function selectAll(opts) {
    if (!S) return;
    opts = opts || {};
    S.view = 'all';
    S.selectedJob = '';
    S.book = null;
    S.token++;
    renderBookList();
    renderGallery();
    if (opts.top !== false && S.mainEl) S.mainEl.scrollTop = 0;
  }

  function selectBook(job, opts) {
    opts = opts || {};
    if (!S || !job) return Promise.resolve();
    const owner = S;
    const token = ++owner.token;
    owner.view = 'book';
    owner.selectedJob = job;
    renderBookList();
    const cached = owner.cache.get(job);
    if (cached) {
      owner.book = cached;
      renderBook();
      if (opts.top !== false && owner.mainEl) owner.mainEl.scrollTop = 0;
      return Promise.resolve(cached);
    }
    setMain(stateHtml('Loading icons and source notes…', 'One book at a time.'));
    return fetchJson('/api/icons/library/book/' + encodeURIComponent(job))
      .then((data) => {
        if (S !== owner || token !== owner.token) return null;
        owner.book = data;
        owner.cache.set(job, data);
        renderBook();
        if (owner.mainEl) owner.mainEl.scrollTop = 0;
        return data;
      })
      .catch((err) => {
        if (S !== owner || token !== owner.token) return null;
        setMain(errorHtml(err && err.message ? err.message : 'Could not load that book.'));
        return null;
      });
  }

  /* ------------------------------------------------------------------ */
  /* potential changes: mode switch + data helpers                      */
  /* ------------------------------------------------------------------ */

  function updateChangeCount() {
    if (!S || !S.root) return;
    const el = $('#icrChangeCount', S.root);
    if (!el) return;
    el.textContent = S.batch && S.batch.itemCount ? String(S.batch.itemCount) : '';
  }

  function syncModeChrome() {
    if (!S || !S.root) return;
    const mode = S.mode === 'library' ? 'library' : (S.mode === 'lab' ? 'lab' : 'changes');
    const lib = $('#icrModeLibrary', S.root);
    const chg = $('#icrModeChanges', S.root);
    const lab = $('#icrModeLab', S.root);
    if (lib) {
      lib.classList.toggle('on', mode === 'library');
      lib.setAttribute('aria-selected', mode === 'library' ? 'true' : 'false');
    }
    if (chg) {
      chg.classList.toggle('on', mode === 'changes');
      chg.setAttribute('aria-selected', mode === 'changes' ? 'true' : 'false');
    }
    if (lab) {
      lab.classList.toggle('on', mode === 'lab');
      lab.setAttribute('aria-selected', mode === 'lab' ? 'true' : 'false');
    }
    const reviewingLab = mode === 'lab';
    const body = $('.icr-body', S.root);
    const labHost = $('#icrLabHost', S.root);
    if (body) body.classList.toggle('hidden', reviewingLab);
    if (labHost) labHost.classList.toggle('hidden', !reviewingLab);
    ['.icr-searchbox', '.icr-zoomctl', '#icrJumpMsg'].forEach((selector) => {
      const el = $(selector, S.root);
      if (el) el.classList.toggle('hidden', reviewingLab);
    });
    if (reviewingLab) {
      if (labHost && YM.IconLab && typeof YM.IconLab.mount === 'function') {
        YM.IconLab.mount(labHost, { preferProject: S.preferJob || '' });
      }
      return;
    }
    const side = $('#icrSideTitle', S.root);
    if (side) side.textContent = mode === 'library' ? 'Books' : 'Review sections';
    const pagesWrap = $('#icrPagesOnlyWrap', S.root);
    if (pagesWrap) pagesWrap.hidden = mode !== 'library';
    const zlabel = $('#icrZoomLabel', S.root);
    if (zlabel) zlabel.textContent = mode === 'library' ? 'Icon size' : 'Default size';
    const search = $('#icrSearch', S.root);
    const phone = window.innerWidth <= 640;
    if (search) {
      search.placeholder = mode === 'library'
        ? (phone ? 'Search books or a code (a1)…' : 'Search books, or type a code and press Enter (a1, b2)…')
        : (phone ? 'Search icons, books, or notes…' : 'Search changes — code, book, story word, or candidate…');
    }
  }

  function setMode(mode) {
    if (!S) return;
    const next = mode === 'library' ? 'library' : (mode === 'lab' ? 'lab' : 'changes');
    S.mode = next;
    if (S.searchTimer) { clearTimeout(S.searchTimer); S.searchTimer = null; }
    S.query = '';
    const search = $('#icrSearch', S.root);
    if (search) search.value = '';
    const clear = $('#icrClear', S.root);
    if (clear) clear.classList.add('hidden');
    closeLightbox();
    setJumpMsg('', '');
    syncModeChrome();
    if (next === 'lab') return;
    if (YM.IconLab && typeof YM.IconLab.unmount === 'function') {
      try { YM.IconLab.unmount(); } catch (e) { /* ignore */ }
    }
    if (next === 'library') {
      setBookCount();
      renderBookList(true);
      if (S.index) {
        if (S.books.length) {
          if (S.view === 'book' && S.selectedJob) {
            const cached = S.cache.get(S.selectedJob);
            if (cached) { S.book = cached; renderBook(); } else selectBook(S.selectedJob);
          } else {
            selectAll();
          }
        } else {
          setMain(unavailableHtml(S.index));
        }
      } else {
        setMain(stateHtml('Loading the icon library…', 'Reading every book and icon code.'));
        loadLibrary();
      }
    } else if (!S.reviewLoaded) {
      setMain(stateHtml('Loading potential changes…', 'Reading the staged review batch.'));
      loadReviews();
    } else if (S.batch) {
      renderChangeList(true);
      setBookCount();
      renderChanges();
    } else {
      setMain(`<div class="icr-state">
        <h3>No potential changes staged yet</h3>
        <p>Add a <code>review.json</code> and <code>assets/</code> folder under <code>iconlib/review-*</code>, then come back here.</p>
      </div>`);
    }
  }

  /* ------------------------------------------------------------------ */
  /* reviewer decisions: winner, notes, accepted / rework queue         */
  /* ------------------------------------------------------------------ */

  const DECISION_SLOTS = ['original', 'a', 'b', 'c', 'd'];

  function decisionForOwner(owner, code) {
    const rec = owner && owner.decisions
      ? owner.decisions[String(code || '').toLowerCase()]
      : null;
    if (!rec || typeof rec !== 'object') return { winner: '', status: 'pending', note: '', updated: 0 };
    const winner = DECISION_SLOTS.includes(rec.winner) ? rec.winner : '';
    const status = (rec.status === 'accepted' || rec.status === 'rework') ? rec.status : 'pending';
    return {
      winner,
      status,
      note: typeof rec.note === 'string' ? rec.note : '',
      updated: Number(rec.updated) || 0,
    };
  }

  function decisionFor(code) {
    return decisionForOwner(S, code);
  }

  function setLocalDecision(owner, code, patch) {
    if (!owner || !code) return;
    code = String(code).toLowerCase();
    const cur = decisionForOwner(owner, code);
    const next = Object.assign({}, cur, patch || {});
    if (next.status === 'accepted' && !next.winner) next.winner = 'original';
    const note = typeof next.note === 'string' ? next.note : '';
    if (next.status === 'pending' && !next.winner && !note.trim()) {
      delete owner.decisions[code];
    } else {
      owner.decisions[code] = {
        winner: next.winner || '',
        status: next.status || 'pending',
        note,
        updated: cur.updated || 0,
      };
    }
  }

  function decisionPayload(owner, code) {
    const d = decisionForOwner(owner, code);
    return { code, winner: d.winner || '', status: d.status, note: String(d.note || '').trim() };
  }

  function setNoteState(owner, code, text, kind) {
    if (!owner || !owner.root) return;
    let els = [];
    try {
      els = owner.root.querySelectorAll('[data-note-state="' + String(code).toLowerCase() + '"]');
    } catch (e) { return; }
    els.forEach((el) => {
      el.textContent = text || '';
      el.className = 'icr-chg-notestate' + (kind ? ' ' + kind : '');
    });
  }

  function sendDecision(owner, code, payload) {
    if (!owner || !owner.batch) return Promise.resolve(false);
    code = String(code).toLowerCase();
    if (!owner.decisionToken) owner.decisionToken = {};
    const token = (owner.decisionToken[code] || 0) + 1;
    owner.decisionToken[code] = token;
    if (!owner.decisionSaving) owner.decisionSaving = {};
    owner.decisionSaving[code] = true;
    setNoteState(owner, code, 'Saving…', 'saving');
    const url = '/api/icons/library/review/' + encodeURIComponent(owner.batch.id) + '/decision';
    return fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload || {}),
    }).then(async (res) => {
      let data = null;
      try { data = await res.json(); } catch (e) { /* not JSON */ }
      if (!res.ok) throw new Error((data && data.error) || ('Save failed (' + res.status + ')'));
      if (owner.decisionToken[code] !== token) return true;
      owner.decisionSaving[code] = false;
      if (data && Object.prototype.hasOwnProperty.call(data, 'decision')) {
        if (data.decision && typeof data.decision === 'object') {
          if (!owner.decisions[code]) owner.decisions[code] = Object.assign({}, data.decision);
          else owner.decisions[code].updated = Number(data.decision.updated) || owner.decisions[code].updated || 0;
        } else {
          delete owner.decisions[code];
        }
      }
      setNoteState(owner, code, 'Saved', 'saved');
      return true;
    }).catch((err) => {
      if (owner.decisionToken[code] === token) {
        owner.decisionSaving[code] = false;
        setNoteState(owner, code, 'Not saved', 'err');
        if (S === owner) {
          YM.toast('Could not save ' + code.toUpperCase() + ': ' + ((err && err.message) || 'request failed'), 'err', 3200);
        }
      }
      return false;
    });
  }

  function cancelNoteTimer(code) {
    if (!S || !S.noteTimers || !S.noteTimers.has(code)) return;
    clearTimeout(S.noteTimers.get(code));
    S.noteTimers.delete(code);
  }

  function saveDecisionNow(code) {
    if (!S || !code) return Promise.resolve(false);
    return sendDecision(S, code, decisionPayload(S, code));
  }

  function reviewCounts(batch) {
    const items = (batch && Array.isArray(batch.items)) ? batch.items : [];
    const out = { total: items.length, accepted: 0, rework: 0, pending: 0 };
    items.forEach((it) => {
      const st = decisionFor(it.code).status;
      if (st === 'accepted') out.accepted++;
      else if (st === 'rework') out.rework++;
      else out.pending++;
    });
    return out;
  }

  function slotShort(item, slot) {
    if (!slot) return '';
    if (slot === 'original') return 'Original';
    const c = (item.candidates || []).find((x) => x.id === slot);
    return 'Option ' + ((c && c.letter) || slot.toUpperCase());
  }

  function winnerDescription(item, slot) {
    if (!slot) return '';
    if (slot === 'original') return 'Original';
    const info = changeSlotInfo(item, slot);
    return 'Option ' + info.letter + (info.label ? ' — ' + info.label : '');
  }

  function refreshReviewUI() {
    if (!S || !S.root || S.mode === 'library') return;
    const top = S.mainEl ? S.mainEl.scrollTop : 0;
    renderChangeList();
    renderChanges();
    if (S.mainEl) S.mainEl.scrollTop = top;
    if (S.rlight) renderChangeLightbox();
  }

  function pickWinner(code, slot) {
    if (!S) return;
    const item = changeItemByCode(code);
    if (!item) return;
    if (slot !== 'original' && !(item.candidates || []).some((c) => c.id === slot)) return;
    const cur = decisionFor(code);
    if (cur.winner === slot) {
      YM.toast(code.toUpperCase() + ': ' + slotShort(item, slot) + ' is already picked', '', 1300);
      return;
    }
    const nextStatus = cur.status === 'accepted' ? 'pending' : cur.status;
    setLocalDecision(S, code, { winner: slot, status: nextStatus });
    cancelNoteTimer(code);
    refreshReviewUI();
    saveDecisionNow(code);
    YM.toast(code.toUpperCase() + ': ' + slotShort(item, slot) + ' picked as winner', 'good', 1500);
  }

  function toggleAccept(code, slot) {
    if (!S) return;
    const item = changeItemByCode(code);
    if (!item) return;
    const target = slot || '';
    const cur = decisionFor(code);
    if (cur.status === 'accepted' && (!target || cur.winner === target)) {
      setLocalDecision(S, code, { status: 'pending' });
      YM.toast(code.toUpperCase() + ': acceptance removed', '', 1500);
    } else {
      const winner = target || cur.winner || 'original';
      setLocalDecision(S, code, { winner, status: 'accepted' });
      YM.toast(code.toUpperCase() + ': accepted ' + winnerDescription(item, winner), 'good', 1800);
    }
    cancelNoteTimer(code);
    refreshReviewUI();
    saveDecisionNow(code);
  }

  function toggleRework(code, slot) {
    if (!S) return;
    const item = changeItemByCode(code);
    if (!item) return;
    const target = slot || '';
    const cur = decisionFor(code);
    if (cur.status === 'rework' && (!target || cur.winner === target)) {
      setLocalDecision(S, code, { status: 'pending' });
      YM.toast(code.toUpperCase() + ': removed from rework queue', '', 1700);
    } else {
      const winner = target || cur.winner || '';
      setLocalDecision(S, code, { winner, status: 'rework' });
      YM.toast(code.toUpperCase() + ': added to rework queue', '', 1700);
    }
    cancelNoteTimer(code);
    refreshReviewUI();
    saveDecisionNow(code);
  }

  function onNoteInput(t) {
    if (!S || !t) return;
    const code = String(t.dataset.noteCode || '').toLowerCase();
    if (!code) return;
    const value = String(t.value || '');
    const cur = decisionFor(code);
    setLocalDecision(S, code, { note: value });
    S.root.querySelectorAll('textarea[data-note-code="' + code + '"]').forEach((other) => {
      if (other !== t && other.value !== value) other.value = value;
    });
    cancelNoteTimer(code);
    setNoteState(S, code, 'Saving…', 'saving');
    const timer = setTimeout(() => {
      if (!S || !S.noteTimers) return;
      S.noteTimers.delete(code);
      saveDecisionNow(code);
    }, 500);
    S.noteTimers.set(code, timer);
  }

  function flushNote(code) {
    if (!S || !code || !S.noteTimers || !S.noteTimers.has(code)) return;
    cancelNoteTimer(code);
    saveDecisionNow(code);
  }

  function changeSections(batch) {
    const items = (batch && Array.isArray(batch.items)) ? batch.items : [];
    const statusOf = (code) => decisionFor(code).status;
    const reworkItems = items.filter((it) => statusOf(it.code) === 'rework');
    const acceptedItems = items.filter((it) => statusOf(it.code) === 'accepted');
    const pendingItems = items.filter((it) => statusOf(it.code) === 'pending');
    const out = [{
      id: 'all', badge: 'ALL', title: 'All potential changes',
      sub: `${items.length} icons · originals + 4 candidates each`, items,
    }, {
      id: 'rework', badge: 'FIX', title: 'Rework queue',
      sub: `${reworkItems.length} icon${reworkItems.length === 1 ? '' : 's'} to try again`, items: reworkItems,
    }, {
      id: 'accepted', badge: 'OK', title: 'Accepted',
      sub: `${acceptedItems.length} icon${acceptedItems.length === 1 ? '' : 's'} accepted`, items: acceptedItems,
    }, {
      id: 'pending', badge: 'OPEN', title: 'Needs a decision',
      sub: `${pendingItems.length} icon${pendingItems.length === 1 ? '' : 's'} still open`, items: pendingItems,
    }];
    const groups = [];
    let cur = [];
    items.forEach((it) => {
      const last = cur[cur.length - 1];
      if (last && last.bookCode !== it.bookCode) { groups.push(cur); cur = [it]; } else cur.push(it);
    });
    if (cur.length) groups.push(cur);
    const merged = [];
    groups.forEach((g) => {
      const prev = merged[merged.length - 1];
      if (prev && prev.length + g.length <= 24) prev.push.apply(prev, g);
      else merged.push(g.slice());
    });
    let idx = 0;
    merged.forEach((g) => {
      if (g.length <= 24) {
        idx++;
        const codes = Array.from(new Set(g.map((x) => x.bookCode)));
        const badge = codes.length > 2 ? `${codes.slice(0, 2).join('+')}…` : codes.join('+');
        const title = codes.length > 1
          ? `${g[0].bookTitle} + ${g[g.length - 1].bookTitle}`
          : (g[0].bookTitle || 'Book');
        out.push({
          id: 's' + idx, badge, title,
          sub: `${g[0].code}–${g[g.length - 1].code} · ${g.length} icon${g.length === 1 ? '' : 's'}`, items: g,
        });
      } else {
        const parts = Math.ceil(g.length / 24);
        const size = Math.ceil(g.length / parts);
        for (let part = 0; part < parts; part++) {
          const chunk = g.slice(part * size, (part + 1) * size);
          if (!chunk.length) continue;
          idx++;
          const code = chunk[0].bookCode;
          out.push({
            id: 's' + idx, badge: `${code}${part + 1}`, title: chunk[0].bookTitle || 'Book',
            sub: `${chunk[0].code}–${chunk[chunk.length - 1].code} · ${chunk.length} icons`, items: chunk,
          });
        }
      }
    });
    return out;
  }

  function activeChangeSection() {
    if (!S || !S.batch) return null;
    const sections = changeSections(S.batch);
    return sections.find((sec) => sec.id === S.section) || sections[0];
  }

  function changeItemByCode(code) {
    if (!S || !S.batch || !Array.isArray(S.batch.items)) return null;
    const want = String(code || '').toLowerCase();
    return S.batch.items.find((it) => it.code === want) || null;
  }

  function changeMatches(item, q) {
    if (!q) return true;
    const bits = [item.code, item.bookCode, item.bookTitle, item.chapterTitle, item.mainIdea];
    const ctx = item.context || {};
    bits.push(ctx.summary, ctx.bestMoment, ctx.setting, ctx.keyLabel, ctx.evidence);
    (ctx.keyEvents || []).forEach((x) => bits.push(x));
    (ctx.alternates || []).forEach((x) => bits.push(x));
    (ctx.props || []).forEach((x) => bits.push(x));
    bits.push(ctx.expression, ctx.composition);
    const orig = item.original || {};
    bits.push(orig.what, orig.subject, orig.action, orig.why, orig.review, orig.design, orig.source);
    (item.candidates || []).forEach((c) => bits.push(c.letter, c.label, c.what, c.why, c.source));
    const dec = decisionFor(item.code);
    bits.push(dec.note, dec.status);
    if (dec.winner) bits.push(slotShort(item, dec.winner), winnerDescription(item, dec.winner));
    return bits.join(' ').toLowerCase().includes(q);
  }

  function visibleChanges() {
    if (!S || !S.batch) return [];
    const q = S.query;
    if (!q) {
      const sec = activeChangeSection();
      return sec ? sec.items : [];
    }
    if (/^[a-z]+\d+$/.test(q)) {
      const exact = S.batch.items.filter((it) => it.code === q);
      if (exact.length) return exact;
    }
    return S.batch.items.filter((it) => changeMatches(it, q));
  }

  /* ------------------------------------------------------------------ */
  /* code lookup                                                        */
  /* ------------------------------------------------------------------ */

  function resolveCode(value) {
    if (!S) return null;
    const q = String(value || '').trim().toLowerCase();
    const match = /^([a-z]+)(\d+)$/.exec(q);
    if (!match) return null;
    const book = S.books.find((b) => b.code === match[1]);
    if (!book) return null;
    const number = Number(match[2]);
    if (!Number.isInteger(number) || number < 1 || number > book.iconCount) return null;
    return { book, number, code: q };
  }

  function flashElement(el) {
    if (!el) return;
    el.scrollIntoView({ block: 'center', behavior: 'smooth' });
    el.classList.add('icr-flash');
    setTimeout(() => el.classList.remove('icr-flash'), 2400);
  }

  function jumpToCode(code) {
    const hit = resolveCode(code);
    if (!hit) {
      setJumpMsg(`No icon code “${String(code).toLowerCase()}”`, 'bad');
      return Promise.resolve();
    }
    if (S.mode !== 'library') {
      const item = changeItemByCode(hit.code);
      if (!item) {
        setJumpMsg(`No icon code “${hit.code}” in this review`, 'bad');
        return Promise.resolve();
      }
      S.query = hit.code;
      const search = $('#icrSearch', S.root);
      if (search) search.value = hit.code;
      const clear = $('#icrClear', S.root);
      if (clear) clear.classList.remove('hidden');
      renderChanges();
      const card = document.getElementById('icr-chg-' + hit.code);
      if (card) flashElement(card);
      setJumpMsg(`Showing ${hit.code} · ${item.bookTitle}`, 'good');
      return Promise.resolve();
    }
    if (S.view === 'all') {
      if (S.query !== hit.code) {
        S.query = hit.code;
        const search = $('#icrSearch', S.root);
        if (search) search.value = hit.code;
      }
      renderBookList(true);
      renderGallery();
      const tile = S.mainEl && S.mainEl.querySelector('.icr-tile[data-code="' + hit.code + '"]');
      if (tile) flashElement(tile);
      setJumpMsg(`Showing ${hit.code} · ${hit.book.title}`, 'good');
      return Promise.resolve();
    }
    setJumpMsg(`Opening ${hit.code} · ${hit.book.title}…`, '');
    return selectBook(hit.book.job, { top: false }).then(() => {
      if (!S || !S.mainEl) return;
      flashElement(S.mainEl.querySelector('.icr-card[data-code="' + hit.code + '"]'));
      setJumpMsg(`Showing ${hit.code} · ${hit.book.title}`, 'good');
      const on = S.root.querySelector('.icr-book.on');
      if (on && on.scrollIntoView) on.scrollIntoView({ block: 'nearest' });
    });
  }

  function handleSearchEnter() {
    if (!S) return;
    const q = S.query;
    if (!q) return;
    if (resolveCode(q)) { jumpToCode(q); return; }
    if (S.mode !== 'library') {
      const hits = visibleChanges();
      if (hits.length) {
        const card = document.getElementById('icr-chg-' + hits[0].code);
        if (card) flashElement(card);
        setJumpMsg(`${hits.length} matching change${hits.length === 1 ? '' : 's'} · first is ${hits[0].code}`, 'good');
      } else {
        setJumpMsg(`No change matches “${q}”`, 'bad');
      }
      return;
    }
    const exactBook = S.books.find((b) => b.code === q);
    if (exactBook) { selectBook(exactBook.job); return; }
    const list = visibleBooks();
    if (list.length) { selectBook(list[0].job); return; }
    setJumpMsg(`No book or icon code matches “${q}”`, 'bad');
  }

  /* ------------------------------------------------------------------ */
  /* book list + zoom controls                                          */
  /* ------------------------------------------------------------------ */

  function bookMetaMatches(b, q) {
    if (!q) return true;
    const title = String(b.title || '').toLowerCase();
    const author = String(b.author || '').toLowerCase();
    if (title.includes(q) || author.includes(q) || b.code === q) return true;
    return q.length >= 2 && /^[a-z]+$/.test(q) && String(b.code || '').startsWith(q);
  }

  function iconMatches(icon, q) {
    if (!q) return true;
    const code = String(icon.code || '').toLowerCase();
    if (code === q || code.startsWith(q)) return true;
    const title = String(icon.title || '').toLowerCase();
    const idea = String(icon.mainIdea || '').toLowerCase();
    return title.includes(q) || idea.includes(q);
  }

  function visibleBooks() {
    if (!S) return [];
    const q = S.query;
    const hit = resolveCode(q);
    return S.books.filter((b) => {
      if (S.pagesOnly && !b.hasPages) return false;
      if (hit) return b.job === hit.book.job;
      if (!q) return true;
      if (bookMetaMatches(b, q)) return true;
      return Array.isArray(b.icons) && b.icons.some((icon) => iconMatches(icon, q));
    });
  }

  function galleryFilteredBooks() {
    if (!S) return [];
    const q = S.query;
    const hit = resolveCode(q);
    let list = S.books.filter((b) => !S.pagesOnly || b.hasPages);
    if (hit) list = list.filter((b) => b.job === hit.book.job);
    return list.map((b) => {
      const icons = (b.icons || []).filter((icon) => {
        if (!q) return true;
        if (hit) return icon.code === hit.code;
        return bookMetaMatches(b, q) || iconMatches(icon, q);
      });
      return Object.assign({}, b, { icons });
    }).filter((b) => b.icons.length > 0);
  }

  function setBookCount() {
    if (!S || !S.root) return;
    const el = $('#icrBookCount', S.root);
    if (!el) return;
    if (S.mode !== 'library' && S.batch) {
      el.textContent = String(changeSections(S.batch).length);
      return;
    }
    el.textContent = S.books.length ? String(S.books.length) : '';
  }

  function setBookListMessage(text) {
    if (!S || !S.root) return;
    const list = $('#icrBookList', S.root);
    if (list) list.innerHTML = `<div class="icr-listempty">${esc(text)}</div>`;
  }

  function renderBookList(resetScroll) {
    if (!S || !S.root) return;
    const list = $('#icrBookList', S.root);
    if (!list) return;
    const keep = list.scrollTop;
    const books = visibleBooks();
    const totalIcons = S.books.reduce((n, b) => n + (Number(b.iconCount) || 0), 0);
    const allOn = S.view === 'all';
    const allEntry = `
      <button type="button" class="icr-book icr-allbooks ${allOn ? 'on' : ''}"
        data-icr="all" role="option" aria-selected="${allOn ? 'true' : 'false'}"
        title="Show every icon from every book">
        <span class="icr-bookletter">ALL</span>
        <span class="icr-bookinfo">
          <span class="icr-booktitle">${S.query ? 'All matching icons' : 'All icons'}</span>
          <span class="icr-bookmeta">${totalIcons} icons · all ${S.books.length} books</span>
        </span>
      </button>
      <div class="icr-bookrule" role="separator"></div>`;
    if (!S.books.length) {
      list.innerHTML = `<div class="icr-listempty">No books yet</div>`;
    } else if (!books.length) {
      list.innerHTML = allEntry + `<div class="icr-listempty">No icons or books match that search.</div>`;
    } else {
      list.innerHTML = allEntry + books.map((b) => `
        <button type="button" class="icr-book ${S.view === 'book' && b.job === S.selectedJob ? 'on' : ''}"
          data-icr="book" data-job="${esc(b.job)}" role="option"
          aria-selected="${S.view === 'book' && b.job === S.selectedJob ? 'true' : 'false'}"
          title="${esc(b.title)}">
          <span class="icr-bookletter">${esc(b.code)}</span>
          <span class="icr-bookinfo">
            <span class="icr-booktitle">${esc(b.title)}</span>
            <span class="icr-bookmeta">${b.iconCount} icon${b.iconCount === 1 ? '' : 's'}${b.hasPages ? ` · ${b.pageCount} page${b.pageCount === 1 ? '' : 's'}` : ''}</span>
          </span>
        </button>`).join('');
    }
    list.scrollTop = resetScroll ? 0 : keep;
    const count = $('#icrBookCount', S.root);
    if (count) {
      count.textContent = books.length === S.books.length
        ? String(S.books.length)
        : `${books.length} of ${S.books.length}`;
    }
  }

  function applyZoom(value) {
    if (!S || !S.root) return;
    const next = clamp(Math.round(Number(value) || DEFAULT_ICON), MIN_ICON, MAX_ICON);
    S.iconSize = next;
    S.root.style.setProperty('--icr-icon', next + 'px');
    const cards = $('#icrCards', S.root);
    if (cards) cards.style.setProperty('--icr-cardmin', Math.max(320, next * 2 + 150) + 'px');
    const range = $('#icrSize', S.root);
    if (range) {
      range.value = String(next);
      range.style.setProperty('--p', ((next - MIN_ICON) / (MAX_ICON - MIN_ICON) * 100).toFixed(1) + '%');
    }
    const out = $('#icrSizeVal', S.root);
    if (out) out.textContent = next + ' px';
    $$('.icr-iconmeta', S.root).forEach((el) => { el.textContent = `16×16 · ${next}px`; });
    if (S.mode !== 'library' && S.batch) {
      $$('.icr-chg-card', S.root).forEach((card) => {
        const code = card.dataset.code;
        if (code && !Object.prototype.hasOwnProperty.call(S.changeZoom || {}, code)) applyCardZoom(code);
      });
    }
    saveSize(next);
  }

  function setJumpMsg(text, kind) {
    if (!S || !S.root) return;
    const el = $('#icrJumpMsg', S.root);
    if (!el) return;
    el.textContent = text || '';
    el.className = 'icr-jumpmsg' + (kind ? ' ' + kind : '');
  }

  function updateJumpHint() {
    if (!S || !S.root) return;
    const q = S.query;
    if (!q) { setJumpMsg('', ''); return; }
    if (S.mode !== 'library') {
      const item = /^[a-z]+\d+$/.test(q) ? changeItemByCode(q) : null;
      if (item) {
        setJumpMsg(`Press Enter to jump to ${item.code} · ${item.bookTitle}`, 'good');
        return;
      }
      if (/^[a-z]+\d+$/.test(q)) {
        setJumpMsg(`No icon code “${q}” in this review`, 'bad');
        return;
      }
      const hits = visibleChanges().length;
      setJumpMsg(hits ? `${hits} matching change${hits === 1 ? '' : 's'} · Enter shows the first` : 'No matching changes', hits ? '' : 'bad');
      return;
    }
    const hit = resolveCode(q);
    if (hit) {
      setJumpMsg(`Press Enter to jump to ${hit.code} · ${hit.book.title}`, 'good');
      return;
    }
    if (/^[a-z]+\d+$/.test(q)) {
      setJumpMsg(`No icon code “${q}”`, 'bad');
      return;
    }
    const exactBook = S.books.find((b) => b.code === q);
    if (exactBook) {
      setJumpMsg(`Press Enter to open book ${exactBook.code} · ${exactBook.title}`, 'good');
      return;
    }
    const n = visibleBooks().length;
    setJumpMsg(n ? `${n} matching book${n === 1 ? '' : 's'} · Enter opens the first` : 'No matching books', n ? '' : 'bad');
  }

  /* ------------------------------------------------------------------ */
  /* main pane rendering                                                */
  /* ------------------------------------------------------------------ */

  function setMain(html) {
    if (!S) return;
    const main = S.mainEl || $('#icrMain', S.root);
    if (main) main.innerHTML = html;
  }

  function stateHtml(title, sub, retry) {
    return `<div class="icr-state">
      <span class="icr-spinner" aria-hidden="true"></span>
      <h3>${esc(title)}</h3>
      ${sub ? `<p>${esc(sub)}</p>` : ''}
      ${retry ? '<button type="button" class="btn small" data-icr="reload">Try again</button>' : ''}
    </div>`;
  }

  function errorHtml(message) {
    return `<div class="icr-state">
      <h3>Could not load the icon library</h3>
      <p>${esc(message || 'Something went wrong.')}</p>
      <button type="button" class="btn small" data-icr="reload">Try again</button>
    </div>`;
  }

  function unavailableHtml(data) {
    const where = data && data.root ? data.root : defaultRootLabel();
    return `<div class="icr-state">
      <h3>No staged icons found</h3>
      <p>This screen reads the icon maker's library from <code>${esc(where)}</code>.</p>
      <p>Make some icons in the icon foundry, then come back here — they will show up beside their source pages and chapter summaries.</p>
      <button type="button" class="btn small" data-icr="reload">Check again</button>
    </div>`;
  }

  function defaultRootLabel() {
    return '';
  }

  function pageCaption(icon) {
    let title = icon.pageTitle || icon.title || 'Source page';
    const book = icon.pageBookTitle || '';
    if (book && !title.toLowerCase().includes(book.toLowerCase())) title = `${book} — ${title}`;
    return title;
  }

  function iconFacts(icon, includeIdea) {
    const isPage = icon.sourceKind === 'page';
    const rows = [];
    const shows = [icon.subject, icon.action].filter(Boolean).join(' — ');
    if (shows) rows.push({ label: 'The icon shows', text: shows });
    if (includeIdea && icon.mainIdea) {
      rows.push({ label: isPage ? 'What happens on the page' : 'What happens in the chapter', text: icon.mainIdea });
    }
    if (icon.why) rows.push({ label: 'Why this moment', text: icon.why });
    if (isPage && icon.text) rows.push({ label: 'Page text', text: icon.text, cls: 'quote' });
    return rows;
  }

  function factsHtml(icon, includeIdea) {
    const rows = iconFacts(icon, includeIdea);
    if (!rows.length) return '';
    return `<dl class="icr-facts">${rows.map((row) => `
      <div class="icr-fact${row.cls ? ' ' + row.cls : ''}">
        <dt>${esc(row.label)}</dt><dd>${esc(row.text)}</dd>
      </div>`).join('')}</dl>`;
  }

  function moreDetailsHtml(icon) {
    const isPage = icon.sourceKind === 'page';
    const rows = [];
    if (!isPage && icon.summary) rows.push({ label: 'Full chapter summary', text: icon.summary });
    if (icon.bestMoment) rows.push({ label: 'Best moment in the chapter', text: icon.bestMoment });
    if (icon.setting) rows.push({ label: 'Setting', text: icon.setting });
    if (icon.evidence) rows.push({ label: 'Evidence from the source', text: icon.evidence });
    if (icon.props && icon.props.length) rows.push({ label: 'Props', text: icon.props.join(', ') });
    if (icon.expression) rows.push({ label: 'Expression', text: icon.expression });
    if (icon.composition) rows.push({ label: 'Composition brief', text: icon.composition });
    if (icon.avoid && icon.avoid.length) rows.push({ label: 'Deliberately left out', text: icon.avoid.join(', ') });
    if (icon.alternates && icon.alternates.length) rows.push({ label: 'Other ideas considered', text: icon.alternates.join(' · ') });
    const artBits = [];
    if (icon.artSource) artBits.push(icon.artSource);
    if (icon.design) artBits.push(icon.design);
    if (artBits.length) rows.push({ label: 'Art in the icon file', text: artBits.join(' · ') });
    const events = icon.keyEvents || [];
    if (!rows.length && !events.length) return '';
    return `<details class="icr-more">
      <summary>More source notes${events.length ? ` · ${events.length} key event${events.length === 1 ? '' : 's'}` : ''}</summary>
      ${events.length ? `<div class="icr-events"><span class="icr-subhead">Key events</span><ul>${events.map((ev) => `<li>${esc(ev)}</li>`).join('')}</ul></div>` : ''}
      ${rows.length ? `<dl class="icr-facts icr-facts-more">${rows.map((row) => `
        <div class="icr-fact"><dt>${esc(row.label)}</dt><dd>${esc(row.text)}</dd></div>`).join('')}</dl>` : ''}
    </details>`;
  }

  function sourceBoxHtml(icon, large) {
    const idea = icon.mainIdea || icon.summary || 'No chapter summary was recorded for this icon.';
    return `<div class="icr-sourcebox${large ? ' large' : ''}">
      <div class="icr-sourcetag">Chapter summary</div>
      <p class="icr-sourceidea">${esc(idea)}</p>
      ${icon.keyLabel ? `<p class="icr-sourcekey"><span>Chosen moment</span>${esc(icon.keyLabel)}</p>` : ''}
      ${large ? '' : `<button type="button" class="icr-sourceopen" data-icr="open" data-code="${esc(icon.code)}">Open compare view ›</button>`}
    </div>`;
  }

  function iconButtonHtml(icon, big) {
    return `<button type="button" class="icr-iconbtn${big ? ' big' : ''}" data-icr="open"
      data-code="${esc(icon.code)}" title="Enlarge icon ${esc(icon.code)}"
      aria-label="Enlarge icon ${esc(icon.code)}">
      <span class="icr-iconstage">
        <img class="icr-iconimg" src="${esc(icon.iconUrl)}" alt="${esc(icon.code)} — ${esc(icon.subject || icon.title)}"
          width="16" height="16" draggable="false">
      </span>
      <span class="icr-iconmeta">16×16 · ${S.iconSize}px</span>
    </button>`;
  }

  function pageButtonHtml(icon) {
    return `<button type="button" class="icr-pagebtn" data-icr="open" data-code="${esc(icon.code)}"
      title="Enlarge the source page for ${esc(icon.code)}" aria-label="Enlarge the source page for ${esc(icon.code)}">
      <img src="${esc(icon.pageUrl)}" alt="Source page for icon ${esc(icon.code)}" loading="lazy" decoding="async">
      <span class="icr-pagecap">${esc(pageCaption(icon))} <em>· click to enlarge</em></span>
    </button>`;
  }

  function cardHtml(icon) {
    const isPage = icon.sourceKind === 'page' && icon.pageUrl;
    return `<article class="icr-card" data-code="${esc(icon.code)}" id="icr-card-${esc(icon.code)}">
      <div class="icr-card-head">
        <button type="button" class="icr-code" data-icr="copy" data-code="${esc(icon.code)}"
          title="Copy code ${esc(icon.code)}">${esc(icon.code)}</button>
        <h4 class="icr-card-title" title="${esc(icon.title)}">${esc(icon.title)}</h4>
        <span class="icr-tag">${isPage ? 'Page source' : 'Chapter summary'}</span>
      </div>
      <div class="icr-compare">
        ${iconButtonHtml(icon)}
        ${isPage ? pageButtonHtml(icon) : sourceBoxHtml(icon, false)}
      </div>
      ${factsHtml(icon, isPage)}
      ${moreDetailsHtml(icon)}
    </article>`;
  }

  function galleryBookHtml(b) {
    const icons = b.icons || [];
    const tiles = icons.map((icon) => `
      <button type="button" class="icr-tile" data-icr="open"
        data-code="${esc(icon.code)}" data-job="${esc(b.job)}"
        title="${esc(icon.code)} — ${esc(icon.title || '')}${icon.mainIdea ? ' · ' + esc(icon.mainIdea) : ''}">
        <span class="icr-tile-art"><img src="${esc(icon.iconUrl)}" alt="${esc(icon.code)} — ${esc(icon.title || '')}"
          width="16" height="16" loading="lazy" decoding="async" draggable="false"></span>
        <span class="icr-tile-code">${esc(icon.code)}</span>
      </button>`).join('');
    const meta = [
      `${icons.length}${S.query ? ' matching' : ''} icon${icons.length === 1 ? '' : 's'}`,
      b.hasPages ? `${b.pageCount} page${b.pageCount === 1 ? '' : 's'}` : '',
    ].filter(Boolean).join(' · ');
    const wide = icons.length > 8 ? ' wide' : '';
    return `<section class="icr-gal-book${wide}" data-job="${esc(b.job)}">
      <header class="icr-gal-head">
        <span class="icr-bookletter">${esc(b.code)}</span>
        <div class="icr-gal-headmain">
          <h4>${esc(b.title)}</h4>
          <p>${esc(meta)}</p>
        </div>
        <button type="button" class="icr-gal-bookbtn" data-icr="book" data-job="${esc(b.job)}">Open book ›</button>
      </header>
      <div class="icr-gal-grid">${tiles}</div>
    </section>`;
  }

  function renderGallery() {
    if (!S || !S.root || S.view !== 'all') return;
    const books = galleryFilteredBooks();
    const total = books.reduce((n, b) => n + b.icons.length, 0);
    const allIcons = S.books.reduce((n, b) => n + (Number(b.iconCount) || 0), 0);
    const meta = S.query
      ? `${total} matching icon${total === 1 ? '' : 's'} in ${books.length} book${books.length === 1 ? '' : 's'}`
      : `${allIcons} icons across ${S.books.length} books`;
    if (!books.length) {
      setMain(`<div class="icr-state">
        <h3>No icons match that search</h3>
        <p>Try a book title, an icon code like <code>a1</code>, or a word from a story beat.</p>
      </div>`);
      return;
    }
    setMain(`
      <header class="icr-bookhead icr-galleryhead">
        <span class="icr-bookcode icr-allcode">ALL</span>
        <div class="icr-bookhead-main">
          <h3>${S.query ? 'Matching icons' : 'All icons'}</h3>
          <p>${esc(meta)} · click any icon for its source and full-size preview</p>
        </div>
        <span class="icr-codetip"><b>ALL</b> = every book · use the size slider to fit more</span>
      </header>
      <div class="icr-gallery" id="icrGallery">${books.map(galleryBookHtml).join('')}</div>`);
    const size = $('#icrSize', S.root);
    if (size) size.style.setProperty('--p', ((S.iconSize - MIN_ICON) / (MAX_ICON - MIN_ICON) * 100).toFixed(1) + '%');
  }

  function renderBook() {
    if (!S || !S.root || !S.book) return;
    const book = S.book;
    const icons = book.icons || [];
    const meta = [
      book.author || '',
      `${icons.length} icon${icons.length === 1 ? '' : 's'}`,
      book.pageCount ? `${book.pageCount} with picture-book page${book.pageCount === 1 ? '' : 's'}` : 'chapter summaries',
    ].filter(Boolean);
    const cards = icons.length
      ? `<div class="icr-cards" id="icrCards" style="--icr-cardmin:${Math.max(320, S.iconSize * 2 + 150)}px">${icons.map(cardHtml).join('')}</div>`
      : `<div class="icr-state"><h3>No icons in this book</h3><p>This book has no finished icons yet.</p></div>`;
    setMain(`
      <header class="icr-bookhead">
        <span class="icr-bookcode" title="Book letter ${esc(book.code)}">${esc(book.code)}</span>
        <div class="icr-bookhead-main">
          <h3>${esc(book.title)}</h3>
          <p>${esc(meta.join(' · '))}</p>
        </div>
        <button type="button" class="icr-backall" data-icr="all" title="Show every icon from every book">← All icons</button>
        <span class="icr-codetip"><b>a1</b> = book letter + icon number · click a code to copy it</span>
      </header>
      ${cards}`);
    const size = $('#icrSize', S.root);
    if (size) size.style.setProperty('--p', ((S.iconSize - MIN_ICON) / (MAX_ICON - MIN_ICON) * 100).toFixed(1) + '%');
  }

  /* ------------------------------------------------------------------ */
  /* potential changes: sidebar, cards, per-card zoom                   */
  /* ------------------------------------------------------------------ */

  function renderChangeList(resetScroll) {
    if (!S || !S.root) return;
    const list = $('#icrBookList', S.root);
    if (!list) return;
    const keep = list.scrollTop;
    const side = $('#icrSideTitle', S.root);
    if (side) side.textContent = 'Review sections';
    if (!S.batch) {
      list.innerHTML = `<div class="icr-listempty">No potential changes staged yet</div>`;
      const c0 = $('#icrBookCount', S.root);
      if (c0) c0.textContent = '';
      return;
    }
    const sections = changeSections(S.batch);
    const counts = reviewCounts(S.batch);
    const active = activeChangeSection();
    const activeId = active ? active.id : 'all';
    const top = `
      <button type="button" class="icr-book icr-allbooks ${activeId === 'all' ? 'on' : ''}"
        data-icr="change-section" data-section="all" role="option" aria-selected="${activeId === 'all' ? 'true' : 'false'}"
        title="Show all ${S.batch.itemCount} potential changes">
        <span class="icr-bookletter">ALL</span>
        <span class="icr-bookinfo">
          <span class="icr-booktitle">All potential changes</span>
          <span class="icr-bookmeta">${S.batch.itemCount} icons · ${counts.accepted} accepted · ${counts.rework} rework</span>
        </span>
      </button>
      <div class="icr-bookrule" role="separator"></div>`;
    const rows = sections.filter((sec) => sec.id !== 'all').map((sec) => {
      const secClass = sec.id === 'rework' ? ' icr-sec-rework'
        : sec.id === 'accepted' ? ' icr-sec-accepted'
          : sec.id === 'pending' ? ' icr-sec-pending' : '';
      return `
      <button type="button" class="icr-book${secClass} ${activeId === sec.id ? 'on' : ''}"
        data-icr="change-section" data-section="${esc(sec.id)}" role="option"
        aria-selected="${activeId === sec.id ? 'true' : 'false'}" title="${esc(sec.title)}">
        <span class="icr-bookletter">${esc(sec.badge)}</span>
        <span class="icr-bookinfo">
          <span class="icr-booktitle">${esc(sec.title)}</span>
          <span class="icr-bookmeta">${esc(sec.sub)}</span>
        </span>
      </button>`;
    }).join('');
    list.innerHTML = top + rows;
    list.scrollTop = resetScroll ? 0 : keep;
    const count = $('#icrBookCount', S.root);
    if (count) count.textContent = String(sections.length);
  }

  function changeZoomFor(code) {
    if (!S) return DEFAULT_ICON;
    const raw = S.changeZoom ? S.changeZoom[code] : undefined;
    const z = Number(raw);
    if (raw !== undefined && Number.isFinite(z)) return clamp(Math.round(z), MIN_ICON, MAX_ICON);
    return S.iconSize;
  }

  function applyCardZoom(code) {
    if (!S) return;
    const card = document.getElementById('icr-chg-' + code);
    if (!card) return;
    const z = changeZoomFor(code);
    card.style.setProperty('--chg-icon', z + 'px');
    card.classList.toggle('is-big', z > 140);
    const input = card.querySelector('input[data-zoom-code]');
    if (input) {
      input.value = String(z);
      input.style.setProperty('--p', ((z - MIN_ICON) / (MAX_ICON - MIN_ICON) * 100).toFixed(1) + '%');
    }
    const out = card.querySelector('[data-zoom-out]');
    if (out) out.textContent = z + ' px';
    const reset = card.querySelector('[data-icr="chg-reset"]');
    if (reset) reset.disabled = !Object.prototype.hasOwnProperty.call(S.changeZoom || {}, code);
  }

  function setChangeZoom(code, value, useDefault) {
    if (!S || !code) return;
    if (!S.changeZoom) S.changeZoom = {};
    if (useDefault) {
      delete S.changeZoom[code];
    } else {
      S.changeZoom[code] = clamp(Math.round(Number(value) || S.iconSize), MIN_ICON, MAX_ICON);
    }
    saveChangeZoom();
    applyCardZoom(code);
  }

  function changeMeta(item) {
    const bits = [item.bookTitle];
    const chapter = String(item.chapterTitle || '').trim();
    if (chapter && chapter.toLowerCase() !== `track ${item.track}`.toLowerCase()) bits.push(chapter);
    bits.push(`track ${item.track}`);
    return bits.filter(Boolean).join(' · ');
  }

  function changeSlotInfo(item, slot) {
    const orig = item.original || {};
    if (slot === 'original') {
      return {
        slot: 'original', letter: 'ORIG', label: 'Original', what: orig.what || '', why: orig.why || '',
        source: [orig.source, orig.design].filter(Boolean).join(' · '), review: orig.review || '',
        recommended: false, iconUrl: orig.iconUrl || '',
      };
    }
    const list = Array.isArray(item.candidates) ? item.candidates : [];
    const c = list.find((x) => x.id === slot) || list[0] || {};
    const id = c.id || 'a';
    return {
      slot: id, letter: c.letter || id.toUpperCase(), label: c.label || '', what: c.what || '', why: c.why || '',
      source: c.source || '', review: '', recommended: !!c.recommended, iconUrl: c.iconUrl || '',
    };
  }

  function changeContextHtml(item, expanded) {
    const ctx = item.context || {};
    const events = Array.isArray(ctx.keyEvents) ? ctx.keyEvents : [];
    const evHtml = events.length
      ? `<div class="icr-events"><span class="icr-subhead">Key events</span><ol>${events.map((ev) => `<li>${esc(ev)}</li>`).join('')}</ol></div>`
      : '';
    const extra = [];
    if (ctx.setting) extra.push(`<p class="icr-chg-line"><b>Setting:</b> ${esc(ctx.setting)}</p>`);
    if (ctx.evidence) extra.push(`<p class="icr-chg-line"><b>Evidence from the source:</b> ${esc(ctx.evidence)}</p>`);
    if (Array.isArray(ctx.alternates) && ctx.alternates.length) {
      extra.push(`<p class="icr-chg-line"><b>Other ideas considered:</b> ${esc(ctx.alternates.join(' · '))}</p>`);
    }
    if (ctx.expression) extra.push(`<p class="icr-chg-line"><b>Expression brief:</b> ${esc(ctx.expression)}</p>`);
    if (ctx.composition) extra.push(`<p class="icr-chg-line"><b>Composition brief:</b> ${esc(ctx.composition)}</p>`);
    if (Array.isArray(ctx.props) && ctx.props.length) {
      extra.push(`<p class="icr-chg-line"><b>Props:</b> ${esc(ctx.props.join(', '))}</p>`);
    }
    if (Array.isArray(ctx.avoid) && ctx.avoid.length) {
      extra.push(`<p class="icr-chg-line"><b>Deliberately left out:</b> ${esc(ctx.avoid.join(', '))}</p>`);
    }
    return `<div class="icr-chg-context">
      ${ctx.summary ? `<p class="icr-chg-summary"><b>Chapter summary:</b> ${esc(ctx.summary)}</p>` : ''}
      ${ctx.bestMoment ? `<p class="icr-chg-line"><b>Best moment:</b> ${esc(ctx.bestMoment)}</p>` : ''}
      ${ctx.keyLabel ? `<p class="icr-chg-line"><b>Chosen visual:</b> ${esc(ctx.keyLabel)}</p>` : ''}
      <details class="icr-more icr-chg-more"${expanded ? ' open' : ''}>
        <summary>More chapter context${events.length ? ` · ${events.length} key event${events.length === 1 ? '' : 's'}` : ''}</summary>
        ${extra.join('')}
        ${evHtml}
      </details>
    </div>`;
  }

  function decisionStateLabel(item, dec) {
    if (dec.status === 'accepted') {
      return 'Accepted' + (dec.winner ? ' · ' + slotShort(item, dec.winner) : '');
    }
    if (dec.status === 'rework') {
      return 'Rework queue' + (dec.winner ? ' · ' + slotShort(item, dec.winner) : ' · no winner picked');
    }
    if (dec.winner) return 'Winner picked · ' + slotShort(item, dec.winner);
    return 'No winner picked';
  }

  function reviewBarHtml(item, dec) {
    const code = item.code;
    const accepted = dec.status === 'accepted';
    const rework = dec.status === 'rework';
    const acceptLabel = accepted
      ? '✓ Accepted · click to undo'
      : (dec.winner ? 'Accept ' + slotShort(item, dec.winner) : 'Accept original');
    const reworkLabel = rework
      ? '✓ In rework queue · click to remove'
      : 'Add to rework queue';
    return `<div class="icr-chg-reviewbar">
      <div class="icr-chg-reviewhead">
        <span class="icr-chg-choice">${dec.winner
          ? `Winner: <b>${esc(winnerDescription(item, dec.winner))}</b>`
          : 'Click an icon above to pick the winner.'}</span>
        <span class="icr-chg-notestate" data-note-state="${esc(code)}"></span>
      </div>
      <label class="icr-chg-notewrap">
        <span class="icr-chg-notelabel">Notes</span>
        <textarea class="icr-chg-note" data-note-code="${esc(code)}" rows="2"
          placeholder="What should the agent keep, fix, or try next?">${esc(dec.note || '')}</textarea>
      </label>
      <div class="icr-chg-actions">
        <button type="button" class="btn small icr-act-accept${accepted ? ' on' : ''}"
          data-icr="chg-accept" data-code="${esc(code)}" aria-pressed="${accepted ? 'true' : 'false'}"
          title="Accept the picked winner as good enough (click again to undo)">${acceptLabel}</button>
        <button type="button" class="btn small icr-act-rework${rework ? ' on' : ''}"
          data-icr="chg-rework" data-code="${esc(code)}" aria-pressed="${rework ? 'true' : 'false'}"
          title="Add this icon to the rework queue (click again to remove)">${reworkLabel}</button>
      </div>
    </div>`;
  }

  function changeCardHtml(item) {
    const code = item.code;
    const z = changeZoomFor(code);
    const orig = item.original || {};
    const meta = changeMeta(item);
    const dec = decisionFor(code);
    const winner = dec.winner;
    const stateClass = dec.status === 'accepted' ? 'accepted'
      : dec.status === 'rework' ? 'rework' : (winner ? 'winner' : 'open');
    const origSource = [orig.source, orig.design].filter(Boolean).join(' · ');
    const origPicked = winner === 'original';
    const origIcon = `<button type="button" class="icr-chg-iconbtn" data-icr="chg-pick" data-code="${esc(code)}" data-slot="original"
        title="${origPicked ? 'Original is the picked winner' : 'Click to pick the original as the winner'}"
        aria-label="Pick original ${esc(code)} as the winner" aria-pressed="${origPicked ? 'true' : 'false'}">
        <span class="icr-chg-stage"><img src="${esc(orig.iconUrl || '')}" alt="Original ${esc(code)}" width="16" height="16" draggable="false"></span>
        ${origPicked ? '<span class="icr-chg-pickedtag">★ Winner</span>' : ''}
      </button>`;
    const candHtml = (item.candidates || []).map((c) => {
      const cid = c.id || 'a';
      const letter = c.letter || cid.toUpperCase();
      const picked = winner === cid;
      return `<article class="icr-chg-cand${c.recommended ? ' rec' : ''}${picked ? ' picked' : ''}" data-icr="chg-pick" data-code="${esc(code)}" data-slot="${esc(cid)}"
          title="Click to pick option ${esc(letter)} as the winner">
        <div class="icr-chg-candtop">
          <button type="button" class="icr-chg-iconbtn" data-icr="chg-pick" data-code="${esc(code)}" data-slot="${esc(cid)}"
            title="Click to pick option ${esc(letter)} as the winner"
            aria-label="Pick option ${esc(letter)} for ${esc(code)} as the winner" aria-pressed="${picked ? 'true' : 'false'}">
            <span class="icr-chg-stage"><img src="${esc(c.iconUrl || '')}" alt="${esc(code)} option ${esc(letter)} — ${esc(c.label || '')}"
              width="16" height="16" loading="lazy" decoding="async" draggable="false"></span>
            ${picked ? '<span class="icr-chg-pickedtag">★ Winner</span>' : ''}
          </button>
          <div class="icr-chg-candmeta">
            <div class="icr-chg-candhead">
              <span class="icr-chg-letter">${esc(letter)}</span>
              <span class="icr-chg-candlabel">${esc(c.label || '')}</span>
            </div>
            ${c.recommended ? '<span class="icr-chg-rec">★ Our pick</span>' : ''}
            ${c.source ? `<span class="icr-chg-src">${esc(c.source)}</span>` : ''}
          </div>
        </div>
        <p class="icr-chg-candwhat">${esc(c.what || '')}</p>
        ${c.why ? `<p class="icr-chg-candwhy">${esc(c.why)}</p>` : ''}
        <button type="button" class="icr-chg-enlarge" data-icr="chg-open" data-code="${esc(code)}" data-slot="${esc(cid)}"
          title="Enlarge and compare option ${esc(letter)}">Enlarge &amp; compare</button>
      </article>`;
    }).join('');
    return `<article class="icr-card icr-chg-card${z > 140 ? ' is-big' : ''}${dec.status === 'accepted' ? ' is-accepted' : ''}${dec.status === 'rework' ? ' is-rework' : ''}" id="icr-chg-${esc(code)}" data-code="${esc(code)}" style="--chg-icon:${z}px">
      <div class="icr-chg-head">
        <div class="icr-chg-title">
          <button type="button" class="icr-code" data-icr="copy" data-code="${esc(code)}" title="Copy code ${esc(code)}">${esc(code)}</button>
          <div class="icr-chg-titletext">
            <h4>${esc(item.mainIdea || '')}</h4>
            <p class="icr-chg-meta">${esc(meta)} · <span class="icr-chg-state ${stateClass}">${esc(decisionStateLabel(item, dec))}</span></p>
          </div>
        </div>
        <div class="icr-chg-zoom" role="group" aria-label="Zoom for ${esc(code)} icons">
          <span class="icr-zlabel">Zoom</span>
          <button type="button" class="icr-zbtn" data-icr="chg-out" data-code="${esc(code)}" title="Smaller ${esc(code)} icons" aria-label="Zoom out ${esc(code)}">−</button>
          <input type="range" min="${MIN_ICON}" max="${MAX_ICON}" step="8" value="${z}" data-zoom-code="${esc(code)}"
            aria-label="Zoom for ${esc(code)} icons">
          <button type="button" class="icr-zbtn" data-icr="chg-in" data-code="${esc(code)}" title="Larger ${esc(code)} icons" aria-label="Zoom in ${esc(code)}">+</button>
          <output class="icr-zval" data-zoom-out="${esc(code)}">${z} px</output>
          <button type="button" class="icr-zreset" data-icr="chg-reset" data-code="${esc(code)}" title="Use the default icon size"${Object.prototype.hasOwnProperty.call(S.changeZoom || {}, code) ? '' : ' disabled'}>Reset</button>
        </div>
      </div>
      ${changeContextHtml(item, false)}
      <div class="icr-chg-body">
        <div class="icr-chg-original${origPicked ? ' picked' : ''}">
          <div class="icr-chg-panehead">
            <span class="icr-chg-tag orig">Original</span>
            ${origSource ? `<span class="icr-chg-src">${esc(origSource)}</span>` : ''}
            <button type="button" class="icr-chg-enlarge" data-icr="chg-open" data-code="${esc(code)}" data-slot="original"
              title="Enlarge and compare the original">Enlarge &amp; compare</button>
          </div>
          ${origIcon}
          <dl class="icr-facts icr-chg-facts">
            ${orig.what ? `<div class="icr-fact"><dt>What it is</dt><dd>${esc(orig.what)}</dd></div>` : ''}
            ${orig.why ? `<div class="icr-fact"><dt>Why it is</dt><dd>${esc(orig.why)}</dd></div>` : ''}
            ${orig.review ? `<div class="icr-fact"><dt>Review</dt><dd>${esc(orig.review)}</dd></div>` : ''}
            ${orig.qcPass === false ? '<div class="icr-fact"><dt>QC</dt><dd>Did not pass the foundry QC gate</dd></div>' : ''}
          </dl>
        </div>
        <div class="icr-chg-cands" role="group" aria-label="New candidates for ${esc(code)}">${candHtml}</div>
      </div>
      ${reviewBarHtml(item, dec)}
    </article>`;
  }

  function changeToolbarHtml(batch) {
    const c = reviewCounts(batch);
    return `<div class="icr-chg-toolbar">
      <div class="icr-chg-stats">
        <span class="icr-chg-stat acc"><b>${c.accepted}</b> accepted</span>
        <span class="icr-chg-stat fix"><b>${c.rework}</b> in rework queue</span>
        <span class="icr-chg-stat open"><b>${c.pending}</b> still open</span>
      </div>
      <button type="button" class="btn primary icr-genprompt" data-icr="gen-prompt"${c.rework ? '' : ' disabled'}
        title="${c.rework ? 'Generate a prompt from the rework queue' : 'Add icons to the rework queue first'}">Generate rework prompt${c.rework ? ` (${c.rework})` : ''}</button>
    </div>`;
  }

  function renderChanges() {
    if (!S || !S.root || S.mode === 'library') return;
    if (!S.batch) {
      setMain(stateHtml('Loading potential changes…', 'Reading the staged review batch.'));
      if (!S.reviewLoaded) loadReviews();
      return;
    }
    const items = visibleChanges();
    const q = S.query;
    const sec = activeChangeSection();
    const batch = S.batch;
    const shown = q
      ? `${items.length} matching change${items.length === 1 ? '' : 's'} for “${q}”`
      : (sec && sec.id !== 'all' ? `${sec.title} · ${sec.sub}` : `${batch.itemCount} icons · a1 → d48`);
    const secId = sec ? sec.id : 'all';
    const head = `<header class="icr-bookhead icr-galleryhead">
        <span class="icr-bookcode icr-allcode">CHG</span>
        <div class="icr-bookhead-main">
          <h3>${esc(batch.title)}</h3>
          <p>${esc(batch.subtitle)} · ${esc(shown)}</p>
        </div>
        ${q
    ? '<button type="button" class="icr-backall" data-icr="change-clear-search" title="Clear the search">Clear search</button>'
    : (secId !== 'all'
      ? `<button type="button" class="icr-backall" data-icr="change-section" data-section="all" title="Show all ${batch.itemCount} icons">← All ${batch.itemCount}</button>`
      : `<span class="icr-codetip">${esc(batch.note || 'Staged only')}</span>`)}
      </header>`;
    if (!items.length) {
      let title = 'No changes match that search';
      let body = 'Try an icon code like <code>c12</code>, a book title, a story word, or a candidate label.';
      if (!q) {
        if (secId === 'rework') {
          title = 'Rework queue is empty';
          body = 'Click <b>Add to rework queue</b> on any icon card and it will appear here.';
        } else if (secId === 'accepted') {
          title = 'No accepted icons yet';
          body = 'Pick a winner by clicking an icon, then click <b>Accept</b> when it is good enough.';
        } else if (secId === 'pending') {
          title = 'Every icon has a decision';
          body = 'All icons are either accepted or in the rework queue.';
        }
      }
      setMain(`${head}${changeToolbarHtml(batch)}
        <div class="icr-state">
          <h3>${title}</h3>
          <p>${body}</p>
        </div>`);
      return;
    }
    setMain(`${head}${changeToolbarHtml(batch)}
      <p class="icr-chg-tip">Click an icon to <b>pick it as the winner</b>. Add <b>notes</b>, then either <b>accept</b> it as good enough or click <b>Add to rework queue</b>. When your queue is ready, click <b>Generate rework prompt</b>. Use <b>Enlarge &amp; compare</b> to inspect an icon closely.</p>
      <div class="icr-chg-list" id="icrChangeCards">${items.map(changeCardHtml).join('')}</div>`);
    const size = $('#icrSize', S.root);
    if (size) size.style.setProperty('--p', ((S.iconSize - MIN_ICON) / (MAX_ICON - MIN_ICON) * 100).toFixed(1) + '%');
  }

  /* ------------------------------------------------------------------ */
  /* potential changes: big compare lightbox with zoom                  */
  /* ------------------------------------------------------------------ */

  function showChangeLight(code, slot) {
    const item = changeItemByCode(code);
    if (!item) return;
    const slots = CHANGE_SLOT_IDS.slice(0, 1 + (item.candidates || []).length);
    const baseZoom = window.innerWidth <= 640 ? 256 : Math.max(320, S.iconSize + 192);
    S.rlight = {
      code: item.code,
      slot: slots.includes(slot) ? slot : 'original',
      zoom: clamp(baseZoom, LB_MIN, LB_MAX),
    };
    renderChangeLightbox();
    const closeBtn = $('#icrClClose', S.root);
    if (closeBtn) { try { closeBtn.focus(); } catch (e) { /* ignore */ } }
  }

  function setChangeLightZoom(value) {
    if (!S || !S.rlight) return;
    S.rlight.zoom = clamp(Math.round(Number(value) || 320), LB_MIN, LB_MAX);
    const img = $('#icrClImg', S.root);
    if (img) { img.style.width = S.rlight.zoom + 'px'; img.style.height = S.rlight.zoom + 'px'; }
    const range = $('#icrClZoom', S.root);
    if (range) range.value = String(S.rlight.zoom);
    const out = $('#icrClZoomOut', S.root);
    if (out) out.textContent = S.rlight.zoom + ' px';
  }

  function stepChangeLightSlot(delta) {
    if (!S || !S.rlight) return;
    const item = changeItemByCode(S.rlight.code);
    if (!item) return;
    const slots = CHANGE_SLOT_IDS.slice(0, 1 + (item.candidates || []).length);
    const idx = Math.max(0, slots.indexOf(S.rlight.slot));
    const next = (idx + delta + slots.length) % slots.length;
    S.rlight.slot = slots[next];
    renderChangeLightbox();
  }

  function stepChangeLightItem(delta) {
    if (!S || !S.rlight || !S.batch) return;
    const items = S.batch.items || [];
    const idx = items.findIndex((it) => it.code === S.rlight.code);
    const next = idx + delta;
    if (next < 0 || next >= items.length) return;
    S.rlight.code = items[next].code;
    const slots = CHANGE_SLOT_IDS.slice(0, 1 + (items[next].candidates || []).length);
    if (!slots.includes(S.rlight.slot)) S.rlight.slot = 'original';
    renderChangeLightbox();
  }

  function closeReviewLight() {
    if (!S) return;
    S.rlight = null;
    const lb = $('#icrLightbox', S.root);
    if (lb) {
      lb.classList.add('hidden');
      lb.innerHTML = '';
    }
  }

  function renderChangeLightbox() {
    if (!S || !S.root || !S.rlight) return;
    const lb = $('#icrLightbox', S.root);
    if (!lb) return;
    const item = changeItemByCode(S.rlight.code);
    if (!item) { closeReviewLight(); return; }
    const batch = S.batch || { items: [item] };
    const items = batch.items || [item];
    const idx = Math.max(0, items.findIndex((it) => it.code === item.code));
    const slots = CHANGE_SLOT_IDS.slice(0, 1 + (item.candidates || []).length);
    const slot = slots.includes(S.rlight.slot) ? S.rlight.slot : 'original';
    S.rlight.slot = slot;
    const info = changeSlotInfo(item, slot);
    const z = S.rlight.zoom;
    const meta = changeMeta(item);
    const dec = decisionFor(item.code);
    const winner = dec.winner;
    const stateClass = dec.status === 'accepted' ? 'accepted'
      : dec.status === 'rework' ? 'rework' : (winner ? 'winner' : 'open');
    const isPicked = winner === slot;
    const acceptedHere = dec.status === 'accepted' && dec.winner === slot;
    const reworkHere = dec.status === 'rework' && dec.winner === slot;
    const slotTabs = slots.map((sid) => {
      const si = changeSlotInfo(item, sid);
      const on = sid === slot;
      const picked = winner === sid;
      return `<button type="button" class="icr-cl-slot${on ? ' on' : ''}${picked ? ' picked' : ''}" data-icr="clight-slot" data-slot="${esc(sid)}" aria-pressed="${on ? 'true' : 'false'}" title="${esc(si.label)}">
        <span class="icr-cl-slotletter">${sid === 'original' ? 'ORIG' : esc(si.letter)}</span>
        <span class="icr-cl-slotlabel">${picked ? '✓ ' : ''}${esc(sid === 'original' ? 'Original' : si.label)}${si.recommended ? ' ★' : ''}</span>
      </button>`;
    }).join('');
    lb.innerHTML = `
      <div class="icr-lb icr-cl">
        <header class="icr-lb-head">
          <button type="button" class="icr-code big" data-icr="copy" data-code="${esc(item.code)}" title="Copy code ${esc(item.code)}">${esc(item.code)}</button>
          <div class="icr-lb-title">
            <h3>${esc(item.mainIdea || item.code)}</h3>
            <p>${esc(meta)} · change ${idx + 1} of ${items.length}</p>
          </div>
          <div class="icr-lb-nav">
            <button type="button" class="btn small" data-icr="clight-prev" title="Previous change" ${idx <= 0 ? 'disabled' : ''}>‹ Prev</button>
            <span class="icr-lb-pos">${idx + 1} / ${items.length}</span>
            <button type="button" class="btn small" data-icr="clight-next" title="Next change" ${idx >= items.length - 1 ? 'disabled' : ''}>Next ›</button>
            <button type="button" class="icr-lb-close" id="icrClClose" data-icr="clight-close" title="Close (Esc)" aria-label="Close compare view">✕</button>
          </div>
        </header>
        <div class="icr-lb-body icr-cl-body">
          <section class="icr-lb-pane icr-lb-iconpane">
            <div class="icr-lb-panehead">
              <span class="icr-lb-label" id="icrClLabel">${slot === 'original' ? 'Original icon' : `Option ${esc(info.letter)}`}${isPicked ? ' · ✓ Winner' : ''}${info.recommended ? ' · ★ Our pick' : ''} · 16×16</span>
              <div class="icr-lb-zoom">
                <button type="button" class="icr-zbtn" data-icr="clight-out" title="Zoom out" aria-label="Zoom out">−</button>
                <input type="range" id="icrClZoom" min="${LB_MIN}" max="${LB_MAX}" step="16" value="${z}" aria-label="Zoom selected icon">
                <button type="button" class="icr-zbtn" data-icr="clight-in" title="Zoom in" aria-label="Zoom in">+</button>
                <output class="icr-zval" id="icrClZoomOut">${z} px</output>
                <button type="button" class="icr-zreset" data-icr="clight-fit" title="Reset zoom">Reset</button>
              </div>
            </div>
            <div class="icr-lb-iconstage icr-cl-stage">
              <button type="button" class="icr-cl-pickstage${isPicked ? ' picked' : ''}" data-icr="clight-pick" data-code="${esc(item.code)}" data-slot="${esc(slot)}"
                title="${isPicked ? 'This is the picked winner' : 'Click to pick this icon as the winner'}" aria-label="Pick this icon as the winner" aria-pressed="${isPicked ? 'true' : 'false'}">
                <img id="icrClImg" class="icr-lb-icon" src="${esc(info.iconUrl || '')}" alt="${esc(item.code)} — ${esc(info.label)}"
                  width="16" height="16" style="width:${z}px;height:${z}px" draggable="false">
                ${isPicked ? '<span class="icr-chg-pickedtag">★ Winner</span>' : ''}
              </button>
            </div>
            <div class="icr-cl-slots" role="group" aria-label="Original and candidate icons">${slotTabs}</div>
          </section>
          <section class="icr-lb-pane icr-cl-info">
            <div class="icr-cl-decision">
              <div class="icr-cl-decisionhead">
                <span class="icr-chg-state ${stateClass}">${esc(decisionStateLabel(item, dec))}</span>
                <span class="icr-chg-notestate" data-note-state="${esc(item.code)}"></span>
              </div>
              <div class="icr-cl-actions">
                <button type="button" class="btn small${isPicked ? ' primary' : ''}" data-icr="clight-pick" data-code="${esc(item.code)}" data-slot="${esc(slot)}">${isPicked ? '✓ Winner' : 'Pick as winner'}</button>
                <button type="button" class="btn small icr-act-accept${acceptedHere ? ' on' : ''}" data-icr="clight-accept" data-code="${esc(item.code)}" data-slot="${esc(slot)}" aria-pressed="${acceptedHere ? 'true' : 'false'}">${acceptedHere ? '✓ Accepted · click to undo' : 'Accept this icon'}</button>
                <button type="button" class="btn small icr-act-rework${reworkHere ? ' on' : ''}" data-icr="clight-rework" data-code="${esc(item.code)}" data-slot="${esc(slot)}" aria-pressed="${reworkHere ? 'true' : 'false'}">${reworkHere ? '✓ In rework queue · click to remove' : 'Add to rework queue'}</button>
              </div>
              <label class="icr-chg-notewrap">
                <span class="icr-chg-notelabel">Notes</span>
                <textarea class="icr-chg-note" data-note-code="${esc(item.code)}" rows="2"
                  placeholder="What should the agent keep, fix, or try next?">${esc(dec.note || '')}</textarea>
              </label>
            </div>
            <div class="icr-lb-label">Selected icon</div>
            <h4 class="icr-cl-selhead"><span class="icr-cl-selletter">${esc(info.letter)}</span> ${esc(info.label)}${isPicked ? ' <span class="icr-chg-pickedchip">★ Winner</span>' : ''}${info.recommended ? ' <span class="icr-chg-rec">★ Our pick</span>' : ''}</h4>
            <dl class="icr-facts">
              ${info.what ? `<div class="icr-fact"><dt>What it is</dt><dd>${esc(info.what)}</dd></div>` : ''}
              ${info.why ? `<div class="icr-fact"><dt>${slot === 'original' ? 'Why it is' : 'Why it fits'}</dt><dd>${esc(info.why)}</dd></div>` : ''}
              ${info.source ? `<div class="icr-fact"><dt>Source</dt><dd>${esc(info.source)}</dd></div>` : ''}
              ${info.review ? `<div class="icr-fact"><dt>Review</dt><dd>${esc(info.review)}</dd></div>` : ''}
            </dl>
            ${changeContextHtml(item, true)}
          </section>
        </div>
      </div>`;
    lb.classList.remove('hidden');
  }

  /* ------------------------------------------------------------------ */
  /* lightbox: big icon + big source                                    */
  /* ------------------------------------------------------------------ */

  function showLight(book, code) {
    if (!S || !book) return;
    const icons = book.icons || [];
    const idx = icons.findIndex((icon) => icon.code === code);
    if (idx < 0) return;
    const iconZoom = clamp(Math.max(320, S.iconSize + 192), LB_MIN, LB_MAX);
    S.light = { book, idx, iconZoom, pageZoom: 100 };
    renderLightbox();
  }

  function openIcon(code, job) {
    if (!S || !code) return Promise.resolve();
    const owner = S;
    const targetJob = job || owner.selectedJob || '';
    if (!targetJob) return Promise.resolve();
    const cached = owner.cache.get(targetJob);
    if (cached) {
      showLight(cached, code);
      return Promise.resolve(cached);
    }
    return fetchJson('/api/icons/library/book/' + encodeURIComponent(targetJob))
      .then((book) => {
        if (S !== owner) return null;
        owner.cache.set(targetJob, book);
        showLight(book, code);
        return book;
      })
      .catch((err) => {
        YM.toast((err && err.message) || 'Could not open that icon.', '', 2400);
        return null;
      });
  }

  function closeLightbox() {
    if (!S) return;
    if (S.rlight) { closeReviewLight(); return; }
    if (!S.light) return;
    S.light = null;
    const lb = $('#icrLightbox', S.root);
    if (lb) {
      lb.classList.add('hidden');
      lb.innerHTML = '';
    }
  }

  function stepLight(delta) {
    if (!S || !S.light || !S.light.book) return;
    const icons = S.light.book.icons || [];
    const next = S.light.idx + delta;
    if (next < 0 || next >= icons.length) return;
    S.light.idx = next;
    S.light.pageZoom = 100;
    renderLightbox();
  }

  function setLightIconZoom(value) {
    if (!S || !S.light) return;
    S.light.iconZoom = clamp(Math.round(Number(value) || 320), LB_MIN, LB_MAX);
    const img = $('#icrLbIcon', S.root);
    if (img) {
      img.style.width = S.light.iconZoom + 'px';
      img.style.height = S.light.iconZoom + 'px';
    }
    const range = $('#icrLbIconZoom', S.root);
    if (range) range.value = String(S.light.iconZoom);
    const out = $('#icrLbIconOut', S.root);
    if (out) out.textContent = S.light.iconZoom + ' px';
  }

  function setLightPageZoom(value) {
    if (!S || !S.light) return;
    S.light.pageZoom = clamp(Math.round(Number(value) || 100), 100, 400);
    const img = $('#icrLbPage', S.root);
    if (img) img.style.width = S.light.pageZoom + '%';
    const range = $('#icrLbPageZoom', S.root);
    if (range) range.value = String(S.light.pageZoom);
    const out = $('#icrLbPageOut', S.root);
    if (out) out.textContent = S.light.pageZoom + '%';
  }

  function renderLightbox() {
    if (!S || !S.root || !S.light || !S.light.book) return;
    const lb = $('#icrLightbox', S.root);
    if (!lb) return;
    const book = S.light.book;
    const icons = book.icons || [];
    const icon = icons[S.light.idx];
    if (!icon) { closeLightbox(); return; }
    const isPage = icon.sourceKind === 'page' && icon.pageUrl;
    const pageZoom = S.light.pageZoom;
    lb.innerHTML = `
      <div class="icr-lb">
        <header class="icr-lb-head">
          <button type="button" class="icr-code big" data-icr="copy" data-code="${esc(icon.code)}"
            title="Copy code ${esc(icon.code)}">${esc(icon.code)}</button>
          <div class="icr-lb-title">
            <h3>${esc(icon.title)}</h3>
            <p>${esc(book.title)} · icon ${icon.number} of ${icons.length}</p>
          </div>
          <div class="icr-lb-nav">
            <button type="button" class="btn small" data-icr="lb-prev" title="Previous icon (←)" ${S.light.idx <= 0 ? 'disabled' : ''}>‹ Prev</button>
            <span class="icr-lb-pos">${S.light.idx + 1} / ${icons.length}</span>
            <button type="button" class="btn small" data-icr="lb-next" title="Next icon (→)" ${S.light.idx >= icons.length - 1 ? 'disabled' : ''}>Next ›</button>
            <button type="button" class="icr-lb-close" id="icrLbClose" data-icr="lb-close" title="Close (Esc)" aria-label="Close compare view">✕</button>
          </div>
        </header>
        <div class="icr-lb-body">
          <section class="icr-lb-pane icr-lb-iconpane">
            <div class="icr-lb-panehead">
              <span class="icr-lb-label">Pixel icon · 16×16</span>
              <div class="icr-lb-zoom">
                <button type="button" class="icr-zbtn" data-icr="lb-icon-out" title="Zoom icon out" aria-label="Zoom icon out">−</button>
                <input type="range" id="icrLbIconZoom" min="${LB_MIN}" max="${LB_MAX}" step="16"
                  value="${S.light.iconZoom}" aria-label="Icon zoom">
                <button type="button" class="icr-zbtn" data-icr="lb-icon-in" title="Zoom icon in" aria-label="Zoom icon in">+</button>
                <output class="icr-zval" id="icrLbIconOut">${S.light.iconZoom} px</output>
              </div>
            </div>
            <div class="icr-lb-iconstage">
              <img id="icrLbIcon" class="icr-lb-icon" src="${esc(icon.iconUrl)}"
                alt="${esc(icon.code)} icon" width="16" height="16"
                style="width:${S.light.iconZoom}px;height:${S.light.iconZoom}px" draggable="false">
            </div>
          </section>
          <section class="icr-lb-pane icr-lb-sourcepane">
            ${isPage ? `
              <div class="icr-lb-panehead">
                <span class="icr-lb-label">Source page</span>
                <div class="icr-lb-zoom">
                  <button type="button" class="icr-zbtn" data-icr="lb-page-out" title="Zoom page out" aria-label="Zoom page out">−</button>
                  <input type="range" id="icrLbPageZoom" min="100" max="400" step="10"
                    value="${pageZoom}" aria-label="Page zoom">
                  <button type="button" class="icr-zbtn" data-icr="lb-page-in" title="Zoom page in" aria-label="Zoom page in">+</button>
                  <output class="icr-zval" id="icrLbPageOut">${pageZoom}%</output>
                  <button type="button" class="icr-zreset" data-icr="lb-page-fit" title="Fit the whole page">Fit</button>
                </div>
              </div>
              <div class="icr-lb-pagescroll" id="icrLbPageScroll">
                <img id="icrLbPage" class="icr-lb-page" src="${esc(icon.pageUrl)}"
                  alt="Source page for icon ${esc(icon.code)}" style="width:${pageZoom}%">
              </div>
              <div class="icr-lb-pagecap">${esc(pageCaption(icon))}</div>
            ` : sourceBoxHtml(icon, true)}
          </section>
          <aside class="icr-lb-notes">
            <div class="icr-lb-label">What &amp; why</div>
            ${factsHtml(icon, isPage)}
            ${moreDetailsHtml(icon)}
          </aside>
        </div>
      </div>`;
    lb.classList.remove('hidden');
    const closeBtn = $('#icrLbClose', lb);
    if (closeBtn) { try { closeBtn.focus(); } catch (e) { /* ignore */ } }
  }

  /* ------------------------------------------------------------------ */
  /* rework prompt                                                      */
  /* ------------------------------------------------------------------ */

  function buildReworkPrompt() {
    if (!S || !S.batch) return { text: '', count: 0 };
    const batch = S.batch;
    const items = (batch.items || []).filter((it) => decisionFor(it.code).status === 'rework');
    const n = items.length;
    if (!n) return { text: '', count: 0 };
    const lines = [];
    lines.push(`You are reworking selected 16×16 pixel-art Yoto icons from the "${batch.title || 'icon review'}" review (batch id: ${batch.id || 'review'}).`);
    lines.push('');
    lines.push(`Scope: rework ONLY ${n === 1 ? 'the icon' : `the ${n} icons`} listed below. Leave every other icon alone.`);
    lines.push('');
    lines.push('For each icon:');
    lines.push('- Try again using the story context, my selected winner, and my notes.');
    lines.push('- Produce 4 fresh 16×16 PNG candidates under the same icon code.');
    lines.push('- If I picked a winner, treat it as the direction I like: refine it and fix what my notes call out. If no winner is picked, choose a better direction from the context and notes.');
    lines.push('- Keep it readable at 16 px: bold silhouette, clean pixel clusters, no text or letters, no clutter, no five-fingered hands.');
    lines.push('- Do not overwrite the current icon library or publish to Yoto. Stage the new candidates for me to review under the same icon code.');
    lines.push('- Reply with a short summary of what you changed for each icon.');
    lines.push('');
    lines.push(`Rework queue (${n} icon${n === 1 ? '' : 's'}):`);
    items.forEach((item) => {
      const dec = decisionFor(item.code);
      const ctx = item.context || {};
      const orig = item.original || {};
      lines.push('');
      lines.push('---');
      lines.push(`ICON ${item.code} — ${item.bookTitle || 'Book'}${item.chapterTitle ? ' — ' + item.chapterTitle : ''} (track ${item.track})`);
      if (item.mainIdea) lines.push(`Story moment: ${item.mainIdea}`);
      if (ctx.bestMoment) lines.push(`Best moment: ${ctx.bestMoment}`);
      if (ctx.keyLabel) lines.push(`Chosen visual: ${ctx.keyLabel}`);
      if (orig.review) lines.push(`Why the original was flagged: ${orig.review}`);
      if (dec.winner) {
        const info = changeSlotInfo(item, dec.winner);
        const wname = dec.winner === 'original' ? 'Original' : `Option ${info.letter} — ${info.label || 'untitled'}`;
        lines.push(`My selected winner (direction to refine): ${wname}`);
        if (info.what) lines.push(`  What it shows: ${info.what}`);
        if (info.why) lines.push(`  Why it fits: ${info.why}`);
      } else {
        lines.push('My selected winner: (none picked — use your judgment from the brief)');
      }
      lines.push(`My notes: ${dec.note && dec.note.trim() ? dec.note.trim() : '(none)'}`);
    });
    lines.push('');
    lines.push('---');
    lines.push(n === 1
      ? 'Stage the new candidates for this icon for review. Do not touch the other icons.'
      : `Stage the new candidates for these ${n} icons for review. Do not touch the other icons.`);
    return { text: lines.join('\n'), count: n };
  }

  function openReworkPrompt() {
    if (!S) return;
    const built = buildReworkPrompt();
    if (!built.count) {
      YM.toast('Add at least one icon to the rework queue first.', '', 2600);
      return;
    }
    S.prompt = { text: built.text, count: built.count };
    renderPromptDialog();
  }

  function closePromptDialog() {
    if (!S) return;
    S.prompt = null;
    const dlg = $('#icrPromptDlg', S.root);
    if (dlg) {
      dlg.classList.add('hidden');
      dlg.innerHTML = '';
    }
  }

  function renderPromptDialog() {
    if (!S || !S.root) return;
    const dlg = $('#icrPromptDlg', S.root);
    if (!dlg) return;
    if (!S.prompt) {
      dlg.classList.add('hidden');
      dlg.innerHTML = '';
      return;
    }
    const count = S.prompt.count || 0;
    const text = S.prompt.text || '';
    dlg.innerHTML = `<div class="icr-promptbox" role="document">
      <header class="icr-prompthead">
        <div>
          <div class="icr-lb-label">Rework queue</div>
          <h3>Prompt for your AI agent</h3>
          <p>${count} icon${count === 1 ? '' : 's'} · each entry includes the code, book, story moment, picked winner, and your notes.</p>
        </div>
        <button type="button" class="icr-lb-close" id="icrPromptClose" data-icr="prompt-close" title="Close (Esc)" aria-label="Close rework prompt">✕</button>
      </header>
      <textarea id="icrPromptText" class="icr-prompttext" spellcheck="false" aria-label="Rework prompt">${esc(text)}</textarea>
      <footer class="icr-promptfoot">
        <span class="icr-promptmeta" id="icrPromptMeta">${text.length} characters · edit before copying if you like</span>
        <button type="button" class="btn" data-icr="prompt-download">Download .txt</button>
        <button type="button" class="btn primary" data-icr="prompt-copy" id="icrPromptCopy">Copy prompt</button>
        <button type="button" class="btn" data-icr="prompt-close">Close</button>
      </footer>
    </div>`;
    dlg.classList.remove('hidden');
    const ta = $('#icrPromptText', dlg);
    if (ta) {
      try { ta.focus(); ta.setSelectionRange(0, 0); ta.scrollTop = 0; } catch (e) { /* ignore */ }
    }
  }

  function promptTextValue() {
    const ta = S && S.root ? $('#icrPromptText', S.root) : null;
    return ta ? String(ta.value || '') : ((S && S.prompt && S.prompt.text) || '');
  }

  function copyPrompt() {
    const text = promptTextValue();
    if (!text) return;
    copyText(text, (ok) => {
      if (!ok) {
        YM.toast('Could not copy — select the prompt and press Ctrl+C', '', 3200);
        return;
      }
      if (S && S.prompt) S.prompt.text = text;
      YM.toast('Rework prompt copied — paste it to your AI agent', 'good', 2600);
      const btn = S && S.root ? $('#icrPromptCopy', S.root) : null;
      if (btn) {
        const old = btn.textContent;
        btn.textContent = 'Copied ✓';
        setTimeout(() => { if (btn.isConnected) btn.textContent = old; }, 1600);
      }
    });
  }

  function downloadPrompt() {
    const text = promptTextValue();
    if (!text) return;
    const name = 'icon-rework-prompt-' + ((S && S.batch && S.batch.id) || 'review') + '.txt';
    const blob = new Blob([text], { type: 'text/plain;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = name;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    YM.toast('Downloaded ' + name, 'good', 2200);
  }

  /* ------------------------------------------------------------------ */
  /* clipboard                                                          */
  /* ------------------------------------------------------------------ */

  function fallbackCopy(text, done) {
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.setAttribute('readonly', '');
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.select();
    try { document.execCommand('copy'); done(true); } catch (e) { done(false); }
    ta.remove();
  }

  function copyText(text, done) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(() => done(true)).catch(() => fallbackCopy(text, done));
    } else {
      fallbackCopy(text, done);
    }
  }

  function copyCode(code, el) {
    const done = (ok) => {
      if (ok) {
        YM.toast(`Copied ${code}`, 'good', 1600);
        if (el) {
          el.classList.add('icr-copied');
          setTimeout(() => el.classList.remove('icr-copied'), 1100);
        }
      } else {
        YM.toast(`Could not copy — the code is ${code}`, '', 2400);
      }
    };
    copyText(code, done);
  }

  /* ------------------------------------------------------------------ */
  /* events                                                             */
  /* ------------------------------------------------------------------ */

  function onRootClick(e) {
    if (!S) return;
    if (e.target && e.target.id === 'icrLightbox') { closeLightbox(); return; }
    if (e.target && e.target.id === 'icrPromptDlg') { closePromptDialog(); return; }
    const el = e.target.closest('[data-icr]');
    if (!el) return;
    const act = el.dataset.icr;
    if (act === 'mode-library') {
      setMode('library');
    } else if (act === 'mode-changes') {
      setMode('changes');
    } else if (act === 'mode-lab') {
      setMode('lab');
    } else if (act === 'change-section') {
      S.section = el.dataset.section || 'all';
      if (S.query) {
        S.query = '';
        const search = $('#icrSearch', S.root);
        if (search) search.value = '';
        const clear = $('#icrClear', S.root);
        if (clear) clear.classList.add('hidden');
        setJumpMsg('', '');
      }
      renderChangeList(true);
      renderChanges();
      if (S.mainEl) S.mainEl.scrollTop = 0;
    } else if (act === 'change-clear-search') {
      clearSearch(true);
    } else if (act === 'all') {
      selectAll();
    } else if (act === 'book') {
      selectBook(el.dataset.job || '');
    } else if (act === 'open') {
      openIcon(el.dataset.code || '', el.dataset.job || '');
    } else if (act === 'chg-open') {
      showChangeLight(el.dataset.code || '', el.dataset.slot || 'original');
    } else if (act === 'chg-pick' || act === 'clight-pick') {
      pickWinner(el.dataset.code || '', el.dataset.slot || 'original');
    } else if (act === 'chg-accept' || act === 'clight-accept') {
      toggleAccept(el.dataset.code || '', act === 'clight-accept' ? (el.dataset.slot || 'original') : '');
    } else if (act === 'chg-rework' || act === 'clight-rework') {
      toggleRework(el.dataset.code || '', act === 'clight-rework' ? (el.dataset.slot || 'original') : '');
    } else if (act === 'gen-prompt') {
      openReworkPrompt();
    } else if (act === 'prompt-close') {
      closePromptDialog();
    } else if (act === 'prompt-copy') {
      copyPrompt();
    } else if (act === 'prompt-download') {
      downloadPrompt();
    } else if (act === 'chg-out') {
      const code = el.dataset.code || '';
      setChangeZoom(code, changeZoomFor(code) - 16);
    } else if (act === 'chg-in') {
      const code = el.dataset.code || '';
      setChangeZoom(code, changeZoomFor(code) + 16);
    } else if (act === 'chg-reset') {
      setChangeZoom(el.dataset.code || '', 0, true);
    } else if (act === 'clight-close') {
      closeReviewLight();
    } else if (act === 'clight-prev') {
      stepChangeLightItem(-1);
    } else if (act === 'clight-next') {
      stepChangeLightItem(1);
    } else if (act === 'clight-slot') {
      if (S.rlight) {
        S.rlight.slot = el.dataset.slot || 'original';
        renderChangeLightbox();
      }
    } else if (act === 'clight-out') {
      setChangeLightZoom((S.rlight ? S.rlight.zoom : 320) - 32);
    } else if (act === 'clight-in') {
      setChangeLightZoom((S.rlight ? S.rlight.zoom : 320) + 32);
    } else if (act === 'clight-fit') {
      setChangeLightZoom(clamp(Math.max(320, S.iconSize + 192), LB_MIN, LB_MAX));
    } else if (act === 'copy') {
      e.preventDefault();
      copyCode(el.dataset.code || '', el);
    } else if (act === 'zoom-out') {
      applyZoom(S.iconSize - 16);
    } else if (act === 'zoom-in') {
      applyZoom(S.iconSize + 16);
    } else if (act === 'zoom-reset') {
      applyZoom(DEFAULT_ICON);
    } else if (act === 'clear-search') {
      clearSearch(true);
    } else if (act === 'reload') {
      if (!S || !S.root) return;
      const host = S.host;
      const preferJob = S.preferJob;
      const mode = S.mode === 'changes' ? 'changes' : 'library';
      unmount();
      mount(host, { preferJob, mode });
    } else if (act === 'lb-close') {
      closeLightbox();
    } else if (act === 'lb-prev') {
      stepLight(-1);
    } else if (act === 'lb-next') {
      stepLight(1);
    } else if (act === 'lb-icon-out') {
      setLightIconZoom((S.light ? S.light.iconZoom : 320) - 32);
    } else if (act === 'lb-icon-in') {
      setLightIconZoom((S.light ? S.light.iconZoom : 320) + 32);
    } else if (act === 'lb-page-out') {
      setLightPageZoom((S.light ? S.light.pageZoom : 100) - 25);
    } else if (act === 'lb-page-in') {
      setLightPageZoom((S.light ? S.light.pageZoom : 100) + 25);
    } else if (act === 'lb-page-fit') {
      setLightPageZoom(100);
    }
  }

  function onRootInput(e) {
    if (!S) return;
    const t = e.target;
    if (!t) return;
    if (t.dataset && t.dataset.noteCode) {
      onNoteInput(t);
      return;
    }
    if (t.id === 'icrPromptText') {
      const meta = $('#icrPromptMeta', S.root);
      if (meta) meta.textContent = String(t.value || '').length + ' characters · edit before copying if you like';
      return;
    }
    if (t.dataset && t.dataset.zoomCode) {
      setChangeZoom(t.dataset.zoomCode, Number(t.value));
      return;
    }
    if (t.id === 'icrClZoom') {
      setChangeLightZoom(Number(t.value));
      return;
    }
    if (!t.id) return;
    if (t.id === 'icrSearch') {
      S.query = String(t.value || '').trim().toLowerCase();
      const clear = $('#icrClear', S.root);
      if (clear) clear.classList.toggle('hidden', !t.value);
      updateJumpHint();
      if (S.mode !== 'library') {
        if (S.searchTimer) clearTimeout(S.searchTimer);
        S.searchTimer = setTimeout(() => {
          S.searchTimer = null;
          if (S && S.mode !== 'library') renderChanges();
        }, 110);
        return;
      }
      renderBookList(true);
      if (S.view === 'all') {
        if (S.searchTimer) clearTimeout(S.searchTimer);
        S.searchTimer = setTimeout(() => {
          S.searchTimer = null;
          if (S && S.mode === 'library' && S.view === 'all') renderGallery();
        }, 110);
      }
    } else if (t.id === 'icrSize') {
      applyZoom(Number(t.value));
    } else if (t.id === 'icrLbIconZoom') {
      setLightIconZoom(Number(t.value));
    } else if (t.id === 'icrLbPageZoom') {
      setLightPageZoom(Number(t.value));
    }
  }

  function onRootChange(e) {
    if (!S) return;
    const t = e.target;
    if (t && t.dataset && t.dataset.noteCode) {
      flushNote(String(t.dataset.noteCode).toLowerCase());
      return;
    }
    if (t && t.id === 'icrPagesOnly' && S.mode === 'library') {
      S.pagesOnly = !!t.checked;
      renderBookList(true);
      updateJumpHint();
      if (S.view === 'all') renderGallery();
    }
  }

  function clearSearch(focus) {
    if (!S || !S.root) return;
    S.query = '';
    const search = $('#icrSearch', S.root);
    if (search) {
      search.value = '';
      if (focus) { try { search.focus(); } catch (e) { /* ignore */ } }
    }
    const clear = $('#icrClear', S.root);
    if (clear) clear.classList.add('hidden');
    if (S.mode !== 'library') {
      renderChanges();
    } else {
      renderBookList(true);
      if (S.view === 'all') renderGallery();
    }
    setJumpMsg('', '');
  }

  function onRootKeyDown(e) {
    if (!S) return;
    const t = e.target;
    if (t && t.id === 'icrSearch') {
      if (e.key === 'Enter') {
        e.preventDefault();
        handleSearchEnter();
      } else if (e.key === 'Escape' && t.value) {
        e.preventDefault();
        e.stopPropagation();
        clearSearch(true);
      }
    }
  }

  function onDocKey(e) {
    if (!S) return;
    if (S.prompt) {
      if (e.key === 'Escape') {
        e.preventDefault();
        e.stopImmediatePropagation();
        closePromptDialog();
      }
      return;
    }
    if (!S.light && !S.rlight) return;
    const tag = (e.target && e.target.tagName) || '';
    const typing = /^(INPUT|SELECT|TEXTAREA)$/.test(tag);
    if (S.rlight) {
      if (e.key === 'Escape') {
        e.preventDefault();
        e.stopImmediatePropagation();
        closeReviewLight();
      } else if (!typing && e.key === 'ArrowLeft') {
        e.preventDefault();
        e.stopImmediatePropagation();
        stepChangeLightSlot(-1);
      } else if (!typing && e.key === 'ArrowRight') {
        e.preventDefault();
        e.stopImmediatePropagation();
        stepChangeLightSlot(1);
      }
      return;
    }
    if (e.key === 'Escape') {
      e.preventDefault();
      e.stopImmediatePropagation();
      closeLightbox();
    } else if (!typing && e.key === 'ArrowLeft') {
      e.preventDefault();
      e.stopImmediatePropagation();
      stepLight(-1);
    } else if (!typing && e.key === 'ArrowRight') {
      e.preventDefault();
      e.stopImmediatePropagation();
      stepLight(1);
    }
  }

  YM.IconReview = {
    mount,
    unmount,
    open: openStandalone,
    openStandalone,
    isMounted,
    resolveCode,
    _state: () => S,
  };
})(window.YM);
