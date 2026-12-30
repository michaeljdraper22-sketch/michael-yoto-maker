/* TOYO Maker shell + local audio workspace UI. */

import { AudioJobController, describeLimits } from './audio/audio-controller.js';
import { AUDIO_SETTINGS, formatDuration, regroupAfterEncoding } from './audio/rules.js';
import { getTrackFile } from './audio/store.js';
import { createStoredZip } from './zip.js';
import { initPublish, providerContractHtml } from './publish-ui.js';
import { initLibrary } from './library-ui.js';

const VIEWS = {
  overview: 'Overview', audio: 'Prepare audio', artwork: 'Artwork studio', icons: 'Pixel icons', sheets: 'Print sheets',
  publish: 'Publish review', library: 'Connected libraries',
};
const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
const toastEl = $('#toast');
let toastTimer = null;
let openDialog = () => {};
let publishUi = null;
let storageSnapshot = null;
let storageBusy = false;
let previewUrl = null;
let currentView = 'overview';

function esc(value) {
  return String(value ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}
function toast(message) {
  if (!toastEl) return;
  toastEl.textContent = message;
  toastEl.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { toastEl.hidden = true; }, 4200);
}
function byteLabel(bytes) {
  if (!Number.isFinite(bytes)) return '—';
  if (bytes >= 1024 * 1024 * 1024) return `${(bytes / 1073741824).toFixed(2)} GiB`;
  if (bytes >= 1024 * 1024) return `${(bytes / 1048576).toFixed(1)} MiB`;
  if (bytes >= 1024) return `${(bytes / 1024).toFixed(1)} KiB`;
  return `${bytes} B`;
}

const audio = new AudioJobController(() => {
  if (audio.job?.status === 'ready' && storageSnapshot) {
    const outputBytes = audio.job.tracks.reduce((n, t) => n + (t.size || 0), 0);
    if (storageSnapshot.bytes < outputBytes) storageSnapshot = null;
  }
  updateSharedState();
  if (currentView === 'audio') renderAudio();
  if (currentView === 'publish' && publishUi) publishUi.render();
});

function updateSharedState() {
  const job = audio.job;
  const badge = $('#navAudioBadge');
  const ov = $('#overviewAudioState');
  if (badge) {
    badge.textContent = !job ? '' : job.status === 'ready' ? 'Ready' : audio.runtime.running ? `${job.tracks.filter((t) => t.status === 'done').length}/${job.tracks.length}` : job.status === 'paused' ? 'Paused' : '';
  }
  if (ov) {
    if (!job || !job.tracks.length) ov.textContent = audio.runtime.busy ? 'Reading local files…' : 'Start with audio →';
    else if (job.status === 'ready') ov.textContent = `${job.tracks.length} track${job.tracks.length === 1 ? '' : 's'} · ${formatDuration(job.totalDuration)} ready →`;
    else if (audio.runtime.running) ov.textContent = `Preparing locally · ${job.tracks.filter((t) => t.status === 'done').length}/${job.tracks.length} done`;
    else if (job.status === 'paused') ov.textContent = 'Paused — reselect source to resume →';
    else if (job.status === 'cancelled') ov.textContent = 'Stopped safely — resume when ready →';
    else if (job.status === 'error') ov.textContent = 'Needs attention — open audio →';
    else ov.textContent = `${job.tracks.length} tracks planned · review and start →`;
  }
}

function go(view, { updateHash = true } = {}) {
  if (!VIEWS[view]) view = 'overview';
  currentView = view;
  document.body.dataset.view = view;
  for (const section of $$('.view')) section.hidden = section.id !== `view-${view}`;
  for (const item of $$('.nav-item')) {
    const active = item.dataset.go === view;
    item.classList.toggle('active', active);
    if (active) item.setAttribute('aria-current', 'page'); else item.removeAttribute('aria-current');
  }
  $('#crumbCurrent').textContent = VIEWS[view];
  document.title = `${VIEWS[view]} · TOYO Maker`;
  document.body.classList.remove('nav-open');
  $('#menuBtn')?.setAttribute('aria-expanded', 'false');
  if (updateHash && location.hash !== `#${view}`) history.replaceState(null, '', `#${view}`);
  if (view === 'audio') renderAudio();
  if (view === 'publish' && publishUi) publishUi.render();
  if (view === 'overview') updateSharedState();
  window.scrollTo({ top: 0, behavior: 'instant' });
}

/* ---------------------------------------------------------------- audio UI */
const audioView = $('#view-audio');
const fileInput = $('#audioFileInput');

async function refreshStorage(force = false) {
  if (storageBusy) return;
  if (!force && storageSnapshot && Date.now() - storageSnapshot.at < 4000) return;
  storageBusy = true;
  try {
    const result = await audio.temporaryUsage();
    storageSnapshot = { ...result, at: Date.now() };
  } catch { /* storage estimate is advisory */ }
  storageBusy = false;
  if (currentView === 'audio') renderAudio();
}

