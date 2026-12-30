/* Michael Yoto Maker — My Cards.
 *
 * Every card this PC has built: downloads, prepared cards, published cards.
 * The detail screen is the card editor: rename it, retitle chapters, replace
 * the cover, draw 16×16 chapter icons, then publish or update it in place.
 */
(function (YM) {
  'use strict';

  const $ = YM.$;
  const esc = YM.esc;
  const Shell = () => YM.Shell;

  const SRC = {
    librivox: 'LibriVox', archive: 'Internet Archive', youtube: 'YouTube',
    abb: 'AudioBookBay', mam: 'MyAnonamouse', stremio: 'Stremio',
    epic: 'Epic!', overdrive: 'Libby', hoopla: 'Hoopla', spotify: 'Spotify',
    local: 'My files', compile: 'Compilation', recording: 'Recording',
  };

  const LANTERN_CATEGORIES = [
    ['stories', 'Stories'],
    ['activities', 'Activities'],
    ['sfx', 'Sound effects'],
    ['music', 'Music'],
  ];

  const S = {
    query: '',
    filter: 'all',
    detailId: null,
    job: null,
    tab: 'details',
    saving: false,
    lastStatus: '',
    lanternJob: null,
    lanternCategory: '',
  };

  function jobs() {
    return Shell().state.jobs || [];
  }

  function jobById(id) {
    return jobs().find((j) => j.id === id) || (S.job && S.job.id === id ? S.job : null);
  }

  function matches(job) {
    const q = S.query.trim().toLowerCase();
    if (q && !(`${job.title || ''} ${job.author || ''} ${job.id || ''}`.toLowerCase().includes(q))) {
      return false;
    }
    if (S.filter === 'active') return Shell().isActive(job);
    if (S.filter === 'ready') return job.status === 'ready';
    if (S.filter === 'published') return job.status === 'published';
    if (S.filter === 'attention') return job.status === 'error' || job.status === 'paused';
    return true;
  }

  function visibleJobs() {
    return jobs().filter(matches).slice().sort((a, b) => {
      const aa = Shell().isActive(a) ? 1 : 0;
      const bb = Shell().isActive(b) ? 1 : 0;
      if (aa !== bb) return bb - aa;
      return String(b.updated || b.created || '').localeCompare(String(a.updated || a.created || ''));
    });
  }

  function counts() {
    const all = jobs();
    return {
      all: all.length,
      active: all.filter((j) => Shell().isActive(j)).length,
      ready: all.filter((j) => j.status === 'ready').length,
      published: all.filter((j) => j.status === 'published').length,
      attention: all.filter((j) => j.status === 'error' || j.status === 'paused').length,
    };
  }

  /* ------------------------------------------------------------------ */
  /* list                                                               */
  /* ------------------------------------------------------------------ */

  function cardTile(job) {
    const st = Shell().statusOf(job);
    const active = Shell().isActive(job);
    const pct = Math.round((Number(job.progress) || 0) * 100);
    const source = SRC[job.source] || job.source || 'Card';
    const tracks = (job.tracks || []).length;
    return `<article class="lcard ${esc(job.status)}" data-job="${esc(job.id)}" tabindex="0" role="button">
      <div class="lart">${Shell().jobCover(job, '', 'ph')}</div>
      <div class="lmain">
        <div class="ltitle">${esc(job.title || 'Untitled card')}</div>
        <div class="lsub">${esc(source)}${job.author ? ' · ' + esc(job.author) : ''}</div>
        <div class="lfoot">
          <span class="badge ${st.kind}">${esc(st.label)}</span>
          ${tracks ? `<span class="lsub" style="margin-left:2px">${tracks} track${tracks === 1 ? '' : 's'}</span>` : ''}
        </div>
      </div>
      ${active || job.status === 'error' ? `<div class="lbar"><i style="width:${pct}%"></i></div>` : ''}
    </article>`;
  }

  function paintGrid() {
    const box = $('#viewCards');
    const list = visibleJobs();
    const host = box && box.querySelector('.cgrid');
    if (!host || !list.length) return false;
    host.outerHTML = `<div class="cgrid">${list.map(cardTile).join('')}</div>`;
    return true;
  }

  function renderList() {
    const box = $('#viewCards');
    if (!box) return;
    const c = counts();
    const list = visibleJobs();
    let body;
    if (!jobs().length) {
      body = `<div class="empty">
        <div class="ic"><svg viewBox="0 0 24 24"><rect x="4.5" y="3.5" width="15" height="17" rx="2.4" fill="none" stroke="currentColor" stroke-width="1.8"/><path d="M8 8h8M8 11.5h8M8 15h5" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg></div>
        <h3>No cards on this PC yet</h3>
        <p>Search an audiobook, paste a YouTube link, or add your own files. The card will appear here while it downloads.</p>
        <button class="btn primary" data-act="discover">Find audio</button>
      </div>`;
    } else if (!list.length) {
      body = `<div class="empty">
        <div class="ic"><svg viewBox="0 0 24 24"><circle cx="11" cy="11" r="6.4" fill="none" stroke="currentColor" stroke-width="1.9"/><path d="m16 16 4 4" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"/></svg></div>
        <h3>Nothing matches</h3>
        <p>Clear the search or switch filters to see your cards.</p>
      </div>`;
    } else {
      body = `<div class="cgrid">${list.map(cardTile).join('')}</div>`;
    }

    const top = box.scrollTop;
    box.innerHTML = `<div class="page">
      <div class="page-head">
        <div>
          <div class="eyebrow"><span class="pip"></span>On this PC</div>
          <h1>My Cards<span class="count">${c.all}</span></h1>
          <p class="lede">Everything you have built here — downloading, ready to publish, or already in Yoto. Open a card to edit its title, chapters, cover and icons.</p>
        </div>
        <div class="head-actions">
          <button class="btn" data-act="icon-review" title="Review every pixel icon next to its source page or summary">Pixel icon review</button>
          <button class="btn" data-act="downloads">Downloads${c.active ? ` · ${c.active}` : ''}</button>
          <button class="btn primary" data-act="discover">New card</button>
        </div>
      </div>

      <div class="toolbar">
        <label class="search">
          <svg viewBox="0 0 24 24"><circle cx="11" cy="11" r="6.4" fill="none" stroke="currentColor" stroke-width="2"/><path d="m16 16 4 4" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>
          <input id="cardsQuery" type="search" placeholder="Search my cards" autocomplete="off" spellcheck="false" value="${esc(S.query)}">
        </label>
        <button class="chip ${S.filter === 'all' ? 'on' : ''}" data-filter="all">All ${c.all}</button>
        <button class="chip ${S.filter === 'active' ? 'on' : ''}" data-filter="active">In progress ${c.active}</button>
        <button class="chip ${S.filter === 'ready' ? 'on' : ''}" data-filter="ready">Ready ${c.ready}</button>
        <button class="chip ${S.filter === 'published' ? 'on' : ''}" data-filter="published">In Yoto ${c.published}</button>
        <button class="chip ${S.filter === 'attention' ? 'on' : ''}" data-filter="attention">Needs attention ${c.attention}</button>
      </div>

      ${body}
    </div>`;
    box.scrollTop = top;
  }

  /* ------------------------------------------------------------------ */
  /* detail                                                             */
  /* ------------------------------------------------------------------ */

  function srcLabel(job) {
    if (job.kind === 'compile') {
      const n = (job.picks || []).length;
      return n ? `Compilation of ${n} file${n === 1 ? '' : 's'}` : 'Compilation';
    }
    return SRC[job.source] || job.source || 'Card';
  }

  function fixedDate(iso) {
    if (!iso) return '—';
    const t = Date.parse(iso);
    if (!t) return '—';
    return new Date(t).toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' });
  }

  function publishedCards(job) {
    const ids = new Set();
    for (const card of job.cards || []) {
      if (card.cardId) ids.add(card.cardId);
    }
    return Array.from(ids);
  }

  function trackRows(job, card, compact) {
    const rows = (card.tracks || []).map((track) => {
      const icon = track.iconUrl
        ? `<img src="${esc(track.iconUrl)}" alt="">`
        : esc(String(track.number));
      return `<div class="row" data-card-index="${card.index}" data-number="${track.number}">
        <span class="num">${track.number}</span>
        <span class="ico">${icon}</span>
        <div class="r-main">
          <div class="r-title" data-title="${esc(track.title)}">${esc(track.title)}</div>
          <div class="r-sub">${esc(track.format ? String(track.format).toUpperCase() : 'MP3')}${track.size ? ' · ' + Shell().fmtBytes(track.size) : ''}</div>
        </div>
        <span class="r-dur">${Shell().fmtDur(track.duration)}</span>
        <div class="r-actions">
          <button class="iconbtn" data-play="${esc(job.id)}" data-number="${track.number}" title="Play this chapter" aria-label="Play">
            <svg viewBox="0 0 24 24"><path d="M8 5.5v13l10-6.5-10-6.5Z" fill="currentColor"/></svg>
          </button>
          <button class="iconbtn" data-rename="${esc(job.id)}" data-card="${card.index}" data-number="${track.number}" title="Rename chapter" aria-label="Rename">
            <svg viewBox="0 0 24 24"><path d="m4 20 4.2-1 10.6-10.6a2.2 2.2 0 0 0-3.1-3.1L5.1 15.8 4 20Z" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round"/></svg>
          </button>
        </div>
      </div>`;
    }).join('');
    return `<div class="rows">${rows || '<div class="empty tight"><p>No prepared tracks yet.</p></div>'}</div>`;
  }

  function chaptersTab(job) {
    const cards = job.cards || [];
    if (!cards.length) {
      return `<div class="empty tight"><p>The tracks appear here once the download and prepare stages finish.</p></div>`;
    }
    return cards.map((card) => `
      <div class="panel" style="margin-bottom:14px">
        <div class="panel-head">
          <h2>${cards.length > 1 ? `Card ${card.index} of ${cards.length}` : 'Chapters'}</h2>
          <span class="muted" style="font-size:10.5px">${(card.tracks || []).length} tracks${card.cardId ? ` · Yoto ${esc(card.cardId)}` : ''}</span>
        </div>
        <div class="panel-body flush">${trackRows(job, card)}</div>
      </div>`).join('');
  }

  function detailsTab(job) {
    const ids = publishedCards(job);
    const publishedNote = job.status === 'published'
      ? `<div class="banner info" style="margin:16px 0 0">
          <div class="ic"><svg viewBox="0 0 24 24"><path d="M12 3v10.5M12 13.5a3 3 0 0 0 3-3V6a3 3 0 1 0-6 0v4.5a3 3 0 0 0 3 3Z" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round"/><path d="M6.5 10.5v.5a5.5 5.5 0 0 0 11 0v-.5M12 16.5V21M9 21h6" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/></svg></div>
          <div><b>Renames and new artwork stay local until you update.</b>
            <p>Press <b>Update on Yoto</b> to push the current title and cover onto the published card. The audio is reused, not re-uploaded.</p></div>
        </div>` : '';
    return `<div class="panel">
      <div class="panel-head"><h2>Card details</h2><span class="muted" style="font-size:10.5px">Local card</span></div>
      <div class="panel-body">
        <div class="form-row">
          <div class="field" style="flex:2 1 320px"><label for="cardTitle">Title</label>
            <input id="cardTitle" value="${esc(job.title || '')}" maxlength="200" spellcheck="false"></div>
          <div class="field" style="flex:1 1 220px"><label for="cardAuthor">Author</label>
            <input id="cardAuthor" value="${esc(job.author || '')}" maxlength="160" spellcheck="false"></div>
        </div>
        <button class="btn primary" data-act="save-meta" id="cardSaveMeta" ${S.saving ? 'disabled' : ''}>
          ${S.saving ? '<span class="spin"></span>Saving…' : 'Save title and author'}</button>
        ${publishedNote}
      </div>
    </div>

    <div class="panel" style="margin-top:16px">
      <div class="panel-head"><h2>About this card</h2></div>
      <div class="panel-body">
        <div class="sidebox" style="border:0;background:none;padding:0">
          <div class="kv"><span>Source</span><span>${esc(srcLabel(job))}</span></div>
          <div class="kv"><span>Tracks</span><span>${(job.tracks || []).length}</span></div>
          <div class="kv"><span>Duration</span><span>${Shell().fmtDur(job.duration) || '—'}</span></div>
          <div class="kv"><span>Prepared size</span><span>${Shell().fmtBytes(job.size) || '—'}</span></div>
          <div class="kv"><span>Created</span><span>${esc(fixedDate(job.created))}</span></div>
          ${job.license ? `<div class="kv"><span>Licence</span><span>${esc(job.license)}</span></div>` : ''}
          ${ids.length ? `<div class="kv"><span>Yoto card</span><span>${ids.map((id) =>
            `<a href="#/yoto/${encodeURIComponent(id)}" style="color:#9ab4ff">${esc(id)}</a>`).join(' · ')}</span></div>` : ''}
        </div>
      </div>
    </div>`;
  }

  function artworkTab(job) {
    const hasCover = !!job.coverUrl;
    return `<div class="panel">
      <div class="panel-head"><h2>Cover art</h2><span class="muted" style="font-size:10.5px">Yoto app + printed card</span></div>
      <div class="panel-body">
        <div class="form-row" style="align-items:flex-start;gap:20px">
          <div style="flex:0 0 220px">
            <div class="detail-art square" style="box-shadow:none">
              ${hasCover
                ? `<img src="${esc(job.coverUrl)}" alt="">`
                : `<div class="ph"><span class="initial">${esc((job.title || '?').slice(0, 1).toUpperCase())}</span></div>`}
            </div>
          </div>
          <div style="flex:1 1 300px;min-width:260px">
            <p class="muted" style="margin:0 0 14px;line-height:1.6;font-size:12px">
              The cover is used when Yoto shows this card and when the card design is added to a sheet.
              Replacing it does not touch the audio.
            </p>
            <div class="cover-drop" id="jobCoverDrop">
              <svg viewBox="0 0 24 24" style="width:22px;height:22px;display:block;margin:0 auto;color:var(--muted)"><path d="M12 16V4m0 0L7.5 8.5M12 4l4.5 4.5M4 16v2.5A1.5 1.5 0 0 0 5.5 20h13a1.5 1.5 0 0 0 1.5-1.5V16" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"/></svg>
              <p>Drop an image here, or choose one. It is cropped square for the card.</p>
              <button class="btn small" data-act="pick-cover">Replace cover</button>
              <button class="btn small" data-act="generate-cover">Generate from title</button>
              <input type="file" id="jobCoverInput" accept="image/*" hidden>
            </div>
            ${(job.cards || []).length ? `<div style="margin-top:16px">
              <button class="btn" data-act="icons">Edit 16×16 chapter icons</button>
              <p class="muted" style="margin:7px 0 0;font-size:10.5px;line-height:1.5">
                These are the tiny pictures on the player screen while a chapter plays.</p>
            </div>` : ''}
          </div>
        </div>
      </div>
    </div>`;
  }

  function lanternCategory(job) {
    if (S.lanternJob === job.id && S.lanternCategory) return S.lanternCategory;
    const saved = job.lantern && job.lantern.category;
    return LANTERN_CATEGORIES.some(([key]) => key === saved) ? saved : 'stories';
  }

  function lanternCardTitle(job, card) {
    const count = (job.cards || []).length;
    const base = job.title || 'Untitled card';
    return count > 1 ? `${base} — Card ${card.index} of ${count}` : base;
  }

  function filesTab(job) {
    const root = (Shell().state.config && Shell().state.config.jobsRoot) || '';
    const audioRows = (job.tracks || []).map((t) => `
      <div class="row" style="grid-template-columns:minmax(0,1fr) auto">
        <div class="r-main"><div class="r-title">${esc(t.file || t.title)}</div>
          <div class="r-sub">${Shell().fmtBytes(t.size)} · ${Shell().fmtDur(t.duration)}</div></div>
        <a class="btn tiny" href="/api/job/${encodeURIComponent(job.id)}/track/${t.number}" download>Download</a>
      </div>`).join('');
    const cards = job.cards || [];
    const selectedCategory = lanternCategory(job);
    const categoryOptions = LANTERN_CATEGORIES.map(([value, label]) =>
      `<option value="${value}"${value === selectedCategory ? ' selected' : ''}>${esc(label)}</option>`).join('');
    const lanternRows = cards.map((card) => `
      <div class="row" style="grid-template-columns:minmax(0,1fr) auto">
        <div class="r-main"><div class="r-title">${esc(lanternCardTitle(job, card))}</div>
          <div class="r-sub">${(card.tracks || []).length} track${(card.tracks || []).length === 1 ? '' : 's'} · Yackorder layout</div></div>
        <a class="btn small" data-lantern-download data-lantern-card="${card.index}"
          href="/api/lantern/cards/${encodeURIComponent(job.id)}/${card.index}/archive.7z?category=${encodeURIComponent(selectedCategory)}"
          download>Download .7z</a>
      </div>`).join('');
    const lanternPanel = cards.length ? `<div class="panel" style="margin-top:16px">
      <div class="panel-head"><h2>Share with Lantern</h2><span class="muted" style="font-size:10.5px">7z archive</span></div>
      <div class="panel-body">
        <p class="muted" style="margin:0 0 12px;line-height:1.6;font-size:12px">
          Packages this prepared card in the Yackorder archive layout Lantern already imports:
          audio, cover, 16×16 icons, <code>playlist.json</code>, a checksum manifest and mapping files.
          Each card is exported as its own archive. Published cards keep their Yoto ID; local cards get a stable <code>mym</code> ID.
        </p>
        <div class="field" style="max-width:260px;margin-bottom:12px">
          <label for="lanternCategory">Archive category</label>
          <select id="lanternCategory" style="height:34px;border:1px solid var(--line);border-radius:8px;background:#12161d;color:var(--text);padding:0 9px;font:inherit;font-size:12px">${categoryOptions}</select>
        </div>
        <div class="rows">${lanternRows}</div>
      </div>
    </div>` : '';
    return `<div class="panel">
      <div class="panel-head"><h2>Files</h2></div>
      <div class="panel-body">
        <div class="sidebox" style="border:0;background:none;padding:0">
          <div class="kv"><span>Job folder</span><span title="${esc(root + '\\' + job.id)}">${esc(job.id)}</span></div>
          <div class="kv"><span>Job root</span><span title="${esc(root)}">${esc(root || '—')}</span></div>
          <div class="kv"><span>Cover</span><span>${job.cover ? esc(job.cover) : 'none'}</span></div>
        </div>
        <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:14px">
          <a class="btn small" href="/api/job/${encodeURIComponent(job.id)}/manifest" target="_blank" rel="noopener">manifest.json</a>
          ${job.cover ? `<a class="btn small" href="${esc(job.coverUrl)}" target="_blank" rel="noopener">cover.jpg</a>` : ''}
        </div>
      </div>
    </div>
    ${audioRows ? `<div class="panel" style="margin-top:16px">
      <div class="panel-head"><h2>Prepared audio</h2><span class="muted" style="font-size:10.5px">${(job.tracks || []).length} files</span></div>
      <div class="panel-body flush">${audioRows}</div>
    </div>` : ''}${lanternPanel}`;
  }

  function sideBox(job) {
    const st = Shell().statusOf(job);
    const pct = Math.round((Number(job.progress) || 0) * 100);
    const active = Shell().isActive(job);
    const ids = publishedCards(job);
    const canPublish = job.status === 'ready' || job.status === 'published' || job.status === 'error';
    return `<div class="sidebox">
      <h3>Status</h3>
      <div style="display:flex;align-items:center;gap:8px;margin-bottom:10px">
        <span class="badge ${st.kind}" id="cardStatusBadge">${esc(st.label)}</span>
        ${active ? `<span class="mini-pct" id="cardPct">${pct}%</span>` : ''}
      </div>
      ${active || job.status === 'error' ? `<div class="dtask-progress" style="margin:0 0 10px"><i id="cardProgressBar" style="width:${pct}%"></i></div>` : ''}
      <p style="margin:0 0 4px" id="cardStage">${esc(job.stage || st.label)}</p>
      ${job.error ? `<p class="job-err" style="color:#ff9d96;margin-top:6px">${esc(job.error)}</p>` : ''}
      ${active ? `<button class="btn" data-act="pause">Pause</button>` : ''}
      ${job.status === 'paused' || job.status === 'error' ? `<button class="btn" data-act="resume">Resume</button>` : ''}
      ${canPublish ? `<button class="btn primary" data-act="publish">${job.status === 'published' ? 'Update on Yoto' : 'Publish to Yoto'}</button>` : ''}
      ${(job.tracks || []).length ? `<button class="btn" data-act="play">Play card</button>` : ''}
      <button class="btn" data-act="sheet">Add design to a sheet</button>
      ${ids.map((id) => `<a class="btn" href="#/yoto/${encodeURIComponent(id)}">Open Yoto card ${esc(id)}</a>`).join('')}
    </div>`;
  }

  function renderDetail() {
    const box = $('#viewCards');
    if (!box) return;
    const job = S.job;
    if (!job) {
      box.innerHTML = `<div class="page"><div class="empty">
        <h3>That card is no longer here</h3>
        <p>It may have been deleted. Go back to the collection.</p>
        <a class="btn primary" href="#/cards">My Cards</a></div></div>`;
      return;
    }
    const st = Shell().statusOf(job);
    const ids = publishedCards(job);
    S.lastStatus = job.status;
    const tabs = [
      ['details', 'Details'],
      ['chapters', `Chapters${(job.tracks || []).length ? ` (${(job.tracks || []).length})` : ''}`],
      ['artwork', 'Artwork'],
      ['files', 'Files'],
    ];
    const tabBody = S.tab === 'chapters' ? chaptersTab(job)
      : S.tab === 'artwork' ? artworkTab(job)
        : S.tab === 'files' ? filesTab(job) : detailsTab(job);

    box.innerHTML = `<div class="detail">
      <a class="backlink" href="#/cards">
        <svg viewBox="0 0 24 24"><path d="m14.5 6-6 6 6 6" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>
        My Cards
      </a>

      <div class="detail-hero">
        <div class="detail-art square">
          ${job.coverUrl
            ? `<img src="${esc(job.coverUrl)}" alt="">`
            : `<div class="ph"><span class="initial">${esc((job.title || '?').slice(0, 1).toUpperCase())}</span>
                 <svg viewBox="0 0 24 24"><rect x="3.5" y="4.5" width="17" height="15" rx="2.4" fill="none" stroke="currentColor" stroke-width="1.6"/><path d="m5 18 5-5 3.5 3.5L16.5 13l2.8 3" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round"/></svg></div>`}
          <div class="art-actions">
            <button class="btn small" data-act="pick-cover">${job.coverUrl ? 'Change cover' : 'Add cover'}</button>
          </div>
          <input type="file" id="jobCoverInput" accept="image/*" hidden>
        </div>

        <div class="detail-copy">
          <div class="eyebrow"><span class="pip"></span>${esc(srcLabel(job))}</div>
          <h1>${esc(job.title || 'Untitled card')}</h1>
          <div class="byline">${job.author ? esc(job.author) : '<span class="muted">No author set</span>'}</div>
          <div class="detail-meta">
            <span class="badge ${st.kind}">${esc(st.label)}</span>
            ${(job.tracks || []).length ? `<span class="badge">${(job.tracks || []).length} tracks</span>` : ''}
            ${job.duration ? `<span class="badge">${Shell().fmtDur(job.duration)}</span>` : ''}
            ${ids.length ? `<span class="badge good">${ids.length === 1 ? 'Yoto ' + esc(ids[0]) : ids.length + ' Yoto cards'}</span>` : ''}
          </div>
          <div class="detail-actions">
            ${(job.tracks || []).length ? '<button class="btn" data-act="play">Play</button>' : ''}
            ${job.status === 'ready' || job.status === 'published' || job.status === 'error'
              ? `<button class="btn primary" data-act="publish">${job.status === 'published' ? 'Update on Yoto' : 'Publish to Yoto'}</button>` : ''}
            <button class="btn" data-act="sheet">Add to sheet</button>
            ${(job.cards || []).length ? '<button class="btn ghost" data-act="icons">Chapter icons</button>' : ''}
          </div>
          <div class="detail-facts">
            <div class="fact"><div class="k">Chapters</div><div class="v">${(job.tracks || []).length || '—'}</div></div>
            <div class="fact"><div class="k">Cards</div><div class="v">${(job.cards || []).length || '—'}</div></div>
            <div class="fact"><div class="k">Size</div><div class="v">${Shell().fmtBytes(job.size) || '—'}</div></div>
            <div class="fact"><div class="k">Updated</div><div class="v">${esc(Shell().relDate(job.updated) || '—')}</div></div>
          </div>
        </div>
      </div>

      <div class="split">
        <div class="stack">
          <div class="tabs">
            ${tabs.map(([key, label]) => `<button class="tab ${S.tab === key ? 'active' : ''}" data-tab="${key}">${esc(label)}</button>`).join('')}
          </div>
          ${tabBody}
        </div>
        <div class="stack">
          ${sideBox(job)}
          <div class="sidebox danger-zone">
            <h3>Remove local card</h3>
            <p>Deletes the downloaded audio and job record. Anything already published to Yoto stays in your library.</p>
            <button class="btn danger" data-act="delete">Remove card…</button>
          </div>
        </div>
      </div>
    </div>`;
  }

  function show(id) {
    if (Shell().state.options && Shell().state.options.filter) {
      S.filter = Shell().state.options.filter;
      Shell().state.options.filter = null;
    }
    if (id) {
      if (S.detailId !== decodeURIComponent(id)) {
        S.lanternJob = null;
        S.lanternCategory = '';
      }
      S.detailId = decodeURIComponent(id);
      S.tab = 'details';
      S.job = jobById(S.detailId);
      if (!S.job) {
        // The poll may not have caught a job created in this session yet.
        Shell().api('/api/job/' + encodeURIComponent(S.detailId))
          .then((job) => { if (S.detailId === job.id) { S.job = job; renderDetail(); } })
          .catch(() => renderDetail());
      }
      renderDetail();
      return;
    }
    S.detailId = null;
    S.job = null;
    renderList();
  }

  /* ------------------------------------------------------------------ */
  /* actions                                                            */
  /* ------------------------------------------------------------------ */

  async function refreshJob() {
    if (!S.detailId) return;
    try {
      S.job = await Shell().api('/api/job/' + encodeURIComponent(S.detailId));
    } catch (err) { /* keep what we have */ }
    Shell().loadJobs();
    renderDetail();
  }

  async function saveMeta() {
    if (!S.job || S.saving) return;
    const title = ($('#cardTitle') || {}).value;
    const author = ($('#cardAuthor') || {}).value;
    if (title == null) return;
    if (!title.trim()) { YM.toast('A card needs a title.', 'err'); return; }
    S.saving = true;
    renderDetail();
    try {
      S.job = await Shell().api('/api/job/' + encodeURIComponent(S.job.id) + '/meta', {
        method: 'POST', body: JSON.stringify({ title, author: author || '' }),
      });
      YM.toast('Card renamed', 'good', 2600);
    } catch (err) {
      YM.toast(err.message || 'Could not rename that card.', 'err', 4600);
    }
    S.saving = false;
    Shell().loadJobs();
    renderDetail();
  }

  function pickCover() {
    const input = $('#jobCoverInput');
    if (input) input.click();
  }

  async function uploadCover(file) {
    if (!file || !S.job) return;
    try {
      S.job = await Shell().api('/api/job/' + encodeURIComponent(S.job.id) + '/cover', {
        method: 'POST',
        headers: { 'Content-Type': file.type || 'image/jpeg' },
        body: await file.arrayBuffer(),
      });
      YM.toast('Cover updated', 'good', 2600);
      Shell().loadJobs();
      renderDetail();
    } catch (err) {
      YM.toast(err.message || 'Could not use that image.', 'err', 5000);
    }
  }

  async function generateCover() {
    if (!S.job) return;
    const ok = await Shell().confirmDialog({
      title: 'Generate a new cover?',
      body: '<p class="muted">A clean typographic cover is drawn from the card title and author. The current cover image is replaced.</p>',
      confirm: 'Generate cover',
    });
    if (!ok) return;
    try {
      S.job = await Shell().api('/api/job/' + encodeURIComponent(S.job.id) + '/cover/generate', {
        method: 'POST', body: '{}',
      });
      YM.toast('New cover generated', 'good', 2800);
      Shell().loadJobs();
      renderDetail();
    } catch (err) {
      YM.toast(err.message || 'Could not generate a cover.', 'err', 5000);
    }
  }

  async function pauseResume(kind) {
    if (!S.job) return;
    try {
      await Shell().api('/api/job/' + encodeURIComponent(S.job.id) + (kind === 'pause' ? '/cancel' : '/resume'),
        { method: 'POST', body: '{}' });
      await Shell().loadJobs();
      refreshJob();
    } catch (err) {
      YM.toast(err.message || 'Could not change that job.', 'err', 4600);
    }
  }

  function startRename(btn) {
    const row = btn.closest('.row');
    if (!row) return;
    const title = row.querySelector('.r-title');
    if (!title || title.querySelector('input')) return;
    const current = title.dataset.title || title.textContent;
    title.innerHTML = `<input type="text" value="${esc(current)}" maxlength="200" spellcheck="false">`;
    const input = title.querySelector('input');
    input.focus();
    input.select();
    let done = false;
    const finish = async (save) => {
      if (done) return;
      done = true;
      const value = input.value.trim();
      if (!save || !value || value === current) {
        title.textContent = current;
        return;
      }
      try {
        S.job = await Shell().api(
          `/api/job/${encodeURIComponent(S.job.id)}/track/${row.dataset.cardIndex}/${row.dataset.number}/title`,
          { method: 'POST', body: JSON.stringify({ title: value }) });
        YM.toast('Chapter renamed — publish to update Yoto', 'good', 3200);
        Shell().loadJobs();
        renderDetail();
      } catch (err) {
        title.textContent = current;
        YM.toast(err.message || 'Could not rename that chapter.', 'err', 4600);
      }
    };
    input.addEventListener('keydown', (e) => {
      e.stopPropagation();
      if (e.key === 'Enter') { e.preventDefault(); finish(true); }
      if (e.key === 'Escape') { e.preventDefault(); finish(false); }
    });
    input.addEventListener('blur', () => finish(true));
  }

  function onClick(event) {
    const act = event.target.closest('[data-act]');
    if (act) {
      const name = act.dataset.act;
      if (name === 'discover') { Shell().go('discover'); return; }
      if (name === 'downloads') { Shell().go('downloads'); return; }
      if (name === 'icon-review') {
        if (YM.IconReview) YM.IconReview.open();
        else YM.toast('The pixel icon review library did not load.', 'err');
        return;
      }
      if (name === 'save-meta') { saveMeta(); return; }
      if (name === 'pick-cover') { pickCover(); return; }
      if (name === 'generate-cover') { generateCover(); return; }
      if (name === 'icons') {
        if (S.job && YM.Icons) YM.Icons.open(S.job, { onClose: () => { Shell().loadJobs(); refreshJob(); } });
        else YM.toast('The icon studio did not load.', 'err');
        return;
      }
      if (name === 'publish') { if (S.job) YM.Library.publishJob(S.job); return; }
      if (name === 'sheet') { if (S.job) YM.Library.addToSheet(S.job); return; }
      if (name === 'play') { if (S.job) YM.Library.playJob(S.job); return; }
      if (name === 'pause') { pauseResume('pause'); return; }
      if (name === 'resume') { pauseResume('resume'); return; }
      if (name === 'delete') { if (S.job) YM.Library.openDeleteConfirm(S.job); return; }
    }
    const tab = event.target.closest('[data-tab]');
    if (tab) {
      S.tab = tab.dataset.tab;
      renderDetail();
      return;
    }
    const play = event.target.closest('[data-play]');
    if (play) {
      event.stopPropagation();
      if (S.job) YM.Library.playJob(S.job, Number(play.dataset.number));
      return;
    }
    const rename = event.target.closest('[data-rename]');
    if (rename) {
      event.stopPropagation();
      startRename(rename);
      return;
    }
    const filter = event.target.closest('[data-filter]');
    if (filter) {
      S.filter = filter.dataset.filter;
      renderList();
      return;
    }
    const card = event.target.closest('[data-job]');
    if (card) Shell().go('cards', card.dataset.job);
  }

  function onChange(event) {
    if (event.target.id === 'lanternCategory') {
      if (!S.job) return;
      const category = LANTERN_CATEGORIES.some(([key]) => key === event.target.value)
        ? event.target.value : 'stories';
      S.lanternJob = S.job.id;
      S.lanternCategory = category;
      const box = $('#viewCards');
      if (box) box.querySelectorAll('[data-lantern-download]').forEach((link) => {
        link.href = `/api/lantern/cards/${encodeURIComponent(S.job.id)}/${link.dataset.lanternCard}`
          + `/archive.7z?category=${encodeURIComponent(category)}`;
      });
      return;
    }
    if (event.target.id === 'cardsQuery') {
      S.query = event.target.value;
      const pos = event.target.selectionStart;
      // Only the grid needs repainting; the toolbar (and the caret) stays.
      if (!paintGrid()) renderList();
      const input = $('#cardsQuery');
      if (input) { input.focus(); try { input.setSelectionRange(pos, pos); } catch (e) { /* ignore */ } }
      return;
    }
    if (event.target.id === 'jobCoverInput') {
      const file = event.target.files && event.target.files[0];
      if (file) uploadCover(file);
      event.target.value = '';
    }
  }

  function onKey(event) {
    if (event.target.id === 'cardsQuery') return;
    const card = event.target.closest('[data-job]');
    if (card && (event.key === 'Enter' || event.key === ' ')) {
      event.preventDefault();
      Shell().go('cards', card.dataset.job);
    }
  }

  function onDrag(event) {
    const drop = event.target.closest('#jobCoverDrop');
    if (!drop) return;
    event.preventDefault();
    drop.classList.toggle('drag', event.type === 'dragover');
  }
  function onDropFile(event) {
    const drop = event.target.closest('#jobCoverDrop');
    if (!drop) return;
    event.preventDefault();
    drop.classList.remove('drag');
    const file = event.dataTransfer && event.dataTransfer.files && event.dataTransfer.files[0];
    if (file) uploadCover(file);
  }

  function bind() {
    const box = $('#viewCards');
    if (!box) return;
    box.addEventListener('click', onClick);
    box.addEventListener('input', onChange);
    box.addEventListener('change', onChange);
    box.addEventListener('keydown', onKey);
    box.addEventListener('dragover', onDrag);
    box.addEventListener('dragleave', onDrag);
    box.addEventListener('drop', onDropFile);
  }

  document.addEventListener('ym:jobs', () => {
    if (document.body.dataset.view !== 'cards') return;
    if (S.detailId) {
      const fresh = (Shell().state.jobs || []).find((j) => j.id === S.detailId);
      if (!fresh) {
        // Removed (here or from the Downloads screen): stop showing a ghost.
        S.job = null;
        renderDetail();
        return;
      }
      // Progress ticks every few seconds; only a status change earns a full
      // repaint, so a half-typed chapter rename is never wiped out.
      if (fresh.status !== S.lastStatus || !S.job) {
        S.job = fresh;
        renderDetail();
      } else {
        S.job = fresh;
        // Same stage/status, moving percentage: update the live bits in
        // place so a half-typed chapter rename is not thrown away.
        const pct = Math.round((Number(fresh.progress) || 0) * 100);
        const bar = $('#cardProgressBar');
        if (bar) bar.style.width = pct + '%';
        const label = $('#cardPct');
        if (label) label.textContent = pct + '%';
        const stage = $('#cardStage');
        if (stage && fresh.stage) stage.textContent = fresh.stage;
      }
    } else {
      // A download ticking over must not eat the search caret.
      if (document.activeElement && document.activeElement.id === 'cardsQuery') paintGrid();
      else renderList();
    }
  });

  YM.Cards = { show, bind, state: S };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', bind);
  else bind();
})(window.YM);
