/* Idempotent publish state machine over the replaceable provider interface. */

import { ProviderError, normaliseReview, reviewDigest } from './contract.js';

const STORAGE_KEY = 'toyo-maker-publish-state-v1';

export class PublishController {
  constructor({ provider, storage = globalThis.localStorage, onChange = () => {}, storageKey = STORAGE_KEY } = {}) {
    this.provider = provider;
    this.storage = storage;
    this.storageKey = storageKey;
    this.onChange = onChange;
    this.busy = false;
    this.currentPromise = null;
    this.progress = { uploadingTrackId: null, fraction: 0, message: '' };
    this.state = this._read();
  }

  _read() {
    try {
      const parsed = JSON.parse(this.storage?.getItem(this.storageKey) || 'null');
      if (parsed && typeof parsed === 'object') return { accountId: null, confirm: null, pending: null, ...parsed };
    } catch { /* ignore corrupt local state */ }
    return { accountId: null, confirm: null, pending: null };
  }

  _persist() {
    try { this.storage?.setItem(this.storageKey, JSON.stringify(this.state)); } catch { /* ignore quota/private mode */ }
    this.onChange(this);
  }

  _emitProgress(patch) {
    Object.assign(this.progress, patch);
    this.onChange(this);
  }

  async selectAccount(accountId) {
    if (this.busy) return false;
    if (this.state.accountId === accountId) return true;
    // A new destination revokes confirmation and abandons any prepared upload
    // session for the old account. A fresh idempotency key will be minted.
    this.state.accountId = accountId;
    this.state.confirm = null;
    this.state.pending = null;
    this.progress = { uploadingTrackId: null, fraction: 0, message: '' };
    this._persist();
    return true;
  }

  async setConfirmed(review, checked) {
    if (this.busy) return false;
    const digest = await reviewDigest(review);
    if (checked && review.accountId === this.state.accountId) {
      this.state.confirm = { digest, accountId: review.accountId, at: new Date().toISOString() };
    } else {
      this.state.confirm = null;
    }
    this._persist();
    return !!this.state.confirm;
  }

  async isConfirmedFor(review) {
    const digest = await reviewDigest(review);
    return !!(this.state.confirm && this.state.confirm.digest === digest && this.state.confirm.accountId === review.accountId && this.state.accountId === review.accountId);
  }

  async confirmationDigest(review) { return reviewDigest(review); }

  /** Explicitly abandon a finished/failed local attempt before a fresh mock run. */
  forgetAttempt() {
    if (this.busy) return false;
    this.state.confirm = null;
    this.state.pending = null;
    this.progress = { uploadingTrackId: null, fraction: 0, message: '' };
    this._persist();
    return true;
  }

  /** Call only after the member has checked the confirmation for this exact review. */
  async publish(reviewInput) {
    if (this.busy) return this.currentPromise;
    const review = normaliseReview(reviewInput);
    const digest = await reviewDigest(review);
    if (this.busy) return this.currentPromise;
    if (!this.state.accountId || this.state.accountId !== review.accountId) throw new ProviderError('account_unconfirmed', 'Choose and confirm the destination account first.');
    if (!this.state.confirm || this.state.confirm.digest !== digest || this.state.confirm.accountId !== review.accountId) throw new ProviderError('confirmation_required', 'The reviewed details changed or were not confirmed. Tick the confirmation for this exact account, artwork, order and groups.');
    let pending = this.state.pending;
    if (!pending || pending.accountId !== review.accountId || pending.reviewDigest !== digest) {
      pending = {
        idempotencyKey: `pub_${crypto.randomUUID()}`,
        accountId: review.accountId, reviewDigest: digest, phase: 'preparing', uploads: {}, lastError: '', playlistId: null,
      };
      this.state.pending = pending;
      this._emitProgress({ message: 'Preparing a publish attempt…' });
    }
    this._persist();
    this.busy = true;
    this.currentPromise = this._execute(review);
    try { return await this.currentPromise; }
    finally { this.busy = false; this.currentPromise = null; this._emitProgress({ uploadingTrackId: null, fraction: 0, message: '' }); }
  }

  _resultFor(pending, review, extra = {}) {
    return {
      outcome: 'recoverable', phase: pending.phase, idempotencyKey: pending.idempotencyKey,
      accountId: pending.accountId, title: review.title, ...extra,
    };
  }

  _markError(pending, error) {
    const known = error instanceof ProviderError;
    const retryable = known ? !!error.retryable : true;
    pending.lastError = error instanceof Error ? error.message : String(error);
    pending.lastCode = known ? error.code : 'unexpected';
    this._persist();
    return this._resultFor(pending, { title: this._lastTitle || '' }, { outcome: 'recoverable', retryable, code: pending.lastCode, message: pending.lastError, uploads: { ...pending.uploads } });
  }