function activeTrackId(job, sourceId) {
  const stat = audio.runtime.sourceStats.get(sourceId);
  if (!audio.runtime.running || !stat || stat.state === 'finished' || stat.stage !== 'Encoding') return null;
  return job.tracks.find((t) => t.sourceId === sourceId && t.status !== 'done')?.id || null;
}

function renderAudio() {
  const job = audio.job;
  const empty = $('#audioEmpty');
  const ws = $('#audioWorkspace');
  if (!empty || !ws) return;
  const hasPlan = !!(job && job.tracks.length);
  empty.hidden = hasPlan;
  ws.hidden = !hasPlan;
  const chooseBtn = $('#btnChooseAudio');
  if (chooseBtn) {
    chooseBtn.disabled = !!audio.runtime.busy;
    chooseBtn.textContent = audio.runtime.busy ? 'Reading local MP3s…' : 'Choose local MP3 files';
  }
  if (audio.runtime.busy && !hasPlan) {
    let note = $('#probingNote');
    if (!note) { note = document.createElement('p'); note.id = 'probingNote'; note.className = 'notice notice-info'; note.style.maxWidth = '620px'; note.style.margin = '0 auto 18px'; empty.insertBefore(note, empty.querySelector('.sample-row')); }
    note.hidden = false; note.textContent = audio.runtime.note || 'Reading local MP3s…';
  } else { const note = $('#probingNote'); if (note) note.hidden = true; }
  if (!hasPlan) return;

  const running = audio.runtime.running;
  const anyDone = job.tracks.some((t) => t.status === 'done');
  const allDone = job.tracks.every((t) => t.status === 'done');
  const busy = running || audio.runtime.busy;
  const plannedCards = job.status === 'ready' && job.finalCards ? job.finalCards : job.forecast;
  const prog = audio._progressObject();
  const missingSources = job.sourceOrder.filter((id) => job.tracks.some((t) => t.sourceId === id && t.status !== 'done') && !audio.files.has(id));
  const canRun = job.status !== 'ready' && missingSources.length === 0;
  const statusInfo = statusCopy(job, audio.runtime, prog, missingSources);
  const r = audio.runtime;

  const sourcesHtml = job.sourceOrder.map((id, index) => {
    const s = job.sources[id];
    const sourceTracks = job.tracks.filter((t) => t.sourceId === id);
    const complete = sourceTracks.length > 0 && sourceTracks.every((t) => t.status === 'done');
    const bound = audio.files.has(id);
    const statusBit = complete ? '<span class="state-badge state-done">✓ Done</span>' : bound ? '<span class="state-badge state-paused">File bound</span>' : '<span class="state-badge state-error">Reselect source</span>';
    const titleDisabled = busy || anyDone || job.status === 'ready';
    return `<div class="source-item" data-source-row="${esc(id)}">
      <span class="source-num">${String(index + 1).padStart(2, '0')}</span>
      <div style="min-width:0">
        <input class="source-title" data-source-title="${esc(id)}" value="${esc(s.title)}" aria-label="Chapter title for ${esc(s.fileName)}" ${titleDisabled ? 'disabled' : ''}>
        <span class="source-meta" title="${esc(s.fileName)}">${esc(s.fileName)} · ${formatDuration(s.duration)} · ${s.originalChannels === 1 ? 'mono' : 'stereo'} ${s.decodedSampleRate.toLocaleString()} Hz source · ${s.originalBitrateKbps} kbps · ${byteLabel(s.fileSize)}</span>
      </div>
      <div class="source-actions">${statusBit}
        <button type="button" class="btn-icon-small" data-move-source="${esc(id)}" data-dir="-1" title="Move up" aria-label="Move ${esc(s.title)} up" ${busy || anyDone || job.status === 'ready' || index === 0 ? 'disabled' : ''}>↑</button>
        <button type="button" class="btn-icon-small" data-move-source="${esc(id)}" data-dir="1" title="Move down" aria-label="Move ${esc(s.title)} down" ${busy || anyDone || job.status === 'ready' || index === job.sourceOrder.length - 1 ? 'disabled' : ''}>↓</button>
        <button type="button" class="btn-icon-small" data-remove-source="${esc(id)}" title="Remove chapter before conversion" aria-label="Remove ${esc(s.title)}" ${busy || anyDone || job.status === 'ready' ? 'disabled' : ''}>×</button>
      </div>
    </div>`;
  }).join('');

  const forecastHtml = plannedCards.map((card) => {
    const ids = card.trackIds || [];
    const ts = job.tracks.filter((t) => ids.includes(t.id));
    return `<div class="forecast-item"><span class="forecast-dot" aria-hidden="true">▣</span><div><b>Card / playlist ${card.index} · ${ts.length} track${ts.length === 1 ? '' : 's'}</b><small>${formatDuration(ts.reduce((n, t) => n + (t.status === 'done' ? t.duration : t.plannedDuration), 0))} · ${byteLabel(card.size ?? ts.reduce((n, t) => n + (t.status === 'done' ? t.size : t.estimatedBytes), 0))} ${job.status === 'ready' ? 'actual' : 'estimated'}</small></div></div>`;
  }).join('');

  const quota = Number.isFinite(storageSnapshot?.quota) ? storageSnapshot.quota : null;
  const used = Number.isFinite(storageSnapshot?.usage) ? storageSnapshot.usage : null;
  const available = quota !== null && used !== null ? Math.max(0, quota - used) : null;
  const need = Math.ceil((job.estimatedBytes || 0) * 1.05);
  const lowSpace = available !== null && need > available;
  const storagePercent = quota ? Math.min(100, ((used || 0) + job.estimatedBytes) / quota * 100) : 0;
  const tempText = storageSnapshot ? `${byteLabel(storageSnapshot.bytes)} in this origin’s temporary output` : 'checking…';
  if (!storageBusy && (!storageSnapshot || Date.now() - storageSnapshot.at > 4000) && !running) refreshStorage(true);

  const trackRows = job.tracks.map((t) => {
    let label = t.status === 'done' ? 'Verified' : t.status === 'error' ? 'Error' : 'Pending';
    let cls = t.status === 'done' ? 'state-done' : t.status === 'error' ? 'state-error' : 'state-pending';
    const stat = audio.runtime.sourceStats.get(t.sourceId);
    if (t.status !== 'done' && running) {
      if (activeTrackId(job, t.sourceId) === t.id) { label = 'Encoding'; cls = 'state-encoding'; }
      else if (stat?.state === 'running') { label = 'Queued / measuring'; cls = 'state-paused'; }
    }
    let result = '<span class="muted">—</span>';
    if (t.status === 'done') {
      const delta = Math.abs(t.verifiedLufs - AUDIO_SETTINGS.targetLufs).toFixed(2);
      result = `<div class="track-result"><b>${byteLabel(t.size)} · ${t.verifiedLufs.toFixed(2)} LUFS</b><small>${t.preserved ? 'Original bytes preserved' : `normalized · Δ ${delta} LU`} · ${formatDuration(t.duration)} verified</small></div>`;
    } else if (t.status === 'error') result = `<span class="muted">${esc(t.error || 'See status')}</span>`;
    else result = `<span class="muted">≈ ${byteLabel(t.estimatedBytes)}</span>`;
    const actions = t.status === 'done'
      ? `<button type="button" class="btn btn-soft btn-sm" data-audio-preview="${esc(t.id)}">Preview</button> <button type="button" class="btn btn-soft btn-sm" data-audio-export="${esc(t.id)}">Download</button>`
      : '<span class="muted">—</span>';
    return `<tr data-track-id="${esc(t.id)}" data-track-status="${esc(t.status)}">
      <td class="num">${String(t.number).padStart(2, '0')}</td>
      <td class="track-title-cell"><b>${esc(t.title)}</b><small>${esc(job.sources[t.sourceId]?.fileName || '')}${t.splitFrom ? ` · split from ${esc(t.splitFrom)} (part ${t.splitIndex}/${t.splitCount})` : ''}</small></td>
      <td>${formatDuration(t.plannedDuration)}</td>
      <td><span class="state-badge ${cls}">${label}</span></td>
      <td>${result}</td>
      <td>${actions}</td>
    </tr>`;
  }).join('');

  const detailsRows = job.tracks.filter((t) => t.status === 'done').map((t) => `<div><b>Track ${String(t.number).padStart(2, '0')} · input → output</b><span>Input ${Number.isFinite(t.originalLufs) ? t.originalLufs.toFixed(2) : '—'} LUFS, peak ${Number.isFinite(t.originalPeakDb) ? t.originalPeakDb.toFixed(2) : '—'} dBFS. Gain ${t.preserved ? '0 dB (preserved)' : `${Number(t.gainDb).toFixed(2)} dB${t.useLimiter ? ` + limiter (max ${Number(t.maxAttenuationDb).toFixed(2)} dB attenuation)` : ' static'}`}. Verified output ${t.verifiedLufs.toFixed(2)} LUFS, sample peak ${t.verifiedPeakDb.toFixed(2)} dBFS, ${t.verifiedFrames.toLocaleString()} frames @ ${t.verifiedSampleRate} Hz.</span><div class="hash">SHA-256 ${esc(t.sha256)}</div></div>`).join('');

  let progressHtml = '';
  if (running) {
    const pct = Math.round(prog.fraction * 100);
    progressHtml = `<div class="progress-panel" id="audioProgress" role="status" aria-live="polite">
      <div class="progress-top"><b>${esc(prog.phase)} · ${prog.doneTracks}/${job.tracks.length} tracks verified</b><span>${pct}%</span></div>
      <div class="progress-track"><div class="progress-fill" style="width:${pct}%"></div></div>
      <div class="progress-figures"><span>Processed <b>${formatDuration(prog.processedFrames / 44100)}</b> of ${formatDuration(prog.totalFrames / 44100)}</span><span>Throughput <b>${prog.speed.toFixed(2)}× realtime</b></span><span>Elapsed <b>${formatDuration(prog.elapsedSeconds).replace(/m (\d+)/, 'm $1')}</b></span><span>ETA <b>${prog.remainingSeconds !== null && prog.processedFrames > 0 ? formatDuration(prog.remainingSeconds) : 'estimating…'}</b></span><span>Verified output <b>${byteLabel(prog.completedBytes)}</b></span></div>
      <div class="worker-chips">${prog.activeSources.map((s) => `<span class="worker-chip" title="${esc(s.detail || '')}">${esc(s.detail || s.stage || 'Working')}${s.stage === 'Encoding' ? ` · ${Math.round(Math.min(1, (s.processed || 0) / Math.max(1, s.total || 1))) * 100}%` : ''}</span>`).join('')}</div>
    </div>`;
  } else if (job.status === 'ready') {
    progressHtml = `<div class="progress-panel done"><div class="progress-top"><b>✓ ${job.tracks.length} track${job.tracks.length === 1 ? '' : 's'} prepared and decoded back for verification</b><span>100%</span></div><div class="progress-figures"><span>Audio duration <b>${formatDuration(job.totalDuration)}</b></span><span>Actual output <b>${byteLabel(job.tracks.reduce((n, t) => n + t.size, 0))}</b></span><span>Local data <b>never uploaded</b></span></div></div>`;
  }

  ws.innerHTML = `
    <div class="workspace-top">
      <div class="job-fields">
        <div class="field"><label for="jobTitle">Audiobook title (used in MP3 tags and artwork)</label><input id="jobTitle" class="job-input" data-meta="title" value="${esc(job.title)}" maxlength="180" ${running ? 'disabled' : ''}></div>
        <div class="field"><label for="jobAuthor">Author / narrator</label><input id="jobAuthor" class="job-input" data-meta="author" value="${esc(job.author || '')}" maxlength="180" ${running ? 'disabled' : ''}></div>
        <div class="field wide"><label for="jobComment">Comment embedded in each prepared track (optional)</label><input id="jobComment" class="job-input" data-meta="comment" value="${esc(job.comment || '')}" maxlength="240" ${running ? 'disabled' : ''}></div>
      </div>
      <span class="pill ${job.status === 'ready' ? 'status-ok' : job.status === 'error' ? 'status-err' : 'status-provisional'}">${job.status === 'ready' ? 'Ready for review' : esc(job.status[0].toUpperCase() + job.status.slice(1))}</span>
    </div>
    ${r.note && !running ? `<div class="notice ${r.note.includes('cannot') || r.note.includes('does not match') || r.note.includes('Only ') ? 'notice-error' : 'notice-info'}" role="status">${esc(r.note)}</div>` : ''}
    <div class="status-card ${esc(job.status)}">
      <div class="status-orb" aria-hidden="true">${job.status === 'ready' ? '✓' : running ? '◌' : job.status === 'error' ? '!' : job.status === 'paused' ? 'Ⅱ' : '♫'}</div>
      <div class="status-copy"><b>${esc(statusInfo.title)}</b><small>${esc(statusInfo.detail)}</small></div>
      <div class="status-actions">
        ${running ? '<button type="button" class="btn btn-danger-soft" id="btnCancelAudio">Cancel safely</button>' : ''}
        ${!running && job.status !== 'ready' ? (missingSources.length ? '<button type="button" class="btn btn-primary" data-reselect>Reselect source files</button>' : `<button type="button" class="btn btn-primary" id="btnRunAudio" ${lowSpace ? 'disabled title="Reported browser storage headroom is below the rough requirement"' : ''}>${job.status === 'paused' || job.status === 'cancelled' || job.status === 'error' ? 'Resume unfinished tracks' : 'Start local preparation'}</button>` ) : ''}
        ${!running && job.status === 'ready' ? '<button type="button" class="btn btn-primary" data-go="publish">Continue to review & publish →</button><button type="button" class="btn btn-quiet" data-go="artwork">Design artwork</button>' : ''}
      </div>
    </div>
    ${progressHtml}
    <div class="audio-columns" style="margin-top:15px">
      <div>
        <div class="box">
          <div class="box-head"><div><h2>Sources & chapter order <small>${job.sourceOrder.length} local MP3 source${job.sourceOrder.length === 1 ? '' : 's'} · reorder before converting</small></h2></div><button type="button" class="btn btn-quiet btn-sm" id="btnAddAudio" ${busy || anyDone || job.status === 'ready' ? 'disabled' : ''}>＋ Add more MP3s</button></div>
          <div class="box-body">
            ${missingSources.length ? `<div class="reselect-row"><b>Source needed:</b> This paused job keeps verified tracks, but not the original files. Pick the same MP3s again — full size and SHA-256 identity are checked before anything resumes. <button type="button" class="btn btn-quiet btn-sm" data-reselect>Reselect MP3 files</button></div>` : ''}
            ${sourcesHtml}
          </div>
        </div>
        <div class="box track-box">
          <div class="box-head"><div><h2>Planned & verified tracks <small>${job.tracks.length} output${job.tracks.length === 1 ? '' : 's'} · provisional 60-minute split rule mirrored from desktop</small></h2></div><span class="muted" style="font-size:10.5px">${job.tracks.filter((t) => t.status === 'done').length} / ${job.tracks.length} verified</span></div>
          <div class="table-wrap"><table class="track-table"><thead><tr><th>#</th><th>Chapter / title</th><th>Planned</th><th>State</th><th>Actual output</th><th>Actions</th></tr></thead><tbody>${trackRows}</tbody></table></div>
          ${anyDone ? `<details class="result-details"><summary>Show measured conversion details & output hashes (${job.tracks.filter((t) => t.status === 'done').length})</summary><div class="result-grid">${detailsRows}</div></details>` : ''}
          <div class="footer-actions">
            ${anyDone && !running ? '<button type="button" class="btn btn-soft btn-sm" id="btnDownloadAll">Download all tracks</button><button type="button" class="btn btn-soft btn-sm" id="btnDraftZip">Export portable draft (.zip)</button>' : ''}
            ${(anyDone || (storageSnapshot?.bytes || 0) > 0) && !running ? '<button type="button" class="btn btn-danger-soft btn-sm" id="btnCleanupAudio">Clear stored audio only</button>' : ''}
            <span class="footer-note">${esc(tempText)} · local output stored in browser-private OPFS${allDone ? ' · ready' : ''}</span>
          </div>
        </div>
      </div>
      <aside>
        <div class="box">
          <div class="box-head"><div><h2>Preflight forecast <small>Before encoding: predicted from provisional rules</small></h2></div></div>
          <div class="box-body">
            <div class="summary-hero"><div><div class="summary-big">${formatDuration(job.totalDuration)}</div><div class="summary-sub">Total programme · ${job.tracks.length} planned output track${job.tracks.length === 1 ? '' : 's'}</div></div></div>
            <div class="summary-stats">
              <div class="stat-tile"><b>${plannedCards.length} card${plannedCards.length === 1 ? '' : 's'} / playlist${plannedCards.length === 1 ? '' : 's'}</b><small>${job.status === 'ready' ? 'Grouped from actual encoded bytes' : 'Predicted; actual bytes decide at the end'}</small></div>
              <div class="stat-tile"><b>${byteLabel(job.status === 'ready' ? job.tracks.reduce((n, t) => n + t.size, 0) : job.estimatedBytes)}</b><small>${job.status === 'ready' ? 'Actual verified output' : 'Estimated MP3 output (128 kbps + 2%)'}</small></div>
              <div class="stat-tile"><b>${byteLabel(job.sourceOrder.reduce((n, id) => n + job.sources[id].fileSize, 0))}</b><small>Local source bytes read</small></div>
              <div class="stat-tile"><b>${available !== null ? byteLabel(available) : 'available on request'}</b><small>Browser storage headroom${quota ? ` of ${byteLabel(quota)}` : ''}</small></div>
            </div>
            <div class="label">Expected storage headroom</div>
            <div class="storage-line"><span style="width:${storagePercent.toFixed(1)}%"></span></div>
            <div class="storage-note" id="storageNote">${available !== null ? `Rough local-output need ≈ ${byteLabel(need)} (estimated MP3 bytes + 5% workspace); browser reports ${byteLabel(used || 0)} already used across this origin.` : 'Browser storage quota is advisory and may be reduced under pressure.'}${lowSpace ? ' <b style="color:var(--danger)">Not enough reported headroom — free browser storage or use a browser profile with more space before starting.</b>' : ''}</div>
            ${job.planIssues?.length ? `<ul class="warning-list">${job.planIssues.map((x) => `<li>${esc(x)}</li>`).join('')}</ul>` : ''}
            <div class="card-forecast">${forecastHtml}</div>
          </div>
        </div>
        <details class="advanced-box"><summary>What the worker does — and what it does not claim</summary>
          <p>Each source is decoded in 512 KiB slices by mpg123 WASM. Stereo is downmixed to mono and resampled to 44.1 kHz. Loudness uses a BS.1770-style K-weighted gated meter; gain is static when peaks allow, otherwise a look-ahead sample limiter protects −2 dBFS. LAME WASM encodes 128 kbps CBR with ID3 tags. Every output is decoded again to verify frame count, sample rate, loudness and sample peak.</p>
          <p><b>Limits:</b> MP3 input only, constant stream format; M4A/M4B/WAV/FLAC input and cover embedding are not in this proof. Sample-peak limiting is not a certified true-peak meter. No DRM is removed. ${esc(describeLimits())}</p>
        </details>
      </aside>
    </div>`;
}

