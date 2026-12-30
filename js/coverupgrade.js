/* AI Cover Upgrader: hand-picked source images or a Sheet Studio .mym -> portrait covers.
 * Frontend only talks to /api/coverupgrade; it never edits Yoto cards or Cover Lab. */
(function (YM) {
  'use strict';
  const CU = (YM.CoverUpgrade = {});
  const api = (path, opts) => YM.Shell.api(path, opts);
  const esc = (x) => YM.esc(x == null ? '' : String(x));
  const root = () => document.getElementById('viewCoverupgrade');
  const S = {
    inited: false, overview: null, settings: null, sources: [], template: null,
    batch: null, picks: {}, busy: '', error: '', notice: '', loading: false,
    poll: null, showSettings: false, showBatches: false,
  };
  const MAX_SOURCES = 60;

  function fmt(n) { return Number(n || 0).toLocaleString(); }
  function cleanName(s) {
    return String(s || '').replace(/\.[^.]+$/, '').replace(/[_]+/g, ' ').replace(/\s+/g, ' ').trim();
  }
  function activeProvider() {
    const s = S.settings || (S.overview && S.overview.settings) || {};
    const p = s.provider || 'auto';
    if (p === 'auto') return s.geminiConfigured ? 'gemini' : 'local';
    return p;
  }
  function activeTypography() {
    const s = S.settings || (S.overview && S.overview.settings) || {};
    const t = s.typography || 'auto';
    if (t === 'auto') return 'friend';
    return t;
  }
  function modelLabel(model) {
    return model === 'gemini-3-pro-image' ? 'Gemini 3 Pro Image (Nano Banana Pro)' : 'Gemini 3.1 Flash Image (Nano Banana 3)';
  }
  function engineSummary() {
    const p = activeProvider();
    if (p === 'gemini') return 'Gemini · ' + modelLabel((S.settings || {}).geminiModel || 'gemini-3.1-flash-image');
    return 'Local Qwen-Image-Edit · free, slower';
  }
  function typographySummary() {
    return activeTypography() === 'friend' ? 'model draws title & author (friend prompt)' : 'textless art + precise typesetting';
  }
  function stopPoll() { if (S.poll) { clearTimeout(S.poll); S.poll = null; } }

  /* ---------------------------------------------------------------- init */
  function init() {
    if (S.inited) return;
    S.inited = true;
    const box = root();
    if (!box) return;
    let inp = document.getElementById('cuFile');
    if (!inp) {
      inp = document.createElement('input');
      inp.type = 'file'; inp.id = 'cuFile'; inp.hidden = true; inp.multiple = true;
      inp.accept = '.mym,.json,.pdf,application/json,application/pdf,image/*';
      document.body.appendChild(inp);
    }
    inp.addEventListener('change', async () => { const fs = Array.from(inp.files || []); inp.value = ''; await ingestFiles(fs); });

    box.addEventListener('click', onClick);
    box.addEventListener('input', (e) => {
      const el = e.target.closest('[data-cu-field]');
      if (!el) return;
      const i = Number(el.dataset.i);
      if (S.sources[i]) S.sources[i][el.dataset.cuField] = el.value;
    });
    box.addEventListener('change', (e) => {
      if (e.target.id === 'cuEngineToggle' || e.target.closest('#cuEngine')) { /* details handles open */ }
    });
    box.addEventListener('toggle', (e) => {
      if (e.target && e.target.id === 'cuEngine') S.showSettings = e.target.open;
    }, true);

    // Drag & drop anywhere in the view.
    ['dragenter', 'dragover'].forEach((ev) => box.addEventListener(ev, (e) => {
      if (e.dataTransfer && Array.from(e.dataTransfer.types || []).includes('Files')) {
        e.preventDefault();
        e.dataTransfer.dropEffect = 'copy';
        const d = box.querySelector('.cu-drop');
        if (d) d.classList.add('drag');
      }
    }));
    box.addEventListener('dragleave', (e) => {
      if (e.target === box || !box.contains(e.relatedTarget)) { const d = box.querySelector('.cu-drop'); if (d) d.classList.remove('drag'); }
    });
    box.addEventListener('drop', async (e) => {
      if (!e.dataTransfer || !Array.from(e.dataTransfer.types || []).includes('Files')) return;
      e.preventDefault();
      const d = box.querySelector('.cu-drop'); if (d) d.classList.remove('drag');
      await ingestFiles(Array.from(e.dataTransfer.files || []));
    });

    bindTopbar();
  }

  let _topbarBound = false;
  function bindTopbar() {
    if (_topbarBound) return;
    const up = document.getElementById('btnUpgradeCovers');
    if (!up) return;
    _topbarBound = true;
    up.addEventListener('click', async () => {
      if (!YM.App || !YM.App.documentPayload) { YM.toast('Open the local app to upgrade covers.', '', 2600); return; }
      const payload = YM.App.documentPayload();
      up.disabled = true;
      try {
        S.error = ''; S.notice = ''; S.sources = []; S.template = null; S.batch = null;
        await ingestDocument(payload, 'Current sheet');
        if (S.sources.length) YM.Shell.go('coverupgrade');
        else YM.toast('This sheet has no images to upgrade yet. Drop some images on cards first.', 'err');
      } catch (err) {
        YM.toast(err.message || String(err), 'err');
      } finally { up.disabled = false; }
    });
  }

  /* ------------------------------------------------------------ loading */
  async function show(param) {
    init();
    const box = root(); if (!box) return;
    stopPoll();
    S.error = ''; S.notice = '';
    box.scrollTop = 0;
    if (param) {
      S.batch = null; S.loading = true; render();
      try {
        const res = await api('/api/coverupgrade/batches/' + encodeURIComponent(param));
        S.batch = res.batch;
        S.picks = {};
        for (const it of S.batch.items || []) if (it.results && it.results[0]) S.picks[it.index] = it.results[0].id;
        if (S.batch.status === 'running') startPoll();
      } catch (err) { S.error = err.message || String(err); S.batch = null; await loadOverview(); }
      S.loading = false; render(); return;
    }
    S.batch = null;
    await loadOverview();
    render();
  }

  async function loadOverview() {
    S.loading = true;
    try {
      const res = await api('/api/coverupgrade');
      S.overview = res;
      S.settings = Object.assign({}, res.settings);
    } catch (err) {
      S.error = err.message || String(err);
    } finally { S.loading = false; }
  }

  function startPoll() {
    stopPoll();
    const bid = S.batch && S.batch.id;
    if (!bid) return;
    const tick = async () => {
      S.poll = null;
      if (!S.batch || S.batch.id !== bid) return;
      if (document.body.dataset.view !== 'coverupgrade') return;
      try {
        const res = await api('/api/coverupgrade/batches/' + encodeURIComponent(bid));
        const prev = S.batch;
        S.batch = res.batch;
        for (const it of S.batch.items || []) {
          if (it.results && it.results.length && !S.picks[it.index]) S.picks[it.index] = it.results[0].id;
        }
        if (document.body.dataset.view === 'coverupgrade' && document.activeElement && document.activeElement.tagName !== 'INPUT') render();
        else if (prev && prev.status !== S.batch.status) render();
        if (S.batch.status === 'running') S.poll = setTimeout(tick, 1700);
      } catch (err) {
        S.poll = setTimeout(tick, 3200);
      }
    };
    S.poll = setTimeout(tick, 1200);
  }

  /* ------------------------------------------------------------ ingestion */
  const GENERIC_IMAGE_NAMES = new Set(['image', 'images', 'img', 'download', 'downloads', 'photo', 'photos', 'picture', 'pictures', 'pic', 'untitled', 'cover', 'file', 'screenshot', 'screen shot', 'tmp', 'temp']);
  function usableLayerName(name) {
    const n = cleanName(name || '');
    if (!n) return '';
    const low = n.toLowerCase();
    if (GENERIC_IMAGE_NAMES.has(low) || /^\d+$/.test(low) || /^img[_\-\s]?\d+$/i.test(low) || /^dsc[_\-\s]?\d+$/i.test(low)) return '';
    return n;
  }
  function titleOfCard(card) {
    const imgs = (card.layers || []).filter((l) => l.type === 'image' && l.visible !== false);
    for (let i = imgs.length - 1; i >= 0; i--) {
      const l = imgs[i];
      if (l.title && String(l.title).trim()) return String(l.title).trim();
      if (l.name && String(l.name).trim() && String(l.name).trim() !== 'Image') {
        const usable = usableLayerName(l.name);
        if (usable) return usable;
      }
    }
    const txt = (card.layers || []).find((l) => l.type === 'text' && l.visible !== false && l.text);
    return txt ? String(txt.text).trim() : '';
  }
  function authorOfCard(card) {
    const imgs = (card.layers || []).filter((l) => l.type === 'image' && l.visible !== false);
    for (let i = imgs.length - 1; i >= 0; i--) if (imgs[i].author && String(imgs[i].author).trim()) return String(imgs[i].author).trim();
    return '';
  }
  function templateOfSheet(sheet) {
    const p = sheet.page || {}, c = sheet.card || {};
    return {
      page: { preset: p.preset || 'letter', width: Number(p.width) || 215.9, height: Number(p.height) || 279.4, margin: p.margin == null ? 8 : Number(p.margin), gap: p.gap == null ? 3 : Number(p.gap) },
      card: { preset: c.preset || 'yoto', width: Number(c.width) || 53.98, height: Number(c.height) || 85.6, radius: c.radius == null ? 3.18 : Number(c.radius) },
    };
  }
  async function renderCardSource(sheet, card) {
    const c = JSON.parse(JSON.stringify(card));
    c.layers = (c.layers || []).filter((l) => l && l.visible !== false && (l.opacity == null || l.opacity > 0));
    for (const l of c.layers) if (l.type === 'image') await YM.ensureImage(l.src);
    const w = Number(sheet.card && sheet.card.width) || 53.98;
    const h = Number(sheet.card && sheet.card.height) || 85.6;
    const temp = {
      page: { width: w, height: h, margin: 0, gap: 0 },
      card: { width: w, height: h, radius: 0 },
      layout: { auto: false, cols: 1, rows: 1 },
      cards: [c],
      _layout: { cols: 1, rows: 1, originX: 0, originY: 0, usedW: w, usedH: h },
    };
    const cv = document.createElement('canvas'); cv.width = 720; cv.height = 1141;
    const ctx = cv.getContext('2d');
    ctx.imageSmoothingQuality = 'high'; ctx.fillStyle = '#ffffff'; ctx.fillRect(0, 0, 720, 1141);
    const sx = 720 / w, sy = 1141 / h;
    ctx.save(); ctx.scale(sx, sy);
    YM.Render.drawPage(ctx, temp, { forExport: true, showGuides: false, showNumbers: false, ppmm: sx });
    ctx.restore();
    return cv.toDataURL('image/jpeg', 0.94);
  }
  async function shrinkImageData(data, maxSide) {
    const im = await YM.ensureImage(data);
    const w = im.naturalWidth || im.width, h = im.naturalHeight || im.height;
    if (Math.max(w, h) <= 1800) return data;
    const sc = (maxSide || 1600) / Math.max(w, h);
    const cv = document.createElement('canvas'); cv.width = Math.round(w * sc); cv.height = Math.round(h * sc);
    const ctx = cv.getContext('2d'); ctx.imageSmoothingQuality = 'high'; ctx.drawImage(im, 0, 0, cv.width, cv.height);
    return cv.toDataURL('image/jpeg', 0.93);
  }
  /** A card holding just one untouched, full-frame image is a staging card, not a
   *  designed composition: send the original full artwork to the model instead of
   *  the cropped card render. Any crop/zoom, text, shape, second image or filter
   *  falls back to rendering the composition exactly as the editor shows it. */
  function simpleCardImage(sheet, card) {
    const layers = (card.layers || []).filter((l) => l && l.visible !== false && (l.opacity == null || l.opacity > 0));
    const imgs = layers.filter((l) => l.type === 'image');
    if (imgs.length !== 1 || layers.length !== 1) return null;
    const l = imgs[0];
    const cw = Number(sheet.card && sheet.card.width) || 53.98;
    const ch = Number(sheet.card && sheet.card.height) || 85.6;
    if (Math.abs(l.x || 0) > 0.02 || Math.abs(l.y || 0) > 0.02 || Math.abs((l.w || 0) - cw) > 0.08 || Math.abs((l.h || 0) - ch) > 0.08) return null;
    if (Math.abs(l.rot || 0) > 0.01 || l.flipH || l.flipV || (l.opacity != null && l.opacity < 0.999)) return null;
    const f = l.filters || {};
    const isDef = (v, d) => v == null || Math.abs(Number(v) - d) < 0.01;
    if (!isDef(f.brightness, 100) || !isDef(f.contrast, 100) || !isDef(f.saturate, 100) || !isDef(f.hue, 0) || !isDef(f.blur, 0) || !isDef(f.grayscale, 0) || !isDef(f.sepia, 0)) return null;
    const iw = l.imgW || 0, ih = l.imgH || 0;
    if (!iw || !ih) return null;
    const imgAspect = iw / ih, frameAspect = cw / ch;
    const fitZ = imgAspect >= frameAspect ? frameAspect / imgAspect : 1;
    const c = l.crop || { z: 1, cx: 0.5, cy: 0.5 };
    if (Math.abs((c.z == null ? 1 : c.z) - fitZ) > 0.025 || Math.abs((c.cx == null ? 0.5 : c.cx) - 0.5) > 0.025 || Math.abs((c.cy == null ? 0.5 : c.cy) - 0.5) > 0.025) return null;
    return l;
  }
  async function originalSourceData(layer) {
    let data = layer.src;
    if (!/^data:/.test(String(data || ''))) {
      const resp = await fetch(data);
      if (!resp.ok) throw new Error('Could not read the original artwork');
      data = await blobToDataURL(await resp.blob());
    }
    return await shrinkImageData(data, 1600);
  }
  async function ingestDocument(doc, labelBase) {
    let sheets;
    if (doc && Array.isArray(doc.sheets) && doc.sheets.length) sheets = doc.sheets;
    else if (doc && doc.page && doc.card && Array.isArray(doc.cards)) sheets = [doc];
    else if (doc && doc.project && doc.project.page && doc.project.card && Array.isArray(doc.project.cards)) sheets = [doc.project];
    else throw new Error('That file is not a Michael Yoto Maker .mym project.');
    const found = [];
    for (let si = 0; si < sheets.length; si++) {
      const sh = sheets[si];
      const cards = Array.isArray(sh.cards) ? sh.cards : [];
      for (let ci = 0; ci < cards.length; ci++) {
        const card = cards[ci];
        if (!YM.hasContent(card)) continue;
        const title = titleOfCard(card) || '';
        let data, fromOriginal = false;
        const simple = simpleCardImage(sh, card);
        if (simple) {
          try { data = await originalSourceData(simple); fromOriginal = true; } catch (err) { /* fall back to rendered card */ }
        }
        if (!data) {
          try { data = await renderCardSource(sh, card); } catch (err) { console.warn('card render failed', si, ci, err); continue; }
        }
        found.push({
          title, author: authorOfCard(card), note: '', data,
          sourceLabel: (labelBase || doc.name || 'Project') + ' · ' + (sheets.length > 1 ? 'sheet ' + (si + 1) + ' · ' : '') + 'card ' + (ci + 1) + (fromOriginal ? ' · full image' : ' · card render'),
        });
        if (found.length >= MAX_SOURCES) break;
      }
      if (found.length >= MAX_SOURCES) break;
    }
    if (found.length) { S.template = templateOfSheet(sheets[0]); S.template.__name = doc.name || labelBase || ''; }
    S.sources = S.sources.concat(found);
    if (S.sources.length > MAX_SOURCES) { S.sources = S.sources.slice(0, MAX_SOURCES); YM.toast('Only the first ' + MAX_SOURCES + ' images were kept — split into smaller batches.', '', 3600); }
    return found.length;
  }
  async function imageFileToSource(file) {
    let data = await YM.readFileAsDataURL(file);
    // Direct image drops follow the same card geometry as Sheet Studio's default
    // drop: cover-fit into the portrait card. This keeps the model's starting
    // composition consistent with the .mym route and avoids ambient-guide text
    // drift on square covers. The Sheet Studio crop controls let the user refine it.
    const im = await YM.ensureImage(data);
    const w = im.naturalWidth || im.width, h = im.naturalHeight || im.height;
    const cv = document.createElement('canvas'); cv.width = 720; cv.height = 1141;
    const ctx = cv.getContext('2d'); ctx.imageSmoothingQuality = 'high';
    const sc = Math.max(720 / w, 1141 / h);
    const dw = w * sc, dh = h * sc;
    ctx.drawImage(im, (720 - dw) / 2, (1141 - dh) / 2, dw, dh);
    data = cv.toDataURL('image/jpeg', 0.94);
    return { title: cleanName(file.name || ''), author: '', note: '', data, sourceLabel: file.name || 'Image' };
  }
  async function ingestFiles(files) {
    if (!files || !files.length) return;
    S.error = ''; S.notice = '';
    const before = S.sources.length;
    S.busy = 'Reading ' + files.length + ' dropped item' + (files.length === 1 ? '' : 's') + '…';
    render();
    const problems = [];
    try {
      for (const f of files) {
        const name = String(f.name || '').toLowerCase();
        try {
          if (name.endsWith('.mym') || f.type === 'application/json' || name.endsWith('.json')) {
            const text = await f.text();
            let doc;
            try { doc = JSON.parse(text); } catch (e) { throw new Error('not valid JSON'); }
            const n = await ingestDocument(doc, cleanName(f.name) || 'Saved sheet');
            if (!n) problems.push(f.name + ' has no images on its cards');
          } else if (name.endsWith('.pdf') || f.type === 'application/pdf') {
            const data = await YM.readFileAsDataURL(f);
            const res = await api('/api/coverupgrade/import-pdf', { method: 'POST', body: JSON.stringify({ data, name: f.name }) });
            if (!res.items || !res.items.length) throw new Error('no card-sized images found');
            for (const it of res.items) {
              if (S.sources.length >= MAX_SOURCES) break;
              S.sources.push(it);
            }
            if (!S.template) S.template = res.template;
          } else if (/^image\//.test(f.type) || /\.(jpe?g|png|webp|gif|bmp)$/.test(name)) {
            S.sources.push(await imageFileToSource(f));
            if (S.sources.length >= MAX_SOURCES) { problems.push('stopped at ' + MAX_SOURCES + ' images'); break; }
          } else {
            problems.push(f.name + ' is not an image or .mym');
          }
        } catch (err) {
          problems.push((f.name || 'A dropped file') + ': ' + (err.message || 'could not be read'));
        }
      }
    } finally { S.busy = ''; }
    const added = S.sources.length - before;
    if (added > 0) S.notice = 'Added ' + added + ' image' + (added === 1 ? '' : 's') + ' from your drop' + (problems.length ? '. ' + problems[0] : '.');
    if (problems.length) S.error = problems.join(' · ');
    else if (!added && !problems.length) S.error = 'No images were found in that drop.';
    render();
    if (problems.length) YM.toast(problems[0], 'err', 4000);
  }
  async function pickFiles() {
    const inp = document.getElementById('cuFile');
    if (inp) { inp.value = ''; inp.click(); }
  }

  /* ------------------------------------------------------------ settings */
  async function saveEngine(silent) {
    const p = document.getElementById('cuProvider');
    if (!p) return;
    const body = { provider: p.value };
    const m = document.getElementById('cuModel'); if (m) body.geminiModel = m.value;
    const ty = document.getElementById('cuTypo'); if (ty) body.typography = ty.value;
    const c = document.getElementById('cuCands'); if (c) body.candidates = Number(c.value) || 1;
    const sz = document.getElementById('cuSize'); if (sz) body.imageSize = sz.value;
    const key = document.getElementById('cuKey');
    if (key && key.value.trim()) body.geminiApiKey = key.value.trim();
    const res = await api('/api/coverupgrade/settings', { method: 'POST', body: JSON.stringify(body) });
    S.overview.settings = res.settings; S.settings = Object.assign({}, res.settings);
    if (!silent) { S.notice = 'Engine settings saved.'; S.error = ''; render(); YM.toast('Engine settings saved', 'good'); }
    return res.settings;
  }

  /* ------------------------------------------------------------- actions */
  async function createAndRun() {
    if (!S.sources.length) { S.error = 'Drop at least one image or a .mym file first.'; render(); return; }
    S.error = ''; S.notice = '';
    try {
      // Always save what is currently in the engine panel first, so a just-pasted
      // API key works without a separate Save click.
      const settings = await saveEngine(true);
      const prov = activeProvider();
      const typo = activeTypography();
      if (prov === 'gemini' && !settings.geminiConfigured) {
        S.error = 'Gemini is selected but no API key is saved. Paste your Gemini API key under Engine & typography, then press Upgrade covers again — or choose Local Qwen.'; S.showSettings = true; render(); return;
      }
      if (typo === 'hybrid') {
        const missing = S.sources.findIndex((x) => !String(x.title || '').trim());
        if (missing >= 0) { S.error = 'Card ' + (missing + 1) + ' has no title. Add a title for precise typesetting, or set Typography to “Model lettering (friend prompt)”.'; S.showSettings = true; render(); return; }
      }
      const items = S.sources.map((x) => ({ title: x.title || '', author: x.author || '', note: x.note || '', data: x.data, sourceLabel: x.sourceLabel || '' }));
      const name = (S.template && S.template.__name) || '';
      S.busy = 'Preparing ' + items.length + ' cover' + (items.length === 1 ? '' : 's') + '…';
      render();
      const created = await api('/api/coverupgrade/batches', { method: 'POST', body: JSON.stringify({ items, template: S.template, name }) });
      const bid = created.batch.id;
      await api('/api/coverupgrade/batches/' + encodeURIComponent(bid) + '/run', { method: 'POST', body: JSON.stringify({ provider: prov, typography: typo, candidates: Number(settings.candidates) || 1 }) });
      S.busy = ''; S.sources = []; S.template = null;
      YM.Shell.go('coverupgrade', bid);
    } catch (err) {
      S.busy = ''; S.error = err.message || String(err); render(); YM.toast(S.error, 'err', 4500);
    }
  }
  async function retryFailed() {
    if (!S.batch) return;
    try {
      S.busy = 'Retrying failed covers…'; render();
      await api('/api/coverupgrade/batches/' + encodeURIComponent(S.batch.id) + '/run', { method: 'POST', body: JSON.stringify({ onlyFailed: true }) });
      S.busy = ''; await refreshOnce(); render();
    } catch (err) { S.busy = ''; S.error = err.message || String(err); render(); }
  }
  async function refreshOnce() {
    if (!S.batch) return;
    try {
      const r = await api('/api/coverupgrade/batches/' + encodeURIComponent(S.batch.id));
      S.batch = r.batch;
      for (const it of S.batch.items || []) if (it.results && it.results.length && !S.picks[it.index]) S.picks[it.index] = it.results[0].id;
      if (S.batch.status === 'running') startPoll();
    } catch (e) { /* keep last state */ }
  }
  async function exportZip() {
    if (!S.batch) return;
    try {
      S.busy = 'Zipping finished covers…'; render();
      const r = await fetch('/api/coverupgrade/batches/' + encodeURIComponent(S.batch.id) + '/export');
      if (!r.ok) { let msg = 'Export failed'; try { msg = (await r.json()).error || msg; } catch (e) { /* ignore */ } throw new Error(msg); }
      const blob = await r.blob();
      YM.download(YM.Export ? YM.Export.safeName(S.batch.name || 'AI Covers') + '.zip' : 'AI-Covers.zip', blob);
      S.busy = ''; S.notice = 'ZIP downloaded.'; render();
    } catch (err) { S.busy = ''; S.error = err.message || String(err); render(); }
  }
  async function openInStudio() {
    if (!S.batch) return;
    const items = (S.batch.items || []).filter((it) => it.results && it.results.length);
    if (!items.length) { S.error = 'No finished covers yet.'; render(); return; }
    if (typeof confirm === 'function' && YM.App && YM.App.S && YM.App.S.sheets && YM.App.S.sheets.some((sh) => YM.Sheets && YM.Sheets.documentHasDesigns && YM.Sheets.documentHasDesigns([sh]))) {
      if (!confirm('Replace the current Sheet Studio project with these ' + items.length + ' upgraded covers? Save any unsaved work first.')) return;
    }
    try {
      S.busy = 'Loading upgraded covers into Sheet Studio…'; render();
      const pics = [];
      for (const it of items) {
        const rid = S.picks[it.index] || (it.results[0] && it.results[0].id) || 'a';
        const r = it.results.find((x) => x.id === rid) || it.results[0];
        const resp = await fetch(r.url + '?t=' + Date.now());
        if (!resp.ok) throw new Error('Could not fetch an upgraded cover.');
        const blob = await resp.blob();
        pics.push({ title: it.title || ('Cover ' + it.index), author: it.author || '', data: await blobToDataURL(blob) });
      }
      const tpl = S.batch.template || { page: { preset: 'letter', width: 215.9, height: 279.4, margin: 8, gap: 3 }, card: { preset: 'yoto', width: 53.98, height: 85.6, radius: 3.18 } };
      const sheets = [];
      const per = 9;
      for (let i = 0; i < pics.length; i += per) {
        const chunk = pics.slice(i, i + per);
        const page = Object.assign({ preset: tpl.page.preset || 'letter', width: tpl.page.width, height: tpl.page.height, margin: tpl.page.margin == null ? 8 : tpl.page.margin, gap: tpl.page.gap == null ? 3 : tpl.page.gap });
        const card = Object.assign({ preset: tpl.card.preset || 'yoto', width: tpl.card.width, height: tpl.card.height, radius: tpl.card.radius == null ? 3.18 : tpl.card.radius });
        const sheet = { version: 1, name: S.batch.name || 'AI Covers', page, card, layout: { auto: true, cols: 3, rows: 3 }, cards: [] };
        for (const p of chunk) {
          const c = YM.newCard();
          const layer = YM.newImageLayer({ src: p.data, imgW: 720, imgH: 1141, project: sheet, name: p.title.slice(0, 30) || 'Cover' });
          layer.title = p.title; layer.author = p.author;
          c.layers.push(layer); sheet.cards.push(c);
        }
        sheets.push(sheet);
      }
      const doc = { app: 'michael-yoto-maker', version: 2, savedAt: new Date().toISOString(), name: S.batch.name || 'AI Covers', docId: YM.uid('doc'), activeSheet: 0, sheets };
      S.busy = ''; S.notice = '';
      YM.App.loadProjectObj(doc, { silentToast: true });
      YM.Shell.go('studio');
      YM.toast('Upgraded covers opened in Sheet Studio · use Save PDF / JPG or Backup', 'good', 4200);
    } catch (err) { S.busy = ''; S.error = err.message || String(err); render(); YM.toast(S.error, 'err', 4000); }
  }
  function blobToDataURL(blob) {
    return new Promise((resolve, reject) => {
      const r = new FileReader(); r.onload = () => resolve(r.result); r.onerror = () => reject(new Error('Could not read an upgraded cover.')); r.readAsDataURL(blob);
    });
  }

  /* ------------------------------------------- Cover Art Lab admission */
  async function importItemsToCoverLab(items, context) {
    const usable = (items || []).filter((x) => x && x.data && String(x.data).startsWith('data:image/'));
    if (!usable.length) throw new Error('There are no finished cover images to send.');
    const n = usable.length;
    const payload = {
      items: usable.map((x, i) => ({
        title: String(x.title || '').trim() || ('Upgraded cover ' + (i + 1)),
        author: String(x.author || '').trim(),
        data: x.data,
        order: -1000 - (n - 1 - i),
        cardId: 'upgraded-cover',
        pilotGroup: 'coverupgrade',
        note: 'Imported from Cover Upgrader' + (context ? ' · ' + context : '') + '. Finished 720 × 1141 master made from the owner’s chosen images.',
        label: 'Cover Upgrader original · full-bleed AI cover',
        engine: 'Qwen-Image-Edit 2511 (local) · Cover Upgrader',
        selectionNote: 'Chosen as a finished full-bleed print master in the Cover Upgrader pass.',
      })),
    };
    const res = await api('/api/coverlab/import-originals', { method: 'POST', body: JSON.stringify(payload) });
    if (!res.projects || !res.projects.length) {
      throw new Error((res.errors && res.errors[0] && res.errors[0].error) || 'Cover Art Lab did not accept the import.');
    }
    if (res.errors && res.errors.length) YM.toast(res.errors[0].error || 'One cover could not be imported.', 'err', 4500);
    const projects = res.projects;
    if (projects.length === 1) {
      YM.Shell.go('coverlab', projects[0].id);
      YM.toast('Opened in Cover Art Lab as a chosen print master.', 'good', 3600);
    } else {
      YM.Shell.go('coverlab');
      setTimeout(() => {
        try { if (YM.CoverLab && YM.CoverLab.openChosen) YM.CoverLab.openChosen(); } catch (e) { /* board is still usable */ }
      }, 120);
      YM.toast(projects.length + ' covers imported into Cover Art Lab · showing Chosen', 'good', 4200);
    }
    return projects;
  }

  async function sendStagedToCoverLab() {
    if (!S.sources.length) { S.error = 'There are no finished covers staged.'; render(); return; }
    S.error = ''; S.notice = '';
    try {
      S.busy = 'Checking your finished covers…'; render();
      const notMaster = [];
      for (let i = 0; i < S.sources.length; i++) {
        const im = await YM.ensureImage(S.sources[i].data);
        const w = im.naturalWidth || im.width, h = im.naturalHeight || im.height;
        if (w !== 720 || h !== 1141) notMaster.push(i + 1);
      }
      if (notMaster.length) throw new Error('These are source images, not finished 720 × 1141 masters. Press Upgrade covers first, then use Open in Cover Art Lab on the results — or drop the finished .mym here.');
      S.busy = 'Registering finished covers in Cover Art Lab…'; render();
      await importItemsToCoverLab(S.sources.map((x) => ({ title: x.title, author: x.author, data: x.data, sourceLabel: x.sourceLabel })), 'staged finished covers');
    } catch (err) {
      S.busy = ''; S.error = err.message || String(err); render(); YM.toast(S.error, 'err', 4800);
    }
  }

  async function openInCoverLab() {
    if (!S.batch) return;
    const items = (S.batch.items || []).filter((it) => it.results && it.results.length);
    if (!items.length) { S.error = 'No finished covers yet.'; render(); return; }
    S.error = ''; S.notice = '';
    try {
      S.busy = 'Sending chosen covers to Cover Art Lab…'; render();
      const payload = [];
      for (const it of items) {
        const rid = S.picks[it.index] || (it.results[0] && it.results[0].id) || 'a';
        const r = it.results.find((x) => x.id === rid) || it.results[0];
        const resp = await fetch(r.url + '?t=' + Date.now());
        if (!resp.ok) throw new Error('Could not fetch an upgraded cover.');
        payload.push({ title: it.title, author: it.author, data: await blobToDataURL(await resp.blob()) });
      }
      await importItemsToCoverLab(payload, 'Batch: ' + (S.batch.name || S.batch.id));
    } catch (err) {
      S.busy = ''; S.error = err.message || String(err); render(); YM.toast(S.error, 'err', 4800);
    }
  }

  /* --------------------------------------------------------------- render */
  function render() {
    const box = root(); if (!box) return;
    if (S.loading && !S.overview && !S.batch) {
      box.innerHTML = '<div class="cv cu"><div class="cv--loading"><span class="cv-spin"></span>Opening Cover Upgrader…</div></div>'; return;
    }
    const inner = S.batch ? renderBatch() : renderStage();
    const y = box.scrollTop;
    box.innerHTML = '<div class="cv cu">' + headerHTML() + '<main class="cu-main">' + inner + '</main></div>';
    box.scrollTop = y;
  }
  function headerHTML() {
    const hint = activeProvider() === 'gemini'
      ? (S.settings && S.settings.geminiConfigured ? 'Gemini ready' : 'Key needed')
      : 'Local engine ready';
    const ok = (activeProvider() === 'gemini' && S.settings && S.settings.geminiConfigured) || (activeProvider() === 'local' && S.settings && S.settings.localAvailable !== false);
    return '<header class="cv-head cu-head"><div class="cv-headcopy"><div class="cv-eyebrow">COVER UPGRADER <span class="cv-dot">·</span> FROM YOUR CHOSEN IMAGES</div>'
      + '<h1>Your images. <em>Finished covers.</em></h1>'
      + '<p>Drop the art you picked — a <b>.mym</b> saved from Sheet Studio, a card-sheet <b>.pdf</b>, or raw images. Each card is repainted as a full-bleed <b>720 × 1141</b> portrait cover with a clear title and author, like the results you liked. Nothing is uploaded to Yoto or changed in Cover Art Lab.</p></div>'
      + '<div class="cv-headactions"><div class="cu-engine-badge ' + (ok ? 'ok' : 'err') + '"><i></i>' + esc(hint) + '</div>'
      + '<div class="cv-headstats"><span><b>' + (S.batch ? (S.batch.counts ? S.batch.counts.candidates : 0) : S.sources.length) + '</b>' + (S.batch ? 'covers made' : 'images staged') + '</span></div></div></header>';
  }
  function stepsHTML(active) {
    const s = (n, label, on) => '<span class="cu-step ' + (on ? 'on' : '') + '"><b>' + n + '</b>' + label + '</span>';
    return '<div class="cu-steps">' + s(1, 'Pick images', active >= 1) + '<span>→</span>' + s(2, 'Stage them in Sheet Studio & export .mym or PDF', active >= 2) + '<span>→</span>' + s(3, 'Drop the save here → Upgrade', active >= 3) + '</div>';
  }
  function bannersHTML() {
    let h = '';
    if (S.error) h += '<div class="cu-banner cu-banner--err">' + esc(S.error) + '</div>';
    if (S.notice) h += '<div class="cu-banner cu-banner--ok">' + esc(S.notice) + '</div>';
    return h;
  }
  function engineHTML() {
    const s = S.settings || {};
    const prov = s.provider || 'auto';
    const avail = s.localAvailable !== false;
    const gpu = s.gpuFreeMb == null ? '' : ' · GPU free ' + fmt(s.gpuFreeMb) + ' MB';
    const ok = s.geminiConfigured || prov === 'local' || prov === 'auto';
    return '<details class="cu-engine" id="cuEngine"' + (S.showSettings ? ' open' : '') + '><summary>Engine &amp; typography <span class="cu-summary-meta"><i class="' + (ok ? '' : 'warn') + '"></i>' + esc(engineSummary()) + ' · ' + esc(typographySummary()) + '</span></summary>'
      + '<div class="cu-enginebody">'
      + '<label class="cu-field"><span>Image engine</span><select id="cuProvider">'
      + '<option value="auto"' + (prov === 'auto' ? ' selected' : '') + '>Auto — Gemini if a key is saved, else Local Qwen</option>'
      + '<option value="gemini"' + (prov === 'gemini' ? ' selected' : '') + '>Gemini image editing — best (needs API key)</option>'
      + '<option value="local"' + (prov === 'local' ? ' selected' : '') + '>Local Qwen-Image-Edit — free, offline, slower</option>'
      + '</select><span class="cu-help">' + (avail ? 'Local Qwen is installed on this PC.' : 'Local Qwen is not available: ' + esc(s.localNote || 'runtime missing')) + esc(gpu) + '</span></label>'
      + '<label class="cu-field"><span>Gemini model</span><select id="cuModel">'
      + Object.keys(s.geminiModels || {}).map((k) => '<option value="' + esc(k) + '"' + ((s.geminiModel || '') === k ? ' selected' : '') + '>' + esc(s.geminiModels[k]) + '</option>').join('')
      + '</select><span class="cu-help">' + (s.geminiConfigured ? 'A Gemini key is saved on this PC (never shown here).' : 'No Gemini key saved yet — add one to use Nano Banana for friend-level results.') + '</span></label>'
      + '<label class="cu-field"><span>Typography</span><select id="cuTypo">'
      + '<option value="auto"' + ((s.typography || 'auto') === 'auto' ? ' selected' : '') + '>Auto — model lettering with the friend prompt (recommended)</option>'
      + '<option value="friend"' + (s.typography === 'friend' ? ' selected' : '') + '>Model lettering — friend’s exact prompt (Gemini best)</option>'
      + '<option value="hybrid"' + (s.typography === 'hybrid' ? ' selected' : '') + '>Textless art + precise typesetting (safe for long titles)</option>'
      + '</select><span class="cu-help">Model lettering matches the friend’s examples most closely — the local Qwen model can do it too. Switch to typesetting only if a long title or series number comes out wrong.</span></label>'
      + '<div class="cu-field"><span>Output &amp; candidates</span><div style="display:flex;gap:8px"><select id="cuCands" aria-label="Candidates per image" style="flex:1">'
      + [1, 2, 3].map((n) => '<option value="' + n + '"' + (Number(s.candidates || 1) === n ? ' selected' : '') + '>' + n + ' candidate' + (n > 1 ? 's' : '') + ' per image</option>').join('') + '</select>'
      + '<select id="cuSize" aria-label="Gemini image size" style="flex:1">' + ['1K', '2K', '4K'].map((z) => '<option value="' + z + '"' + ((s.imageSize || '2K') === z ? ' selected' : '') + '>' + z + ' · Gemini</option>').join('') + '</select></div><span class="cu-help">Each accepted cover is 720 × 1141 RGB JPEG. Gemini cost at list price is roughly $0.05 (2K NB3) per image.</span></div>'
      + '<label class="cu-field"><span>Gemini API key (optional; stored locally only)</span><input id="cuKey" type="password" autocomplete="off" spellcheck="false" placeholder="' + (s.geminiConfigured ? 'A key is saved — leave blank to keep it' : 'Paste your Gemini API key to enable Nano Banana') + '"><span class="cu-help">Get one at Google AI Studio → API keys. The key is stored in your local config, never displayed back and never sent anywhere except Google’s API.</span></label>'
      + '<div class="cu-enginefoot"><button type="button" class="cv-btn cu-smallbtn" data-cu="save-engine">Save engine settings</button><span class="cu-note">Local Qwen is free; it runs on this PC’s GPU and can take a few minutes per cover. Gemini is faster and much better at lettering.</span></div>'
      + '</div></details>';
  }
  function dropzoneHTML(small) {
    return '<div class="cu-drop' + (small ? ' cu-drop--small' : '') + '" data-cu="pickfiles" role="button" tabindex="0" aria-label="Drop a .mym save or image files here, or click to choose">'
      + '<div class="cu-dropicon"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="M12 16V5m0 0-4 4m4-4 4 4"/><path d="M5 15v2.5A1.5 1.5 0 0 0 6.5 19h11a1.5 1.5 0 0 0 1.5-1.5V15"/></svg></div>'
      + (small ? '<div class="cu-dropcopy"><h2>Drop more images, a .mym or a sheet PDF</h2><p>They are added to the batch below. Click to choose files instead.</p></div>'
        : '<h2>Drop your saved sheet or images here</h2><p>Drop the <b>.mym</b> you saved from Sheet Studio, the card-sheet <b>.pdf</b> exported from it, or any number of images you found. Each card becomes one portrait cover. You can also click here to choose files.</p>'
          + '<div class="cu-drop-chips"><span class="cu-chip">SHEET STUDIO .MYM</span><span class="cu-chip">SHEET .PDF</span><span class="cu-chip">JPG</span><span class="cu-chip">PNG</span><span class="cu-chip">WEBP</span></div>'
          + '<div class="cu-or">or click to choose</div>')
      + '</div>';
  }
  function renderStage() {
    const n = S.sources.length;
    let h = stepsHTML(n ? 2 : 1) + engineHTML() + bannersHTML() + dropzoneHTML(n > 0);
    if (S.busy) h += '<div class="cu-busy" style="display:flex;gap:10px;align-items:center;margin-top:12px"><span class="cv-spin"></span><span>' + esc(S.busy) + '</span></div>';
    if (!n) {
      h += '<div class="cu-banner" style="margin-top:16px"><b>How this fits your workflow:</b> open <b>Sheet Studio</b> → drop all the images you want onto cards → press <b>Backup</b> for a <b>.mym</b> save (or <b>Save PDF / JPG</b> for a sheet PDF) → drop that file right here. A sheet PDF is split back into its cards automatically; its titles are blank, so type them in before upgrading. You can also use the <b>Upgrade covers</b> button in Sheet Studio to skip the save-file step. The <b>Cover Art Lab</b> catalogues stay separate.</div>';
      const batches = (S.overview && S.overview.batches) || [];
      if (batches.length) {
        h += '<div class="cu-minihead" style="margin-top:20px"><h2>Recent batches</h2></div><div class="cu-batches">' + batches.slice(0, 6).map((b) => batchRowHTML(b)).join('') + '</div>';
      }
      return h;
    }
    h += '<div class="cu-stagehead"><div><h2>' + n + ' image' + (n === 1 ? '' : 's') + ' ready</h2><p>Check or edit the title and author. Add an Art direction for a richer reimagining (blank stays faithful to your image). Then upgrade.</p></div><div class="cu-actions"><button type="button" class="cv-btn cu-smallbtn" data-cu="reimagine" title="Fill blank Art direction fields with a storybook reimagining prompt">Add reimagining note</button><button type="button" class="cv-btn cu-smallbtn" data-cu="clear">Clear all</button></div></div>';
    h += '<div class="cu-stage">' + S.sources.map((x, i) => '<article class="cu-item" data-i="' + i + '"><div class="cu-thumb"><img src="' + x.data + '" alt=""><span class="cu-num">' + String(i + 1).padStart(2, '0') + '</span></div><div class="cu-fields">'
      + '<label class="cu-field"><span>Title</span><input data-cu-field="title" data-i="' + i + '" value="' + esc(x.title || '') + '" placeholder="Book title" spellcheck="true"></label>'
      + '<label class="cu-field"><span>Author</span><input data-cu-field="author" data-i="' + i + '" value="' + esc(x.author || '') + '" placeholder="Author (optional)" spellcheck="true"></label>'
      + '<label class="cu-field"><span>Art direction <em style="font-style:normal;text-transform:none;letter-spacing:0;font-weight:500;color:#778293">(optional)</em></span><input data-cu-field="note" data-i="' + i + '" value="' + esc(x.note || '') + '" placeholder="Blank = stay faithful · or e.g. reimagine as a richly painted storybook scene"></label>'
      + '<div class="cu-from"><span>' + esc(x.sourceLabel || 'Dropped image') + '</span></div><div class="cu-itemtools"><button type="button" class="cu-remove" data-cu="remove" data-i="' + i + '">Remove</button></div></div></article>').join('') + '</div>';
    h += '<div class="cu-actions cu-actions--end" style="margin-top:16px"><span class="cu-note cu-grow">Engine: <b>' + esc(engineSummary()) + '</b> · Typography: <b>' + esc(typographySummary()) + '</b> · ' + esc(String((S.settings || {}).candidates || 1)) + ' candidate' + (Number((S.settings || {}).candidates || 1) > 1 ? 's' : '') + ' each</span><button type="button" class="cv-btn cu-smallbtn" data-cu="tocoverlab" title="Already have finished 720 × 1141 covers (for example, a saved upgraded .mym)? Register them in Cover Art Lab as chosen print masters — no AI run.">Send to Cover Art Lab</button><button type="button" class="cv-btn cv-btn--amber cu-primary" data-cu="run">Upgrade ' + n + ' cover' + (n === 1 ? '' : 's') + '</button></div>';
    return h;
  }
  function batchRowHTML(b) {
    const st = b.status === 'done' ? 'ok' : (b.status === 'error' ? 'err' : (b.status === 'running' ? 'warn' : ''));
    const label = b.status === 'done' ? 'done' : b.status;
    const sub = (b.counts ? (b.counts.candidates + ' cover' + (b.counts.candidates === 1 ? '' : 's')) : '') + (b.provider ? ' · ' + b.provider : '');
    return '<button type="button" class="cu-batchrow" data-cu="openbatch" data-id="' + esc(b.id) + '">' + (b.thumb ? '<img src="' + esc(b.thumb) + '" alt="">' : '<img alt="">')
      + '<span class="cu-br"><b>' + esc(b.name || b.id) + '</b><small>' + esc(sub) + '</small></span><span class="cu-badge ' + st + '">' + esc(label) + '</span></button>';
  }
  function renderBatch() {
    const b = S.batch;
    if (!b) return renderStage();
    const c = b.counts || {};
    const done = c.done || 0, errs = c.error || 0, total = (b.items || []).length;
    const pct = total ? Math.round(((done + errs) / total) * 100) : 0;
    const running = b.status === 'running' || b.status === 'ready';
    let status;
    if (b.status === 'running') status = '<div class="cu-statusline"><span class="cv-spin"></span>Working — ' + done + ' of ' + total + ' finished' + (errs ? ' · ' + errs + ' failed' : '') + ' · you can leave this page; it keeps running.</div>';
    else if (b.status === 'done') status = '<div class="cu-statusline ok">✓ Finished — ' + done + ' of ' + total + ' covers' + (errs ? ' · ' + errs + ' failed' : '') + '</div>';
    else if (b.status === 'error') status = '<div class="cu-statusline err">✕ ' + esc(b.error || 'The batch failed.') + '</div>';
    else status = '<div class="cu-statusline">' + esc(b.status || '') + '</div>';
    let h = stepsHTML(3) + bannersHTML();
    if (S.busy) h += '<div class="cu-banner cu-banner--warn">' + esc(S.busy) + '</div>';
    h += '<div class="cu-actions" style="margin-bottom:12px"><button type="button" class="cv-btn cu-smallbtn" data-cu="new">← New batch</button><span class="cu-grow"></span>'
      + (errs ? '<button type="button" class="cv-btn cu-smallbtn" data-cu="retry"' + (running ? ' disabled' : '') + '>Retry failed</button>' : '')
      + '<button type="button" class="cv-btn cu-smallbtn" data-cu="export"' + ((c.candidates || 0) ? '' : ' disabled') + '>Download all (ZIP)</button>'
      + '<button type="button" class="cv-btn cu-smallbtn" data-cu="coverlab"' + (done ? '' : ' disabled') + ' title="Import the chosen candidate for each finished card into Cover Art Lab as a chosen print master">Open in Cover Art Lab</button>'
      + '<button type="button" class="cv-btn cv-btn--amber cu-smallbtn" data-cu="studio"' + (done ? '' : ' disabled') + '>Open results in Sheet Studio</button>'
      + '<button type="button" class="cv-btn cu-smallbtn" data-cu="delete" title="Remove this batch and its files from this PC">Delete batch</button></div>';
    h += '<div class="cu-batchbar"><div class="cu-bt"><h2>' + esc(b.name || b.id) + '</h2><small>' + esc(b.provider === 'gemini' ? 'Gemini · ' + modelLabel(b.model || ((S.settings || {}).geminiModel || 'gemini-3.1-flash-image')) : (b.provider === 'local' ? 'Local Qwen-Image-Edit' : 'Engine')) + ' · ' + esc(b.typography === 'friend' ? 'model lettering (friend prompt)' : (b.typography === 'hybrid' ? 'textless art + typesetting' : '')) + ' · ' + (b.candidates || 1) + ' candidate' + ((b.candidates || 1) > 1 ? 's' : '') + ' per image · 720 × 1141</small><div class="cu-progress"><i style="width:' + pct + '%"></i></div>' + status + '</div></div>';
    h += '<div class="cu-batchgrid">' + (b.items || []).map((it) => renderBatchItem(it)).join('') + '</div>';
    return h;
  }
  function renderBatchItem(it) {
    const src = it.sourceUrl ? '<img src="' + esc(it.sourceUrl) + '" alt="">' : '';
    let body;
    if (it.status === 'done' && it.results && it.results.length) {
      const n = it.results.length;
      const pick = S.picks[it.index] || it.results[0].id;
      body = '<div class="cu-cands" style="--n:' + n + '">' + it.results.map((r) => '<div class="cu-res ' + (r.id === pick ? 'pick' : '') + '" data-cu="pick" data-i="' + it.index + '" data-rid="' + esc(r.id) + '" role="button" tabindex="0" title="Choose this candidate and preview it"><img src="' + esc(r.url) + '" alt="Candidate ' + esc(r.id.toUpperCase()) + '" loading="lazy"><span class="cu-picktag">' + esc(r.id.toUpperCase()) + (r.id === pick ? ' · chosen' : '') + '</span><a class="cu-dl" href="' + esc(r.url) + '" download="' + esc(cleanName(it.title) || ('cover-' + it.index)) + '-' + esc(r.id) + '.jpg" title="Download this JPG" data-cu="download">↓</a></div>').join('') + '</div>';
    } else if (it.status === 'error') {
      body = '<div class="cu-error"><b>Couldn’t make this cover.</b> ' + esc(it.error || 'Unknown error') + '</div>';
    } else if (it.status === 'running') {
      body = '<div class="cu-queued"><span class="cv-spin"></span>Generating this cover…</div>';
    } else {
      body = '<div class="cu-queued">Queued — waiting for the engine…</div>';
    }
    return '<article class="cu-bitem" data-i="' + it.index + '"><div class="cu-bitemhead"><div class="cu-bthumb">' + src + '</div><div><h3>' + esc(it.title || 'Untitled') + '</h3><p>' + esc(it.author || '') + (it.author ? ' · ' : '') + esc(it.sourceLabel || '') + '</p></div></div>' + body + '</article>';
  }

  /* --------------------------------------------------------------- events */
  async function onClick(e) {
    const pick = e.target.closest('[data-cu="pick"], [data-cu="pickfiles"]');
    if (pick) {
      if (e.target.closest('a.cu-dl')) return;
      if (pick.dataset.cu === 'pickfiles') { await pickFiles(); return; }
      const i = Number(pick.dataset.i), rid = pick.dataset.rid;
      if (rid) { S.picks[i] = rid; const url = pick.querySelector('img') && pick.querySelector('img').src; render(); if (url) showPreview(url); }
      return;
    }
    const el = e.target.closest('[data-cu]');
    if (!el) return;
    const act = el.dataset.cu;
    if (act === 'save-engine') { try { await saveEngine(false); } catch (err) { S.error = err.message || String(err); render(); YM.toast(S.error, 'err'); } return; }
    if (act === 'run') { el.disabled = true; await createAndRun(); return; }
    if (act === 'tocoverlab') { el.disabled = true; await sendStagedToCoverLab(); return; }
    if (act === 'clear') { if (confirm('Clear all staged images?')) { S.sources = []; S.template = null; S.error = ''; S.notice = ''; render(); } return; }
    if (act === 'reimagine') {
      const note = 'Reimagine as a richly painted storybook scene with a rich sense of place and atmosphere, keeping the main character, costume and props recognisable.';
      let n = 0;
      S.sources.forEach((x) => { if (!String(x.note || '').trim()) { x.note = note; n++; } });
      S.notice = n ? 'Added a storybook reimagining note to ' + n + ' image' + (n === 1 ? '' : 's') + ' — edit or clear it if you prefer a faithful clean-up.' : 'Every image already has an art direction note.';
      render();
      return;
    }
    if (act === 'remove') { const i = Number(el.dataset.i); if (!isNaN(i)) { S.sources.splice(i, 1); render(); } return; }
    if (act === 'new') { S.sources = []; S.template = null; S.error = ''; S.notice = ''; S.batch = null; stopPoll(); YM.Shell.go('coverupgrade'); return; }
    if (act === 'openbatch') { stopPoll(); YM.Shell.go('coverupgrade', el.dataset.id); return; }
    if (act === 'retry') { el.disabled = true; await retryFailed(); return; }
    if (act === 'export') { el.disabled = true; await exportZip(); return; }
    if (act === 'studio') { el.disabled = true; await openInStudio(); return; }
    if (act === 'coverlab') { el.disabled = true; await openInCoverLab(); return; }
    if (act === 'delete') {
      if (!confirm('Delete this batch and its finished covers from this PC? This cannot be undone.')) return;
      try {
        stopPoll();
        await api('/api/coverupgrade/batches/' + encodeURIComponent(S.batch.id), { method: 'DELETE' });
        S.batch = null; S.error = ''; S.notice = 'Batch deleted.';
        YM.Shell.go('coverupgrade');
      } catch (err) { S.error = err.message || String(err); render(); }
      return;
    }
  }
  function showPreview(url) {
    const m = document.createElement('div');
    m.className = 'cu-previewmodal';
    m.innerHTML = '<img src="' + url + '" alt="Cover preview">';
    m.addEventListener('click', () => m.remove());
    document.body.appendChild(m);
  }
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') { const m = document.querySelector('.cu-previewmodal'); if (m) m.remove(); }
    if (e.key === 'Enter' && document.body.dataset.view === 'coverupgrade' && document.activeElement && document.activeElement.matches('[data-cu="pickfiles"]')) { document.activeElement.click(); }
  });

  CU.show = show;
  CU.open = (bid) => YM.Shell.go('coverupgrade', bid);
  CU.S = S;
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', bindTopbar);
  else bindTopbar();
})(window.YM);
