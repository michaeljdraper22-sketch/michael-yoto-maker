/* TOYO Maker Icon Studio — browser-only finishing of owned chapter illustrations. */

import {
  ICON_STAGES, ICON_PALETTES, RECIPE_KEYS, recipeKey, recipeLabel, renderPixelIcon,
} from './icon-pixel.js';
import { createStoredZip } from './zip.js';

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
const ICON_PROOF_KEY = 'toyo-maker-icon-proof-v1';
const MAX_SOURCE_BYTES = 24 * 1024 * 1024;
const MAX_CARD_CHAPTERS = 100;
const state = { title: '', author: '', chapters: [], suggestions: new Map(), generating: false, generated: false, contactSheet: null };
let toastTimer = null;

function esc(value) { return String(value ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c])); }
function toast(message) { const el = $('#iconToast'); el.textContent = message; el.hidden = false; clearTimeout(toastTimer); toastTimer = setTimeout(() => { el.hidden = true; }, 4600); }
function stateText(message, cls = '') { const el = $('#iconSaveState'); el.textContent = message; el.className = `ic-state ${cls}`; }
function slug(value) { return String(value || 'icon').normalize('NFKD').replace(/[\u0300-\u036f]/g, '').toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 64) || 'icon'; }
function titleFromFile(name) { return String(name || 'Untitled chapter').replace(/\.[^.]+$/, '').replace(/^\d+\s*[-_.]\s*/, '').replace(/[_]+/g, ' ').replace(/\s+/g, ' ').trim() || 'Untitled chapter'; }
function bytesLabel(n) { return n >= 1024 ? `${(n / 1024).toFixed(1)} KiB` : `${n} B`; }
function hex(bytes) { return [...new Uint8Array(bytes)].map((b) => b.toString(16).padStart(2, '0')).join(''); }
async function sha256(bytes) { return hex(await crypto.subtle.digest('SHA-256', bytes)); }
function selected(chapter) { return chapter.candidates.get(chapter.chosenKey); }
function firstKeyFor(chapter) { return chapter.suggestedRecipe && chapter.candidates.has(chapter.suggestedRecipe) ? chapter.suggestedRecipe : chapter.candidates.has('vivid-balanced') ? 'vivid-balanced' : RECIPE_KEYS.find((k) => chapter.candidates.has(k)); }
function allCandidates(chapters = state.chapters) { return chapters.reduce((n, c) => n + c.candidates.size, 0); }

/* ------------------------------------------------------------ file import */
$('#btnIconChoose').addEventListener('click', () => $('#iconSourceFiles').click());
$('#iconSourceFiles').addEventListener('change', async () => {
  const files = [...$('#iconSourceFiles').files]; $('#iconSourceFiles').value = '';
  if (files.length) await importFiles(files);
});

