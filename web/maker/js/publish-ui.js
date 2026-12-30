/* Review-and-publish screen. Operates the local mock only; never calls Yoto. */

import { MOCK_SCENARIOS, MockYotoProvider } from './providers/mock-yoto.js';
import { PublishController } from './providers/publish-controller.js';
import { formatDuration } from './audio/rules.js';
import { bytesLabel } from './providers/contract.js';

const COVER_KEY = 'toyo-maker-cover-v1';
const ICON_KEY = 'toyo-maker-icon-proof-v1';

export function initPublish(root, { audio, toast = () => {}, openDialog = () => {} }) {
  if (!root) return null;
  const provider = new MockYotoProvider();
  let lastResult = null;
  let session = null;
  let cover = readCover();
  let iconProof = readIconProof();
  const controller = new PublishController({ provider, onChange: () => render() });
  provider.subscribe(() => { lastResult = null; render(); });

  const refreshCover = () => { cover = readCover(); iconProof = readIconProof(); render(); };
  window.addEventListener('message', (event) => {
    if (event.origin !== location.origin) return;
    if (['toyo-maker:cover-saved', 'toyo-maker:icons-saved'].includes(event.data?.type)) refreshCover();
  });
  window.addEventListener('storage', (event) => { if ([COVER_KEY, ICON_KEY].includes(event.key)) refreshCover(); });

  const review = () => {
    const model = audio.reviewModel();
    if (!model) return null;
    const validPreview = cover?.preview && /^data:image\/(?:jpeg|png);base64,[A-Za-z0-9+/=]+$/.test(cover.preview) ? cover.preview : '';
    return {
      draftId: audio.job.id,
      draftRevision: audio.job.tracks.map((t) => t.sha256).join('.').slice(0, 2000),
      accountId: controller.state.accountId || '',
      title: model.title || 'Untitled audiobook',
      author: model.author || '',
      artwork: {
        coverName: cover?.fileName || '',
        coverSha256: cover?.sha256 || '',
        label: cover ? `${cover.width}×${cover.height} ${cover.format.toUpperCase()} · ${cover.fileName}` : 'No cover saved yet — placeholder artwork (mock only)',
        preview: validPreview,
        iconsDigest: iconProof?.digest || '',
        iconsCount: Number(iconProof?.count || 0),
      },
      tracks: model.tracks.map((t) => ({
        id: t.id, number: t.number, title: t.title, duration: t.duration, size: t.size, sha256: t.sha256,
      })),
      cards: model.cards.map((c) => ({ index: c.index, trackIds: c.trackIds })),
    };
  };

  const ensureSession = async () => {
    if (!session) {
      try { session = await provider.getSession(); } catch (error) { session = { error: error.message, accounts: [], notice: '' }; }
      render();
    }
    return session;
  };

  const render = () => {
    const model = audio.reviewModel();
    if (!model) {
      root.innerHTML = `<div class="publish-empty"><span class="eyebrow">PUBLISH PREVIEW</span><h2>Your reviewed audio will appear here.</h2><p>Finish preparing the audiobook locally first. Publishing stays locked until every track has a verified output, so the review can show exact durations and hashes instead of guesses.</p><button type="button" class="btn btn-primary" data-go="audio">${audio.job && audio.job.tracks.length ? 'Continue preparing audio' : 'Prepare an audiobook'} →</button><div style="margin-top:15px;font-size:11.5px;color:var(--muted)">Mock provider · no account connection or upload to Yoto exists in this build.</div></div>`;
      return;
    }
    if (!session) {
      root.innerHTML = '<div class="publish-empty"><h2>Loading the simulated provider…</h2></div>';
      ensureSession();
      return;
    }
    if (session.error) {
      root.innerHTML = `<div class="notice notice-error">Could not load the mock provider: ${esc(session.error)}</div>`;
      return;
    }
    const r = review();
    if (!r) return;
    const accountId = controller.state.accountId || '';
    const pending = controller.state.pending;
    const busy = controller.busy;
    const created = pending?.phase === 'created';
    const result = lastResult || (created ? { outcome: 'success', playlistId: pending.playlistId } : (pending?.lastError ? { outcome: 'recoverable', code: pending.lastCode, message: pending.lastError, retryable: true } : null));
    const selectedAccount = session.accounts.find((a) => a.id === accountId);
    const preview = r.artwork.preview
      ? `<img class="cover-thumb cover-preview-img" src="${r.artwork.preview}" alt="Saved cover proof thumbnail">`
      : '<div class="cover-thumb" aria-hidden="true"><small>TOYO MAKER</small><b>A little<br>adventure</b></div>';
    const iconChapters = Array.isArray(iconProof?.chapters) ? iconProof.chapters.filter((c) => /^data:image\/png;base64,[A-Za-z0-9+/=]+$/.test(c.dataUrl || '')) : [];
    const iconStrip = iconChapters.length ? `<div class="icon-proof-strip" aria-label="${iconChapters.length} browser-made chapter icons">${iconChapters.slice(0, 12).map((c) => `<img src="${c.dataUrl}" alt="${esc(c.title)} icon" title="${esc(c.title)} · ${esc(c.label)}">`).join('')}${iconChapters.length > 12 ? `<span>+${iconChapters.length - 12}</span>` : ''}</div>` : '';
    const iconLine = iconProof?.count ? `<p>Chapter icons: <b>${iconProof.count} browser-made 16×16 proofs</b> · ${esc(iconProof.title || r.title)} · digest ${esc((iconProof.digest || '').slice(0, 16))}…</p>${iconStrip}` : '<p>Chapter icons: none exported in this browser yet (optional for the local mock).</p>';
    const tracksOrdered = [...model.tracks].sort((a, b) => a.number - b.number);
    const groups = model.cards.map((card) => ({
      ...card,
      tracks: tracksOrdered.filter((t) => card.trackIds.includes(t.id)),
    }));
    const uploadItems = pending && !created ? r.tracks.map((t) => {
      const status = pending.uploads?.[t.id] || 'not started';
      return `<li><span>${t.number}. ${esc(t.title)}</span><span>${status === 'complete' ? '✓ complete' : status === 'expired' ? '↻ capability expired' : status === 'pending' ? '… pending' : '○ not started'}</span></li>`;
    }).join('') : '';
    const progress = busy && controller.progress.message ? `<div class="publish-result info"><b>Working on the mock publish…</b>${esc(controller.progress.message)}${uploadItems ? `<ul class="upload-list">${uploadItems}</ul>` : ''}</div>` : '';
    let resultHtml = '';
    if (!busy && result) {
      if (result.outcome === 'success') {
        resultHtml = `<div class="publish-result success" id="publishOutcome" data-outcome="success"><b>Published to the simulated provider — not to Yoto.</b>One mock playlist now exists with ${r.tracks.length} reviewed track${r.tracks.length === 1 ? '' : 's'}. Its id is intentionally prefixed “mock”.<code>playlistId: ${esc(result.playlistId || pending?.playlistId || '')}</code><code>idempotencyKey: ${esc(result.idempotencyKey || pending?.idempotencyKey || '')}</code>Retries with this key return the same playlist rather than creating another.</div>`;
      } else if (result.outcome === 'recoverable') {
        const code = result.code || pending?.lastCode || 'recoverable';
        resultHtml = `<div class="publish-result error" id="publishOutcome" data-outcome="recoverable" data-code="${esc(code)}"><b>${code === 'outcome_unknown' ? 'Outcome not confirmed yet — reconcile before retrying.' : result.retryable === false ? 'This attempt needs attention.' : 'Recoverable provider problem.'}</b>${esc(result.message || pending?.lastError || '')}<code>idempotencyKey: ${esc(result.idempotencyKey || pending?.idempotencyKey || '')}</code>${uploadItems ? `<ul class="upload-list">${uploadItems}</ul>` : ''}${code === 'outcome_unknown' ? ' A retry uses the same key and reconciles first.' : ' Use Retry to continue this same attempt.'}</div>`;
      }
    }
    const canConfirm = !!accountId && !busy && !created;
    const publishLabel = busy ? 'Working…' : pending?.phase === 'unknown' ? 'Reconcile and retry' : pending?.lastError ? 'Retry this attempt' : 'Publish to simulated account';
    root.innerHTML = `
      <div class="publish-main">
        <section class="publish-card">
          <h2><span class="card-index">1</span>Choose the destination</h2>
          <p>Invented test accounts only. Switching accounts revokes confirmation and abandons uploads prepared for the previous account.</p>
          <div class="account-list" role="radiogroup" aria-label="Simulated destination account">
            ${session.accounts.map((a) => `<label class="account-option"><input type="radio" name="publishAccount" value="${esc(a.id)}" ${accountId === a.id ? 'checked' : ''} ${busy ? 'disabled' : ''}><span class="account-avatar ${a.id === 'invented-moss' ? 'alt' : ''}" aria-hidden="true">${esc(a.initials)}</span><span><b>${esc(a.label)}</b><small>${esc(a.description)}</small></span></label>`).join('')}
          </div>
        </section>
        <section class="publish-card">
          <h2><span class="card-index">2</span>Review the exact artwork and order</h2>
          <p>These are the verified outputs from this browser and the cover most recently saved by the Cover Studio.</p>
          <div class="review-cover-row">${preview}<div><b>${esc(r.title)}</b>${r.author ? `<div style="font-size:12px;color:var(--muted)">${esc(r.author)}</div>` : ''}<p>${esc(r.artwork.label)}</p><p>${r.tracks.length} track${r.tracks.length === 1 ? '' : 's'} · ${formatDuration(model.tracks.reduce((n, t) => n + t.duration, 0))} · ${bytesLabel(model.tracks.reduce((n, t) => n + t.size, 0))}</p>${iconLine}</div></div>
          <div style="display:flex;flex-direction:column;gap:8px;margin-top:15px">
            ${groups.map((g) => `<div class="card-group"><div class="card-group-head"><b>Card / playlist ${g.index}</b><span>${g.tracks.length} track${g.tracks.length === 1 ? '' : 's'} · ${bytesLabel(g.size)}</span></div><ol class="order-list" start="${g.tracks[0]?.number || 1}">${g.tracks.map((t) => `<li><span class="track-no">${String(t.number).padStart(2, '0')}</span><span class="track-name">${esc(t.title)}${t.preserved ? ' · preserved' : ''}</span><span class="track-dur">${formatDuration(t.duration)} · ${bytesLabel(t.size)}</span></li>`).join('')}</ol></div>`).join('')}
          </div>
        </section>
        <section class="publish-card">
          <h2><span class="card-index">3</span>Confirm this exact publish</h2>
          <p>The confirmation is cryptographically bound to the destination, title, artwork reference, track hashes, order and card groups shown above.</p>
          <div class="confirm-box">
            <label class="confirm-check"><input type="checkbox" id="publishConfirm" ${canConfirm ? '' : 'disabled'} ${created ? '' : ''}><span>I reviewed <b>${esc(selectedAccount?.label || 'a connected account')}</b>, the artwork, chapter icons, every track and these ${model.cards.length} card${model.cards.length === 1 ? '' : 's'}. I understand this action only writes to the local mock provider${selectedAccount ? '' : ' — choose an account first'}.</span></label>
            <div class="confirm-id">Draft fingerprint <span class="hash" id="confirmDigest">calculating…</span></div>
          </div>
          <div class="publish-actions">
            <button type="button" class="btn btn-primary" id="btnPublishNow" disabled>${created ? 'Published to mock' : esc(publishLabel)}</button>
            ${pending && !busy ? '<button type="button" class="btn btn-quiet" id="btnForgetAttempt">Start a fresh mock attempt</button>' : ''}
            <span class="hint">Idempotency key stays fixed for this reviewed attempt.</span>
          </div>
          ${progress}${resultHtml}
        </section>
      </div>
      <aside class="publish-side">
        <section class="publish-card">
          <h2>Provider state</h2>
          <p>${esc(session.notice)}</p>
          <div class="summary-stats" style="margin-bottom:0">
            <div class="stat-tile"><b>${pending ? esc(pending.phase) : 'No attempt'}</b><small>Local attempt phase</small></div>
            <div class="stat-tile"><b>${Object.values(pending?.uploads || {}).filter((v) => v === 'complete').length} / ${r.tracks.length}</b><small>Mock tracks completed</small></div>
          </div>
          ${pending?.idempotencyKey ? `<div class="confirm-id" style="padding:0;border:0">Current idempotency key<div class="hash">${esc(pending.idempotencyKey)}</div></div>` : ''}
        </section>
        <section class="publish-card">
          <h2>Test a recovery path</h2>
          <p>Choose what the invented provider should do. These switches only change local test behaviour; they are not real Yoto failure controls.</p>
          <div class="scenario-grid" role="radiogroup" aria-label="Mock provider scenario">
            ${MOCK_SCENARIOS.map((s) => `<label class="scenario-option"><input type="radio" name="mockScenario" value="${s.id}" ${provider.getScenario() === s.id ? 'checked' : ''} ${busy ? 'disabled' : ''}><span><b>${esc(s.title)}</b><small>${esc(s.help)}</small></span></label>`).join('')}
          </div>
          <div style="display:flex;gap:7px;flex-wrap:wrap;margin-top:12px"><button type="button" class="btn btn-quiet btn-sm" id="btnResetMock" ${busy ? 'disabled' : ''}>Reset simulated provider</button><button type="button" class="btn btn-quiet btn-sm" id="btnViewContract">Provider contract</button></div>
        </section>
        <section class="publish-card">
          <h2>What is real here?</h2>
          <p style="margin-bottom:0">The review, digest, confirmation, idempotency, upload progress and recovery state machine are real code and are exercised by offline tests. The accounts, upload destination and playlist are entirely local. <b>Nothing is sent to Yoto.</b></p>
        </section>
      </aside>`;

    const digestEl = root.querySelector('#confirmDigest');
    controller.confirmationDigest(r).then((digest) => {
      if (!root.isConnected) return;
      if (digestEl) digestEl.textContent = digest;
      controller.isConfirmedFor(r).then((ok) => {
        const checkbox = root.querySelector('#publishConfirm'); const btn = root.querySelector('#btnPublishNow');
        if (!checkbox || !btn) return;
        checkbox.checked = ok && !created;
        checkbox.disabled = !canConfirm;
        btn.disabled = busy || created || !ok || !accountId;
      });
    });
  };

  root.addEventListener('change', async (event) => {
    const target = event.target;
    if (target.name === 'publishAccount') {
      if (controller.busy) { target.checked = false; return; }
      lastResult = null;
      await controller.selectAccount(target.value);
    } else if (target.name === 'mockScenario') {
      provider.setScenario(target.value);
      lastResult = null;
      toast(`Mock scenario set: ${MOCK_SCENARIOS.find((s) => s.id === target.value)?.title || target.value}`);
      render();
    } else if (target.id === 'publishConfirm') {
      const r = review();
      if (!r) return;
      await controller.setConfirmed(r, target.checked);
    }
  });
  root.addEventListener('click', async (event) => {
    if (event.target.closest('#btnPublishNow')) {
      const r = review();
      if (!r) return;
      lastResult = null;
      try {
        lastResult = await controller.publish(r);
      } catch (error) {
        lastResult = { outcome: 'recoverable', retryable: false, code: error.code || 'unexpected', message: error.message, idempotencyKey: controller.state.pending?.idempotencyKey };
      }
      render();
    } else if (event.target.closest('#btnForgetAttempt')) {
      if (controller.forgetAttempt()) { lastResult = null; render(); }
    } else if (event.target.closest('#btnResetMock')) {
      if (controller.busy) return;
      provider.reset(); controller.forgetAttempt(); lastResult = null; render();
      toast('Simulated provider reset. No Yoto data or real accounts were involved.');
    } else if (event.target.closest('#btnViewContract')) {
      openDialog('Replaceable provider contract', providerContractHtml());
    }
  });
  ensureSession();
  render();
  return { refreshCover, render, provider, controller, review };
}

