/*
 * Invented, local-only Yoto provider used to prove publishing behaviour.
 * There are no Yoto endpoints, credentials or real accounts in this module.
 * State lives in the supplied storage object so a reload can reconcile too.
 */

import { ProviderError, normaliseReview } from './contract.js';

const KEY = 'toyo-maker-mock-yoto-v1';
const delay = (ms) => ms > 0 ? new Promise((resolve) => setTimeout(resolve, ms)) : Promise.resolve();

const ACCOUNTS = Object.freeze([
  { id: 'invented-lantern', label: 'Lantern House', description: 'Invented mock test account · not Yoto', initials: 'LH', connected: true },
  { id: 'invented-moss', label: 'Moss & Maple', description: 'Invented mock test account · not Yoto', initials: 'MM', connected: true },
]);

export class MockYotoProvider {
  constructor({ storage = globalThis.localStorage, latencyMs = 140 } = {}) {
    this.storage = storage;
    this.latencyMs = latencyMs;
    this.memory = null;
    this.listeners = new Set();
  }

  _load() {
    if (this.memory) return this.memory;
    let parsed = null;
    try { parsed = JSON.parse(this.storage?.getItem(KEY) || 'null'); } catch { parsed = null; }
    this.memory = parsed && typeof parsed === 'object' ? parsed : { scenario: 'normal', publishes: {}, failures: {}, v: 1 };
    return this.memory;
  }

  _save() {
    try { this.storage?.setItem(KEY, JSON.stringify(this._load())); } catch { /* in-memory still works */ }
    for (const listener of this.listeners) { try { listener(this.getScenario()); } catch { /* ignore */ } }
  }

  subscribe(listener) { this.listeners.add(listener); return () => this.listeners.delete(listener); }

  getScenario() { return this._load().scenario || 'normal'; }

  setScenario(name) {
    const allowed = ['normal', 'capability_expired', 'second_track_fails', 'connection_dropped', 'lost_response_after_create', 'temporarily_unavailable'];
    if (!allowed.includes(name)) throw new Error(`Unknown mock scenario: ${name}`);
    this._load().scenario = name;
    // Arm one-shot behaviours for a fresh attempt when a scenario is chosen.
    const state = this._load();
    state.armed = name === 'normal' ? null : { scenario: name, nonce: `${Date.now()}-${Math.random()}` };
    this._save();
  }

  reset() {
    this.memory = { scenario: 'normal', publishes: {}, failures: {}, v: 1 };
    this._save();
  }

  _throwIfUnavailable() {
    if (this.getScenario() === 'temporarily_unavailable') {
      throw new ProviderError('temporarily_unavailable', 'The mock provider is temporarily unavailable. Your confirmation is still valid; try again when it returns.', { retryable: true });
    }
  }

  async getSession() {
    await delay(Math.min(this.latencyMs, 80));
    return {
      provider: 'yoto', mode: 'mock', simulated: true, connected: true,
      accounts: ACCOUNTS.map((a) => ({ ...a })),
      notice: 'Invented accounts and playlists. No request leaves this browser and nothing is sent to Yoto.',
      scenario: this.getScenario(),
    };
  }

  _public(record) {
    if (!record) return null;
    return JSON.parse(JSON.stringify({
      publishId: record.publishId, idempotencyKey: record.idempotencyKey, accountId: record.accountId,
      reviewDigest: record.reviewDigest, title: record.title, status: record.status,
      uploads: record.uploads.map((u) => ({ trackId: u.trackId, status: u.status })),
      playlistId: record.status === 'created' ? record.playlistId : null,
    }));
  }

  async preparePublish(reviewInput, idempotencyKey) {
    if (!idempotencyKey || String(idempotencyKey).length < 8) throw new ProviderError('bad_request', 'A stable idempotency key is required.');
    await delay(this.latencyMs);
    this._throwIfUnavailable();
    const state = this._load();
    const existing = state.publishes[idempotencyKey];
    if (existing) {
      if (existing.accountId !== reviewInput.accountId) throw new ProviderError('idempotency_conflict', 'That idempotency key belongs to a different destination account.', { retryable: false });
      return this._public(existing);
    }
    const review = normaliseReview(reviewInput);
    const account = ACCOUNTS.find((a) => a.id === review.accountId);
    if (!account?.connected) throw new ProviderError('account_unavailable', 'That account is not connected. Choose a connected destination.', { retryable: false });
    if (!review.tracks.length) throw new ProviderError('bad_request', 'There are no reviewed tracks to publish.');
    const record = {
      publishId: `mockpub-${crypto.randomUUID()}`,
      idempotencyKey, accountId: review.accountId, reviewDigest: await _digest(review), title: review.title,
      status: 'prepared', playlistId: null,
      uploads: review.tracks.map((t) => ({ trackId: t.id, status: 'pending' })),
      reviewSnapshot: review,
    };
    state.publishes[idempotencyKey] = record;
    state.failures[idempotencyKey] = { scenario: state.scenario, armedNonce: state.armed?.nonce || null, fired: false, expiredRefresh: false };
    this._save();
    return this._public(record);
  }