function statusCopy(job, runtime, prog, missingSources) {
  if (runtime.busy) return { title: 'Reading local files', detail: runtime.note || 'Checking headers, decoding duration and fingerprinting sources…' };
  if (runtime.running) return { title: prog.phase === 'Encoding' ? 'Encoding locally — you can keep using this tab' : prog.phase, detail: prog.activeSources.map((s) => s.detail).filter(Boolean).slice(0, 2).join(' · ') || 'Workers are processing your local files.' };
  switch (job.status) {
    case 'ready': return { title: 'Audiobook is prepared and verified locally', detail: 'Each output was decoded back and checked. Review the actual order, sizes and loudness below; download tracks or export the draft bundle. Nothing has been uploaded.' };
    case 'paused': return { title: 'Paused — your verified tracks are still here', detail: missingSources.length ? 'Reselect the original MP3s to prove identity, then resume at the first unfinished track.' : 'The original files are still selected. Resume unfinished tracks.' };
    case 'cancelled': return { title: 'Stopped safely — completed tracks are kept', detail: missingSources.length ? 'Reselect the original sources to resume unfinished tracks.' : 'Only completed, verified tracks remain. Resume to redo unfinished work.' };
    case 'error': return { title: 'Conversion stopped with an error', detail: `${job.lastError || 'An audio worker failed.'} Completed tracks, if any, remain.` };
    default: return { title: 'Plan is ready — nothing has been encoded yet', detail: 'Check chapter order, titles, predicted splits, cards and storage headroom. Then start local preparation in this browser.' };
  }
}

