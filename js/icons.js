/* Michael Yoto Maker — pixel icon studio.
 *
 * The player's little screen shows one 16x16 pixel icon per chapter; the
 * printed cover never reaches it. This modal edits those icons: drop a photo
 * or drawing on a chapter box and it is centre-cropped, downsampled to 16x16
 * and reduced to a small palette, then every pixel can be painted by hand.
 *
 * Conversion and drawing happen in the browser — 256 pixels is nothing — so
 * the studio behaves the same on a desktop and a phone. Only saving and
 * publishing talk to the local service.
 */
(function (YM) {
  'use strict';

  const $ = YM.$;
  const $$ = YM.$$;
  const esc = YM.esc;
  const PX = 16;
  const CHANNELS = PX * PX * 4;

  // Fixed palettes for people who want a period-correct look.
  const PICO8 = ['#000000', '#1d2b53', '#7e2553', '#008751', '#ab5236', '#5f574f',
    '#c2c3c7', '#fff1e8', '#ff004d', '#ffa300', '#ffec27', '#00e436',
    '#29adff', '#83769c', '#ff77a8', '#ffccaa'].map(hexToRgb);
  const GAMEBOY = ['#0f380f', '#306230', '#8bac0f', '#9bbc0f'].map(hexToRgb);
  const GREY = ['#111111', '#555555', '#aaaaaa', '#ffffff'].map(hexToRgb);

  const PALETTES = {
    auto: { label: 'Auto · 16 colours' },
    pico8: { label: 'PICO-8 · 16', colors: PICO8 },
    gameboy: { label: 'Game Boy · 4', colors: GAMEBOY },
    gray: { label: 'Grey · 4', colors: GREY },
    full: { label: 'Original colours' },
  };

  // How the dropped picture becomes 16x16. Photos average down to mud; flat
  // art and logos survive when a cell takes its block's dominant colour and
  // the white/transparent margin is removed first.
  const STYLES = {
    sharp: { label: 'Sharp · cutout' },
    smooth: { label: 'Smooth · photo' },
    pixel: { label: 'Pixel art · nearest' },
  };

  let studio = null;

  /* ------------------------------------------------------------------ */
  /* open / close                                                       */
  /* ------------------------------------------------------------------ */

  function open(job, opts) {
    opts = opts || {};
    const cards = (job.cards || []).filter((c) => (c.tracks || []).length);
    if (!cards.length) {
      YM.toast('Prepare the audio first — icons attach to chapters.', 'err', 4200);
      return;
    }
    if (studio && studio.root && studio.root.isConnected) studio.modal.close();

    const s = studio = {
      job,
      cards,
      opts,
      // Cloud mode: the pixels are written straight onto a card that already
      // exists in the Yoto account, without republishing its audio.
      cloud: !!opts.cloudCardId,
      cloudCardId: opts.cloudCardId || '',
      // 'edit' draws on this card's icons; 'review' browses every staged
      // icon in the icon library next to its page or chapter summary.
      mode: 'edit',
      cardIndex: cards[0].index,
      cells: new Map(),
      sections: new Map(),
      active: null,
      tool: 'pencil',
      color: '#ffb020',
      palette: 'auto',
      style: 'sharp',
      closed: false,
      root: null,
      modal: null,
    };

    const m = YM.UI.modal({
      title: cardTitle(cards[0]),
      subtitle: subtitleFor(cards[0]),
      wide: true,
      dismissable: true,
      body: `
        <div class="px-studio">
          <div class="px-modebar" role="tablist" aria-label="Pixel icon studio mode">
            <button class="px-mode on" data-pxmode="edit" role="tab" aria-selected="true">Edit this card</button>
            <button class="px-mode" data-pxmode="review" role="tab" aria-selected="false">Review all icons &amp; sources</button>
          </div>
          <div class="px-editpane" id="pxEditPane">
            ${cards.length > 1 ? `<div class="px-tabs" role="tablist">
              ${cards.map((c) => `<button class="px-tab ${c.index === s.cardIndex ? 'on' : ''}"
                role="tab" data-card="${c.index}"
                aria-label="Card ${c.index}, ${c.tracks.length} chapter${c.tracks.length === 1 ? '' : 's'}">Card ${c.index}<span aria-hidden="true">· ${c.tracks.length}</span></button>`).join('')}
            </div>` : ''}
            ${toolbarHtml()}
            <div class="px-cards" id="pxCards"></div>
          </div>
          <div class="px-reviewpane hidden" id="pxReviewPane"></div>
        </div>`,
      footer: `<span class="px-foot-note" id="pxFootNote">${footNote()}</span>
        <button class="btn" id="pxDone">Done</button>
        ${canPush() ? '<button class="btn primary" id="pxPush">Update on Yoto</button>' : ''}`,
      onClose: () => {
        s.closed = true;
        document.removeEventListener('paste', onPaste);
        document.removeEventListener('keydown', onKey);
        if (YM.IconReview) YM.IconReview.unmount();
        // Cloud pixels are the only copy; finish a debounced save even when
        // the modal is dismissed with Escape or the backdrop.
        if (s.cloud) flush([...s.cells.values()]);
        if (opts.onClose) opts.onClose();
      },
    });
    m.root.classList.add('px-modal');
    if (m.backdrop) m.backdrop.classList.add('px-backdrop');
    s.root = m.root;
    s.modal = m;

    bindToolbar();
    bindModal();
    document.addEventListener('paste', onPaste);
    document.addEventListener('keydown', onKey);
    selectCard(s.cardIndex);
  }

  function cardTitle(card) {
    const s = studio;
    const title = s.job.title || 'Untitled card';
    return s.cards.length > 1
      ? `${title} — Card ${card.index} of ${s.cards.length}`
      : title;
  }

  function subtitleFor(card) {
    const n = card.tracks.length;
    return `${n} chapter${n === 1 ? '' : 's'} · the 16×16 picture the player shows`;
  }

  function footNote() {
    if (studio.cloud) return 'Icons save straight to the card in Yoto as you draw.';
    return studio.job.status === 'published'
      ? 'Changes save here. Press Update on Yoto when you are happy.'
      : 'Icons save with this job and upload when you publish it.';
  }

  function setHeader(title, subtitle) {
    if (!studio || !studio.root) return;
    const h = studio.root.querySelector('.modal-head h2');
    const p = studio.root.querySelector('.modal-head p');
    if (h) h.textContent = title;
    if (p && subtitle != null) p.textContent = subtitle;
  }

  /**
   * Switch the studio modal between drawing on this card and the read-only
   * review library. The review pane is mounted inside the same modal so the
   * two modes share one header, close button and Escape handling.
   */
  function setMode(mode) {
    const s = studio;
    if (!s || !s.root) return;
    if (mode === 'review' && !YM.IconReview) mode = 'edit';
    s.mode = mode;
    const reviewing = mode === 'review';
    s.root.classList.toggle('px-reviewing', reviewing);
    $$('.px-mode', s.root).forEach((b) => {
      const on = b.dataset.pxmode === mode;
      b.classList.toggle('on', on);
      b.setAttribute('aria-selected', on ? 'true' : 'false');
    });
    const editPane = $('#pxEditPane', s.root);
    const reviewPane = $('#pxReviewPane', s.root);
    if (editPane) editPane.classList.toggle('hidden', reviewing);
    if (reviewPane) reviewPane.classList.toggle('hidden', !reviewing);

    const push = $('#pxPush', s.root);
    const done = $('#pxDone', s.root);
    const note = $('#pxFootNote', s.root);
    if (reviewing) {
      if (s._editFoot == null) s._editFoot = note ? note.textContent : '';
      setHeader('Pixel icon review', 'Every 16×16 icon next to its source page or chapter summary');
      if (note) note.textContent = 'Codes are unique: book letter + icon number (a1, a2, then b1, b2). Click any code to copy it.';
      if (push) push.classList.add('hidden');
      if (done) done.textContent = 'Close';
      if (YM.IconReview) YM.IconReview.mount(reviewPane, { preferJob: s.cloud ? '' : s.job.id });
    } else {
      const card = s.cards.find((c) => Number(c.index) === Number(s.cardIndex)) || s.cards[0];
      setHeader(cardTitle(card), subtitleFor(card));
      if (note) note.textContent = footNote();
      if (push) push.classList.remove('hidden');
      if (done) done.textContent = 'Done';
    }
  }

  function canPush() {
    return !studio.cloud && studio.job.status === 'published';
  }

  /* ------------------------------------------------------------------ */
  /* markup                                                             */
  /* ------------------------------------------------------------------ */

  function toolbarHtml() {
    return `<div class="px-tools">
      <div class="px-tools-row">
        <div class="px-toolgroup" role="group" aria-label="Drawing tools">
          <button class="px-tool on" data-tool="pencil" title="Pencil (P)" aria-label="Pencil">
            <svg viewBox="0 0 24 24"><path d="m4 16.5-.8 4.3 4.3-.8L19 8.5 15.5 5 4 16.5Z" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"/><path d="m13.8 6.7 3.5 3.5" stroke="currentColor" stroke-width="1.8"/></svg>
          </button>
          <button class="px-tool" data-tool="eraser" title="Eraser (E)" aria-label="Eraser">
            <svg viewBox="0 0 24 24"><path d="M4.5 15.5 13 7l5.5 5.5-8.5 8.5H7l-2.5-2.5v-3Z" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"/><path d="m9 11 5.5 5.5M4.5 20.5H20" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>
          </button>
          <button class="px-tool" data-tool="fill" title="Fill (F)" aria-label="Fill">
            <svg viewBox="0 0 24 24"><path d="M5 11.5 11.5 5l7 7-6.5 6.5L5 11.5Z" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"/><path d="M9 8.5 6.5 6M19 15c0 1.4 1 2.5 1 3.5a1.5 1.5 0 0 1-3 0c0-1 1-2.1 1-3.5Z" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>
          </button>
          <button class="px-tool" data-tool="pick" title="Pick a colour (I)" aria-label="Eyedropper">
            <svg viewBox="0 0 24 24"><path d="m4 20 1-4 9-9 3 3-9 9-4 1Z" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"/><path d="m13.5 6.5 2.2-2.2a2.3 2.3 0 0 1 3.2 0l.8.8a2.3 2.3 0 0 1 0 3.2L17.5 10.5" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>
          </button>
        </div>
        <span class="px-sep"></span>
        <button class="btn small" data-act="undo" title="Undo (Ctrl+Z)">Undo</button>
        <button class="btn small" data-act="redo" title="Redo (Ctrl+Shift+Z)">Redo</button>
        <button class="btn small" data-act="clear" title="Make this icon empty">Clear</button>
        <span class="px-sep"></span>
        <label class="px-color" title="Drawing colour">
          <input type="color" id="pxColor" value="#ffb020">
          <span>Colour</span>
        </label>
        <div class="px-swatches" id="pxSwatches" aria-label="Colours in this icon"></div>
        <span class="px-grow"></span>
        <button class="btn small" data-act="all" title="Copy this icon to every chapter on this card">Copy to all</button>
      </div>
      <div class="px-tools-row px-convert">
        <span class="px-convert-label">From the picture</span>
        <label class="px-palette" title="How the dropped picture is sampled into 16×16 pixels">
          <span>Style</span>
          <select id="pxStyle">
            ${Object.keys(STYLES).map((k) => `<option value="${k}">${esc(STYLES[k].label)}</option>`).join('')}
          </select>
        </label>
        <label class="px-palette" title="Colour count of the icon">
          <span>Palette</span>
          <select id="pxPalette">
            ${Object.keys(PALETTES).map((k) => `<option value="${k}">${esc(PALETTES[k].label)}</option>`).join('')}
          </select>
        </label>
        <span class="px-convert-note">Style re-samples the dropped picture; palette recolours the pixels you have now.</span>
      </div>
    </div>
    <p class="px-hint">Drop flat art, a logo or pixel art — <b>Sharp</b> cuts out a plain background and keeps edges. Photos cannot survive 16×16; they turn to mush.</p>`;
  }

  function makeCell(card, track) {
    const key = card.index + ':' + track.number;
    const existing = studio.cells.get(key);
    if (existing) return existing;

    const el = document.createElement('article');
    el.className = 'px-cell';
    el.dataset.key = key;
    el.innerHTML = `
      <div class="px-cell-head">
        <span class="px-num">${track.number}</span>
        <div class="px-cell-title" title="${esc(track.title)}">${esc(track.title)}</div>
        <span class="px-state" aria-hidden="true"></span>
      </div>
      <div class="px-board">
        <canvas class="px-canvas" width="${PX}" height="${PX}"
          aria-label="Icon for ${esc(track.title)}"></canvas>
        <span class="px-empty">Drop an image</span>
      </div>
      <div class="px-cell-foot">
        <button class="btn small" data-act="upload">Upload</button>
        ${!studio.cloud && studio.job.coverUrl ? '<button class="btn small" data-act="cover">From cover</button>' : ''}
        <span class="px-spacer"></span>
        <span class="px-actual-wrap" title="Actual size on the player">
          <canvas class="px-actual" width="${PX}" height="${PX}" aria-hidden="true"></canvas>
          <em>1×</em>
        </span>
      </div>`;

    const cell = {
      key, card, track, el,
      // Saved with the cell, not read from the module global: a slow save must
      // still land in the card it came from if another studio is opened.
      jobId: studio.job.id,
      cloudCardId: studio.cloud ? studio.cloudCardId : '',
      cloudChapterKey: track.chapterKey || '',
      canvas: $('.px-canvas', el),
      actual: $('.px-actual', el),
      pixels: new Uint8ClampedArray(CHANNELS),
      source: null,
      raw: null,
      undo: [],
      redo: [],
      dirty: false,
      editStamp: 0,
      loaded: false,
      touched: false,
      drawing: false,
      strokeBefore: null,
      last: null,
      saveTimer: null,
      saveChain: Promise.resolve(),
      status: 'empty',
    };
    studio.cells.set(key, cell);
    draw(cell);
    wireCell(cell);
    if (track.iconUrl) loadExisting(cell);
    else setStatus(cell, 'empty');
    return cell;
  }

  function ensureSection(card) {
    if (studio.sections.has(card.index)) return studio.sections.get(card.index);
    const section = document.createElement('section');
    section.className = 'px-card-section';
    section.dataset.card = card.index;
    const grid = document.createElement('div');
    grid.className = 'px-grid';
    section.appendChild(grid);
    $('#pxCards', studio.root).appendChild(section);

    const entry = { el: section, grid, cells: [] };
    studio.sections.set(card.index, entry);
    const frag = document.createDocumentFragment();
    for (const track of card.tracks) {
      const cell = makeCell(card, track);
      entry.cells.push(cell);
      frag.appendChild(cell.el);
    }
    grid.appendChild(frag);
    return entry;
  }

  /* ------------------------------------------------------------------ */
  /* card tabs / selection                                              */
  /* ------------------------------------------------------------------ */

  function selectCard(index) {
    const s = studio;
    const card = s.cards.find((c) => Number(c.index) === Number(index)) || s.cards[0];
    s.cardIndex = card.index;
    $$('.px-tab', s.root).forEach((b) => {
      b.classList.toggle('on', Number(b.dataset.card) === Number(card.index));
    });
    for (const [i, entry] of s.sections) {
      entry.el.classList.toggle('hidden', Number(i) !== Number(card.index));
    }
    const entry = ensureSection(card);
    entry.el.classList.remove('hidden');

    const h = s.root.querySelector('.modal-head h2');
    const p = s.root.querySelector('.modal-head p');
    if (h) h.textContent = cardTitle(card);
    if (p) p.textContent = subtitleFor(card);

    const keep = s.active && s.active.card.index === card.index ? s.active : entry.cells[0];
    if (keep) selectCell(keep);
  }

  function selectCell(cell) {
    const s = studio;
    if (!cell) return;
    s.active = cell;
    for (const c of s.cells.values()) c.el.classList.toggle('active', c === cell);
    setColor(s.color);
    refreshSwatches(cell);
    updateToolState();
  }

  /* ------------------------------------------------------------------ */
  /* pixel drawing                                                      */
  /* ------------------------------------------------------------------ */

  function draw(cell) {
    const copy = new Uint8ClampedArray(cell.pixels);
    const image = new ImageData(copy, PX, PX);
    cell.canvas.getContext('2d').putImageData(image, 0, 0);
    cell.actual.getContext('2d').putImageData(new ImageData(new Uint8ClampedArray(cell.pixels), PX, PX), 0, 0);
    cell.el.classList.toggle('has-art', hasArt(cell));
  }

  function hasArt(cell) {
    for (let i = 3; i < cell.pixels.length; i += 4) if (cell.pixels[i]) return true;
    return false;
  }

  function same(a, b) {
    if (a.length !== b.length) return false;
    for (let i = 0; i < a.length; i++) if (a[i] !== b[i]) return false;
    return true;
  }

  function setPixel(cell, x, y, rgba) {
    if (x < 0 || y < 0 || x >= PX || y >= PX) return false;
    const i = (y * PX + x) * 4;
    const d = cell.pixels;
    if (d[i] === rgba[0] && d[i + 1] === rgba[1] && d[i + 2] === rgba[2] && d[i + 3] === rgba[3]) {
      return false;
    }
    d[i] = rgba[0]; d[i + 1] = rgba[1]; d[i + 2] = rgba[2]; d[i + 3] = rgba[3];
    return true;
  }

  function line(cell, x0, y0, x1, y1) {
    // Bresenham, so a fast drag leaves an unbroken stroke.
    const rgba = studio.tool === 'eraser' ? [0, 0, 0, 0] : hexToRgba(studio.color);
    let dx = Math.abs(x1 - x0);
    let dy = -Math.abs(y1 - y0);
    const sx = x0 < x1 ? 1 : -1;
    const sy = y0 < y1 ? 1 : -1;
    let err = dx + dy;
    for (;;) {
      setPixel(cell, x0, y0, rgba);
      if (x0 === x1 && y0 === y1) break;
      const e2 = 2 * err;
      if (e2 >= dy) { err += dy; x0 += sx; }
      if (e2 <= dx) { err += dx; y0 += sy; }
    }
  }

  function floodFill(cell, x, y) {
    const d = cell.pixels;
    const start = (y * PX + x) * 4;
    const target = [d[start], d[start + 1], d[start + 2], d[start + 3]];
    const rgba = hexToRgba(studio.color);
    if (target[0] === rgba[0] && target[1] === rgba[1] && target[2] === rgba[2] && target[3] === rgba[3]) {
      return false;
    }
    const seen = new Uint8Array(PX * PX);
    const stack = [[x, y]];
    let changed = false;
    while (stack.length) {
      const [cx, cy] = stack.pop();
      if (cx < 0 || cy < 0 || cx >= PX || cy >= PX) continue;
      const idx = cy * PX + cx;
      if (seen[idx]) continue;
      seen[idx] = 1;
      const i = idx * 4;
      if (d[i] !== target[0] || d[i + 1] !== target[1] ||
          d[i + 2] !== target[2] || d[i + 3] !== target[3]) continue;
      d[i] = rgba[0]; d[i + 1] = rgba[1]; d[i + 2] = rgba[2]; d[i + 3] = rgba[3];
      changed = true;
      stack.push([cx + 1, cy], [cx - 1, cy], [cx, cy + 1], [cx, cy - 1]);
    }
    return changed;
  }

  function pos(e, canvas) {
    const r = canvas.getBoundingClientRect();
    return {
      x: YM.clamp(Math.floor(((e.clientX - r.left) / r.width) * PX), 0, PX - 1),
      y: YM.clamp(Math.floor(((e.clientY - r.top) / r.height) * PX), 0, PX - 1),
    };
  }

  function applyAt(cell, x, y) {
    if (studio.tool === 'pick') {
      const i = (y * PX + x) * 4;
      const d = cell.pixels;
      if (d[i + 3]) setColor(rgbToHex(d[i], d[i + 1], d[i + 2]));
      return 'pick';
    }
    if (studio.tool === 'fill') {
      return commit(cell, () => floodFill(cell, x, y)) ? 'dirty' : 'noop';
    }
    const rgba = studio.tool === 'eraser' ? [0, 0, 0, 0] : hexToRgba(studio.color);
    setPixel(cell, x, y, rgba);
    return 'draw';
  }

  function beginStroke(cell) {
    cell.strokeBefore = new Uint8ClampedArray(cell.pixels);
    cell.drawing = true;
    cell.touched = true;
  }

  function endStroke(cell) {
    if (!cell.drawing) return;
    cell.drawing = false;
    if (cell.strokeBefore && !same(cell.strokeBefore, cell.pixels)) {
      cell.undo.push(cell.strokeBefore);
      if (cell.undo.length > 80) cell.undo.shift();
      cell.redo.length = 0;
      cell.source = null;
      markDirty(cell);
      refreshSwatches(cell);
      updateToolState();
    }
    cell.strokeBefore = null;
    cell.last = null;
  }

  function commit(cell, fn) {
    const before = new Uint8ClampedArray(cell.pixels);
    fn();
    if (same(before, cell.pixels)) return false;
    cell.undo.push(before);
    if (cell.undo.length > 80) cell.undo.shift();
    cell.redo.length = 0;
    cell.source = null;
    cell.touched = true;
    markDirty(cell);
    draw(cell);
    refreshSwatches(cell);
    updateToolState();
    return true;
  }

  /* ------------------------------------------------------------------ */
  /* history                                                            */
  /* ------------------------------------------------------------------ */

  function undo(cell) {
    if (!cell || !cell.undo.length) return;
    cell.redo.push(new Uint8ClampedArray(cell.pixels));
    cell.pixels = cell.undo.pop();
    cell.source = null;
    cell.touched = true;
    markDirty(cell);
    draw(cell);
    refreshSwatches(cell);
    updateToolState();
  }

  function redo(cell) {
    if (!cell || !cell.redo.length) return;
    cell.undo.push(new Uint8ClampedArray(cell.pixels));
    cell.pixels = cell.redo.pop();
    cell.source = null;
    cell.touched = true;
    markDirty(cell);
    draw(cell);
    refreshSwatches(cell);
    updateToolState();
  }

  function updateToolState() {
    const s = studio;
    if (!s || !s.root) return;
    const cell = s.active;
    const undoBtn = $('[data-act="undo"]', s.root);
    const redoBtn = $('[data-act="redo"]', s.root);
    if (undoBtn) undoBtn.disabled = !(cell && cell.undo.length);
    if (redoBtn) redoBtn.disabled = !(cell && cell.redo.length);
    $$('.px-tool', s.root).forEach((b) => {
      b.classList.toggle('on', b.dataset.tool === s.tool);
      b.setAttribute('aria-pressed', b.dataset.tool === s.tool ? 'true' : 'false');
    });
  }

  function selectTool(name) {
    studio.tool = name;
    updateToolState();
  }

  /* ------------------------------------------------------------------ */
  /* colour                                                             */
  /* ------------------------------------------------------------------ */

  function setColor(hex) {
    studio.color = hex;
    const input = $('#pxColor', studio.root);
    if (input) input.value = hex;
    $$('.px-swatch', studio.root).forEach((b) => {
      b.classList.toggle('on', b.dataset.color === hex);
    });
  }

  function refreshSwatches(cell) {
    const box = $('#pxSwatches', studio.root);
    if (!box || !cell) return;
    const counts = new Map();
    for (let i = 0; i < cell.pixels.length; i += 4) {
      if (!cell.pixels[i + 3]) continue;
      const hex = rgbToHex(cell.pixels[i], cell.pixels[i + 1], cell.pixels[i + 2]);
      counts.set(hex, (counts.get(hex) || 0) + 1);
    }
    const list = [...counts.entries()].sort((a, b) => b[1] - a[1]).slice(0, 16);
    box.innerHTML = list.map(([hex]) => `<button class="px-swatch ${hex === studio.color ? 'on' : ''}"
      style="--c:${hex}" data-color="${hex}" title="${hex}" aria-label="Use ${hex}"></button>`).join('');
  }

  /* ------------------------------------------------------------------ */
  /* image → 16x16                                                      */
  /* ------------------------------------------------------------------ */

  async function applyImage(cell, src) {
    if (!cell) return;
    cell.el.classList.add('busy');
    setStatus(cell, 'reading');
    try {
      const bitmap = await toBitmap(src);
      const raw = prepareSource(bitmap);
      if (bitmap.close) bitmap.close();
      cell.raw = raw;
      const next = convert(raw, studio.style, studio.palette);
      cell.el.classList.remove('busy');
      commit(cell, () => { cell.pixels = next; });
      // Keep a 16x16 copy for the palette control: changing the palette should
      // recolour the icon, not re-sample the source and move its edges.
      cell.source = new Uint8ClampedArray(cell.pixels);
      cell.touched = true;
    } catch (err) {
      cell.el.classList.remove('busy');
      setStatus(cell, 'error', err.message || 'Could not read that image.');
      YM.toast(err.message || 'Could not read that image.', 'err', 4200);
    }
  }

  async function toBitmap(src) {
    let blob = src;
    if (!(src instanceof Blob)) {
      const res = await fetch(src, { cache: 'no-store' });
      if (!res.ok) throw new Error('That image is not available.');
      blob = await res.blob();
    }
    if (window.createImageBitmap) {
      try { return await createImageBitmap(blob); } catch (e) { /* fall back */ }
    }
    return await new Promise((resolve, reject) => {
      const img = new Image();
      const url = URL.createObjectURL(blob);
      img.onload = () => { URL.revokeObjectURL(url); resolve(img); };
      img.onerror = () => { URL.revokeObjectURL(url); reject(new Error('Could not read that image.')); };
      img.src = url;
    });
  }

  /* -- source preparation --------------------------------------------- */

  const MAX_SOURCE = 128;

  function prepareSource(bitmap) {
    const w0 = bitmap.width || 1;
    const h0 = bitmap.height || 1;
    const scale = Math.min(1, MAX_SOURCE / Math.max(w0, h0));
    const w = Math.max(1, Math.round(w0 * scale));
    const h = Math.max(1, Math.round(h0 * scale));
    const c = document.createElement('canvas');
    c.width = w;
    c.height = h;
    const ctx = c.getContext('2d', { willReadFrequently: true });
    ctx.imageSmoothingEnabled = scale < 1;
    ctx.imageSmoothingQuality = 'high';
    ctx.clearRect(0, 0, w, h);
    ctx.drawImage(bitmap, 0, 0, w, h);
    return { data: new Uint8ClampedArray(ctx.getImageData(0, 0, w, h).data), w, h };
  }

  function rawCanvas(raw) {
    const c = document.createElement('canvas');
    c.width = raw.w;
    c.height = raw.h;
    c.getContext('2d').putImageData(
      new ImageData(new Uint8ClampedArray(raw.data), raw.w, raw.h), 0, 0);
    return c;
  }

  /**
   * Remove a plain background and crop to what is left.
   *
   * Google-image logos usually sit on white; averaging that margin into the
   * icon wastes half the 16x16 grid on empty pixels. Flood-filling from the
   * border only touches colours connected to the edge, so white eyes or
   * highlights inside the subject survive. Non-uniform borders (photos) are
   * left alone.
   */
  function cutout(raw) {
    const { data, w, h } = raw;
    const full = { data, box: { x: 0, y: 0, w, h } };
    if (w < 4 || h < 4) return full;

    const border = [];
    const add = (x, y) => {
      const i = (y * w + x) * 4;
      border.push([data[i], data[i + 1], data[i + 2], data[i + 3]]);
    };
    for (let x = 0; x < w; x++) { add(x, 0); add(x, h - 1); }
    for (let y = 1; y < h - 1; y++) { add(0, y); add(w - 1, y); }

    const median = [0, 1, 2].map((ch) => {
      const vals = border.filter((p) => p[3] > 8).map((p) => p[ch]).sort((a, b) => a - b);
      return vals.length ? vals[vals.length >> 1] : 0;
    });

    const TOL = 46;
    const near = (r, g, b) => {
      const dr = r - median[0];
      const dg = g - median[1];
      const db = b - median[2];
      return dr * dr + dg * dg + db * db <= TOL * TOL;
    };
    let matching = 0;
    for (const p of border) {
      if (p[3] <= 8 || near(p[0], p[1], p[2])) matching++;
    }
    // A photo's border is not one colour; leave it whole.
    if (matching / border.length < 0.86) return full;

    const out = new Uint8ClampedArray(data);
    const seen = new Uint8Array(w * h);
    const stack = [];
    const seed = (x, y) => { stack.push(x, y); };
    for (let x = 0; x < w; x++) { seed(x, 0); seed(x, h - 1); }
    for (let y = 1; y < h - 1; y++) { seed(0, y); seed(w - 1, y); }

    while (stack.length) {
      const y = stack.pop();
      const x = stack.pop();
      if (x < 0 || y < 0 || x >= w || y >= h) continue;
      const idx = y * w + x;
      if (seen[idx]) continue;
      seen[idx] = 1;
      const i = idx * 4;
      const clear = data[i + 3] <= 8 || near(data[i], data[i + 1], data[i + 2]);
      if (!clear) continue;
      out[i + 3] = 0;
      seed(x + 1, y);
      seed(x - 1, y);
      seed(x, y + 1);
      seed(x, y - 1);
    }

    let minX = w, minY = h, maxX = -1, maxY = -1;
    let left = 0;
    for (let y = 0; y < h; y++) {
      for (let x = 0; x < w; x++) {
        if (out[(y * w + x) * 4 + 3] <= 8) continue;
        left++;
        if (x < minX) minX = x;
        if (x > maxX) maxX = x;
        if (y < minY) minY = y;
        if (y > maxY) maxY = y;
      }
    }
    // If that ate almost everything, the border colour was also the subject.
    if (left < w * h * 0.02 || maxX < 0) return full;

    const pad = 1;
    const x = Math.max(0, minX - pad);
    const y = Math.max(0, minY - pad);
    return {
      data: out,
      box: {
        x,
        y,
        w: Math.min(w - 1, maxX + pad) - x + 1,
        h: Math.min(h - 1, maxY + pad) - y + 1,
      },
    };
  }

  function convert(raw, style, palette) {
    if (style === 'sharp') return sharpSample(raw, palette);
    return smoothSample(raw, style, palette);
  }

  /**
   * Dominant-colour sampling. Each output pixel takes the commonest palette
   * colour in its 4x4 block instead of the block's average, which keeps edges
   * and colours crisp at the cost of some source nuance.
   */
  function sharpSample(raw, paletteMode) {
    const cut = cutout(raw);
    const source = rawCanvas({ data: cut.data, w: raw.w, h: raw.h });
    const SIZE = 64;
    const c = document.createElement('canvas');
    c.width = c.height = SIZE;
    const ctx = c.getContext('2d', { willReadFrequently: true });
    ctx.clearRect(0, 0, SIZE, SIZE);
    ctx.imageSmoothingEnabled = true;
    ctx.imageSmoothingQuality = 'high';
    const box = cut.box;
    const scale = Math.min((SIZE - 4) / Math.max(1, box.w), (SIZE - 4) / Math.max(1, box.h));
    const dw = Math.max(1, Math.round(box.w * scale));
    const dh = Math.max(1, Math.round(box.h * scale));
    ctx.drawImage(source, box.x, box.y, box.w, box.h,
      Math.round((SIZE - dw) / 2), Math.round((SIZE - dh) / 2), dw, dh);
    const data = ctx.getImageData(0, 0, SIZE, SIZE).data;

    let palette = null;
    if (paletteMode !== 'full') {
      const fixed = PALETTES[paletteMode] && PALETTES[paletteMode].colors;
      palette = fixed || medianCut(data, 16);
    }

    const counts = Array.from({ length: PX * PX }, () => new Map());
    const opacity = new Uint16Array(PX * PX);
    const nearest = new Map();
    for (let y = 0; y < SIZE; y++) {
      for (let x = 0; x < SIZE; x++) {
        const i = (y * SIZE + x) * 4;
        if (data[i + 3] < 24) continue;
        let r = data[i];
        let g = data[i + 1];
        let b = data[i + 2];
        if (palette) {
          const key = (r << 16) | (g << 8) | b;
          let hit = nearest.get(key);
          if (!hit) {
            hit = nearestColor(palette, r, g, b);
            nearest.set(key, hit);
          }
          r = hit[0]; g = hit[1]; b = hit[2];
        }
        const block = (y >> 2) * PX + (x >> 2);
        const colorKey = (r << 16) | (g << 8) | b;
        const map = counts[block];
        map.set(colorKey, (map.get(colorKey) || 0) + 1);
        opacity[block]++;
      }
    }

    const out = new Uint8ClampedArray(CHANNELS);
    for (let block = 0; block < PX * PX; block++) {
      if (opacity[block] < 3) continue;
      let best = 0;
      let bestCount = -1;
      for (const [key, n] of counts[block]) {
        if (n > bestCount) { bestCount = n; best = key; }
      }
      const i = block * 4;
      out[i] = (best >> 16) & 255;
      out[i + 1] = (best >> 8) & 255;
      out[i + 2] = best & 255;
      out[i + 3] = 255;
    }
    return out;
  }

  function smoothSample(raw, style, paletteMode) {
    const source = rawCanvas(raw);
    const c = document.createElement('canvas');
    c.width = c.height = PX;
    const ctx = c.getContext('2d', { willReadFrequently: true });
    ctx.imageSmoothingEnabled = style !== 'pixel';
    ctx.imageSmoothingQuality = 'high';
    ctx.clearRect(0, 0, PX, PX);
    const side = Math.max(1, Math.min(raw.w, raw.h));
    ctx.drawImage(source, (raw.w - side) / 2, (raw.h - side) / 2, side, side, 0, 0, PX, PX);
    const data = ctx.getImageData(0, 0, PX, PX).data;
    for (let i = 3; i < data.length; i += 4) data[i] = data[i] < 56 ? 0 : 255;
    return quantize(data, paletteMode);
  }

  function nearestColor(palette, r, g, b) {
    let best = palette[0];
    let bestD = Infinity;
    for (const p of palette) {
      const dr = r - p[0];
      const dg = g - p[1];
      const db = b - p[2];
      const d = dr * dr + dg * dg + db * db;
      if (d < bestD) { bestD = d; best = p; }
    }
    return best;
  }

  function quantize(data, mode) {
    const spec = PALETTES[mode] || PALETTES.auto;
    if (mode === 'full') return new Uint8ClampedArray(data);
    const palette = spec.colors || medianCut(data, 16);
    if (!palette.length) return new Uint8ClampedArray(data);
    const out = new Uint8ClampedArray(data);
    const cache = new Map();
    for (let i = 0; i < data.length; i += 4) {
      if (!data[i + 3]) { out[i + 3] = 0; continue; }
      const key = (data[i] << 16) | (data[i + 1] << 8) | data[i + 2];
      let pick = cache.get(key);
      if (!pick) {
        let best = palette[0];
        let bestD = Infinity;
        for (const p of palette) {
          const dr = data[i] - p[0];
          const dg = data[i + 1] - p[1];
          const db = data[i + 2] - p[2];
          const d = dr * dr + dg * dg + db * db;
          if (d < bestD) { bestD = d; best = p; }
        }
        pick = best;
        cache.set(key, pick);
      }
      out[i] = pick[0]; out[i + 1] = pick[1]; out[i + 2] = pick[2];
    }
    return out;
  }

  function medianCut(data, max) {
    const points = [];
    for (let i = 0; i < data.length; i += 4) {
      if (data[i + 3]) points.push([data[i], data[i + 1], data[i + 2]]);
    }
    if (!points.length) return [[0, 0, 0]];
    let boxes = [points];
    while (boxes.length < max) {
      let pick = -1;
      let channel = 0;
      let score = -1;
      for (let b = 0; b < boxes.length; b++) {
        const box = boxes[b];
        if (box.length < 2) continue;
        const lo = [255, 255, 255];
        const hi = [0, 0, 0];
        for (const p of box) {
          for (let c = 0; c < 3; c++) {
            if (p[c] < lo[c]) lo[c] = p[c];
            if (p[c] > hi[c]) hi[c] = p[c];
          }
        }
        let ch = 0;
        for (let c = 1; c < 3; c++) if (hi[c] - lo[c] > hi[ch] - lo[ch]) ch = c;
        const s = (hi[ch] - lo[ch]) * Math.sqrt(box.length);
        if (s > score) { score = s; pick = b; channel = ch; }
      }
      if (pick < 0) break;
      const box = boxes[pick].slice().sort((a, b) => a[channel] - b[channel]);
      const mid = box.length >> 1;
      boxes.splice(pick, 1, box.slice(0, mid), box.slice(mid));
    }
    return boxes.filter((b) => b.length).map((box) => {
      let r = 0, g = 0, b = 0;
      for (const p of box) { r += p[0]; g += p[1]; b += p[2]; }
      const n = box.length || 1;
      return [Math.round(r / n), Math.round(g / n), Math.round(b / n)];
    });
  }

  async function loadExisting(cell) {
    const owner = studio;
    try {
      const bitmap = await toBitmap(cell.track.iconUrl);
      if (cell.touched || studio !== owner) return; // the user already started drawing
      const c = document.createElement('canvas');
      c.width = c.height = PX;
      const ctx = c.getContext('2d', { willReadFrequently: true });
      ctx.clearRect(0, 0, PX, PX);
      ctx.drawImage(bitmap, 0, 0, PX, PX);
      if (bitmap.close) bitmap.close();
      cell.pixels = new Uint8ClampedArray(ctx.getImageData(0, 0, PX, PX).data);
      cell.source = new Uint8ClampedArray(cell.pixels);
      // A saved icon is already 16x16; keep that as its "source" so switching
      // style or palette still has something to work from.
      cell.raw = { data: new Uint8ClampedArray(cell.pixels), w: PX, h: PX };
      cell.loaded = true;
      draw(cell);
      setStatus(cell, 'saved');
      if (studio.active === cell) refreshSwatches(cell);
    } catch (err) {
      setStatus(cell, 'empty');
    }
  }

  /* ------------------------------------------------------------------ */
  /* saving                                                             */
  /* ------------------------------------------------------------------ */

  function markDirty(cell) {
    cell.dirty = true;
    cell.editStamp++;
    queueSave(cell, 250);
  }

  function queueSave(cell, delay) {
    if (!cell.dirty) return;
    clearTimeout(cell.saveTimer);
    cell.saveTimer = setTimeout(() => {
      cell.saveChain = cell.saveChain.then(() => saveCell(cell)).catch(() => {});
    }, delay || 0);
  }

  function pngBlob(cell) {
    return new Promise((resolve) => {
      const c = document.createElement('canvas');
      c.width = c.height = PX;
      c.getContext('2d').putImageData(new ImageData(new Uint8ClampedArray(cell.pixels), PX, PX), 0, 0);
      c.toBlob((blob) => resolve(blob), 'image/png');
    });
  }

  async function saveCell(cell) {
    if (!cell.dirty) return;
    const stamp = cell.editStamp;
    const blob = await pngBlob(cell);
    if (!blob) return;
    setStatus(cell, 'saving');
    const cloud = !!cell.cloudCardId;
    const url = cloud
      ? `/api/yoto/card/${encodeURIComponent(cell.cloudCardId)}/icon`
        + `?chapter=${encodeURIComponent(cell.cloudChapterKey)}`
      : `/api/job/${encodeURIComponent(cell.jobId)}/icon`
        + `?card=${encodeURIComponent(cell.card.index)}&track=${encodeURIComponent(cell.track.number)}`;
    try {
      const res = await fetch(url, {
        method: 'POST',
        headers: { 'Content-Type': 'image/png' },
        body: blob,
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.error || (res.status === 403
          ? 'Reconnect Yoto to edit this card.'
          : 'Could not save the icon.'));
      }
      if (cloud) {
        const fresh = (data.chapters || []).find((c) => c.key === cell.cloudChapterKey);
        if (fresh) cell.track.iconUrl = fresh.iconUrl;
      } else {
        // Keep the track fresh so reopening does not need a full job refresh.
        const freshCard = (data.cards || []).find((c) => c.index === cell.card.index);
        const freshTrack = freshCard && (freshCard.tracks || []).find((t) => t.number === cell.track.number);
        if (freshTrack) {
          cell.track.iconUrl = freshTrack.iconUrl;
          cell.track.icon = freshTrack.icon;
          cell.track.iconStamp = freshTrack.iconStamp;
        }
      }
      if (cell.editStamp === stamp) cell.dirty = false;
      setStatus(cell, cell.dirty ? 'saving' : 'saved');
    } catch (err) {
      setStatus(cell, 'error', err.message);
      YM.toast(err.message, 'err', 4200);
    }
    if (cell.dirty) queueSave(cell, 250);
  }

  function setStatus(cell, kind, message) {
    cell.status = kind;
    const dot = $('.px-state', cell.el);
    if (!dot) return;
    dot.className = 'px-state ' + kind;
    dot.title = message || {
      empty: 'No icon yet',
      reading: 'Reading image…',
      saving: 'Saving…',
      saved: 'Saved',
      error: 'Not saved',
    }[kind] || '';
  }

  async function flush(cells) {
    for (const cell of cells) {
      clearTimeout(cell.saveTimer);
      if (cell.dirty) {
        cell.saveChain = cell.saveChain.then(() => saveCell(cell)).catch(() => {});
      }
    }
    await Promise.all(cells.map((c) => c.saveChain));
  }

  /* ------------------------------------------------------------------ */
  /* wiring                                                             */
  /* ------------------------------------------------------------------ */

  function wireCell(cell) {
    const board = $('.px-board', cell.el);
    const canvas = cell.canvas;

    board.addEventListener('pointerdown', (e) => {
      if (e.target.closest('button')) return;
      e.preventDefault();
      selectCell(cell);
      try { canvas.setPointerCapture(e.pointerId); } catch (err) { /* ignore */ }
      const p = pos(e, canvas);
      if (studio.tool === 'fill' || studio.tool === 'pick') {
        applyAt(cell, p.x, p.y);
        draw(cell);
        return;
      }
      beginStroke(cell);
      cell.last = p;
      applyAt(cell, p.x, p.y);
      draw(cell);
    });

    canvas.addEventListener('pointermove', (e) => {
      if (!cell.drawing || !cell.last) return;
      const p = pos(e, canvas);
      if (p.x === cell.last.x && p.y === cell.last.y) return;
      line(cell, cell.last.x, cell.last.y, p.x, p.y);
      cell.last = p;
      draw(cell);
    });

    const stop = () => {
      endStroke(cell);
      refreshSwatches(cell);
    };
    canvas.addEventListener('pointerup', stop);
    canvas.addEventListener('pointercancel', stop);

    // Drop an image right on the box.
    board.addEventListener('dragover', (e) => {
      e.preventDefault();
      board.classList.add('drop');
    });
    board.addEventListener('dragleave', () => board.classList.remove('drop'));
    board.addEventListener('drop', (e) => {
      e.preventDefault();
      board.classList.remove('drop');
      selectCell(cell);
      const file = [...(e.dataTransfer.files || [])].find((f) => f.type.startsWith('image/'));
      if (file) applyImage(cell, file);
    });

    cell.el.addEventListener('click', (e) => {
      const b = e.target.closest('button[data-act]');
      if (!b) return;
      e.preventDefault();
      e.stopPropagation();
      selectCell(cell);
      const act = b.dataset.act;
      if (act === 'upload') pickImage(cell);
      else if (act === 'cover') useCover(cell);
      else if (act === 'clear') {
        commit(cell, () => { cell.pixels = new Uint8ClampedArray(CHANNELS); });
      }
    });
  }

  function bindToolbar() {
    const s = studio;
    s.root.addEventListener('click', (e) => {
      const modeBtn = e.target.closest('[data-pxmode]');
      if (modeBtn) { setMode(modeBtn.dataset.pxmode); return; }
      if (e.target.id === 'pxDone') {
        if (s.cloud) {
          const btn = e.target;
          btn.disabled = true;
          btn.textContent = 'Saving…';
          flush([...s.cells.values()]).then(() => s.modal.close());
        } else {
          s.modal.close();
        }
        return;
      }
      if (e.target.id === 'pxPush') { pushToYoto(e.target); return; }
      if (s.mode === 'review') return;
      const tool = e.target.closest('[data-tool]');
      if (tool) { selectTool(tool.dataset.tool); return; }
      const act = e.target.closest('[data-act]');
      if (act) {
        const name = act.dataset.act;
        if (name === 'undo') undo(s.active);
        else if (name === 'redo') redo(s.active);
        else if (name === 'clear' && s.active) {
          commit(s.active, () => { s.active.pixels = new Uint8ClampedArray(CHANNELS); });
        } else if (name === 'all') copyToAll();
        return;
      }
      const tab = e.target.closest('.px-tab');
      if (tab) selectCard(Number(tab.dataset.card));
      const swatch = e.target.closest('.px-swatch');
      if (swatch) setColor(swatch.dataset.color);
    });

    const color = $('#pxColor', s.root);
    if (color) color.addEventListener('input', () => setColor(color.value));

    const palette = $('#pxPalette', s.root);
    if (palette) {
      palette.addEventListener('change', () => {
        s.palette = palette.value;
        for (const cell of s.cells.values()) {
          const src = cell.source || cell.pixels;
          const next = quantize(src, s.palette);
          if (same(next, cell.pixels)) continue;
          commit(cell, () => { cell.pixels = next; });
          cell.source = new Uint8ClampedArray(cell.pixels);
        }
        if (s.active) refreshSwatches(s.active);
      });
    }

    const style = $('#pxStyle', s.root);
    if (style) {
      style.addEventListener('change', () => {
        s.style = style.value;
        for (const cell of s.cells.values()) {
          if (!cell.raw) continue;
          const next = convert(cell.raw, s.style, s.palette);
          if (same(next, cell.pixels)) continue;
          commit(cell, () => { cell.pixels = next; });
          cell.source = new Uint8ClampedArray(cell.pixels);
        }
        if (s.active) refreshSwatches(s.active);
      });
    }
  }

  function bindModal() {
    const root = studio.root;
    // A file dropped anywhere else must not navigate the window away.
    root.addEventListener('dragover', (e) => e.preventDefault());
    root.addEventListener('drop', (e) => e.preventDefault());
  }

  function pickImage(cell) {
    const input = document.createElement('input');
    input.type = 'file';
    input.accept = 'image/*';
    input.onchange = () => {
      const file = input.files && input.files[0];
      if (file) applyImage(cell, file);
    };
    input.click();
  }

  function useCover(cell) {
    if (!studio.job.coverUrl) {
      YM.toast('This job has no cover art to copy.', '', 3000);
      return;
    }
    applyImage(cell, studio.job.coverUrl);
  }

  function copyToAll() {
    const s = studio;
    const source = s.active;
    if (!source) return;
    const entry = s.sections.get(s.cardIndex);
    if (!entry) return;
    const targets = entry.cells.filter((c) => c !== source);
    if (!targets.length) return;
    for (const cell of targets) {
      commit(cell, () => { cell.pixels = new Uint8ClampedArray(source.pixels); });
    }
    YM.toast(`Copied to ${targets.length} chapter${targets.length === 1 ? '' : 's'}`, 'good', 2200);
  }

  function onPaste(e) {
    const s = studio;
    if (!s || s.closed || s.mode === 'review' || !s.active) return;
    const items = (e.clipboardData && e.clipboardData.items) || [];
    for (const item of items) {
      if (item.type && item.type.startsWith('image/')) {
        const file = item.getAsFile();
        if (file) {
          e.preventDefault();
          applyImage(s.active, file);
          return;
        }
      }
    }
  }

  function onKey(e) {
    const s = studio;
    if (!s || s.closed || s.mode === 'review' || !s.root || !s.root.isConnected) return;
    const tag = (document.activeElement && document.activeElement.tagName) || '';
    if (/^(INPUT|SELECT|TEXTAREA)$/.test(tag)) return;
    const mod = e.ctrlKey || e.metaKey;
    const key = (e.key || '').toLowerCase();
    if (mod && key === 'z') {
      e.preventDefault();
      if (e.shiftKey) redo(s.active); else undo(s.active);
    } else if (mod && key === 'y') {
      e.preventDefault();
      redo(s.active);
    } else if (!mod && key === 'p') selectTool('pencil');
    else if (!mod && key === 'e') selectTool('eraser');
    else if (!mod && key === 'f') selectTool('fill');
    else if (!mod && key === 'i') selectTool('pick');
  }

  /* ------------------------------------------------------------------ */
  /* apply to Yoto                                                      */
  /* ------------------------------------------------------------------ */

  async function pushToYoto(btn) {
    const s = studio;
    if (!s) return;
    btn.disabled = true;
    btn.textContent = 'Saving icons…';
    try {
      await flush([...s.cells.values()]);
      btn.textContent = 'Updating Yoto…';
      const res = await fetch(`/api/job/${encodeURIComponent(s.job.id)}/publish`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: '{}',
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.error || 'Could not start the update.');

      const started = Date.now();
      let done = false;
      while (Date.now() - started < 5 * 60 * 1000) {
        await new Promise((r) => setTimeout(r, 900));
        const jr = await fetch(`/api/job/${encodeURIComponent(s.job.id)}`);
        const job = await jr.json();
        if (job.status === 'published') {
          s.job.status = 'published';
          YM.toast('Icons updated on Yoto', 'good', 3600);
          btn.textContent = 'Updated';
          done = true;
          break;
        }
        if (job.status === 'error') throw new Error(job.error || 'Yoto rejected the update.');
        if (job.status === 'paused') throw new Error('The update was paused.');
      }
      if (!done) throw new Error('Yoto is taking longer than expected — check the queue.');
    } catch (err) {
      YM.toast(err.message, 'err', 6000);
      btn.disabled = false;
      btn.textContent = 'Update on Yoto';
    }
  }

  /* ------------------------------------------------------------------ */
  /* colour helpers                                                     */
  /* ------------------------------------------------------------------ */

  function hexToRgba(hex) {
    const [r, g, b] = hexToRgb(hex);
    return [r, g, b, 255];
  }

  function hexToRgb(hex) {
    let h = String(hex || '').replace('#', '');
    if (h.length === 3) h = h.split('').map((c) => c + c).join('');
    const n = parseInt(h, 16);
    return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
  }

  function rgbToHex(r, g, b) {
    return '#' + [r, g, b].map((v) => v.toString(16).padStart(2, '0')).join('');
  }

  YM.Icons = { open };
})(window.YM);
