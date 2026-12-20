/* Michael Yoto Maker — the real Yoto library.
 *
 * GET /content/mine lists every card in the account. A card's chapters need
 * /content/{cardId}, which requires the view scope; when the connection is
 * older than that grant the screen says so once and offers a reconnect,
 * instead of hiding the library the user already has.
 *
 * Editing is deliberately narrow: title, author and cover. Those are the
 * fields that make a library legible, and they can be written back with the
 * full card GET /content/{id} returns. Audio itself is never re-uploaded here.
 */
(function (YM) {
  'use strict';

  const $ = YM.$;
  const esc = YM.esc;
  const Shell = () => YM.Shell;

  const S = {
    query: '',
    filter: 'all',
    sort: 'recent',
    detailId: null,
    detail: null,
    detailLoading: false,
    detailError: null,
    needsScope: false,
    uploading: false,
    saving: false,
  };

  function cards() {
    return Shell().state.yotoCards || [];
  }

  function config() {
    return Shell().state.config;
  }

  function connected() {
    const cfg = config();
    return !!(cfg && cfg.yoto && cfg.yoto.connected);
  }

  function localJob(cardId) {
    return Shell().localJobForCard(cardId);
  }

  function filtered() {
    const q = S.query.trim().toLowerCase();
    let list = cards();
    if (q) {
      list = list.filter((c) =>
        (c.title || '').toLowerCase().includes(q) ||
        (c.author || '').toLowerCase().includes(q));
    }
    if (S.filter === 'missing') list = list.filter((c) => !c.cover);
    if (S.filter === 'local') list = list.filter((c) => !!localJob(c.cardId));
    if (S.sort === 'title') {
      list = list.slice().sort((a, b) => (a.title || '').localeCompare(b.title || ''));
    }
    return list;
  }

  function canEdit() {
    const cfg = config();
    return !!(cfg && cfg.yoto && cfg.yoto.connected && cfg.yoto.canEdit);
  }

  function pageHead(count, missing) {
    const editBanner = connected() && !canEdit()
      ? `<div class="banner" style="margin-bottom:18px">
          <div class="ic"><svg viewBox="0 0 24 24"><path d="M12 3v10.5M12 13.5a3 3 0 0 0 3-3V6a3 3 0 1 0-6 0v4.5a3 3 0 0 0 3 3Z" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round"/><path d="M6.5 10.5v.5a5.5 5.5 0 0 0 11 0v-.5M12 16.5V21M9 21h6" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/></svg></div>
          <div><b>Editing is locked on this Yoto connection</b>
            <p>You can browse every card, but changing a title or adding a cover needs one extra read permission. Reconnect once — same account, one more consent screen.</p></div>
          <button class="btn primary" data-act="reconnect">Enable editing</button>
        </div>`
      : '';
    return `<div class="page-head">
      <div>
        <div class="eyebrow"><span class="pip"></span>Your Yoto</div>
        <h1>Yoto Library${count != null ? `<span class="count">${count}</span>` : ''}</h1>
        <p class="lede">The cards in your real Yoto account. Fix a title, add missing cover art, or jump to the local card that made it.</p>
      </div>
      <div class="head-actions">
        <button class="btn" data-act="icon-review" title="Review every pixel icon next to its source page or summary">Pixel icon review</button>
        <button class="btn" data-act="refresh" title="Ask Yoto for the latest list">Refresh</button>
        ${connected()
          ? `<button class="btn ${canEdit() ? 'ghost' : 'primary'}" data-act="reconnect"
               title="Reconnect if editing is locked">${canEdit() ? 'Reconnect' : 'Enable editing'}</button>`
          : '<button class="btn primary" data-act="connect">Connect Yoto</button>'}
      </div>
    </div>
    ${editBanner}
    ${canEdit() && missing != null && missing > 0 && S.filter !== 'missing'
      ? `<div class="callout" style="margin-bottom:18px">
          <div class="ic"><svg viewBox="0 0 24 24"><rect x="3.5" y="4.5" width="17" height="15" rx="2.4" fill="none" stroke="currentColor" stroke-width="1.8"/><circle cx="9" cy="10" r="1.7" fill="currentColor"/><path d="m5 18 5-5 3.5 3.5L16.5 13l2.8 3" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"/></svg></div>
          <div><b>${missing} card${missing === 1 ? '' : 's'} in your library ${missing === 1 ? 'has' : 'have'} no cover art.</b>
            <p>A cover makes a card obvious in the Yoto app and on newer players. Add one here without touching the audio.</p></div>
          <button class="btn primary" data-filter="missing">Show them</button>
        </div>`
      : ''}`;
  }

  function toolbar() {
    return `<div class="toolbar">
      <label class="search">
        <svg viewBox="0 0 24 24"><circle cx="11" cy="11" r="6.4" fill="none" stroke="currentColor" stroke-width="2"/><path d="m16 16 4 4" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>
        <input id="yotoQuery" type="search" placeholder="Search your Yoto library" autocomplete="off" spellcheck="false" value="${esc(S.query)}">
      </label>
      <button class="chip ${S.filter === 'all' ? 'on' : ''}" data-filter="all">All cards</button>
      <button class="chip ${S.filter === 'missing' ? 'on' : ''}" data-filter="missing">Missing art</button>
      <button class="chip ${S.filter === 'local' ? 'on' : ''}" data-filter="local">Made here</button>
      <span class="spacer"></span>
      <button class="chip ${S.sort === 'recent' ? 'on' : ''}" data-sort="recent">Recently updated</button>
      <button class="chip ${S.sort === 'title' ? 'on' : ''}" data-sort="title">A–Z</button>
    </div>`;
  }

  function cardTile(card) {
    const job = localJob(card.cardId);
    const author = card.author || (job && job.author) || '';
    return `<article class="ycard" data-card="${esc(card.cardId)}" tabindex="0" role="button"
        aria-label="${esc(card.title)}">
      <div class="yart">
        ${card.cover
          ? `<img src="${esc(card.cover)}" alt="" loading="lazy">`
          : `<div class="ph"><span class="initial">${esc((card.title || '?').slice(0, 1).toUpperCase())}</span>
               <svg viewBox="0 0 24 24"><rect x="3.5" y="4.5" width="17" height="15" rx="2.4" fill="none" stroke="currentColor" stroke-width="1.6"/><path d="m5 18 5-5 3.5 3.5L16.5 13l2.8 3" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round"/></svg></div>`}
        ${!card.cover ? '<span class="nocover">No cover</span>' : ''}
        ${job ? '<span class="local">Made here</span>' : ''}
      </div>
      <div class="ybody">
        <div class="ytitle">${esc(card.title)}</div>
        <div class="ymeta">
          ${author ? `<span>${esc(author)}</span><span class="sep">·</span>` : ''}
          <span>${Shell().fmtDur(card.duration) || 'unknown length'}</span>
        </div>
        <div class="yactions">
          <button class="btn tiny" data-open="${esc(card.cardId)}">Open</button>
          <button class="btn tiny" data-cover="${esc(card.cardId)}">${card.cover ? 'Change cover' : 'Add cover'}</button>
        </div>
      </div>
    </article>`;
  }

  function skeleton() {
    return `<div class="loading-grid">${Array.from({ length: 12 }, () => '<div class="skeleton"></div>').join('')}</div>`;
  }

  function renderList() {
    const box = $('#viewYoto');
    if (!box) return;
    const all = cards();
    const missing = all.filter((c) => !c.cover).length;
    const shown = filtered();
    const st = Shell().state;

    let body = '';
    if (!connected()) {
      body = `<div class="empty">
        <div class="ic"><svg viewBox="0 0 24 24"><path d="M7.5 18.5h9.8a3.7 3.7 0 0 0 .5-7.37 5.6 5.6 0 0 0-10.9-1.4A4.3 4.3 0 0 0 7.5 18.5Z" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round"/></svg></div>
        <h3>See the cards in your Yoto account</h3>
        <p>Connect once and your real library appears here with cover art, titles and chapters. Publishing uses the same connection.</p>
        <button class="btn primary" data-act="connect">Connect Yoto</button>
      </div>`;
    } else if (st.yotoLoading && !all.length) {
      body = skeleton();
    } else if (st.yotoError && !all.length) {
      const needs = st.yotoError.status === 403 || st.yotoError.status === 401;
      body = `<div class="banner ${needs ? '' : 'bad'}">
        <div class="ic"><svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9" fill="none" stroke="currentColor" stroke-width="1.8"/><path d="M12 7.5v5M12 16.5h.01" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg></div>
        <div><b>${needs ? 'Reconnect to read your library' : 'Could not load your Yoto library'}</b>
          <p>${esc(st.yotoError.message || 'Unknown error')}</p></div>
        <button class="btn primary" data-act="${needs ? 'reconnect' : 'refresh'}">${needs ? 'Reconnect' : 'Try again'}</button>
      </div>`;
    } else if (!shown.length) {
      body = `<div class="empty">
        <div class="ic"><svg viewBox="0 0 24 24"><circle cx="11" cy="11" r="6.4" fill="none" stroke="currentColor" stroke-width="1.9"/><path d="m16 16 4 4" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"/></svg></div>
        <h3>${S.query ? 'No cards match that search' : 'Nothing in this filter'}</h3>
        <p>${S.query ? 'Try a shorter title or clear the search.' : 'Switch back to All cards to see the whole library.'}</p>
      </div>`;
    } else {
      body = `<div class="ygrid">${shown.map(cardTile).join('')}</div>`;
    }

    const top = box.scrollTop;
    box.innerHTML = `<div class="page">
      ${pageHead(all.length || null, missing)}
      ${connected() ? toolbar() : ''}
      ${body}
    </div>`;
    box.scrollTop = top;
  }

  /* ------------------------------------------------------------------ */
  /* detail                                                             */
  /* ------------------------------------------------------------------ */

  function summaryFromId(cardId) {
    return (cards() || []).find((c) => c.cardId === cardId) || null;
  }

  function localChapters(job) {
    const rows = [];
    for (const card of job.cards || []) {
      for (const track of card.tracks || []) {
        rows.push({
          key: `local-${card.index}-${track.number}`,
          title: track.title || `Chapter ${track.number}`,
          duration: track.duration || 0,
          icon: track.iconUrl || '',
          number: track.number,
          card: card.index,
        });
      }
    }
    return rows;
  }

  function chapterRows(chapters) {
    if (!chapters || !chapters.length) {
      return `<div class="empty tight"><p>No chapter list available yet. Reconnect Yoto to read the card's chapters.</p></div>`;
    }
    return `<div class="rows">${chapters.map((ch, i) => `
      <div class="row">
        <span class="num">${i + 1}</span>
        <span class="ico">${ch.icon && ch.icon.startsWith('/')
          ? `<img src="${esc(ch.icon)}" alt="">`
          : esc((ch.title || '?').slice(0, 1))}</span>
        <div class="r-main">
          <div class="r-title">${esc(ch.title)}</div>
          <div class="r-sub">${ch.tracks ? `${ch.tracks} track${ch.tracks === 1 ? '' : 's'}` : 'Chapter'}</div>
        </div>
        <span class="r-dur">${Shell().fmtDur(ch.duration)}</span>
        <span></span>
      </div>`).join('')}</div>`;
  }

  function renderDetail() {
    const box = $('#viewYoto');
    if (!box) return;
    const id = S.detailId;
    const summary = (S.detail && S.detail.card) || summaryFromId(id);
    if (!summary) {
      box.innerHTML = `<div class="detail"><a class="backlink" href="#/yoto">Back to Yoto Library</a>
        <div class="empty"><h3>That card is not in the library list</h3>
        <p>Refresh the library and try again.</p></div></div>`;
      return;
    }
    const job = localJob(id);
    const chapters = S.detail ? S.detail.chapters : (job ? localChapters(job) : []);
    const chapterCount = chapters.length;
    const iconReady = !!job || (S.detail && (S.detail.chapters || []).length > 0);
    const format = (iso) => iso ? new Date(iso).toLocaleDateString(undefined,
      { year: 'numeric', month: 'short', day: 'numeric' }) : '—';
    const scopeBanner = S.needsScope ? `<div class="banner">
      <div class="ic"><svg viewBox="0 0 24 24"><path d="M12 3v10.5M12 13.5a3 3 0 0 0 3-3V6a3 3 0 1 0-6 0v4.5a3 3 0 0 0 3 3Z" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round"/><path d="M6.5 10.5v.5a5.5 5.5 0 0 0 11 0v-.5M12 16.5V21M9 21h6" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/></svg></div>
      <div><b>Editing this card needs one more permission</b>
        <p>Your Yoto sign-in predates the library screen. Reconnect once — the same account, one extra read permission — and titles, covers and chapters unlock.</p></div>
      <button class="btn primary" data-act="reconnect">Reconnect Yoto</button>
    </div>` : '';

    const editDisabled = S.needsScope ? 'disabled' : '';

    box.innerHTML = `<div class="detail">
      <a class="backlink" href="#/yoto">
        <svg viewBox="0 0 24 24"><path d="m14.5 6-6 6 6 6" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>
        Yoto Library
      </a>

      ${scopeBanner}

      <div class="detail-hero">
        <div class="detail-art wide" id="yotoArt">
          ${summary.cover
            ? `<img id="yotoArtImg" src="${esc(summary.cover)}" alt="">`
            : `<div class="ph"><span class="initial">${esc((summary.title || '?').slice(0, 1).toUpperCase())}</span>
                 <svg viewBox="0 0 24 24"><rect x="3.5" y="4.5" width="17" height="15" rx="2.4" fill="none" stroke="currentColor" stroke-width="1.6"/><path d="m5 18 5-5 3.5 3.5L16.5 13l2.8 3" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round"/></svg></div>`}
          <div class="art-actions">
            <button class="btn small" data-act="pick-cover" ${editDisabled}>${summary.cover ? 'Change cover' : 'Add cover'}</button>
          </div>
          <input type="file" id="yotoCoverInput" accept="image/*" hidden>
        </div>

        <div class="detail-copy">
          <div class="eyebrow"><span class="pip"></span>In your Yoto account</div>
          <h1>${esc(summary.title)}</h1>
          ${(summary.author || (job && job.author))
            ? `<div class="byline">${esc(summary.author || (job && job.author))}</div>`
            : '<div class="byline muted">No author on this card</div>'}
          <div class="detail-meta">
            <span class="badge good">In Yoto</span>
            ${!summary.cover ? '<span class="badge warn">No cover art</span>' : ''}
            ${job ? '<span class="badge blue">Made on this PC</span>' : ''}
            <span class="badge">${esc(summary.cardId)}</span>
          </div>
          <div class="detail-facts">
            <div class="fact"><div class="k">Duration</div><div class="v">${Shell().fmtDur(summary.duration) || '—'}</div></div>
            <div class="fact"><div class="k">Chapters</div><div class="v">${chapterCount || '—'}</div></div>
            <div class="fact"><div class="k">Updated</div><div class="v">${esc(format(summary.updatedAt))}</div></div>
            <div class="fact"><div class="k">Card ID</div><div class="v">${esc(summary.cardId)}</div></div>
          </div>
          <div class="detail-actions">
            <button class="btn primary" data-act="pick-cover" ${editDisabled}>${summary.cover ? 'Change cover' : 'Add cover art'}</button>
            ${iconReady ? '<button class="btn" data-act="icons">Pixel icons</button>' : ''}
            ${chapters.length ? '<button class="btn" data-act="sheet">Add to sheet</button>' : ''}
            ${job ? `<button class="btn ghost" data-act="open-local">Edit local card</button>` : ''}
            <button class="btn ghost" data-act="refresh">Refresh from Yoto</button>
          </div>
        </div>
      </div>

      <div class="split">
        <div class="stack">
          <div class="panel">
            <div class="panel-head"><h2>Card details</h2>
              <span class="muted" style="font-size:10.5px">Saved back to Yoto</span></div>
            <div class="panel-body">
              ${S.needsScope
                ? '<p class="muted" style="margin:0 0 2px;line-height:1.6">Reconnect above to edit the title and author. The cover picker unlocks at the same time.</p>'
                : `<div class="form-row">
                    <div class="field" style="flex:2 1 300px"><label for="yotoTitle">Title</label>
                      <input id="yotoTitle" value="${esc(summary.title)}" maxlength="200" spellcheck="false"></div>
                    <div class="field" style="flex:1 1 200px"><label for="yotoAuthor">Author</label>
                      <input id="yotoAuthor" value="${esc(summary.author || '')}" maxlength="160" spellcheck="false"></div>
                  </div>
                  <button class="btn primary" data-act="save-meta" ${S.saving ? 'disabled' : ''} id="yotoSaveMeta">
                    ${S.saving ? '<span class="spin"></span>Saving…' : 'Save changes'}</button>`}
            </div>
          </div>

          <div class="panel">
            <div class="panel-head"><h2>Chapters</h2><span class="muted" style="font-size:10.5px">${chapterCount || 0} total</span></div>
            <div class="panel-body flush">
              ${S.detailLoading && !chapters.length
                ? `<div style="padding:16px"><div class="skeleton" style="height:120px"></div></div>`
                : chapterRows(chapters)}
            </div>
          </div>
        </div>

        <div class="stack">
          <div class="sidebox">
            <h3>Cover art</h3>
            <p>Yoto shows cover art in the app and on newer players. It is separate from the audio, so replacing it never re-uploads a track.</p>
            <div class="cover-drop" id="yotoCoverDrop" style="margin-top:12px">
              <svg viewBox="0 0 24 24" style="width:22px;height:22px;display:block;margin:0 auto;color:var(--muted)"><path d="M12 16V4m0 0L7.5 8.5M12 4l4.5 4.5M4 16v2.5A1.5 1.5 0 0 0 5.5 20h13a1.5 1.5 0 0 0 1.5-1.5V16" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"/></svg>
              <p>Drop an image here, or choose a file.<br>It is cropped to 520 × 400 for Yoto.</p>
              <button class="btn small" data-act="pick-cover" ${editDisabled}>Choose image</button>
            </div>
          </div>

          <div class="sidebox">
            <h3>Player icons</h3>
            <p>The player's little screen shows one 16×16 picture per chapter.
              These are separate from the cover and never re-upload the audio.</p>
            ${iconReady
              ? '<button class="btn" data-act="icons">Edit pixel icons</button>'
              : `<p class="muted" style="margin-top:9px;font-size:10.5px">Reconnect Yoto to load this card's chapters, then pixel icons can be edited here.</p>`}
          </div>

          ${job ? `<div class="sidebox">
            <h3>Local card</h3>
            <p>This card was made here. The local copy owns the tracks, chapter titles and source files.</p>
            <div class="kv"><span>Job</span><span>${esc(job.id)}</span></div>
            <div class="kv"><span>Tracks</span><span>${(job.tracks || []).length}</span></div>
            <button class="btn" data-act="open-local">Open in My Cards</button>
          </div>` : ''}

          ${chapters.length ? `<div class="sidebox">
            <h3>Printable card</h3>
            <p>Adds a front (cover, title, author) and a numbered back for this
              card to Sheet Studio. It uses the cover and chapter list from
              Yoto, so the card does not need a local job.</p>
            <button class="btn" data-act="sheet">Add to sheet</button>
          </div>` : ''}

          <div class="sidebox danger-zone">
            <h3>Remove from Yoto</h3>
            <p>Deletes the card from the Yoto account. The local copy and its audio stay on this PC.</p>
            <button class="btn danger" data-act="delete" ${editDisabled}>Delete from Yoto…</button>
          </div>
        </div>
      </div>
    </div>`;
  }

  function renderDetailLoading() {
    const box = $('#viewYoto');
    if (!box) return;
    const summary = summaryFromId(S.detailId);
    if (summary) {
      S.detail = null;
      renderDetail();
    } else {
      box.innerHTML = `<div class="detail"><a class="backlink" href="#/yoto">Back to Yoto Library</a>
        <div class="skeleton" style="height:280px;margin-bottom:20px"></div></div>`;
    }
  }

  async function loadDetail(id) {
    S.detailError = null;
    S.needsScope = false;
    S.detailLoading = true;
    renderDetail();
    try {
      S.detail = await Shell().api('/api/yoto/card/' + encodeURIComponent(id));
      S.needsScope = false;
      // Keep the grid summary in sync with the full record.
      const list = Shell().state.yotoCards;
      if (list) {
        const i = list.findIndex((c) => c.cardId === id);
        if (i >= 0) list[i] = S.detail.card;
      }
    } catch (err) {
      S.detail = null;
      S.detailError = err;
      S.needsScope = err.status === 403;
    }
    S.detailLoading = false;
    if (S.detailId === id) renderDetail();
  }

  function show(id) {
    if (Shell().state.options && Shell().state.options.filter) {
      S.filter = Shell().state.options.filter;
      Shell().state.options.filter = null;
    }
    if (id) {
      S.detailId = decodeURIComponent(id);
      renderDetailLoading();
      loadDetail(S.detailId);
      return;
    }
    S.detailId = null;
    S.detail = null;
    S.needsScope = false;
    renderList();
    if (connected() && Shell().state.yotoCards === null && !Shell().state.yotoLoading) {
      Shell().loadYoto();
    }
  }

  /* ------------------------------------------------------------------ */
  /* actions                                                            */
  /* ------------------------------------------------------------------ */

  function pickCover() {
    const input = $('#yotoCoverInput');
    if (input) input.click();
  }

  async function uploadCover(file) {
    if (!file || !S.detailId) return;
    if (S.uploading) return;
    S.uploading = true;
    const box = $('#viewYoto');
    const btn = box && box.querySelector('[data-act="pick-cover"]');
    if (btn) btn.innerHTML = '<span class="spin"></span>Uploading…';
    try {
      await Shell().api('/api/yoto/card/' + encodeURIComponent(S.detailId) + '/cover', {
        method: 'POST',
        headers: { 'Content-Type': file.type || 'image/jpeg' },
        body: await file.arrayBuffer(),
      });
      YM.toast('Cover art updated on Yoto', 'good', 3200);
      S.uploading = false;
      await Shell().loadYoto(true);
      await loadDetail(S.detailId);
    } catch (err) {
      S.uploading = false;
      if (err.status === 403) {
        S.needsScope = true;
        renderDetail();
        YM.toast('Reconnect Yoto to add cover art.', 'err', 5000);
      } else {
        renderDetail();
        YM.toast(err.message || 'Could not upload that cover.', 'err', 5200);
      }
    }
  }

  async function saveMeta() {
    if (!S.detailId || S.saving) return;
    const title = ($('#yotoTitle') || {}).value || '';
    const author = ($('#yotoAuthor') || {}).value || '';
    if (!title.trim()) { YM.toast('A card needs a title.', 'err'); return; }
    S.saving = true;
    renderDetail();
    try {
      S.detail = await Shell().api('/api/yoto/card/' + encodeURIComponent(S.detailId) + '/meta', {
        method: 'POST',
        body: JSON.stringify({ title, author }),
      });
      S.needsScope = false;
      const list = Shell().state.yotoCards;
      if (list) {
        const i = list.findIndex((c) => c.cardId === S.detailId);
        if (i >= 0) list[i] = S.detail.card;
      }
      YM.toast('Card updated in your Yoto library', 'good', 3000);
      S.saving = false;
      renderDetail();
    } catch (err) {
      S.saving = false;
      if (err.status === 403) {
        S.needsScope = true;
        YM.toast('Reconnect Yoto to save changes.', 'err', 5000);
      } else {
        YM.toast(err.message || 'Could not save that card.', 'err', 5200);
      }
      renderDetail();
    }
  }

  function openIcons() {
    if (!S.detailId) return;
    const job = localJob(S.detailId);
    const chapters = (S.detail && S.detail.chapters) || [];
    // With a full card in hand, edit the pixels straight on the live card:
    // uploading an icon does not touch the audio or republish the tracks.
    if (chapters.length && YM.Icons) {
      const tracks = chapters
        .filter((ch, index) => ch.key)
        .map((ch, index) => ({
          number: index + 1,
          title: ch.title || `Chapter ${index + 1}`,
          duration: ch.duration || 0,
          iconUrl: ch.iconUrl || '',
          chapterKey: ch.key,
        }));
      if (tracks.length) {
        YM.Icons.open({
          id: null,
          title: (S.detail.card && S.detail.card.title) || 'Card',
          status: 'cloud',
          coverUrl: '',
          cards: [{ index: 1, tracks }],
        }, {
          cloudCardId: S.detailId,
          onClose: () => setTimeout(() => {
            if (S.detailId) loadDetail(S.detailId);
          }, 700),
        });
        return;
      }
    }
    // Older connection: the local card can still hold the icons and push them
    // with its normal publish path.
    if (job && YM.Icons) {
      YM.Icons.open(job, {
        onClose: () => {
          Shell().loadJobs();
          setTimeout(() => { if (S.detailId) loadDetail(S.detailId); }, 500);
        },
      });
      return;
    }
    YM.toast('Reconnect Yoto to edit pixel icons on this card.', 'err', 5200);
  }

  async function deleteCard() {
    const summary = (S.detail && S.detail.card) || summaryFromId(S.detailId);
    if (!summary) return;
    const ok = await Shell().confirmDialog({
      title: 'Delete this card from Yoto?',
      subtitle: esc(summary.title),
      body: `<p class="muted">The card is removed from the Yoto account and from every player.
        The local job, its audio and the printed sheet stay on this PC.</p>`,
      confirm: 'Delete from Yoto',
      danger: true,
    });
    if (!ok) return;
    try {
      await Shell().api('/api/yoto/card/' + encodeURIComponent(S.detailId), { method: 'DELETE' });
      YM.toast('Card deleted from Yoto', 'good', 3200);
      S.detailId = null;
      S.detail = null;
      await Shell().loadYoto(true);
      Shell().go('yoto');
    } catch (err) {
      YM.toast(err.message || 'Could not delete that card.', 'err', 5200);
    }
  }

  function onClick(event) {
    const act = event.target.closest('[data-act]');
    if (act) {
      const name = act.dataset.act;
      if (name === 'refresh') {
        if (S.detailId) loadDetail(S.detailId);
        Shell().loadYoto(true);
        return;
      }
      if (name === 'icon-review') {
        if (YM.IconReview) YM.IconReview.open();
        else YM.toast('The pixel icon review library did not load.', 'err');
        return;
      }
      if (name === 'connect' || name === 'reconnect') { Shell().connectYoto(); return; }
      if (name === 'pick-cover') { pickCover(); return; }
      if (name === 'save-meta') { saveMeta(); return; }
      if (name === 'icons') { openIcons(); return; }
      if (name === 'sheet') {
        if (S.detailId && YM.Library && YM.Library.addCloudToSheet) {
          YM.Library.addCloudToSheet(S.detailId);
        }
        return;
      }
      if (name === 'delete') { deleteCard(); return; }
      if (name === 'open-local') {
        const job = localJob(S.detailId);
        if (job) Shell().go('cards', job.id);
        return;
      }
    }
    const filter = event.target.closest('[data-filter]');
    if (filter) {
      S.filter = filter.dataset.filter;
      if (S.detailId) { S.detailId = null; S.detail = null; }
      renderList();
      return;
    }
    const sort = event.target.closest('[data-sort]');
    if (sort) {
      S.sort = sort.dataset.sort;
      renderList();
      return;
    }
    const coverBtn = event.target.closest('[data-cover]');
    if (coverBtn) {
      event.stopPropagation();
      Shell().go('yoto', coverBtn.dataset.cover);
      setTimeout(() => pickCover(), 120);
      return;
    }
    const open = event.target.closest('[data-open]');
    if (open) {
      event.stopPropagation();
      Shell().go('yoto', open.dataset.open);
      return;
    }
    const tile = event.target.closest('[data-card]');
    if (tile) {
      Shell().go('yoto', tile.dataset.card);
    }
  }

  function onChange(event) {
    if (event.target.id === 'yotoQuery') {
      S.query = event.target.value;
      const pos = event.target.selectionStart;
      renderList();
      const input = $('#yotoQuery');
      if (input) { input.focus(); try { input.setSelectionRange(pos, pos); } catch (e) { /* ignore */ } }
      return;
    }
    if (event.target.id === 'yotoCoverInput') {
      const file = event.target.files && event.target.files[0];
      if (file) uploadCover(file);
      event.target.value = '';
    }
  }

  function onKey(event) {
    if (event.target.id === 'yotoQuery') return;
    const tile = event.target.closest('[data-card]');
    if (tile && (event.key === 'Enter' || event.key === ' ')) {
      event.preventDefault();
      Shell().go('yoto', tile.dataset.card);
    }
  }

  function onDrag(event) {
    const drop = event.target.closest('#yotoCoverDrop');
    if (!drop) return;
    event.preventDefault();
    drop.classList.toggle('drag', event.type === 'dragover');
  }
  function onDropFile(event) {
    const drop = event.target.closest('#yotoCoverDrop');
    if (!drop) return;
    event.preventDefault();
    drop.classList.remove('drag');
    const file = event.dataTransfer && event.dataTransfer.files && event.dataTransfer.files[0];
    if (file) uploadCover(file);
  }

  function bind() {
    const box = $('#viewYoto');
    if (!box) return;
    box.addEventListener('click', onClick);
    box.addEventListener('input', onChange);
    box.addEventListener('change', onChange);
    box.addEventListener('keydown', onKey);
    box.addEventListener('dragover', onDrag);
    box.addEventListener('dragleave', onDrag);
    box.addEventListener('drop', onDropFile);
  }

  document.addEventListener('ym:yoto', () => {
    if (document.body.dataset.view !== 'yoto') return;
    if (S.detailId) {
      // A refresh from Yoto while looking at a card should not close it.
      const summary = summaryFromId(S.detailId);
      if (summary && S.detail) S.detail.card = summary;
      if (S.needsScope && canEdit()) loadDetail(S.detailId);
      else renderDetail();
    } else {
      renderList();
    }
  });
  document.addEventListener('ym:config', () => {
    if (document.body.dataset.view !== 'yoto') return;
    if (!S.detailId) {
      renderList();
      return;
    }
    // After the reconnect round trip the page must unlock itself: fetch the
    // full card again instead of leaving the old "reconnect" banner up.
    if (S.needsScope && canEdit()) loadDetail(S.detailId);
  });

  YM.YotoLibrary = { show, bind, state: S };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', bind);
  else bind();
})(window.YM);