fileInput?.addEventListener('change', async () => {
  const files = [...fileInput.files];
  fileInput.value = '';
  if (!files.length) return;
  await handlePickedFiles(files);
});

async function handlePickedFiles(files) {
  try {
    const result = await audio.addFiles(files);
    if (result.rejected?.length) toast(`${result.accepted.length} accepted, ${result.rejected.length} rejected: ${result.rejected.map((r) => r.error).join(' ')}`.slice(0, 520));
    else if (result.accepted.some((a) => a.resumed)) toast('Recording identity verified. Unfinished tracks are ready to resume.');
    else if (result.accepted.length) toast(`${result.accepted.length} source${result.accepted.length === 1 ? '' : 's'} added. Review the preflight forecast.`);
  } catch (error) { toast(error.message || String(error)); }
  if (currentView === 'audio') renderAudio();
}

async function handleAudioClick(event) {
  const target = event.target.closest('button,a');
  if (!target) return;
  if (target.id === 'btnChooseAudio' || target.id === 'btnAddAudio' || target.hasAttribute('data-reselect')) { fileInput.click(); return; }
  if (target.id === 'btnRunAudio') {
    try { await audio.run(); } catch (error) { toast(error.message || String(error)); }
    return;
  }
  if (target.id === 'btnCancelAudio') { audio.cancel(); toast('Cancelled. Completed verified tracks are kept; unfinished partials are removed.'); return; }
  const move = target.closest('[data-move-source]');
  if (move) { await audio.moveSource(move.dataset.moveSource, Number(move.dataset.dir)); return; }
  const remove = target.closest('[data-remove-source]');
  if (remove) { await audio.removeSource(remove.dataset.removeSource); return; }
  const ex = target.closest('[data-audio-export]');
  if (ex) { try { await audio.exportTrack(ex.dataset.audioExport); } catch (error) { toast(error.message); } return; }
  const prev = target.closest('[data-audio-preview]');
  if (prev) {
    try {
      const file = await getTrackFile(audio.job.id, prev.dataset.audioPreview);
      const track = audio.job.tracks.find((t) => t.id === prev.dataset.audioPreview);
      if (previewUrl) URL.revokeObjectURL(previewUrl);
      previewUrl = URL.createObjectURL(file);
      openDialog(`Preview · ${track.title}`, `<p style="font-size:12px;margin-bottom:12px">This is the verified local MP3 output. Previewing it creates a browser blob URL only; nothing is uploaded.</p><audio id="makerPreview" controls style="width:100%" src="${previewUrl}"></audio><div class="result-grid" style="margin-top:15px"><div><b>Duration</b><span>${formatDuration(track.duration)}</span></div><div><b>Loudness</b><span>${track.verifiedLufs.toFixed(2)} LUFS measured after decode</span></div><div><b>Size</b><span>${byteLabel(track.size)}</span></div><div><b>Preserved</b><span>${track.preserved ? 'Yes, original bytes' : 'No, encoded locally'}</span></div></div>`, () => { if (previewUrl) { URL.revokeObjectURL(previewUrl); previewUrl = null; } });
    } catch (error) { toast(error.message); }
    return;
  }
  if (target.id === 'btnDownloadAll') {
    for (const t of audio.job.tracks) { try { await audio.exportTrack(t.id); await new Promise((r) => setTimeout(r, 220)); } catch (error) { toast(error.message); } }
    return;
  }
  if (target.id === 'btnDraftZip') { await exportDraftZip(target); return; }
  if (target.id === 'btnCleanupAudio') {
    if (!window.confirm('Clear the converted MP3s stored in this browser and reset track states? Your plan, titles, cover and other app data stay. You can run conversion again later from the bound source files.')) return;
    await audio.cleanupCurrent(); storageSnapshot = null; toast('Stored audio cleared. Design data, plan and other origin data were left alone.'); renderAudio(); return;
  }
}

