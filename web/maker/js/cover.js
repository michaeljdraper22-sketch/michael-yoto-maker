/* TOYO Maker Cover Studio — original browser-only layered portrait cover editor. */

const W = 720;
const H = 1141;
const DRAFT_KEY = 'toyo-maker-cover-draft-v1';
const COVER_KEY = 'toyo-maker-cover-v1';
const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
const canvas = $('#coverCanvas');
const ctx = canvas.getContext('2d');
let state = null;
let selectedId = null;
let metrics = new Map();
let renderVersion = 0;
let saveTimer = null;
let hideToastTimer = null;
let catalog = { artwork: [], icons: [], notice: '' };
let assetKind = 'artwork';
let drag = null;
let proofUrl = null;
const imageCache = new Map();
const FONTS = {
  georgia: { label: 'Georgia serif', css: 'Georgia, "Times New Roman", serif' },
  sans: { label: 'Segoe UI sans', css: '"Segoe UI", Arial, sans-serif' },
  trebuchet: { label: 'Trebuchet', css: '"Trebuchet MS", sans-serif' },
  verdana: { label: 'Verdana', css: 'Verdana, sans-serif' },
  mono: { label: 'Courier mono', css: '"Courier New", monospace' },
};
const newId = (prefix) => `${prefix}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 7)}`;

