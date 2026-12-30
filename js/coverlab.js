/* Cover Art Lab — a retrieval-first studio for portrait card artwork.
 *
 * This is intentionally not part of Icon Lab. Icons are tiny player pictures;
 * covers are a book-finding, art-direction and print-master problem. The
 * backend owns all network calls and file access. This module is only the
 * review surface: gather -> compare -> choose -> export a portrait master.
 */
(function (YM) {
  'use strict';

  const esc = YM.esc;
  const $ = YM.$;
  const root = () => $('#viewCoverlab');
  const api = (path, opts) => YM.Shell.api(path, opts);
  const enc = encodeURIComponent;

  const S = {
    overview: null,
    project: null,
    selected: '',
    filter: 'all',
    q: '',
    busy: '',
    busyDetail: '',
    error: '',
    notice: '',
    modal: false,
    form: { title: '', author: '' },
    loading: false,
  };

  const GROUP_LABELS = {
    'published-portrait': 'Established picture-book cover',
    'classic-edition': 'Classic children’s book',
    'catalogue-source': 'Catalogue-source comparison',
    'marketing-or-square': 'Edition & packaging check',
    'audio-only-anthology': 'Audio collection or anthology',
    'audio-only-original': 'Audio-only / no single book cover',
    'benchmark': 'External benchmark from the conversation',
    'coverupgrade': 'Cover Upgrader import',
  };

  function setBusy(label, detail) {
    S.busy = label || '';
    S.busyDetail = detail || '';
    if (S.busy) render();
  }

  async function refreshOverview() {
    S.overview = await api('/api/coverlab');
  }

  async function refreshSelected() {
    if (!S.selected) { S.project = null; return; }
    const res = await api('/api/coverlab/projects/' + enc(S.selected));
    S.project = res.project;
  }

  async function reload() {
    await refreshOverview();
    await refreshSelected();
  }

  function providerShort(id) {
    return ({ 'apple-books': 'Apple Books', 'google-books': 'Google Books', 'open-library': 'Open Library' })[id] || id || 'Source';
  }

  function stateTone(state) {
    return ({ chosen: 'good', ready: 'warm', 'needs-original': 'attention', new: 'quiet' })[state] || 'quiet';
  }

  function statusPill(p, extra) {
    const label = p.chosen ? 'Chosen for print' : p.stateLabel;
    const tone = p.chosen ? 'good' : stateTone(p.state);
    return '<span class="cv-pill cv-pill--' + tone + (extra ? ' ' + extra : '') + '"><i></i>' + esc(label) + '</span>';
  }

  function filteredProjects() {
    const rows = (S.overview && S.overview.projects) || [];
    const q = S.q.trim().toLowerCase();
    return rows.filter((p) => {
      if (S.filter === 'ready' && !(p.state === 'ready' || p.state === 'chosen')) return false;
      if (S.filter === 'chosen' && p.state !== 'chosen') return false;
      if (S.filter === 'needs' && !(p.state === 'needs-original' || p.state === 'new')) return false;
      if (q && !((p.title || '') + ' ' + (p.author || '') + ' ' + (p.cardId || '')).toLowerCase().includes(q)) return false;
      return true;
    });
  }

  function filtersHtml() {
    const stats = (S.overview && S.overview.stats) || {};
    const options = [
      ['all', 'All cards', stats.projects || 0],
      ['ready', 'Ready to review', (stats.ready || 0) + (stats.chosen || 0)],
      ['chosen', 'Chosen', stats.chosen || 0],
      ['needs', 'Needs artwork', stats.needsOriginal || 0],
    ];
    return options.map(([id, label, count]) =>
      '<button type="button" class="cv-filter' + (S.filter === id ? ' on' : '') + '" data-filter="' + id + '">' +
        esc(label) + ' <b>' + esc(count) + '</b></button>').join('');
  }

  function cardHtml(p) {
    const img = p.heroUrl
      ? '<img src="' + esc(p.heroUrl) + '" alt="' + esc(p.title) + ' artwork preview" loading="lazy">'
      : '<div class="cv-noart"><span>◌</span><small>No artwork yet</small></div>';
    const c = p.counts || {};
    const bits = [];
    if (c.sources) bits.push(c.sources + ' gathered');
    if (c.treatments) bits.push(c.treatments + ' portrait candidate' + (c.treatments === 1 ? '' : 's'));
    if (!bits.length) bits.push('Ready to search public catalogues');
    const kind = p.heroKind === 'treatment' ? (p.chosen ? 'Print choice' : 'Top treatment') : p.heroKind === 'baseline' ? 'Starting-point artwork' : p.heroKind === 'source' ? 'Gathered artwork' : '';
    return '<button type="button" class="cv-card" data-open="' + esc(p.id) + '" aria-label="Open ' + esc(p.title) + ' in Cover Art Lab">' +
      '<div class="cv-cardart">' + img +
        '<span class="cv-cardstate">' + statusPill(p) + '</span>' +
        (p.pilot ? '<span class="cv-pilotmark">PILOT</span>' : '') +
      '</div>' +
      '<div class="cv-cardbody">' +
        '<div class="cv-cardtitle">' + esc(p.title) + '</div>' +
        '<div class="cv-cardauthor">' + esc(p.author || 'Author not set') + '</div>' +
        '<div class="cv-cardfoot"><span>' + esc(bits.join(' · ')) + '</span>' + (kind ? '<em>' + esc(kind) + '</em>' : '') + '</div>' +
      '</div></button>';
  }

  function gridHtml() {
    const rows = filteredProjects();
    if (!rows.length) {
      return '<div class="cv-empty"><span class="cv-emptyart">▤</span><h3>No cards in this view</h3><p>Clear the search or switch filters to see the rest of the lab.</p></div>';
    }
    return rows.map(cardHtml).join('');
  }

  function boardHtml() {
    return '<div class="cv-board">' +
      '<div class="cv-boardbar">' +
        '<div class="cv-filters" role="group" aria-label="Filter cover projects">' + filtersHtml() + '</div>' +
        '<label class="cv-search"><span aria-hidden="true">⌕</span><input id="cvSearch" type="search" placeholder="Find a title or author…" autocomplete="off" value="' + esc(S.q) + '" aria-label="Search cover projects"></label>' +
        '<button type="button" class="cv-btn cv-btn--amber" data-add>＋ Add a title</button>' +
      '</div>' +
      (S.error ? '<div class="cv-banner cv-banner--err">' + esc(S.error) + '</div>' : '') +
      (S.notice ? '<div class="cv-banner cv-banner--ok">' + esc(S.notice) + '</div>' : '') +
      (S.busy ? busyHtml() : '') +
      '<div class="cv-grid" id="cvGrid">' + gridHtml() + '</div>' +
    '</div>';
  }

  function busyHtml() {
    return '<div class="cv-busy" role="status"><span class="cv-spin"></span><div><b>' + esc(S.busy) + '</b>' + (S.busyDetail ? '<small>' + esc(S.busyDetail) + '</small>' : '') + '</div></div>';
  }

  function baselineHtml(p) {
    if (!p.baseline) return '';
    const b = p.baseline;
    return '<section class="cv-side-section">' +
      '<div class="cv-side-head"><span>Starting-point artwork</span><em>REFERENCE</em></div>' +
      '<div class="cv-baseline"><img src="' + esc(b.url) + '" alt="Previous artwork for ' + esc(p.title) + '">' +
        '<div><b>' + esc(b.label || 'Previous Cover Atlas master') + '</b>' +
        '<small>' + esc(b.note || 'Kept only for comparison. Not counted as a gathered candidate or a new treatment.') + '</small>' +
        (b.approach ? '<span>' + esc(b.approach) + '</span>' : '') + '</div></div>' +
    '</section>';
  }

  function sourceHtml(s) {
    return '<article class="cv-source">' +
      '<a class="cv-sourceimg" href="' + esc(s.url) + '" target="_blank" rel="noopener" title="Open the stored source artwork">' +
        '<img src="' + esc(s.url) + '" alt="' + esc(s.title) + ' source artwork" loading="lazy">' +
      '</a>' +
      '<div class="cv-sourcetext">' +
        '<div class="cv-sourceprov">' + esc(providerShort(s.provider)) + '<span>' + esc(s.width) + ' × ' + esc(s.height) + '</span></div>' +
        '<b title="' + esc(s.title) + '">' + esc(s.title) + '</b>' +
        '<small>' + (s.authors || []).map(esc).join(', ') + (s.published ? ' · ' + esc(s.published) : '') + '</small>' +
        '<div class="cv-sourcemetrics"><span>Match <b>' + Math.round(Number(s.relevance) || 0) + '</b></span><span>Print <b>' + Math.round(Number(s.printQuality) || 0) + '</b></span>' +
          (s.infoUrl ? '<a href="' + esc(s.infoUrl) + '" target="_blank" rel="noopener">Listing ↗</a>' : '') + '</div>' +
      '</div></article>';
  }

  function warningsHtml(t) {
    if (!t.warnings || !t.warnings.length) return '';
    const serious = t.kind === 'portrait' && t.cropLoss > 0.115;
    return '<div class="cv-warn' + (serious ? ' cv-warn--strong' : '') + '">' +
      '<span aria-hidden="true">' + (serious ? '!' : 'i') + '</span><p>' + esc(t.warnings[0]) + '</p></div>' +
      (t.warnings.length > 1 ? '<details class="cv-warnmore"><summary>More checks &amp; provenance</summary><ul>' + t.warnings.slice(1).map((w) => '<li>' + esc(w) + '</li>').join('') + '</ul></details>' : '');
  }

  function treatmentHtml(t, p) {
    const chosen = !!t.chosen;
    const provider = t.kind === 'original' ? (t.generator || 'Local model') : providerShort(t.sourceProvider);
    const action = chosen
      ? '<button type="button" class="cv-btn cv-btn--chosen" disabled>✓ Chosen for print</button>'
      : '<button type="button" class="cv-btn cv-btn--choose" data-choose="' + esc(t.id) + '"' + (t.rejected ? ' disabled' : '') + '>Choose for print</button>';
    const reject = t.rejected
      ? '<button type="button" class="cv-btn cv-btn--ghost" data-restore="' + esc(t.id) + '">Restore</button>'
      : '<button type="button" class="cv-btn cv-btn--ghost cv-btn--reject" data-reject="' + esc(t.id) + '">Not this one</button>';
    return '<article class="cv-tcard' + (chosen ? ' is-chosen' : '') + (t.rejected ? ' is-rejected' : '') + '">' +
      '<div class="cv-tlabelrow"><span class="cv-kind cv-kind--' + esc(t.kind) + '">' + esc(t.kindLabel) + '</span>' +
        (chosen ? '<span class="cv-chosenmark">PRINT CHOICE</span>' : '') + '</div>' +
      '<a class="cv-proof" href="' + esc(t.url) + '" target="_blank" rel="noopener" title="Open the 720 × 1141 print master">' +
        '<img src="' + esc(t.url) + '" alt="' + esc(t.kindLabel) + ' for ' + esc(p.title) + '" loading="lazy">' +
      '</a>' +
      '<div class="cv-tsource"><div><b>' + esc(provider) + '</b><span>' + (t.kind === 'original' ? 'Generated + typography' : t.kind === 'portrait' ? 'Real published artwork' : t.kind === 'trimmed' ? 'Real artwork, packaging trimmed' : 'Real artwork, designed wrap') + '</span></div>' +
        '<span class="cv-smallproof" title="Small-size legibility check"><img src="' + esc(t.url) + '" alt=""><em>Small check</em></span></div>' +
      '<div class="cv-tmeta">' +
        '<span><b>' + esc(t.width) + ' × ' + esc(t.height) + ' px</b> portrait JPEG</span>' +
        '<span>Source ' + esc(t.sourceWidth) + ' × ' + esc(t.sourceHeight) + ' px</span>' +
      '</div>' +
      '<p class="cv-tsummary">' + esc(t.summary || '') + '</p>' +
      warningsHtml(t) +
      '<div class="cv-tactions">' + action + reject + '</div>' +
      '<div class="cv-tlinks"><a href="' + esc(t.url) + '" download="' + esc((p.title || 'cover').replace(/[^A-Za-z0-9]+/g, '-').replace(/^-|-$/g, '').slice(0, 48) || 'cover') + '-' + esc(t.id) + '.jpg">↓ Download master</a>' +
        (t.provenanceUrl ? '<a href="' + esc(t.provenanceUrl) + '" target="_blank" rel="noopener">Source listing ↗</a>' : '') +
      '</div>' +
      (t.rejected ? '<div class="cv-rejectstamp">Not for print</div>' : '') +
      (t.rejected && t.reviewNote ? '<p class="cv-reviewnote">' + esc(t.reviewNote) + '</p>' : '') +
    '</article>';
  }

  function detailHtml(p) {
    const ts = p.treatments || [];
    const sources = p.sources || [];
    const chosenCount = ts.filter((t) => t.chosen).length;
    const activeTs = ts.filter((t) => !t.rejected);
    const errors = ((p.lastRun && p.lastRun.errors) || []).concat((p.lastRun && p.lastRun.searchErrors) || []);
    const group = GROUP_LABELS[p.pilotGroup] || '';
    const title = p.title || 'Untitled';
    let main;
    if (!ts.length) {
      main = '<div class="cv-empty cv-empty--detail">' +
        '<div class="cv-emptyart">' + (sources.length ? '✂' : '⌕') + '</div>' +
        '<h3>' + (sources.length ? 'Artwork gathered — ready to make portrait masters' : (p.searchedAt ? 'No confident cover match yet' : 'Find better artwork for this card')) + '</h3>' +
        '<p>' + (sources.length ? 'The lab found ' + sources.length + ' source image' + (sources.length === 1 ? '' : 's') + '. Render the portrait treatments to compare them.' : (p.searchedAt ? 'The public catalogues did not return artwork that matches this title closely enough. A wrong cover would be worse than none. This card needs a designed original or a manual artwork upload.' : 'The lab searches Apple Books, Google Books and Open Library for a real portrait cover, then scores each hit by title, author and print quality.')) + '</p>' +
        '<div class="cv-emptyactions">' +
          (sources.length ? '<button type="button" class="cv-btn cv-btn--amber" data-rebuild>Build portrait treatments</button>' : '<button type="button" class="cv-btn cv-btn--amber" data-gather>Gather covers</button>') +
          (sources.length || p.searchedAt ? '<button type="button" class="cv-btn" data-gather data-refresh="1">Search catalogues again</button>' : '') +
        '</div>' +
      '</div>';
    } else {
      main = '<div class="cv-treatmentgrid">' + ts.map((t) => treatmentHtml(t, p)).join('') + '</div>';
    }
    return '<div class="cv-detail">' +
      '<div class="cv-detailtop">' +
        '<button type="button" class="cv-back" data-back><span aria-hidden="true">←</span> All cards</button>' +
        '<div class="cv-detailtitle"><div class="cv-eyebrow">' + esc(group || 'COVER ART LAB') + (p.pilot ? ' · PILOT CARD' : '') + '</div><h1>' + esc(title) + '</h1><p>' + esc(p.author || 'Author not set') + (p.cardId ? '<span> · Yoto card ' + esc(p.cardId) + '</span>' : '') + '</p></div>' +
        '<div class="cv-detailactions">' +
          '<button type="button" class="cv-btn" data-gather ' + (S.busy ? 'disabled' : '') + '>' + (sources.length ? 'Gather again' : 'Gather covers') + '</button>' +
          '<button type="button" class="cv-btn" data-rebuild ' + (!sources.length || S.busy ? 'disabled' : '') + '>Re-render masters</button>' +
        '</div>' +
      '</div>' +
      (S.error ? '<div class="cv-banner cv-banner--err">' + esc(S.error) + '</div>' : '') +
      (S.notice ? '<div class="cv-banner cv-banner--ok">' + esc(S.notice) + '</div>' : '') +
      (S.busy ? busyHtml() : '') +
      '<div class="cv-detailcols">' +
        '<aside class="cv-side">' +
          '<section class="cv-side-section cv-provenance"><div class="cv-side-head"><span>Printed object</span><em>MASTER</em></div>' +
            '<div class="cv-spec"><div class="cv-speclogo">' + '<svg viewBox="0 0 58 90" aria-hidden="true"><rect x="2" y="2" width="54" height="86" rx="7" fill="none" stroke="currentColor" stroke-width="1.6"/><circle cx="29" cy="37" r="13" fill="none" stroke="currentColor" stroke-width="1.4"/><path d="M24 37h10M29 32v10" stroke="currentColor" stroke-width="1.4" stroke-linecap="round"/><path d="M16 69h26" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg>' + '</div>' +
              '<div><b>720 × 1141 px</b><span>Portrait RGB JPEG · CR80 card</span><small>53.98 × 85.60 mm · Rendered locally</small></div></div>' +
            '<p class="cv-sidecopy">A portrait print master is kept separately from the square Yoto thumbnail. Choose one candidate here, then download it or export your chosen masters.</p>' +
          '</section>' +
          baselineHtml(p) +
          '<section class="cv-side-section cv-sources-section">' +
            '<div class="cv-side-head"><span>Gathered artwork</span><em>' + sources.length + ' FOUND</em></div>' +
            (sources.length ? '<p class="cv-sidecopy">Full downloaded sources with their original resolution and provenance. These are material, not finished card masters.</p><div class="cv-sourcelist">' + sources.map(sourceHtml).join('') + '</div>' :
              '<p class="cv-sidecopy">No source artwork downloaded yet. Search the public catalogues to begin.</p>') +
            (errors.length ? '<details class="cv-errors"' + (errors.length ? ' open' : '') + '><summary>' + errors.length + ' source note' + (errors.length === 1 ? '' : 's') + '</summary><ul>' + errors.map((e) => '<li>' + esc(e) + '</li>').join('') + '</ul></details>' : '') +
          '</section>' +
          '<section class="cv-side-section cv-privacy"><div class="cv-side-head"><span>How this lab works</span></div>' +
            '<ul><li><b>Real art first.</b> Search, match and preserve published artwork.</li><li><b>Keep the whole picture.</b> Square-only art gets an ambient wrap, not a reckless stretch.</li><li><b>You make the print choice.</b> Nothing here uploads to Yoto or edits a live card.</li></ul>' +
            '<p class="cv-sidecopy">Artwork remains the property of its creator or publisher. Treat these masters as personal reference for cards you own.</p>' +
          '</section>' +
        '</aside>' +
        '<section class="cv-mainproof">' +
          '<div class="cv-proofhead"><div><div class="cv-eyebrow">PORTRAIT CANDIDATES</div><h2>' + (ts.length ? activeTs.length + ' treatment' + (activeTs.length === 1 ? '' : 's') + ' to compare' : 'Your portrait artwork') + '</h2></div>' +
            (ts.length ? '<p>Same 720 × 1141 print ratio.<br>Use the <b>small check</b> to judge legibility at card size.</p>' : '') + '</div>' +
          (p.lastRun && p.lastRun.newSources !== undefined && !S.busy ? '<div class="cv-runline"><span>Latest gather ' + esc(timeAgo(p.lastRun.at)) + '</span><i></i><span>' + esc(p.lastRun.found || 0) + ' catalogue matches</span><i></i><span>' + esc(p.lastRun.newSources || 0) + ' new source' + (p.lastRun.newSources === 1 ? '' : 's') + '</span>' + (p.searchedAt ? '<i></i><span>Checked across ' + esc(p.counts.providers) + ' source' + (p.counts.providers === 1 ? '' : 's') + '</span>' : '') + '</div>' : '') +
          main +
        '</section>' +
      '</div>' +
    '</div>';
  }

  function timeAgo(iso) {
    const t = Date.parse(iso || '');
    if (!Number.isFinite(t)) return 'just now';
    const sec = Math.max(0, Math.round((Date.now() - t) / 1000));
    if (sec < 60) return 'just now';
    if (sec < 3600) return Math.floor(sec / 60) + 'm ago';
    if (sec < 86400) return Math.floor(sec / 3600) + 'h ago';
    return Math.floor(sec / 86400) + 'd ago';
  }

  function modalHtml() {
    if (!S.modal) return '';
    return '<div class="cv-modalback" data-modalback>' +
      '<form class="cv-modal" id="cvNewForm" role="dialog" aria-modal="true" aria-labelledby="cvNewTitle">' +
        '<div class="cv-modaltop"><div><div class="cv-eyebrow">NEW COVER PROJECT</div><h2 id="cvNewTitle">Give a card a better cover.</h2></div><button type="button" class="cv-x" data-close-modal aria-label="Close">×</button></div>' +
        '<p class="cv-modalsub">Start with the book or audio title. The lab searches public book catalogues for real artwork; it does not use your library account or Yoto credentials.</p>' +
        '<label class="cv-field"><span>Title</span><input id="cvNewTitleInput" name="title" required maxlength="280" autocomplete="off" value="' + esc(S.form.title) + '" placeholder="e.g. A Bear Called Paddington"></label>' +
        '<label class="cv-field"><span>Author <em>optional</em></span><input name="author" maxlength="200" autocomplete="off" value="' + esc(S.form.author) + '" placeholder="e.g. Michael Bond"></label>' +
        '<div class="cv-modalnote"><span>What happens next</span> The lab looks for strong title matches, downloads a small diverse set, and renders portrait print masters for you to compare.</div>' +
        (S.error ? '<div class="cv-banner cv-banner--err">' + esc(S.error) + '</div>' : '') +
        '<div class="cv-modalfoot"><button type="button" class="cv-btn" data-close-modal>Cancel</button><button type="submit" class="cv-btn cv-btn--amber"' + (S.busy ? ' disabled' : '') + '>' + (S.busy ? 'Searching…' : 'Create & gather covers') + '</button></div>' +
      '</form></div>';
  }

  function headerHtml() {
    const stats = (S.overview && S.overview.stats) || {};
    const chosen = stats.chosen || 0;
    return '<header class="cv-head">' +
      '<div class="cv-headcopy"><div class="cv-eyebrow"><span class="cv-earmark">COVER</span> ART LAB <span class="cv-dot">·</span> MICHAEL YOTO MAKER</div>' +
        '<h1>Real artwork first. <em>Beautiful cards second.</em></h1>' +
        '<p>Find better covers for your cards, compare them at portrait size, and keep a print-ready master. No square thumbnail is stretched into a sticker.</p></div>' +
      '<div class="cv-headactions"><div class="cv-headstats"><span><b>' + esc(stats.projects || 0) + '</b> pilot &amp; lab cards</span><span><b>' + esc(stats.treatments || 0) + '</b> portrait treatments</span><span><b>' + esc(chosen) + '</b> chosen</span></div>' +
        '<button type="button" class="cv-btn cv-btn--export" data-export' + (chosen ? '' : ' disabled') + ' title="' + (chosen ? 'Download a ZIP of your chosen portrait masters' : 'Choose a treatment on a card first') + '">' + '<span aria-hidden="true">↓</span> Export chosen' + (chosen ? ' <b>' + esc(chosen) + '</b>' : '') + '</button></div>' +
    '</header>' +
    '<div class="cv-fineprint"><span><i></i> Retrieval-first workflow</span><span>Apple Books · Google Books · Open Library</span><span>720 × 1141 portrait print masters</span><span>Local · private · nothing uploaded to Yoto</span></div>';
  }

  function render() {
    const el = root();
    if (!el) return;
    if (S.loading && !S.overview) {
      el.innerHTML = '<div class="cv cv--loading"><span class="cv-spin"></span><span>Opening the Cover Art Lab…</span></div>';
      return;
    }
    if (!S.overview) {
      el.innerHTML = '<div class="cv"><div class="cv-fatal"><h2>Cover Art Lab could not open.</h2><p>' + esc(S.error || 'The local service did not answer.') + '</p><button type="button" class="cv-btn cv-btn--amber" data-retry>Try again</button></div></div>';
      return;
    }
    el.innerHTML = '<div class="cv' + (S.selected ? ' cv--detail' : '') + '">' + headerHtml() + (S.selected ? detailHtml(S.project || { title: S.selected, treatments: [], sources: [], counts: { providers: 0 } }) : boardHtml()) + modalHtml() + '</div>';
    el.onclick = onClick;
    el.oninput = onInput;
    el.onsubmit = onSubmit;
  }

  function goBoard() {
    S.notice = '';
    S.error = '';
    location.hash = '#/coverlab';
  }

  async function onInput(e) {
    if (e.target && e.target.id === 'cvSearch') {
      S.q = e.target.value || '';
      const grid = $('#cvGrid');
      if (grid) grid.innerHTML = gridHtml();
    }
  }

  async function onSubmit(e) {
    if (!e.target || e.target.id !== 'cvNewForm') return;
    e.preventDefault();
    if (S.busy) return;
    const fd = new FormData(e.target);
    const title = String(fd.get('title') || '').trim();
    const author = String(fd.get('author') || '').trim();
    if (!title) return;
    S.error = '';
    S.notice = '';
    setBusy('Creating your cover project…', 'The catalogues are next.');
    try {
      const created = await api('/api/coverlab/projects', { method: 'POST', body: JSON.stringify({ title, author }) });
      S.project = created.project;
      S.selected = created.project.id;
      S.modal = false;
      S.form = { title: '', author: '' };
      location.hash = '#/coverlab/' + enc(S.selected);
      await gatherSelected(true);
    } catch (err) {
      S.busy = '';
      S.error = err.message || 'Could not create that cover project.';
      render();
    }
  }

  async function choose(tid) {
    if (S.busy) return;
    setBusy('Keeping that treatment for print…');
    try {
      const res = await api('/api/coverlab/projects/' + enc(S.selected) + '/choose', { method: 'POST', body: JSON.stringify({ treatmentId: tid }) });
      S.project = res.project;
      S.notice = 'Chosen for print. Export chosen masters whenever you are ready.';
      S.error = '';
      await refreshOverview();
    } catch (err) {
      S.error = err.message || 'Could not choose that treatment.';
    }
    S.busy = '';
    render();
  }

  async function reject(tid, rejected) {
    if (S.busy) return;
    setBusy(rejected ? 'Setting that candidate aside…' : 'Restoring that candidate…');
    try {
      const res = await api('/api/coverlab/projects/' + enc(S.selected) + '/treatments/' + enc(tid) + '/reject', { method: 'POST', body: JSON.stringify({ rejected }) });
      S.project = res.project;
      S.error = '';
      await refreshOverview();
    } catch (err) {
      S.error = err.message || 'Could not update that candidate.';
    }
    S.busy = '';
    render();
  }

  async function gatherSelected(justCreated) {
    if (!S.selected || S.busy) return;
    S.error = '';
    S.notice = '';
    setBusy('Searching for real cover artwork…', 'Matching the title and author across Apple Books, Google Books and Open Library.');
    let ok = false;
    try {
      const res = await api('/api/coverlab/projects/' + enc(S.selected) + '/collect', { method: 'POST', body: JSON.stringify({ refresh: true, perProvider: 2, total: 8 }) });
      S.project = res.project;
      const sources = (S.project.sources || []).length;
      const run = S.project.lastRun || {};
      if (sources) {
        setBusy('Making portrait print masters…', 'Trimming real portrait covers to CR80 and designing ambient wraps for square artwork.');
        const built = await api('/api/coverlab/projects/' + enc(S.selected) + '/build', { method: 'POST', body: '{}' });
        S.project = built.project;
        const made = (S.project.lastRunBuild || S.project.lastBuild || {}).rendered;
        S.notice = justCreated ? 'Your cover project is ready to review.' : 'Finished gathering artwork and rendering portrait candidates.';
        ok = true;
      } else {
        S.notice = 'No confident artwork match was found. This card is in the needs-artwork queue.';
      }
      await refreshOverview();
    } catch (err) {
      S.error = err.message || 'Could not gather covers for that card.';
    }
    S.busy = '';
    render();
    return ok;
  }

  async function rebuildSelected() {
    if (!S.selected || S.busy) return;
    S.error = '';
    S.notice = '';
    setBusy('Rendering portrait print masters…', 'Building from the gathered source artwork without redrawing it.');
    try {
      const res = await api('/api/coverlab/projects/' + enc(S.selected) + '/build', { method: 'POST', body: '{}' });
      S.project = res.project;
      S.notice = 'Portrait candidates are up to date.';
      await refreshOverview();
    } catch (err) {
      S.error = err.message || 'Could not render the portrait candidates.';
    }
    S.busy = '';
    render();
  }

  async function onClick(e) {
    const t = e.target.closest('button,a,[data-modalback]');
    if (!t) return;
    if (t.matches('[data-modalback]') && e.target === t) { S.modal = false; S.error = ''; render(); return; }
    if (t.matches('[data-open]')) {
      S.notice = ''; S.error = '';
      location.hash = '#/coverlab/' + enc(t.dataset.open);
      return;
    }
    if (t.matches('[data-back]')) { goBoard(); return; }
    if (t.matches('[data-filter]')) { S.filter = t.dataset.filter; render(); return; }
    if (t.matches('[data-add]')) {
      S.error = ''; S.modal = true; S.form = { title: '', author: '' }; render();
      const f = $('#cvNewTitleInput'); if (f) { f.focus(); }
      return;
    }
    if (t.matches('[data-close-modal]')) { S.modal = false; S.error = ''; render(); return; }
    if (t.matches('[data-retry]')) { await show(S.selected); return; }
    if (t.matches('[data-export]')) {
      if (t.disabled) return;
      S.error = '';
      try {
        const res = await fetch('/api/coverlab/export');
        if (!res.ok) { let msg = 'Export failed (' + res.status + ')'; try { msg = (await res.json()).error || msg; } catch (_) {} throw new Error(msg); }
        const blob = await res.blob();
        const cd = res.headers.get('Content-Disposition') || '';
        const name = (cd.match(/filename="?([^";]+)"?/i) || [])[1] || 'coverlab-chosen.zip';
        const link = document.createElement('a');
        link.href = URL.createObjectURL(blob); link.download = name;
        document.body.appendChild(link); link.click(); link.remove();
        setTimeout(() => URL.revokeObjectURL(link.href), 15000);
        S.notice = 'Export downloaded: your chosen masters, a manifest with provenance, and a READ-ME.';
        render();
      } catch (err) { S.error = err.message || 'Export failed.'; render(); }
      return;
    }
    if (t.matches('[data-gather]')) { await gatherSelected(false); return; }
    if (t.matches('[data-rebuild]')) { await rebuildSelected(); return; }
    if (t.matches('[data-choose]')) { await choose(t.dataset.choose); return; }
    if (t.matches('[data-reject]')) { await reject(t.dataset.reject, true); return; }
    if (t.matches('[data-restore]')) { await reject(t.dataset.restore, false); return; }
  }

  async function show(param) {
    const el = root();
    if (!el) return;
    const selected = param ? decodeURIComponent(param) : '';
    if (selected !== S.selected) { S.error = ''; S.notice = ''; S.busy = ''; S.modal = false; }
    S.selected = selected;
    S.loading = true;
    if (!S.overview) render();
    try {
      await reload();
      S.error = '';
    } catch (err) {
      S.error = err.message || 'Could not load the Cover Art Lab.';
    }
    S.loading = false;
    render();
  }

  async function openChosen() {
    S.selected = '';
    S.filter = 'chosen';
    S.q = '';
    S.error = '';
    S.notice = '';
    S.busy = '';
    S.loading = true;
    try { await refreshOverview(); S.project = null; } catch (err) { S.error = err.message || 'Could not load the Cover Art Lab.'; }
    S.loading = false;
    render();
  }

  YM.CoverLab = { show, refresh: async () => { await reload(); render(); }, openChosen, _state: () => S };
})(window.YM);