audioView?.addEventListener('click', handleAudioClick);
audioView?.addEventListener('change', async (event) => {
  const target = event.target;
  if (target.classList?.contains('job-input')) { await audio.updateMeta({ [target.dataset.meta]: target.value }); return; }
  if (target.classList?.contains('source-title')) { await audio.renameSource(target.dataset.sourceTitle, target.value); }
});

async function exportDraftZip(button) {
  if (!audio.job || audio.runtime.running) return;
  const done = audio.job.tracks.filter((t) => t.status === 'done');
  if (!done.length) { toast('No finished tracks to export yet.'); return; }
  const old = button.textContent;
  button.disabled = true; button.textContent = 'Building draft…';
  try {
    const manifest = {
      schema: 'toyo-maker-portable-draft/1', exportedAt: new Date().toISOString(),
      note: 'Local portable draft exported by the browser proof. Media bytes are stored without compression in this ZIP. Import/restore is not part of this proof; verification values are recorded, not re-derived on import.',
      job: { id: audio.job.id, title: audio.job.title, author: audio.job.author, comment: audio.job.comment, createdAt: audio.job.createdAt, updatedAt: audio.job.updatedAt, status: audio.job.status },
      settings: audio.job.settings, limits: { trackMaxBytes: 100 * 1024 * 1024, trackMaxSeconds: 3600, cardMaxBytes: 500 * 1024 * 1024, cardMaxTracks: 100, status: audio.job.limitsStatus },
      sources: audio.job.sourceOrder.map((id) => { const s = audio.job.sources[id]; return { id: s.id, fileName: s.fileName, fileSize: s.fileSize, sha256: s.sha256, duration: s.duration, decodedSampleRate: s.decodedSampleRate, originalChannels: s.originalChannels, originalBitrateKbps: s.originalBitrateKbps }; }),
      tracks: audio.job.tracks.map((t) => ({ ...t, hostedDraftPath: t.status === 'done' ? `tracks/${t.outputName}` : null, tags: { title: t.title, album: audio.job.title, artist: audio.job.author, track: `${t.number}/${audio.job.tracks.length}` } })),
      finalCards: audio.job.finalCards || regroupAfterEncoding(audio.job),
    };
    const entries = [
      { name: 'README.txt', data: ['TOYO Maker portable draft', '========================', '', `${audio.job.title} — ${audio.job.author || 'Author not set'}`, `Exported ${manifest.exportedAt}`, '', 'manifest.json holds the source and output records. tracks/ holds each verified MP3.', 'This is a draft/records bundle; it has not been imported into any live service.', 'Audio was prepared locally on the member device. No member media was sent to GitHub Actions or TOYO.', ''].join('\n'), date: new Date() },
      { name: 'manifest.json', data: JSON.stringify(manifest, null, 2), date: new Date() },
    ];
    for (const t of done) entries.push({ name: `tracks/${t.outputName}`, data: await getTrackFile(audio.job.id, t.id), date: new Date(t.completedAt || Date.now()) });
    const { blob, entries: listing } = await createStoredZip(entries, { onProgress: (f) => { button.textContent = `Building draft… ${Math.round(f * 100)}%`; } });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement('a'); anchor.href = url; anchor.download = `${safeDownload(audio.job.title)}-portable-draft.zip`; document.body.appendChild(anchor); anchor.click(); anchor.remove();
    setTimeout(() => URL.revokeObjectURL(url), 60_000);
    toast(`Portable draft exported: ${listing.length} files, ${byteLabel(blob.size)}.`);
  } catch (error) { toast(`Could not export draft: ${error.message || error}`); }
  finally { button.disabled = false; button.textContent = old; }
}
function safeDownload(value) { return String(value || 'audiobook').replace(/[<>:"/\\|?*\u0000-\u001f]/g, '').trim().replace(/\s+/g, '-').slice(0, 70) || 'audiobook'; }

/* ------------------------------------------------------- evidence / dialog */
function showDialog(title, html, onClose = null) {
  const dialog = $('#infoDialog');
  $('#dialogTitle').textContent = title;
  $('#dialogBody').innerHTML = html;
  dialog._onClose = onClose;
  if (!dialog.open) dialog.showModal();
}
openDialog = showDialog;
$('#dialogClose')?.addEventListener('click', () => $('#infoDialog').close());
$('#infoDialog')?.addEventListener('close', () => { const cb = $('#infoDialog')._onClose; $('#infoDialog')._onClose = null; if (cb) cb(); });
$('#infoDialog')?.addEventListener('click', (event) => { if (event.target.id === 'infoDialog') event.target.close(); });
$('#btnProviderContract')?.addEventListener('click', () => showDialog('Replaceable provider contract', providerContractHtml()));
$('#overviewProofLink')?.addEventListener('click', () => showDialog('Build notes', `<div class="provider-contract"><h3>What this build is</h3><p>A standalone browser proof extending the reviewed M1 Sheet Studio. It adds a local audio preparation workspace, cover designer, simulated Yoto publishing and simulated connected-library states.</p><h3>What it is not</h3><p>It is not deployed to TOYO, does not connect real accounts, does not talk to Yoto and does not show real library availability. TOYO approval and live credentials remain external requirements. The full status and measured browser audio evidence are in the repository documentation and the review bundle.</p><h3>GitHub Actions boundary</h3><p>Actions only test, build and package software from synthetic fixtures. No member recordings or tokens enter workflows.</p></div>`));

/* ------------------------------------------------------------- boot + nav */
document.addEventListener('click', (event) => {
  const button = event.target.closest?.('[data-go]');
  if (!button || button.closest('iframe')) return;
  if (button.tagName === 'A') event.preventDefault();
  go(button.dataset.go);
});
$('#menuBtn')?.addEventListener('click', () => { const open = document.body.classList.toggle('nav-open'); $('#menuBtn').setAttribute('aria-expanded', String(open)); });
window.addEventListener('hashchange', () => go(location.hash.replace('#', ''), { updateHash: false }));
$('#btnNewAudio')?.addEventListener('click', async () => {
  if (audio.runtime.running || audio.runtime.busy) { toast('Wait for the current local task to stop first.'); return; }
  if (audio.job?.tracks.length && !window.confirm('Replace the current audiobook workspace? Its local converted tracks and plan will be deleted. Cover designs and other origin data stay.')) return;
  if (audio.job) await audio.deleteCurrentJob({ removeMedia: true });
  await audio.startNewJob();
  storageSnapshot = null; renderAudio(); toast('New audiobook workspace ready. Choose local MP3 files.');
});

// Drag/drop on the audio view.
for (const evt of ['dragenter', 'dragover']) {
  audioView?.addEventListener(evt, (event) => { if ([...event.dataTransfer.types].includes('Files') && audio.job?.status !== 'ready' && !audio.runtime.running) { event.preventDefault(); $('#audioEmpty')?.classList.toggle('dragover', !audio.job?.tracks.length); } });
}
audioView?.addEventListener('dragleave', (event) => { if (!audioView.contains(event.relatedTarget)) $('#audioEmpty')?.classList.remove('dragover'); });
audioView?.addEventListener('drop', (event) => {
  event.preventDefault(); $('#audioEmpty')?.classList.remove('dragover');
  const files = [...(event.dataTransfer?.files || [])];
  if (files.length) handlePickedFiles(files);
});

$('#btnSampleAudio')?.addEventListener('click', async () => {
  try {
    const names = ['01 - The Lantern Wakes.mp3', '02 - The Map in the Attic.mp3'];
    const files = [];
    for (const name of names) {
      const response = await fetch(`sample/${encodeURIComponent(name)}`);
      if (!response.ok) throw new Error(`Sample file missing (${response.status}).`);
      files.push(new File([await response.blob()], name, { type: 'audio/mpeg', lastModified: 1767000000000 }));
    }
    await handlePickedFiles(files);
  } catch (error) { toast(`Could not load the bundled sample: ${error.message}`); }
});

async function boot() {
  initLibrary($('#libraryApp'), { toast });
  publishUi = initPublish($('#publishApp'), { audio, toast, openDialog: showDialog });
  await audio.loadActive();
  go(location.hash.replace('#', '') || 'overview', { updateHash: false });
  await refreshStorage(true);
  window.MakerApp = { audio, go, get publish() { return publishUi; }, toast, refreshPublish: () => publishUi?.render() };
  document.documentElement.dataset.makerReady = 'true';
}
boot().catch((error) => { console.error(error); toast(`Maker failed to start: ${error.message}`); });