  async uploadTrack(idempotencyKey, trackId, { onProgress = null } = {}) {
    const record = this._find(idempotencyKey);
    await delay(this.latencyMs);
    this._throwIfUnavailable();
    if (!record) throw new ProviderError('not_prepared', 'Prepare the publish before uploading tracks.', { retryable: true });
    if (record.status === 'created') return { trackId, status: 'complete', uploadId: `${record.publishId}:${trackId}`, alreadyCreated: true };
    const upload = record.uploads.find((u) => u.trackId === trackId);
    if (!upload) throw new ProviderError('unknown_track', 'That track is not part of the prepared publish.', { retryable: false });
    if (upload.status === 'complete') return { trackId, status: 'complete', uploadId: `${record.publishId}:${trackId}`, reused: true };
    if (upload.status === 'expired') throw new ProviderError('capability_expired', 'The upload capability expired. Refresh it and retry this track.', { retryable: true, trackId });
    const failure = this._load().failures[idempotencyKey] || { fired: false };
    const scenario = this.getScenario();
    const index = record.uploads.indexOf(upload);
    const armedForThis = failure.scenario === scenario && failure.armedNonce === this._load().armed?.nonce;
    if (armedForThis && !failure.fired && scenario === 'capability_expired' && index === 0) {
      upload.status = 'expired'; failure.fired = true; this._load().failures[idempotencyKey] = failure; this._save();
      throw new ProviderError('capability_expired', 'The upload capability expired before the first track was sent. Refresh it and retry.', { retryable: true, trackId });
    }
    if (armedForThis && !failure.fired && index === 1 && ['second_track_fails', 'connection_dropped'].includes(scenario)) {
      failure.fired = true; this._load().failures[idempotencyKey] = failure; this._save();
      if (scenario === 'second_track_fails') throw new ProviderError('upload_failed', 'The second track failed on the mock provider. The first track is already complete; retry only the missing uploads.', { retryable: true, trackId });
      throw new ProviderError('connection_dropped', 'The connection dropped while the second track was uploading. Completed uploads are kept.', { retryable: true, trackId });
    }
    onProgress?.(0);
    await delay(this.latencyMs);
    onProgress?.(1);
    upload.status = 'complete';
    upload.uploadId = `${record.publishId}:${trackId}`;
    this._save();
    return { trackId, status: 'complete', uploadId: upload.uploadId };
  }

  async refreshUpload(idempotencyKey, trackId) {
    const record = this._find(idempotencyKey);
    await delay(this.latencyMs);
    this._throwIfUnavailable();
    if (!record) throw new ProviderError('not_prepared', 'No prepared publish exists for this attempt.', { retryable: true });
    const upload = record.uploads.find((u) => u.trackId === trackId);
    if (!upload) throw new ProviderError('unknown_track', 'That track is not part of this publish.', { retryable: false });
    if (upload.status === 'expired') upload.status = 'pending';
    this._save();
    return { trackId, status: upload.status, refreshed: true };
  }

  async commitPublish(idempotencyKey) {
    const record = this._find(idempotencyKey);
    await delay(this.latencyMs);
    this._throwIfUnavailable();
    if (!record) throw new ProviderError('not_prepared', 'No prepared publish exists for this attempt.', { retryable: true });
    if (record.status === 'created') return this._public(record);
    if (record.uploads.some((u) => u.status !== 'complete')) throw new ProviderError('uploads_incomplete', 'Every reviewed track must finish uploading before publishing.', { retryable: true });
    if (!record.playlistId) record.playlistId = `mock-playlist-${crypto.randomUUID()}`;
    record.status = 'created';
    this._save();
    const scenario = this.getScenario();
    const failure = this._load().failures[idempotencyKey] || {};
    if (scenario === 'lost_response_after_create' && !failure.lostResponseFired) {
      failure.scenario = scenario; failure.armedNonce = this._load().armed?.nonce; failure.lostResponseFired = true; failure.fired = true;
      this._load().failures[idempotencyKey] = failure; this._save();
      throw new ProviderError('response_lost', 'The playlist was created but the response was lost. Reconcile before trying again; do not create a fresh publish.', { retryable: true, unknown: true });
    }
    return this._public(record);
  }

  async reconcile(idempotencyKey) {
    await delay(this.latencyMs);
    this._throwIfUnavailable();
    const record = this._find(idempotencyKey);
    if (record?.status === 'created' && record.playlistId) {
      return { status: 'created', playlistId: record.playlistId, idempotencyKey, uploads: record.uploads.map((u) => ({ trackId: u.trackId, status: u.status })) };
    }
    if (record) return { status: 'not_found', idempotencyKey, uploads: record.uploads.map((u) => ({ trackId: u.trackId, status: u.status })) };
    return { status: 'not_found', idempotencyKey };
  }

  // Read-only inspection used by offline tests; never exposed in the UI.
  _debugRecord(idempotencyKey) { return this._find(idempotencyKey); }
  _publishedCount() { return Object.values(this._load().publishes).filter((r) => r.status === 'created').length; }
  _find(idempotencyKey) { return this._load().publishes[idempotencyKey] || null; }
}

async function _digest(review) {
  const { reviewDigest } = await import('./contract.js');
  return reviewDigest(review);
}

export const MOCK_SCENARIOS = Object.freeze([
  { id: 'normal', title: 'Everything works', help: 'Happy path: all tracks upload and one mock playlist is created.' },
  { id: 'capability_expired', title: 'Upload capability expires', help: 'The first capability expires once. Refresh it and retry only that track.' },
  { id: 'second_track_fails', title: 'Second track fails', help: 'Track 1 is kept. Retrying uploads only the missing tracks.' },
  { id: 'connection_dropped', title: 'Connection drops mid-upload', help: 'A recoverable network error on track 2; completed uploads are reused.' },
  { id: 'lost_response_after_create', title: 'Response lost after playlist creation', help: 'The mock creates the playlist then hides the response. Reconcile using the same idempotency key.' },
  { id: 'temporarily_unavailable', title: 'Provider temporarily unavailable', help: 'Every provider call fails recoverably until you choose another scenario.' },
]);