function sampleState() {
  return {
    schema: 'toyo-maker-cover-draft/1', title: 'The Lantern Club', width: W, height: H, revision: 1, updatedAt: new Date().toISOString(),
    layers: [
      shape('Midnight backdrop', 'rect', .5, .5, W, H, '#16344a', 1, 0),
      shape('Harvest moon', 'circle', .745, .208, 150, 150, '#ffc857', 1, 0),
      shape('Apricot horizon', 'rect', .5, .54, W, 252, '#e9a069', 1, 0),
      shape('Distant hill', 'circle', .15, .70, 530, 390, '#1b7061', 1, 0),
      shape('Nearer hill', 'circle', .86, .70, 610, 410, '#155c51', 1, 0),
      shape('Deep foreground', 'rect', .5, .885, W, 265, '#10473f', 1, 0),
      text('Series line', 'TOYO MAKER SAMPLE', .5, .235, 19, 'sans', '#ffe2a6', { fontWeight: 700, letterSpacing: 4.2, shadow: false }),
      text('Title lettering', 'A little\nadventure', .5, .363, 91, 'georgia', '#fff7e0', { lineHeight: 1.01, shadow: true, fontWeight: 600 }),
      text('Byline', 'The Lantern Club', .5, .793, 34, 'georgia', '#fff1cf', { shadow: false, italic: true }),
      text('Footer note', 'A STORY PREPARED LOCALLY', .5, .947, 14, 'sans', '#cbe8d8', { fontWeight: 700, letterSpacing: 2.3, shadow: false }),
    ],
  };
}
function shape(name, shapeType, x, y, width, height, fill, opacity = 1, rotation = 0) {
  return { id: newId('shape'), type: 'shape', name, shape: shapeType, x, y, width, height, fill, opacity, rotation, visible: true, radius: shapeType === 'rect' ? 22 : 0 };
}
function text(name, content, x, y, fontSize, fontKey, color, extra = {}) {
  return { id: newId('text'), type: 'text', name, text: content, x, y, fontKey, fontSize, color, opacity: 1, visible: true, fontWeight: 700, italic: false, align: 'center', letterSpacing: 0, lineHeight: 1.08, maxWidth: 620, shadow: true, ...extra };
}
function esc(value) {
  return String(value ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}
function safeName(value) { return String(value || 'cover').replace(/[<>:"/\\|?*\u0000-\u001f]/g, '').trim().replace(/\s+/g, '-').slice(0, 60) || 'cover'; }
function clamp(value, lo, hi) { return Math.min(hi, Math.max(lo, value)); }
function toast(message) { const el = $('#coverToast'); el.textContent = message; el.hidden = false; clearTimeout(hideToastTimer); hideToastTimer = setTimeout(() => { el.hidden = true; }, 4200); }
function setSaveState(message, kind = '') { const el = $('#coverSaveState'); el.textContent = message; el.className = `cv-save-state ${kind}`; }
function opStatus(message) { $('#coverOpStatus').textContent = message; }
function selectedLayer() { return state.layers.find((l) => l.id === selectedId) || null; }

function wrapLines(context, value, maxWidth) {
  const output = [];
  for (const paragraph of String(value ?? '').split('\n')) {
    if (!paragraph.trim()) { output.push(''); continue; }
    let current = '';
    for (const originalWord of paragraph.trim().split(/\s+/)) {
      let word = originalWord;
      while (context.measureText(word).width > maxWidth && word.length > 1) {
        let take = word.length - 1;
        while (take > 1 && context.measureText(word.slice(0, take)).width > maxWidth) take -= 1;
        if (current) { output.push(current); current = ''; }
        output.push(word.slice(0, take)); word = word.slice(take);
      }
      if (!current) current = word;
      else if (context.measureText(`${current} ${word}`).width <= maxWidth) current += ` ${word}`;
      else { output.push(current); current = word; }
    }
    if (current) output.push(current);
  }
  return output;
}

function loadImage(src) {
  if (imageCache.has(src)) return imageCache.get(src);
  const promise = new Promise((resolve, reject) => {
    const img = new Image();
    if (!src.startsWith('data:') && !src.startsWith('blob:')) img.crossOrigin = 'anonymous';
    img.onload = () => resolve(img);
    img.onerror = () => reject(new Error('This image could not be loaded. Check that the host allows CORS for artwork, or upload a local file.'));
    img.src = src;
  });
  imageCache.set(src, promise);
  promise.catch(() => imageCache.delete(src));
  return promise;
}

async function drawScene(context, includeOverlay = false) {
  const newMetrics = new Map();
  context.save();
  context.clearRect(0, 0, W, H);
  context.fillStyle = '#13212d';
  context.fillRect(0, 0, W, H);
  for (const layer of state.layers) {
    if (!layer.visible) continue;
    context.save();
    context.globalAlpha = clamp(Number(layer.opacity ?? 1), 0, 1);
    if (layer.type === 'shape') {
      const cx = layer.x * W; const cy = layer.y * H;
      const rotation = (Number(layer.rotation) || 0) * Math.PI / 180;
      context.translate(cx, cy); context.rotate(rotation); context.fillStyle = layer.fill || '#ffffff';
      context.beginPath();
      if (layer.shape === 'circle') context.ellipse(0, 0, layer.width / 2, layer.height / 2, 0, 0, Math.PI * 2);
      else {
        const r = clamp(Number(layer.radius) || 0, 0, Math.min(layer.width, layer.height) / 2);
        context.roundRect(-layer.width / 2, -layer.height / 2, layer.width, layer.height, r);
      }
      context.fill();
      const c = Math.abs(Math.cos(rotation)); const s = Math.abs(Math.sin(rotation));
      const halfW = c * layer.width / 2 + s * layer.height / 2; const halfH = s * layer.width / 2 + c * layer.height / 2;
      newMetrics.set(layer.id, { x: cx - halfW, y: cy - halfH, width: halfW * 2, height: halfH * 2 });
    } else if (layer.type === 'image') {
      let img;
      try { img = await loadImage(layer.src); } catch (error) {
        newMetrics.set(layer.id, { x: 0, y: 0, width: W, height: H });
        context.fillStyle = 'rgba(255,120,110,.13)'; context.fillRect(0, 0, W, H);
        context.fillStyle = '#ffb3a8'; context.font = '26px "Segoe UI", sans-serif'; context.textAlign = 'center'; context.fillText('Image unavailable — check host/CORS', W / 2, H / 2);
        opStatus(error.message); context.restore(); continue;
      }
      const zoom = clamp(Number(layer.zoom ?? 1), .1, 8);
      if ((layer.fit || 'cover') === 'cover') {
        const scale = Math.max(W / img.naturalWidth, H / img.naturalHeight) * zoom;
        const dw = img.naturalWidth * scale; const dh = img.naturalHeight * scale;
        const dx = (W - dw) / 2 + (Number(layer.offsetX) || 0) * W;
        const dy = (H - dh) / 2 + (Number(layer.offsetY) || 0) * H;
        context.drawImage(img, dx, dy, dw, dh);
        newMetrics.set(layer.id, { x: 0, y: 0, width: W, height: H });
      } else {
        const bw = Number(layer.baseWidth) || 130; const bh = Number(layer.baseHeight) || bw;
        const scale = Math.min(bw / img.naturalWidth, bh / img.naturalHeight) * zoom;
        const dw = img.naturalWidth * scale; const dh = img.naturalHeight * scale;
        const cx = layer.x * W + (Number(layer.offsetX) || 0) * W;
        const cy = layer.y * H + (Number(layer.offsetY) || 0) * H;
        context.drawImage(img, cx - dw / 2, cy - dh / 2, dw, dh);
        newMetrics.set(layer.id, { x: cx - dw / 2, y: cy - dh / 2, width: dw, height: dh });
      }
    } else if (layer.type === 'text') {
      const font = FONTS[layer.fontKey] || FONTS.georgia;
      const size = clamp(Number(layer.fontSize) || 48, 8, 300);
      context.font = `${layer.italic ? 'italic ' : ''}${Number(layer.fontWeight) || 500} ${size}px ${font.css}`;
      context.fillStyle = layer.color || '#ffffff';
      context.textBaseline = 'middle';
      context.textAlign = layer.align || 'center';
      try { context.letterSpacing = `${Number(layer.letterSpacing) || 0}px`; } catch { /* older browser */ }
      if (layer.shadow) { context.shadowColor = 'rgba(0,0,0,.42)'; context.shadowBlur = 15; context.shadowOffsetY = 5; }
      const lines = wrapLines(context, layer.text, clamp(Number(layer.maxWidth) || 620, 60, W));
      const widths = lines.map((line) => context.measureText(line).width);
      const blockWidth = Math.max(0, ...widths);
      const lineHeight = size * clamp(Number(layer.lineHeight) || 1.08, .7, 2.2);
      const totalHeight = lines.length * lineHeight;
      const anchorX = layer.x * W; const top = layer.y * H - totalHeight / 2;
      const left = context.textAlign === 'left' ? anchorX : context.textAlign === 'right' ? anchorX - blockWidth : anchorX - blockWidth / 2;
      lines.forEach((line, index) => context.fillText(line, anchorX, top + lineHeight * (index + .5)));
      newMetrics.set(layer.id, { x: left, y: top, width: blockWidth, height: totalHeight });
    }
    context.restore();
  }
  context.restore();
  metrics = newMetrics;
  if (includeOverlay) {
    const layer = selectedLayer();
    if (layer?.visible && metrics.has(layer.id)) {
      const b = metrics.get(layer.id);
      const x = Math.max(2, b.x - 5); const y = Math.max(2, b.y - 5);
      const w = Math.min(W - x - 2, b.width + 10); const h = Math.min(H - y - 2, b.height + 10);
      context.save(); context.strokeStyle = '#57d9e3'; context.lineWidth = 3; context.setLineDash([9, 6]); context.strokeRect(x, y, w, h);
      context.setLineDash([]); context.fillStyle = '#0c1720'; context.fillRect(x - 2, y - 2, 18, 18); context.fillStyle = '#57d9e3'; context.fillRect(x + 2, y + 2, 10, 10);
      context.restore();
    }
  }
}

async function renderCover() {
  const version = ++renderVersion;
  try { await drawScene(ctx, true); } catch (error) { if (version === renderVersion) opStatus(`Preview error: ${error.message}`); return; }
  if (version !== renderVersion) return;
  const layer = selectedLayer();
  $('#selectionHint').textContent = layer ? `Selected: ${layer.name} · drag to ${layer.type === 'image' && layer.fit === 'cover' ? 'pan' : 'move'}` : 'No layer selected · click artwork or pick a layer';
  canvas.classList.toggle('draggable', !!layer);
}

function layerIcon(layer) { return layer.type === 'text' ? 'T' : layer.type === 'image' ? '▧' : layer.shape === 'circle' ? '●' : '▭'; }
function renderLayerList() {
  const list = $('#layerList');
  $('#layerCount').textContent = `${state.layers.length} layer${state.layers.length === 1 ? '' : 's'}`;
  list.innerHTML = [...state.layers].reverse().map((l) => `<div class="cv-layer-row ${l.id === selectedId ? 'selected' : ''} ${l.visible ? '' : 'hidden-layer'}" data-layer-id="${l.id}" role="option" aria-selected="${l.id === selectedId}">
    <input type="checkbox" data-visible-id="${l.id}" aria-label="Show ${esc(l.name)}" ${l.visible ? 'checked' : ''}>
    <span class="cv-layer-type">${layerIcon(l)}</span><button type="button" class="cv-layer-name" data-select-id="${l.id}" title="${esc(l.name)}">${esc(l.name)}</button></div>`).join('');
  const index = state.layers.findIndex((l) => l.id === selectedId);
  $('#btnLayerUp').disabled = index < 0 || index === state.layers.length - 1;
  $('#btnLayerDown').disabled = index <= 0;
  $('#btnLayerDup').disabled = index < 0;
  $('#btnLayerDelete').disabled = index < 0;
}

function field(label, control, valueName = '') { return `<div class="cv-field"><label>${label}${valueName ? `<span id="val-${valueName}"></span>` : ''}</label>${control}</div>`; }
function range(prop, min, max, step, value, display = (v) => v) {
  return `<input type="range" data-prop="${prop}" data-display="${display.toString().includes('toFixed') ? 'fixed2' : ''}" min="${min}" max="${max}" step="${step}" value="${value}">`;
}
function renderInspector() {
  const l = selectedLayer();
  const kind = $('#inspectorKind');
  if (!l) {
    kind.textContent = ''; $('#inspector').innerHTML = '<p class="cv-insp-empty">Select a layer in the list or on the cover to edit its text, colour, crop, opacity and position. New text, shapes and artwork are added above the current selection as appropriate.</p>';
    return;
  }
  kind.textContent = l.type;
  const opacity = field('Layer opacity', range('opacity', 0, 1, .01, l.opacity ?? 1), 'opacity');
  let body = '';
  if (l.type === 'text') {
    body = `${field('Text — press Enter for a new line', `<textarea data-prop="text" spellcheck="false">${esc(l.text)}</textarea>`)}
      <div class="cv-row">${field('Font', `<select data-prop="fontKey">${Object.entries(FONTS).map(([id, f]) => `<option value="${id}" ${l.fontKey === id ? 'selected' : ''}>${esc(f.label)}</option>`).join('')}</select>`)}${field('Size', `<input type="number" data-prop="fontSize" min="8" max="300" step="1" value="${l.fontSize}">`, 'fontSize')}</div>
      <div class="cv-row">${field('Alignment', `<select data-prop="align">${['left', 'center', 'right'].map((a) => `<option value="${a}" ${l.align === a ? 'selected' : ''}>${a[0].toUpperCase() + a.slice(1)}</option>`).join('')}</select>`)}${field('Colour', `<input type="color" data-prop="color" value="${esc(l.color)}">`)}</div>
      <div class="cv-row">${field('Letter spacing', `<input type="range" data-prop="letterSpacing" data-display="spacing" min="0" max="14" step=".1" value="${l.letterSpacing || 0}">`, 'letterSpacing')}${field('Line height', `<input type="range" data-prop="lineHeight" data-display="lineheight" min=".8" max="1.8" step=".01" value="${l.lineHeight || 1.08}">`, 'lineHeight')}</div>
      <label class="cv-checkrow"><input type="checkbox" data-prop="shadow" ${l.shadow ? 'checked' : ''}> Soft text shadow</label>
      <label class="cv-checkrow"><input type="checkbox" data-prop="italic" ${l.italic ? 'checked' : ''}> Italic</label>`;
  } else if (l.type === 'shape') {
    body = `<div class="cv-row">${field('Shape', `<select data-prop="shape"><option value="rect" ${l.shape === 'rect' ? 'selected' : ''}>Rounded rectangle</option><option value="circle" ${l.shape === 'circle' ? 'selected' : ''}>Circle / ellipse</option></select>`)}${field('Fill', `<input type="color" data-prop="fill" value="${esc(l.fill)}">`)}</div>
      ${field('Width', `<input type="range" data-prop="width" data-display="widthpx" min="6" max="1100" step="1" value="${l.width}">`, 'width')}
      ${field('Height', `<input type="range" data-prop="height" data-display="heightpx" min="6" max="1500" step="1" value="${l.height}">`, 'height')}
      ${field('Rotation', `<input type="range" data-prop="rotation" data-display="rotation" min="-180" max="180" step="1" value="${l.rotation || 0}">`, 'rotation')}
      ${l.shape === 'rect' ? field('Corner radius', `<input type="range" data-prop="radius" data-display="radius" min="0" max="180" step="1" value="${l.radius || 0}">`, 'radius') : ''}`;
  } else if (l.type === 'image') {
    const cover = (l.fit || 'cover') === 'cover';
    body = `<div class="cv-field"><label>Source</label><div style="font-size:10.5px;color:#c5d8df;overflow-wrap:anywhere">${esc(l.name)}</div>${l.assetRef ? `<small style="color:var(--cv-muted);font-size:9.5px">${esc(l.assetRef.source || 'Host-supplied')} · ${esc(l.assetRef.license || 'Licence recorded by catalogue')} · ID ${esc(l.assetRef.id)}</small>` : '<small style="color:var(--cv-muted);font-size:9.5px">Local image · decoded in this browser only</small>'}</div>
      ${field(cover ? 'Crop zoom' : 'Icon scale', `<input type="range" data-prop="zoom" data-display="zoom" min=".3" max="4" step=".01" value="${l.zoom ?? 1}">`, 'zoom')}
      ${field(cover ? 'Pan horizontally' : 'Offset horizontally', `<input type="range" data-prop="offsetX" data-display="offsetx" min="-.49" max=".49" step=".005" value="${l.offsetX || 0}">`, 'offsetX')}
      ${field(cover ? 'Pan vertically' : 'Offset vertically', `<input type="range" data-prop="offsetY" data-display="offsety" min="-.49" max=".49" step=".005" value="${l.offsetY || 0}">`, 'offsetY')}
      ${cover ? '<p class="cv-hint">Cover art fills the 720 × 1141 master. Drag it on the canvas to reposition the crop. Zoom in to reduce visible edges.</p>' : '<p class="cv-hint">Icons keep their aspect ratio. Drag on canvas to reposition; scale with the slider.</p>'}`;
  }
  $('#inspector').innerHTML = `<div class="cv-field"><label>Layer name</label><div style="font-size:12px;font-weight:700;color:#f0f5f2">${esc(l.name)}</div></div>${body}<div class="cv-divider"></div>${opacity}`;
  updateDisplays(l);
}
function updateDisplays(l) {
  for (const input of $$('[data-display]', $('#inspector'))) {
    const span = $(`#val-${input.dataset.prop}`); if (!span) continue;
    const v = input.type === 'checkbox' ? input.checked : input.value;
    const kind = input.dataset.display;
    if (kind === 'fixed2') span.textContent = Number(v).toFixed(2);
    else if (kind === 'spacing') span.textContent = `${Number(v).toFixed(1)} px`;
    else if (kind === 'lineheight') span.textContent = Number(v).toFixed(2);
    else if (kind === 'widthpx' || kind === 'heightpx' || kind === 'radius') span.textContent = `${Math.round(Number(v))} px`;
    else if (kind === 'rotation') span.textContent = `${Math.round(Number(v))}°`;
    else if (kind === 'zoom') span.textContent = `${Number(v).toFixed(2)}×`;
    else if (kind === 'offsetx' || kind === 'offsety') span.textContent = `${(Number(v) * 100).toFixed(1)}%`;
    else span.textContent = v;
  }
  const o = $('#inspector [data-prop="opacity"]'); if (o) $('#val-opacity').textContent = `${Math.round(Number(o.value) * 100)}%`;
  // Inputs use range/number/select values; text inputs show their own value.
  for (const id of ['fontSize']) { const inp = $(`#inspector [data-prop="${id}"]`); if (inp) { const sp = $(`#val-${id}`); if (sp) sp.textContent = `${inp.value} px`; } }
}

function scheduleSave(delay = 350) {
  clearTimeout(saveTimer);
  setSaveState('Saving draft…');
  saveTimer = setTimeout(saveDraft, delay);
}
function saveDraft() {
  try {
    state.updatedAt = new Date().toISOString();
    state.revision = (state.revision || 0) + 1;
    localStorage.setItem(DRAFT_KEY, JSON.stringify(state));
    setSaveState('Draft saved locally', 'ok');
  } catch (error) {
    setSaveState('Draft not saved — storage may be full. Export a proof to keep it.', 'warn');
  }
}
function selectLayer(id) {
  if (id && !state.layers.some((l) => l.id === id)) id = null;
  selectedId = id; renderLayerList(); renderInspector(); renderCover();
}
function afterStructureChange(message = '') { renderLayerList(); renderInspector(); renderCover(); scheduleSave(); if (message) opStatus(message); }
function addLayer(layer, message) { state.layers.push(layer); selectedId = layer.id; afterStructureChange(message); }
function addImageLayer(layer) {
  // Art sits above decorative shapes/background but below lettering, so the
  // title stays readable. Existing layers remain editable/hideable.
  const firstText = state.layers.findIndex((l) => l.type === 'text');
  if (firstText < 0) state.layers.push(layer); else state.layers.splice(firstText, 0, layer);
  selectedId = layer.id; afterStructureChange(`Added “${layer.name}”. Lettering remains above it; hide or remove layers you do not want.`);
}

/* ------------------------------------------------------------ inspector events */
$('#inspector').addEventListener('input', (event) => {
  const input = event.target.closest('[data-prop]'); if (!input) return;
  const layer = selectedLayer(); if (!layer) return;
  const prop = input.dataset.prop;
  let value;
  if (input.type === 'checkbox') value = input.checked;
  else if (input.type === 'range' || input.type === 'number') value = Number(input.value);
  else value = input.value;
  if (!Number.isFinite(value) && (input.type === 'range' || input.type === 'number')) return;
  layer[prop] = value;
  if ((prop === 'width' || prop === 'height') && layer.type === 'shape') layer.radius = Math.min(layer.radius || 0, Math.min(layer.width, layer.height) / 2);
  updateDisplays(layer); renderCover(); scheduleSave(700);
});
$('#inspector').addEventListener('change', (event) => { if (event.target.closest('[data-prop]')) scheduleSave(100); });
$('#inspector').addEventListener('keydown', (event) => { if (event.key === 'Enter' && event.target.tagName === 'TEXTAREA' && event.ctrlKey) { event.preventDefault(); scheduleSave(10); } });

/* --------------------------------------------------------------- layer events */
$('#layerList').addEventListener('click', (event) => {
  const checkbox = event.target.closest('[data-visible-id]'); if (checkbox) return;
  const pick = event.target.closest('[data-select-id]'); if (pick) selectLayer(pick.dataset.selectId);
});
$('#layerList').addEventListener('change', (event) => {
  const checkbox = event.target.closest('[data-visible-id]'); if (!checkbox) return;
  const layer = state.layers.find((l) => l.id === checkbox.dataset.visibleId); if (!layer) return;
  layer.visible = checkbox.checked; renderLayerList(); renderCover(); scheduleSave(100); opStatus(`${layer.name} ${layer.visible ? 'shown' : 'hidden'} on canvas.`);
});
$('#btnLayerUp').addEventListener('click', () => { const i = state.layers.findIndex((l) => l.id === selectedId); if (i < 0 || i >= state.layers.length - 1) return; [state.layers[i], state.layers[i + 1]] = [state.layers[i + 1], state.layers[i]]; afterStructureChange('Layer moved up (drawn later).'); });
$('#btnLayerDown').addEventListener('click', () => { const i = state.layers.findIndex((l) => l.id === selectedId); if (i <= 0) return; [state.layers[i], state.layers[i - 1]] = [state.layers[i - 1], state.layers[i]]; afterStructureChange('Layer moved down (drawn earlier).'); });
$('#btnLayerDup').addEventListener('click', () => { const src = selectedLayer(); if (!src) return; const copy = JSON.parse(JSON.stringify(src)); copy.id = newId(src.type); copy.name = `${src.name} copy`; copy.x = (copy.x ?? .5) + .035; copy.y = (copy.y ?? .5) + .025; state.layers.splice(state.layers.indexOf(src) + 1, 0, copy); selectedId = copy.id; afterStructureChange(`Duplicated ${src.name}.`); });
$('#btnLayerDelete').addEventListener('click', () => { const src = selectedLayer(); if (!src) return; const i = state.layers.indexOf(src); state.layers.splice(i, 1); selectedId = state.layers[Math.min(i, state.layers.length - 1)]?.id || null; afterStructureChange(`Removed ${src.name}.`); });

/* --------------------------------------------------------------- add controls */
$('#btnAddText').addEventListener('click', () => addLayer(text('New lettering', 'Once upon a time', .5, .5, 64, 'georgia', '#fff7e0', { lineHeight: 1.05 }), 'Added text at the centre. Edit the wording in the Inspector, then drag to position it.'));
$('#btnAddCircle').addEventListener('click', () => addLayer(shape('New circle', 'circle', .5, .5, 180, 180, '#ffc857', .94, 0), 'Added a circle. Choose its fill, size and opacity in the Inspector.'));
$('#btnAddRect').addEventListener('click', () => addLayer(shape('New rectangle', 'rect', .5, .65, 300, 110, '#ffd5c6', .92, 0), 'Added a rounded rectangle. Adjust width, height, fill and corner radius in the Inspector.'));
$('#btnAddImage').addEventListener('click', () => $('#coverFileInput').click());
$('#coverFileInput').addEventListener('change', async () => {
  const file = $('#coverFileInput').files[0]; $('#coverFileInput').value = '';
  if (!file) return;
  try {
    if (!['image/png', 'image/jpeg', 'image/webp'].includes(file.type)) throw new Error('Choose a PNG, JPEG or WebP raster image. SVG and other formats are not accepted here.');
    if (file.size > 30 * 1024 * 1024) throw new Error('That image is over 30 MiB. Choose a smaller raster copy.');
    opStatus(`Reading ${file.name} locally…`);
    const bitmap = await createImageBitmap(file);
    if (!bitmap.width || !bitmap.height) throw new Error('The image has no readable dimensions.');
    const maxSide = 1800; const scale = Math.min(1, maxSide / Math.max(bitmap.width, bitmap.height));
    const c = document.createElement('canvas'); c.width = Math.max(1, Math.round(bitmap.width * scale)); c.height = Math.max(1, Math.round(bitmap.height * scale));
    const g = c.getContext('2d'); g.fillStyle = '#13212d'; g.fillRect(0, 0, c.width, c.height); g.imageSmoothingQuality = 'high'; g.drawImage(bitmap, 0, 0, c.width, c.height); bitmap.close?.();
    const dataUrl = c.toDataURL('image/jpeg', .9);
    addImageLayer({ id: newId('image'), type: 'image', name: file.name.replace(/\.[^.]+$/, '').slice(0, 60) || 'Uploaded artwork', src: dataUrl, fit: 'cover', zoom: 1, offsetX: 0, offsetY: 0, opacity: 1, visible: true, assetRef: null });
    toast('Your artwork was added locally. Use the Inspector to zoom or pan the crop.');
  } catch (error) { opStatus(error.message); toast(error.message); }
});

/* ------------------------------------------------------------ catalog adapter */
async function loadCatalog() {
  const cfg = window.TOYO_MAKER_CONFIG || {};
  try {
    const url = new URL(cfg.artworkCatalogUrl || 'config/artwork-catalog.json', location.href);
    if (url.origin !== location.origin) throw new Error('The catalogue index must be hosted same-origin by TOYO.');
    const response = await fetch(url, { credentials: 'omit', cache: 'no-store' });
    if (!response.ok) throw new Error(`Catalogue request failed (${response.status}).`);
    const data = await response.json();
    const normalize = (items, kind) => (Array.isArray(items) ? items : []).filter((x) => x && x.id && x.label && x.url).map((x) => {
      const resolved = new URL(x.url, url);
      if (!['https:', 'http:'].includes(resolved.protocol) || (resolved.protocol === 'http:' && resolved.origin !== location.origin)) throw new Error(`Unsafe asset URL for ${x.label}.`);
      return { ...x, kind, url: resolved.href, preview: new URL(x.preview || x.url, url).href };
    });
    catalog = { artwork: normalize(data.artwork, 'artwork'), icons: normalize(data.icons, 'icon'), notice: data.notice || '', source: data.source || 'host' };
    $('#catalogSourceBadge').textContent = catalog.source === 'local-sample' ? 'LOCAL SAMPLE' : 'HOST CATALOGUE';
    $('#catalogNotice').textContent = catalog.notice || 'Approved artwork supplied by the host catalogue.';
    renderAssets();
  } catch (error) {
    $('#catalogNotice').textContent = `No catalogue available: ${error.message} Local upload and drawing tools still work.`;
    $('#catalogSourceBadge').textContent = 'UNAVAILABLE'; catalog = { artwork: [], icons: [], notice: '' }; renderAssets();
  }
}
function renderAssets() {
  const grid = $('#assetGrid'); const items = catalog[assetKind] || [];
  grid.classList.toggle('icons-mode', assetKind === 'icons');
  grid.innerHTML = items.length ? items.map((item) => `<button type="button" class="cv-asset" data-asset-id="${esc(item.id)}" title="${esc(item.source || 'Host catalogue')} · ${esc(item.license || 'Licence in catalogue')}"><img src="${esc(item.preview)}" alt="" loading="lazy"><b>${esc(item.label)}</b><small>${assetKind === 'icons' ? 'Place icon' : 'Use as cover art'}</small></button>`).join('') : '<div class="cv-asset-empty">The host has not supplied any approved items yet. Upload your own raster artwork instead.</div>';
}
$('#assetGrid').addEventListener('click', (event) => {
  const tile = event.target.closest('[data-asset-id]'); if (!tile) return;
  const item = (catalog[assetKind] || []).find((x) => x.id === tile.dataset.assetId); if (!item) return;
  const ref = { id: item.id, kind: item.kind, label: item.label, source: item.source || '', license: item.license || '', url: item.url };
  if (assetKind === 'icons') {
    addLayer({ id: newId('image'), type: 'image', name: `Icon · ${item.label}`, src: item.url, fit: 'contain', x: .19, y: .15, baseWidth: 132, baseHeight: 132, zoom: 1, offsetX: 0, offsetY: 0, opacity: 1, visible: true, assetRef: ref }, `Placed approved icon “${item.label}”. Drag it anywhere; its source and licence are kept in the layer records.`);
  } else {
    addImageLayer({ id: newId('image'), type: 'image', name: `Artwork · ${item.label}`, src: item.url, fit: 'cover', zoom: 1, offsetX: 0, offsetY: 0, opacity: 1, visible: true, assetRef: ref });
  }
});
for (const tab of $$('.cv-asset-tab')) tab.addEventListener('click', () => {
  assetKind = tab.dataset.assetKind;
  for (const other of $$('.cv-asset-tab')) { const on = other === tab; other.classList.toggle('active', on); other.setAttribute('aria-selected', String(on)); }
  renderAssets();
});

/* -------------------------------------------------------------------- dragging */
function canvasPoint(event) { const r = canvas.getBoundingClientRect(); return { x: (event.clientX - r.left) / r.width * W, y: (event.clientY - r.top) / r.height * H }; }
function hitTest(point) {
  for (let i = state.layers.length - 1; i >= 0; i -= 1) {
    const l = state.layers[i]; const b = metrics.get(l.id);
    if (l.visible && b && point.x >= b.x && point.x <= b.x + b.width && point.y >= b.y && point.y <= b.y + b.height) return l.id;
  }
  return null;
}
canvas.addEventListener('pointerdown', (event) => {
  if (event.button !== 0) return;
  event.preventDefault(); canvas.focus({ preventScroll: true });
  const id = hitTest(canvasPoint(event)) || selectedId;
  if (!id) return;
  selectLayer(id);
  const layer = selectedLayer(); const rect = canvas.getBoundingClientRect();
  drag = { id, pointerId: event.pointerId, startX: event.clientX, startY: event.clientY, rectWidth: rect.width, rectHeight: rect.height, origX: layer.x, origY: layer.y, origOffsetX: layer.offsetX || 0, origOffsetY: layer.offsetY || 0, moved: false };
  try { canvas.setPointerCapture(event.pointerId); } catch { /* ignore */ }
  canvas.classList.add('dragging');
});
canvas.addEventListener('pointermove', (event) => {
  if (!drag || event.pointerId !== drag.pointerId) return;
  const dx = (event.clientX - drag.startX) / drag.rectWidth; const dy = (event.clientY - drag.startY) / drag.rectHeight;
  if (Math.abs(dx) + Math.abs(dy) > .001) drag.moved = true;
  const layer = state.layers.find((l) => l.id === drag.id); if (!layer) return;
  if (layer.type === 'image' && (layer.fit || 'cover') === 'cover') {
    layer.offsetX = clamp(drag.origOffsetX + dx, -.49, .49); layer.offsetY = clamp(drag.origOffsetY + dy, -.49, .49);
    opStatus(`Panning “${layer.name}” to ${(layer.offsetX * 100).toFixed(1)}%, ${(layer.offsetY * 100).toFixed(1)}%.`);
  } else {
    layer.x = clamp(drag.origX + dx, -.25, 1.25); layer.y = clamp(drag.origY + dy, -.25, 1.25);
    if (layer.type === 'image') { layer.offsetX = 0; layer.offsetY = 0; }
    opStatus(`Moving “${layer.name}” to ${(layer.x * 100).toFixed(1)}%, ${(layer.y * 100).toFixed(1)}%.`);
  }
  renderInspector(); renderCover();
});
function endDrag(event) {
  if (!drag || (event && event.pointerId !== drag.pointerId)) return;
  const moved = drag.moved; drag = null; canvas.classList.remove('dragging');
  if (moved) { scheduleSave(80); opStatus('Position updated. Draft will save locally.'); }
}
canvas.addEventListener('pointerup', endDrag); canvas.addEventListener('pointercancel', endDrag);
canvas.addEventListener('keydown', (event) => {
  const layer = selectedLayer(); if (!layer) return;
  if (event.key === 'Delete' || event.key === 'Backspace') { event.preventDefault(); $('#btnLayerDelete').click(); return; }
  const nudge = event.shiftKey ? .02 : .005;
  const map = { ArrowLeft: [-nudge, 0], ArrowRight: [nudge, 0], ArrowUp: [0, -nudge], ArrowDown: [0, nudge] };
  if (!map[event.key]) return;
  event.preventDefault(); const [dx, dy] = map[event.key];
  if (layer.type === 'image' && (layer.fit || 'cover') === 'cover') { layer.offsetX = clamp((layer.offsetX || 0) + dx, -.49, .49); layer.offsetY = clamp((layer.offsetY || 0) + dy, -.49, .49); }
  else { layer.x = clamp((layer.x ?? .5) + dx, -.25, 1.25); layer.y = clamp((layer.y ?? .5) + dy, -.25, 1.25); }
  renderInspector(); renderCover(); scheduleSave(120);
});

/* ---------------------------------------------------------------- save / export */
$('#coverProjectName').addEventListener('input', () => { state.title = $('#coverProjectName').value.slice(0, 70); scheduleSave(500); });
$('#btnCoverReset').addEventListener('click', () => { if (!window.confirm('Restore the original sample cover? Current draft layers on this page will be replaced.')) return; state = sampleState(); selectedId = state.layers.find((l) => l.name === 'Title lettering')?.id || null; $('#coverProjectName').value = state.title; renderLayerList(); renderInspector(); renderCover(); saveDraft(); opStatus('Original sample restored.'); });
$('#btnExportJpg').addEventListener('click', () => exportProof('jpg'));
$('#btnExportPng').addEventListener('click', () => exportProof('png'));
$('#btnProofClose').addEventListener('click', () => $('#proofDialog').close());
$('#proofDialog').addEventListener('click', (event) => { if (event.target.id === 'proofDialog') event.target.close(); });
$('#proofDialog').addEventListener('close', () => { if (proofUrl) { URL.revokeObjectURL(proofUrl); proofUrl = null; } $('#proofImage').removeAttribute('src'); });

async function exportProof(format) {
  const buttons = ['#btnExportJpg', '#btnExportPng'].map((sel) => $(sel));
  buttons.forEach((b) => { b.disabled = true; });
  try {
    saveDraft();
    opStatus('Rendering the clean 720 × 1141 master without selection handles…');
    await loadReadyCatalogImages();
    const master = document.createElement('canvas'); master.width = W; master.height = H;
    const mctx = master.getContext('2d');
    await drawScene(mctx, false);
    const mime = format === 'jpg' ? 'image/jpeg' : 'image/png'; const ext = format === 'jpg' ? 'jpg' : 'png';
    const blob = await new Promise((resolve, reject) => master.toBlob((b) => b ? resolve(b) : reject(new Error('The browser returned an empty export.')), mime, format === 'jpg' ? .93 : undefined));
    if (!blob) throw new Error('Could not encode the cover proof.');
    const bytes = await blob.arrayBuffer();
    const digest = await crypto.subtle.digest('SHA-256', bytes);
    const sha256 = [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, '0')).join('');
    const thumb = document.createElement('canvas'); thumb.width = 180; thumb.height = Math.round(180 * H / W);
    const tctx = thumb.getContext('2d'); tctx.imageSmoothingQuality = 'high'; tctx.drawImage(master, 0, 0, thumb.width, thumb.height);
    const preview = thumb.toDataURL('image/jpeg', .78);
    const fileName = `${safeName(state.title)}-cover-${W}x${H}.${ext}`;
    const savedAt = new Date().toISOString();
    const meta = { schema: 'toyo-maker-cover-proof/1', fileName, sha256, width: W, height: H, format: ext, mime, size: blob.size, savedAt, preview, project: state.title, status: 'designed-locally-awaiting-toyo-review', artworkSource: state.layers.some((l) => l.assetRef) ? state.layers.filter((l) => l.assetRef).map((l) => ({ ...l.assetRef })) : [] };
    localStorage.setItem(COVER_KEY, JSON.stringify(meta));
    if (document.referrer && window.parent !== window) window.parent.postMessage({ type: 'toyo-maker:cover-saved', sha256, fileName, width: W, height: H }, location.origin);
    const url = URL.createObjectURL(blob);
    if (proofUrl) URL.revokeObjectURL(proofUrl); proofUrl = url;
    $('#proofImage').src = url; $('#proofTitle').textContent = fileName; $('#proofInfo').textContent = `${W} × ${H} px · ${(blob.size / 1024).toFixed(1)} KiB · SHA-256 ${sha256.slice(0, 16)}… · saved for mock Publish review on this device`;
    if (!$('#proofDialog').open) $('#proofDialog').showModal();
    const anchor = document.createElement('a'); anchor.href = url; anchor.download = fileName; document.body.appendChild(anchor); anchor.click(); anchor.remove();
    setSaveState('Proof saved & registered for Publish review', 'ok');
    opStatus(`Exported ${fileName} (${W} × ${H} ${ext.toUpperCase()}, ${(blob.size / 1024).toFixed(1)} KiB). This proof is now the cover reference on the Publish screen.`); toast(`Clean ${ext.toUpperCase()} proof saved locally and registered for review.`);
  } catch (error) {
    const message = error?.name === 'SecurityError' ? 'The browser blocked export because an approved catalogue image did not permit CORS. Ask the host to serve CORS-enabled assets or upload a local copy.' : `Export failed: ${error.message || error}`;
    opStatus(message); toast(message); setSaveState('Proof not saved', 'warn');
  } finally { buttons.forEach((b) => { b.disabled = false; }); }
}
async function loadReadyCatalogImages() {
  for (const layer of state.layers) if (layer.visible && layer.type === 'image') { try { await loadImage(layer.src); } catch { /* drawScene reports the unavailable image and export still renders the rest */ } }
}

async function boot() {
  let restored = false;
  try {
    const saved = JSON.parse(localStorage.getItem(DRAFT_KEY) || 'null');
    if (saved?.schema === 'toyo-maker-cover-draft/1' && Array.isArray(saved.layers) && saved.layers.length && saved.width === W && saved.height === H) { state = saved; restored = true; }
  } catch { restored = false; }
  if (!state) state = sampleState();
  $('#coverProjectName').value = state.title || 'Untitled cover';
  selectedId = state.layers.find((l) => l.name === 'Title lettering')?.id || state.layers[state.layers.length - 1]?.id || null;
  renderLayerList(); renderInspector(); await renderCover(); renderAssets();
  setSaveState(restored ? 'Draft restored from this browser' : 'Original sample loaded', restored ? 'ok' : '');
  await loadCatalog();
  document.documentElement.dataset.coverReady = 'true';
}
window.CoverStudio = { getState: () => state, getSelected: selectedLayer, exportProof, renderCover };
boot().catch((error) => { console.error(error); opStatus(`Cover Studio failed to start: ${error.message}`); });