function readCover() {
  try {
    const value = JSON.parse(localStorage.getItem(COVER_KEY) || 'null');
    if (!value || !value.sha256 || !value.width || !value.height) return null;
    return value;
  } catch { return null; }
}

function readIconProof() {
  try {
    const value = JSON.parse(localStorage.getItem(ICON_KEY) || 'null');
    if (!value || value.schema !== 'toyo-maker-icon-proof/1' || !value.digest || !value.count || !Array.isArray(value.chapters)) return null;
    return value;
  } catch { return null; }
}

export function providerContractHtml() {
  return `<div class="provider-contract">
    <p>The UI only calls the small asynchronous provider interface below. The included <b>MockYotoProvider</b> implements it entirely in this browser with invented accounts. TOYO owns the live implementation and secrets.</p>
    <pre>getSession() → { connected, accounts[], notice }
preparePublish(review, idempotencyKey) → { publishId, status, uploads[] }
uploadTrack(idempotencyKey, trackId, {onProgress}) → { status:'complete' }
refreshUpload(idempotencyKey, trackId) → renewed capability
commitPublish(idempotencyKey) → { status:'created', playlistId }
reconcile(idempotencyKey) → { status:'created', playlistId } | { status:'not_found' }</pre>
    <h3>Rules the live adapter must preserve</h3>
    <ul><li>Only short-lived capabilities reach the browser. Long-lived Yoto tokens stay server-side in TOYO’s store and never enter this static bundle.</li><li>A publish is prepared and committed with one idempotency key bound to the reviewed account and review digest.</li><li>An unknown commit result is reconciled with that same key before any new create request.</li><li>Changing accounts revokes confirmation and cannot reuse prepared uploads from the old account.</li><li>Uploads resume only missing tracks and never silently discard completed work.</li><li>Errors are classified into retryable, recoverable or non-retryable states and shown as plain-language outcomes.</li></ul>
    <h3>Status of the live side</h3>
    <p>Not implemented or claimed: TOYO’s OAuth callbacks, account/session storage, upload relay or direct Yoto destination, live test-account run, and real provider limits. The local mock and its tests prove client behaviour only. The full network/data contract is in <code>docs/TOYO-PROVIDER-CONTRACT.md</code> in the repository.</p>
  </div>`;
}

function esc(value) {
  return String(value ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}