  _success(pending, review, playlistId) {
    pending.phase = 'created';
    pending.playlistId = playlistId;
    pending.lastError = '';
    pending.lastCode = '';
    this.state.confirm = null;
    this._persist();
    return { outcome: 'success', phase: 'created', idempotencyKey: pending.idempotencyKey, accountId: pending.accountId, title: review.title, playlistId, uploads: { ...pending.uploads } };
  }

  async _execute(review) {
    const pending = this.state.pending;
    this._lastTitle = review.title;
    try {
      if (pending.phase === 'created') return this._success(pending, review, pending.playlistId);
      if (pending.phase === 'preparing') {
        this._emitProgress({ message: 'Preparing a publish attempt and idempotency key…' });
        const prepared = await this.provider.preparePublish(review, pending.idempotencyKey);
        pending.phase = 'uploading';
        for (const upload of prepared.uploads) pending.uploads[upload.trackId] = upload.status;
        if (prepared.status === 'created' && prepared.playlistId) return this._success(pending, review, prepared.playlistId);
        this._persist();
      }
      if (pending.phase === 'uploading') {
        for (const track of review.tracks) {
          if (pending.uploads[track.id] === 'complete') continue;
          if (pending.uploads[track.id] === 'expired') {
            this._emitProgress({ uploadingTrackId: track.id, fraction: 0, message: `Refreshing expired capability for track ${track.number}…` });
            await this.provider.refreshUpload(pending.idempotencyKey, track.id);
            pending.uploads[track.id] = 'pending';
            this._persist();
          }
          this._emitProgress({ uploadingTrackId: track.id, fraction: 0.05, message: `Uploading track ${track.number} of ${review.tracks.length}: ${track.title}` });
          try {
            await this.provider.uploadTrack(pending.idempotencyKey, track.id, {
              onProgress: (fraction) => this._emitProgress({ uploadingTrackId: track.id, fraction, message: `Uploading track ${track.number} of ${review.tracks.length}: ${track.title}` }),
            });
          } catch (error) {
            if (error instanceof ProviderError && error.code === 'capability_expired') pending.uploads[track.id] = 'expired';
            throw error;
          }
          pending.uploads[track.id] = 'complete';
          this._persist();
        }
        pending.phase = 'committing';
        this._persist();
      }
      if (pending.phase === 'unknown') {
        this._emitProgress({ message: 'Checking whether the mock playlist was already created…' });
        const reconciled = await this.provider.reconcile(pending.idempotencyKey);
        if (reconciled.status === 'created' && reconciled.playlistId) return this._success(pending, review, reconciled.playlistId);
        if (reconciled.uploads) {
          for (const upload of reconciled.uploads) pending.uploads[upload.trackId] = upload.status;
        }
        // Reconcile says no playlist exists for this key. Committing again is
        // safe: it uses the same key and the provider returns any existing one.
        pending.phase = 'committing';
        this._persist();
      }
      if (pending.phase === 'committing') {
        this._emitProgress({ message: 'Sending the reviewed publish with the same idempotency key…' });
        try {
          const result = await this.provider.commitPublish(pending.idempotencyKey);
          if (result?.status === 'created' && result.playlistId) return this._success(pending, review, result.playlistId);
          throw new ProviderError('unexpected_result', 'The provider did not return a created playlist.', { retryable: true, unknown: true });
        } catch (error) {
          if (error instanceof ProviderError && (error.unknown || error.code === 'response_lost')) {
            pending.phase = 'unknown';
            pending.lastError = error.message;
            pending.lastCode = error.code;
            this._persist();
            this._emitProgress({ message: 'Outcome unknown. Reconciling before any retry…' });
            try {
              const reconciled = await this.provider.reconcile(pending.idempotencyKey);
              if (reconciled.status === 'created' && reconciled.playlistId) return this._success(pending, review, reconciled.playlistId);
              // Not found: keep the unknown phase so the next explicit Retry
              // reconciles again, then may commit with the same key.
              return this._resultFor(pending, review, { retryable: true, code: 'outcome_unknown', message: 'The result could not be confirmed yet. Retry will reconcile again with the same idempotency key; it will not create a second publish.', uploads: { ...pending.uploads } });
            } catch (reconcileError) {
              return this._resultFor(pending, review, { retryable: true, code: reconcileError.code || 'reconcile_failed', message: reconcileError.message, uploads: { ...pending.uploads } });
            }
          }
          throw error;
        }
      }
      throw new Error(`Unhandled publish phase: ${pending.phase}`);
    } catch (error) {
      return this._markError(pending, error);
    }
  }
}