async function importFiles(files) {
  if (state.generating) return;
  let imported = 0; const rejected = [];
  // Sidecar recipe suggestions/title metadata, when a saved MYM migration pack supplies one.
  for (const file of files.filter((f) => /\.json$/i.test(f.name) || f.type === 'application/json')) {
    try {
      if (file.size > 1024 * 1024) throw new Error('metadata file is over 1 MiB');
      const meta = JSON.parse(await file.text());
      if (!meta || !Array.isArray(meta.suggestions)) throw new Error('expected a suggestions[] array');
      if (typeof meta.title === 'string' && !$('#iconCardTitle').value.trim()) { state.title = meta.title.slice(0, 120); $('#iconCardTitle').value = state.title; }
      if (typeof meta.author === 'string' && !$('#iconCardAuthor').value.trim()) { state.author = meta.author.slice(0, 100); $('#iconCardAuthor').value = state.author; }
      for (const s of meta.suggestions.slice(0, MAX_CARD_CHAPTERS)) {
        if (!s?.fileName || !s.recipe) continue;
        state.suggestions.set(String(s.fileName).toLowerCase(), { title: typeof s.title === 'string' ? s.title.slice(0, 180) : null, recipe: String(s.recipe), label: typeof s.label === 'string' ? s.label.slice(0, 80) : '' });
      }
    } catch (error) { rejected.push(`${file.name}: metadata ignored — ${error.message}`); }
  }
  for (const file of files.filter((f) => !(/\.json$/i.test(f.name) || f.type === 'application/json'))) {
    if (state.chapters.length >= MAX_CARD_CHAPTERS) { rejected.push(`${file.name}: chapter limit ${MAX_CARD_CHAPTERS} reached`); continue; }
    try {
      if (!/\.(png|jpe?g|webp)$/i.test(file.name) || !['image/png', 'image/jpeg', 'image/webp'].includes(file.type)) throw new Error('choose a PNG, JPEG or WebP raster illustration');
      if (file.size > MAX_SOURCE_BYTES) throw new Error('image is over 24 MiB');
      const bitmap = await createImageBitmap(file);
      if (!bitmap.width || !bitmap.height || bitmap.width > 8192 || bitmap.height > 8192) throw new Error('image dimensions are outside 1–8192 px');
      const originalWidth = bitmap.width; const originalHeight = bitmap.height;
      const side = Math.min(512, Math.max(originalWidth, originalHeight));
      const normalized = document.createElement('canvas'); normalized.width = side; normalized.height = side;
      const g = normalized.getContext('2d'); g.imageSmoothingEnabled = true; g.imageSmoothingQuality = 'high'; g.drawImage(bitmap, 0, 0, side, side); bitmap.close?.();
      const sourceBytes = new Uint8Array(await file.arrayBuffer());
      const suggestion = state.suggestions.get(file.name.toLowerCase()) || null;
      state.chapters.push({
        id: `chapter-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 7)}`, fileName: file.name, title: suggestion?.title || titleFromFile(file.name),
        originalWidth, originalHeight, normalizedSide: side, normalized,
        sourceSha256: await sha256(sourceBytes), sourceBytes: file.size, suggestedRecipe: suggestion?.recipe || null, candidates: new Map(), chosenKey: null, working: new Map(),
      });
      imported += 1;
    } catch (error) { rejected.push(`${file.name}: ${error.message || error}`); }
  }
  state.chapters.sort((a, b) => a.fileName.localeCompare(b.fileName, undefined, { numeric: true, sensitivity: 'base' }));
  state.generated = false; state.contactSheet = null;
  for (const ch of state.chapters) { ch.candidates = new Map(); ch.chosenKey = null; }
  if (state.chapters.length) {
    if (!$('#iconCardTitle').value.trim()) { state.title = titleFromFile(state.chapters[0].fileName).replace(/\s*\(part.*$/i, '') || 'Untitled icon set'; $('#iconCardTitle').value = state.title; }
    stateText(`${imported} illustration${imported === 1 ? '' : 's'} ready · generate icons`, 'ok');
  } else stateText('Choose chapter illustrations to begin');
  $('#iconProgressPanel').hidden = true;
  render();
  if (imported) toast(`${imported} chapter illustration${imported === 1 ? '' : 's'} loaded locally.`);
  if (rejected.length) { stateText(`${rejected.length} file(s) ignored — see message`, 'warn'); toast(rejected.join(' · ').slice(0, 520)); }
}

$('#iconCardTitle').addEventListener('input', () => { state.title = $('#iconCardTitle').value.slice(0, 120); });
$('#iconCardAuthor').addEventListener('input', () => { state.author = $('#iconCardAuthor').value.slice(0, 100); });
$('#btnIconClear').addEventListener('click', () => {
  if (state.generating) return;
  state.chapters = []; state.generated = false; state.generating = false; state.contactSheet = null; state.suggestions.clear();
  $('#iconSourceFiles').value = ''; $('#iconProgressPanel').hidden = true;
  stateText('Sources cleared · choose chapter illustrations to begin');
  render();
});

/* --------------------------------------------------------------- rendering */
for (const pal of ICON_PALETTES) for (const stage of ICON_STAGES) {
  const option = document.createElement('option'); option.value = recipeKey(stage.stage, pal.key); option.textContent = `${stage.label} · ${pal.label}`; $('#iconSingleRecipe').appendChild(option);
}
$('#iconSingleRecipe').value = 'vivid-balanced';
$('#iconAllLadder').addEventListener('change', () => { $('#iconSingleRecipe').disabled = $('#iconAllLadder').checked; });
$('#iconSingleRecipe').disabled = true;

function render() {
  const hasChapters = state.chapters.length > 0;
  const anyGenerated = hasChapters && state.chapters.every((c) => c.chosenKey && c.candidates.size);
  $('#btnIconGenerate').disabled = !hasChapters || state.generating;
  $('#btnIconGenerate').textContent = state.generating ? 'Generating locally…' : state.generated ? 'Generate again' : 'Generate icons';
  $('#btnIconSheet').disabled = !anyGenerated || state.generating; $('#btnIconZip').disabled = !anyGenerated || state.generating; $('#btnIconClear').disabled = !hasChapters || state.generating;
  $('#iconEmpty').hidden = hasChapters;
  $('#iconSummary').hidden = !hasChapters;
  const total = allCandidates();
  if (hasChapters) $('#iconSummary').innerHTML = `<b>${esc(state.title || 'Untitled icon set')}</b><span>${state.chapters.length} chapter illustration${state.chapters.length === 1 ? '' : 's'} loaded from local files</span>${total ? `<span class="ic-summary-chip">${total} candidate${total === 1 ? '' : 's'} generated in this browser</span><span>${state.chapters.filter((c) => c.chosenKey).length} chosen locally · nothing applied to Yoto</span>` : '<span>Pick a recipe and generate to see all 16×16 icons.</span>'}`;
  const grid = $('#iconGrid');
  if (!total) { grid.hidden = true; grid.innerHTML = ''; return; }
  grid.hidden = false;
  grid.innerHTML = state.chapters.map((ch, index) => {
    const pick = selected(ch); const suggestionHit = ch.suggestedRecipe === ch.chosenKey;
    const optionKeys = RECIPE_KEYS.filter((key) => ch.candidates.has(key));
    return `<article class="ic-card" data-icon-card="${ch.id}" data-icon-title="${esc(ch.title)}">
      <div class="ic-card-head"><span class="ic-num">${String(index + 1).padStart(2, '0')}</span><div class="ic-card-title"><b>${esc(ch.title)}${suggestionHit ? '<span class="ic-tag-suggested">desktop suggestion kept</span>' : ''}</b><small>${esc(ch.fileName)} · ${ch.normalizedSide} px working square</small></div></div>
      <div class="ic-card-body"><button type="button" class="ic-hero-button" data-icon-preview="${ch.id}" title="Enlarge chosen icon" aria-label="Enlarge icon for ${esc(ch.title)}"><img class="ic-hero-icon" src="${pick.dataUrl}" alt="${esc(pick.label)} icon for ${esc(ch.title)}"></button>
        <div class="ic-selected-meta"><span class="ic-recipe-badge">${esc(pick.label)}</span><p>16×16 RGBA PNG · ${bytesLabel(pick.pngBytes.length)} · ${pick.info.paletteUsed} palette colour slots used<br>${pick.info.opaqueColours} opaque colours · mean luma ${pick.info.meanLuma}</p><code title="SHA-256 ${pick.sha256}">sha256 ${pick.sha256}</code></div></div>
      <div class="ic-options" role="group" aria-label="Icon looks for ${esc(ch.title)}">${optionKeys.map((key) => { const c = ch.candidates.get(key); const [pal, stage] = [c.palette, ICON_STAGES.find((s) => s.stage === c.stage)]; return `<button type="button" class="ic-option ${key === ch.chosenKey ? 'selected' : ''}" data-icon-option="${ch.id}" data-key="${key}" aria-pressed="${key === ch.chosenKey}" title="${esc(c.label)}${key === ch.suggestedRecipe ? ' · saved desktop suggestion' : ''}"><img src="${c.dataUrl}" alt=""><span>${esc(stage.label)}</span><small>${esc(pal === 'vivid' ? 'Vivid' : 'Classic')}</small></button>`; }).join('')}</div>
      ${pick.info.inkBoost ? '<div class="ic-card-warning">Crisp+ ink emphasis can over-darken eyes/details — compare with Crisp before choosing.</div>' : ''}
    </article>`;
  }).join('');
}

/* --------------------------------------------------------------- generation */
function workingFor(chapter, stage) {
  const size = stage === 1 ? 32 : stage === 2 ? 48 : chapter.normalizedSide;
  if (chapter.working.has(size)) return chapter.working.get(size);
  const canvas = document.createElement('canvas'); canvas.width = size; canvas.height = size;
  const g = canvas.getContext('2d', { willReadFrequently: true }); g.imageSmoothingEnabled = true; g.imageSmoothingQuality = 'high'; g.drawImage(chapter.normalized, 0, 0, size, size);
  const data = g.getImageData(0, 0, size, size).data;
  chapter.working.set(size, data); return data;
}
async function rgbaToPng(rgba) {
  const canvas = document.createElement('canvas'); canvas.width = 16; canvas.height = 16; const g = canvas.getContext('2d'); g.putImageData(new ImageData(new Uint8ClampedArray(rgba), 16, 16), 0, 0);
  const blob = await new Promise((resolve, reject) => canvas.toBlob((b) => b ? resolve(b) : reject(new Error('Browser could not encode the 16×16 PNG.')), 'image/png'));
  const bytes = new Uint8Array(await blob.arrayBuffer()); return { pngBytes: bytes, dataUrl: canvas.toDataURL('image/png'), sha256: await sha256(bytes) };
}
function progress(done, total, detail, pctOverride = null) {
  const pct = pctOverride === null ? Math.round(done / Math.max(1, total) * 100) : pctOverride;
  $('#iconProgressPanel').hidden = false; $('#iconProgressTitle').textContent = detail || 'Generating icons locally…'; $('#iconProgressPercent').textContent = `${pct}%`; $('#iconProgressFill').style.width = `${pct}%`; $('#iconProgressDetail').textContent = `Canvas + typed arrays in this tab · no model call, upload, Yoto token or live-card write`;
}
$('#btnIconGenerate').addEventListener('click', generateIcons);
async function generateIcons() {
  if (state.generating || !state.chapters.length) return;
  state.generating = true; state.generated = false; state.contactSheet = null; render();
  const ladder = $('#iconAllLadder').checked; const recipes = ladder ? [...RECIPE_KEYS] : [$('#iconSingleRecipe').value];
  const total = state.chapters.length * recipes.length; let done = 0; const started = performance.now();
  try {
    for (const ch of state.chapters) {
      ch.candidates = new Map(); ch.chosenKey = null;
      for (const key of recipes) {
        const pal = ICON_PALETTES.find((p) => key.startsWith(`${p.key}-`)); const stage = ICON_STAGES.find((s) => key.endsWith(`-${s.key}`));
        const width = stage.stage === 1 ? 32 : stage.stage === 2 ? 48 : ch.normalizedSide;
        const result = renderPixelIcon(workingFor(ch, stage.stage), width, width, { stage: stage.stage, palette: pal.key, colours: 16, roundingRadius: 2 });
        const png = await rgbaToPng(result.rgba);
        ch.candidates.set(key, { key, stage: stage.stage, palette: pal.key, label: recipeLabel(stage.stage, pal.key), info: result.info, ...png });
        done += 1; progress(done, total, `Finishing ${done}/${total} · ${ch.title} · ${stage.label} / ${pal.label}`);
        if (done % 2 === 0) await new Promise((resolve) => setTimeout(resolve, 0));
      }
      ch.chosenKey = firstKeyFor(ch);
    }
    state.generated = true; state.generating = false; render();
    const elapsed = ((performance.now() - started) / 1000).toFixed(2);
    progress(total, total, `Generated ${total} icon candidate${total === 1 ? '' : 's'} in ${elapsed} s — review and choose below`);
    localStorage.removeItem(ICON_PROOF_KEY);
    stateText(`${total} candidates generated · review locally · not applied to any card`, 'ok'); toast(`${total} icons rendered locally in ${elapsed} s. Nothing was published or applied to Yoto.`);
  } catch (error) {
    state.generating = false; render(); stateText(`Generation failed: ${error.message || error}`, 'warn'); toast(`Generation failed: ${error.message || error}`);
  }
}

/* ---------------------------------------------------------------- selection */
$('#iconGrid').addEventListener('click', (event) => {
  if (state.generating) return;
  const option = event.target.closest('[data-icon-option]');
  if (option) {
    const ch = state.chapters.find((x) => x.id === option.dataset.iconOption); if (!ch || !ch.candidates.has(option.dataset.key)) return;
    ch.chosenKey = option.dataset.key; state.contactSheet = null; localStorage.removeItem(ICON_PROOF_KEY); render(); stateText('Selection changed locally — export again to register the updated set', ''); return;
  }
  const preview = event.target.closest('[data-icon-preview]');
  if (preview) {
    const ch = state.chapters.find((x) => x.id === preview.dataset.iconPreview); if (!ch) return; const c = selected(ch); if (!c) return;
    $('#iconPreviewTitle').textContent = `Icon ${String(state.chapters.indexOf(ch) + 1).padStart(2, '0')} · ${ch.title}`; $('#iconPreviewSub').textContent = `${c.label} · browser-made candidate, not applied to a live card`; $('#iconPreviewImage').src = c.dataUrl;
    $('#iconPreviewInfo').innerHTML = `<b>16 × 16 RGBA PNG · ${c.pngBytes.length} bytes</b><br>SHA-256 <code>${c.sha256}</code><br>Palette slots used: ${c.info.paletteUsed} · opaque colours: ${c.info.opaqueColours} · mean saturation ${c.info.meanSaturation} · dark fraction ${c.info.darkFraction}<br>${c.info.paletteHex.slice(0, 8).join(' ')}${c.info.paletteHex.length > 8 ? ' …' : ''}`;
    $('#iconPreviewDialog').showModal(); return;
  }
});
$('#btnIconPreviewClose').addEventListener('click', () => $('#iconPreviewDialog').close());
$('#iconPreviewDialog').addEventListener('click', (event) => { if (event.target.id === 'iconPreviewDialog') event.target.close(); });

/* --------------------------------------------------------------- contact sheet */
function loadDataUrl(src) { return new Promise((resolve, reject) => { const img = new Image(); img.onload = () => resolve(img); img.onerror = () => reject(new Error('Could not load a generated icon for the contact sheet.')); img.src = src; }); }
async function makeContactSheet() {
  const count = state.chapters.length; const cols = count <= 4 ? 2 : count <= 8 ? 4 : 6; const rows = Math.ceil(count / cols); const gap = 14; const pad = 42; const cellW = 236; const cellH = 226; const top = 141;
  const width = Math.max(760, pad * 2 + cols * cellW + (cols - 1) * gap); const height = top + rows * cellH + (rows - 1) * gap + 69;
  const canvas = document.createElement('canvas'); canvas.width = width; canvas.height = height; const g = canvas.getContext('2d');
  const bg = g.createLinearGradient(0, 0, width, height); bg.addColorStop(0, '#0a1823'); bg.addColorStop(.55, '#112938'); bg.addColorStop(1, '#0b1b26'); g.fillStyle = bg; g.fillRect(0, 0, width, height);
  g.fillStyle = '#ffc857'; g.font = '800 12px "Segoe UI", Arial, sans-serif'; g.fillText('TOYO MAKER  /  BROWSER ICON STUDIO', pad, 38);
  g.fillStyle = '#f7f5eb'; g.font = `500 ${width > 1500 ? 47 : 40}px Georgia, serif`; g.fillText(state.title || 'Untitled icon set', pad, 90, width - pad * 2);
  const chosenLabels = state.chapters.map((ch) => selected(ch)?.label || ''); const variants = [...new Set(chosenLabels)]; g.fillStyle = '#a9c2cc'; g.font = '13px "Segoe UI", Arial, sans-serif'; g.fillText(`${count} chapters · 16 × 16 px RGBA icons · ${state.author || 'author not set'} · finished locally in the browser`, pad, 119, width - pad * 2);
  g.fillStyle = '#7c9aa8'; g.font = '11px "Segoe UI", Arial, sans-serif'; g.fillText(`Chosen locally from browser-generated candidates: ${variants.join(' · ')}`, pad, 136, width - pad * 2);
  for (let i = 0; i < count; i += 1) {
    const ch = state.chapters[i]; const c = selected(ch); const col = i % cols; const row = Math.floor(i / cols); const x = pad + col * (cellW + gap); const y = top + row * (cellH + gap);
    g.save(); g.fillStyle = 'rgba(255,255,255,.035)'; g.strokeStyle = 'rgba(139,193,212,.18)'; g.lineWidth = 1; g.beginPath(); g.roundRect(x, y, cellW, cellH, 15); g.fill(); g.stroke();
    g.fillStyle = '#ffc857'; g.font = '800 11px Consolas, monospace'; g.fillText(String(i + 1).padStart(2, '0'), x + 15, y + 25);
    g.fillStyle = '#f1f5ef'; g.font = '600 14px "Segoe UI", Arial, sans-serif'; g.fillText(ch.title, x + 40, y + 25, cellW - 53);
    const img = await loadDataUrl(c.dataUrl); g.imageSmoothingEnabled = false; g.shadowColor = 'rgba(0,0,0,.38)'; g.shadowBlur = 14; g.shadowOffsetY = 6; g.drawImage(img, x + 15, y + 47, 118, 118); g.shadowColor = 'transparent';
    g.fillStyle = '#d5e5eb'; g.font = '700 11px "Segoe UI", Arial, sans-serif'; const words = c.label.split(' · '); g.fillText(words[0], x + 147, y + 74); g.fillStyle = '#ffd88a'; g.font = 'italic 12px Georgia, serif'; g.fillText(words[1] || '', x + 147, y + 93);
    g.fillStyle = '#89a8b7'; g.font = '9.5px Consolas, monospace'; g.fillText(`${c.pngBytes.length} B`, x + 147, y + 113); g.fillText(c.sha256.slice(0, 10), x + 147, y + 127);
    g.fillStyle = '#95b1bf'; g.font = '10px "Segoe UI", Arial, sans-serif'; g.fillText(`${c.info.opaqueColours} opaque colours · ${c.info.paletteUsed} slots`, x + 15, y + 188); g.fillText('New local candidate · not applied to a live card', x + 15, y + 205);
    g.restore();
  }
  g.fillStyle = '#6f92a3'; g.font = '10px "Segoe UI", Arial, sans-serif'; g.fillText('Generated and rendered in the browser with local source illustrations. No model call, upload or Yoto write.', pad, height - 29);
  const blob = await new Promise((resolve, reject) => canvas.toBlob((b) => b ? resolve(b) : reject(new Error('Could not encode contact sheet.')), 'image/png'));
  const bytes = new Uint8Array(await blob.arrayBuffer()); return { blob, bytes, width, height, sha256: await sha256(bytes) };
}
function downloadBlob(blob, name) { const url = URL.createObjectURL(blob); const anchor = document.createElement('a'); anchor.href = url; anchor.download = name; document.body.appendChild(anchor); anchor.click(); anchor.remove(); setTimeout(() => URL.revokeObjectURL(url), 30000); }
$('#btnIconSheet').addEventListener('click', async () => {
  try { progress(1, 1, 'Drawing the contact sheet in Canvas…', 100); state.contactSheet = await makeContactSheet(); downloadBlob(state.contactSheet.blob, `${slug(state.title)}-browser-icons-sheet.png`); stateText('Contact sheet downloaded locally', 'ok'); toast(`Contact sheet ${state.contactSheet.width}×${state.contactSheet.height}, ${bytesLabel(state.contactSheet.bytes.length)}.`); }
  catch (error) { toast(error.message || String(error)); }
});

/* ---------------------------------------------------------------- export ZIP */
$('#btnIconZip').addEventListener('click', exportIcons);
async function exportIcons() {
  if (state.generating || !state.chapters.every((c) => c.chosenKey)) return;
  try {
    const generatedAt = new Date().toISOString(); progress(1, 1, 'Building the local icons package…', 100);
    if (!state.contactSheet) state.contactSheet = await makeContactSheet();
    const manifest = { schema: 'toyo-maker-icon-set/1', title: state.title || 'Untitled icon set', author: state.author || '', generatedAt, generator: 'TOYO Maker Icon Studio — local browser Canvas/typed-array pixel finisher', note: 'Candidates finished in the browser from user-supplied illustrations. No Yoto API was called; these files are not installed on a live card.', sourceIllustrationSha256: 'recorded per chapter; source files are not included', recipes: { stages: ICON_STAGES.map(({ stage, key, label, summary }) => ({ stage, key, label, summary })), palettes: ICON_PALETTES.map(({ key, label }) => ({ key, label })) }, chapters: [] };
    const entries = []; const chosenDigests = [];
    for (let i = 0; i < state.chapters.length; i += 1) {
      const ch = state.chapters[i]; const c = selected(ch); const nn = String(i + 1).padStart(2, '0'); const base = `${nn}-${slug(ch.title)}`;
      manifest.chapters.push({ number: i + 1, title: ch.title, sourceFileName: ch.fileName, sourceSha256: ch.sourceSha256, sourceBytes: ch.sourceBytes, originalDimensions: [ch.originalWidth, ch.originalHeight], normalizedWorkingSquare: ch.normalizedSide, suggestedRecipe: ch.suggestedRecipe || null, chosen: { recipe: c.key, label: c.label, stage: c.stage, palette: c.palette, file: `icons-16/${base}.png`, bytes: c.pngBytes.length, sha256: c.sha256, stats: c.info }, candidates: [...ch.candidates.values()].map((x) => ({ recipe: x.key, label: x.label, stage: x.stage, palette: x.palette, file: `candidates/${base}/${x.key}.png`, bytes: x.pngBytes.length, sha256: x.sha256 })) });
      chosenDigests.push(c.sha256); entries.push({ name: `icons-16/${base}.png`, data: c.pngBytes, date: new Date(generatedAt) });
      for (const x of ch.candidates.values()) entries.push({ name: `candidates/${base}/${x.key}.png`, data: x.pngBytes, date: new Date(generatedAt) });
    }
    const digest = await sha256(new TextEncoder().encode(chosenDigests.join('\n')));
    manifest.chosenIconsDigest = digest; manifest.chapterCount = state.chapters.length; manifest.totalCandidatesIncluded = allCandidates();
    const readme = ['TOYO Maker — browser-generated icon candidates', '============================================', '', `${state.title || 'Untitled icon set'}${state.author ? ` · ${state.author}` : ''}`, `${state.chapters.length} chapters · ${allCandidates()} candidate icons generated locally`, '', 'icons-16/ contains one chosen 16×16 RGBA PNG per chapter.', 'candidates/ contains all browser-generated looks for each chapter.', 'manifest.json records palette/sharpness settings, stats and SHA-256 for every PNG.', 'contact-sheet.png shows the chosen candidates for quick review.', '', 'These are new local candidates made in the browser from the supplied illustrations.', 'They have NOT been written to Yoto, MYM live-card icons, or any account.', 'Crisp+ / ink emphasis can over-darken details; inspect before choosing manually.', ''].join('\r\n');
    entries.unshift({ name: 'README.txt', data: readme, date: new Date(generatedAt) }, { name: 'manifest.json', data: JSON.stringify(manifest, null, 2), date: new Date(generatedAt) }, { name: 'contact-sheet.png', data: state.contactSheet.bytes, date: new Date(generatedAt) });
    const { blob } = await createStoredZip(entries); downloadBlob(blob, `${slug(state.title)}-browser-icons.zip`);
    const proof = { schema: 'toyo-maker-icon-proof/1', title: state.title || 'Untitled icon set', author: state.author || '', count: state.chapters.length, digest, generatedAt, exportedAt: new Date().toISOString(), candidates: allCandidates(), contactSheet: { filename: `${slug(state.title)}-browser-icons-sheet.png`, width: state.contactSheet.width, height: state.contactSheet.height, sha256: state.contactSheet.sha256 }, chapters: state.chapters.map((ch, i) => { const c = selected(ch); return { number: i + 1, title: ch.title, recipe: c.key, label: c.label, sha256: c.sha256, dataUrl: c.dataUrl }; }) };
    try { localStorage.setItem(ICON_PROOF_KEY, JSON.stringify(proof)); } catch { /* draft proof registration is optional; the downloaded files remain */ }
    if (window.parent !== window) { try { window.parent.postMessage({ type: 'toyo-maker:icons-saved', digest, count: state.chapters.length }, location.origin); } catch { /* ignore */ } }
    stateText(`${state.chapters.length} chosen icons + ${allCandidates()} candidates exported · registered for mock review · not sent to Yoto`, 'ok'); toast(`Icon package exported: ${state.chapters.length} chapters, ${allCandidates()} candidates, ${bytesLabel(blob.size)}. Nothing touched your live card.`);
  } catch (error) { stateText(`Export failed: ${error.message || error}`, 'warn'); toast(`Icon export failed: ${error.message || error}`); }
}

window.IconStudio = { getState: () => state, generateIcons, exportIcons, makeContactSheet };
render(); document.documentElement.dataset.iconReady = 'true';
