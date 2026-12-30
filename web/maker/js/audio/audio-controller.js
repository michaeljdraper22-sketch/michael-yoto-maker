/*
 * Main-thread coordinator for local browser audio preparation.
 * Workers own WASM decoding/encoding; IndexedDB holds records and OPFS holds
 * finished audio. No source or output media leaves this browser.
 */

import {
  AUDIO_SETTINGS, LIMITS, buildAudioPlan, regroupAfterEncoding, formatDuration,
} from './rules.js';
import {
  saveJob, getJob, deleteJob, activeAudioJobId, setActiveAudioJobId,
  getTrackFile, listTrackFiles, removeTrackFile, clearJobMedia, clearAllTemporaryAudio,
  temporaryAudioUsage, storageEstimate, persistAudioStorage, downloadBlob,
} from './store.js';

const workerUrl = new URL('./mp3-worker.js', import.meta.url);
const rand = () => (crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(36).slice(2)}`);

export class AudioJobController {
  constructor(onChange = () => {}) {
    this.onChange = onChange;
    this.job = null;
    this.files = new Map(); // bound File objects for this tab only
    this.workers = new Map(); // sourceId -> Worker
    this.runtime = { running: false, startedAt: 0, sourceStats: new Map(), error: null, note: '', busy: false };
    this.runPromise = null;
    this.resolveRun = null;
    this.cancelRequested = false;
    this.pump = null;
    this.startRetries = new Map();
    this.retrying = new Set();
  }

  emit() {
    this.onChange(this);
  }

  _setRuntime(patch) {
    Object.assign(this.runtime, patch);
    this.emit();
  }

  _progressObject() {
    const r = this.runtime;
    const job = this.job;
    if (!job) return null;
    const doneFrames = job.tracks.filter((t) => t.status === 'done').reduce((n, t) => n + t.plannedOutputFrames, 0);
    let activeFrames = 0;
    let measuring = false;
    let verifying = false;
    for (const stat of r.sourceStats.values()) {
      if (stat.state === 'finished') continue;
      if (/Measuring|Balancing|Preserving/.test(stat.stage || '') && !/Encoding|Verifying/.test(stat.stage || '')) measuring = true;
      if (/Verifying|output/.test(stat.stage || '')) verifying = true;
      if (stat.stage === 'Encoding' && Number.isFinite(stat.processed)) activeFrames += Math.min(stat.processed, stat.total || Infinity);
    }
    const totalFrames = job.tracks.reduce((n, t) => n + t.plannedOutputFrames, 0) || 1;
    let processedFrames = Math.min(totalFrames, doneFrames + activeFrames);
    const elapsedSeconds = r.startedAt ? (performance.now() - r.startedAt) / 1000 : 0;
    let phase = 'Waiting';
    if (r.running) {
      if (verifying) phase = 'Verifying outputs';
      else if (measuring) phase = 'Measuring loudness';
      else if (activeFrames > 0 || [...r.sourceStats.values()].some((s) => s.stage === 'Encoding')) phase = 'Encoding';
      else phase = 'Preparing workers';
      // While the worker is still measuring, show completed-track share rather
      // than pretending unmeasured audio is encoded.
      processedFrames = Math.min(totalFrames, doneFrames + activeFrames);
    } else if (job.status === 'ready') processedFrames = totalFrames;
    const speed = elapsedSeconds > 0 ? processedFrames / 44100 / elapsedSeconds : 0;
    const remainingSeconds = speed > 0 ? Math.max(0, (totalFrames - processedFrames) / 44100 / speed) : null;
    return {
      phase, processedFrames, totalFrames, fraction: totalFrames ? processedFrames / totalFrames : 0,
      elapsedSeconds, speed, remainingSeconds,
      completedBytes: job.tracks.filter((t) => t.status === 'done').reduce((n, t) => n + (t.size || 0), 0),
      doneTracks: job.tracks.filter((t) => t.status === 'done').length,
      activeSources: [...r.sourceStats.values()].filter((s) => s.state === 'running').map((s) => ({ ...s })),
    };
  }

  async loadActive() {
    const id = activeAudioJobId();
    if (!id) { this.emit(); return; }
    const job = await getJob(id);
    if (!job) { setActiveAudioJobId(null); this.emit(); return; }
    // A tab closed mid-run cannot keep its workers. Completed tracks remain;
    // unfinished tracks become pending and require reselecting the source.
    if (job.status === 'running') {
      job.status = 'paused';
      job.updatedAt = new Date().toISOString();
      await saveJob(job);
    }
    for (const track of job.tracks) {
      if (track.status !== 'done') continue;
      try {
        const file = await getTrackFile(job.id, track.id);
        if (file.size !== track.size) {
          track.status = 'pending';
          delete track.size; delete track.sha256; delete track.verifiedFrames; delete track.duration;
        }
      } catch {
        track.status = 'pending';
        delete track.size; delete track.sha256; delete track.verifiedFrames; delete track.duration;
      }
    }
    this.job = job;
    this.files.clear();
    await saveJob(job);
    this.emit();
  }

  async startNewJob({ title = 'Untitled audiobook', author = '' } = {}) {
    if (this.runtime.running) return false;
    const now = new Date().toISOString();
    const job = {
      id: `audio-${Date.now()}-${rand().slice(0, 8)}`,
      schema: 'toyo-maker-audio-job/1',
      title, author, comment: '',
      createdAt: now, updatedAt: now,
      status: 'planned', sources: {}, sourceOrder: [],
      tracks: [], forecast: [], settings: { ...AUDIO_SETTINGS },
    };
    this.job = job;
    this.files.clear();
    this.runtime = { running: false, startedAt: 0, sourceStats: new Map(), error: null, note: '', busy: false };
    setActiveAudioJobId(job.id);
    await saveJob(job);
    this.emit();
    return true;
  }

  async deleteCurrentJob({ removeMedia = true } = {}) {
    if (this.runtime.running) this.cancel();
    if (!this.job) return;
    const id = this.job.id;
    if (removeMedia) await clearJobMedia(id);
    await deleteJob(id);
    if (activeAudioJobId() === id) setActiveAudioJobId(null);
    this.job = null;
    this.files.clear();
    this.runtime = { running: false, startedAt: 0, sourceStats: new Map(), error: null, note: '', busy: false };
    this.emit();
  }

  _probeOne(sourceId, file, onStatus) {
    return new Promise((resolve, reject) => {
      let worker;
      try { worker = new Worker(workerUrl, { type: 'module' }); } catch (error) { reject(error); return; }
      const finish = (fn, value) => { try { worker.terminate(); } catch { /* ignore */ } fn(value); };
      worker.onmessage = (event) => {
        const message = event.data;
        if (message.type === 'probe-done') finish(resolve, message.info);
        else if (message.type === 'probe-progress') onStatus?.(message);
        else if (message.type === 'status') onStatus?.(message);
        else if (message.type === 'error') finish(reject, new Error(message.message || 'Could not read this MP3.'));
      };
      worker.onerror = (event) => finish(reject, new Error(event.message || 'Audio worker failed to start.'));
      worker.postMessage({ type: 'probe', sourceId, file });
    });
  }

  async _probeOneWithRetry(sourceId, file, onStatus) {
    let lastError;
    for (let attempt = 1; attempt <= 4; attempt += 1) {
      try { return await this._probeOne(sourceId, file, onStatus); }
      catch (error) {
        lastError = error;
        // Browsers can transiently refuse a new module worker while many
        // recently terminated ones are still being reclaimed. Retry the same
        // read-only probe; never mislabel an accepted source as unsupported.
        if (attempt < 4) await new Promise((resolve) => setTimeout(resolve, 180 * attempt));
      }
    }
    throw lastError;
  }

  /**
   * Probe newly picked local files and either add them to a new plan or bind
   * them to sources of a paused job after verifying full SHA-256 identity.
   */
  async addFiles(fileList) {
    if (this.runtime.running) return { accepted: [], rejected: [{ name: '', error: 'Wait for conversion to finish or cancel first.' }] };
    const files = [...fileList];
    if (!files.length) return { accepted: [], rejected: [] };
    if (!this.job) await this.startNewJob();
    this.runtime.busy = true;
    this.runtime.note = 'Reading local MP3 headers and calculating source identity…';
    this.emit();
    const accepted = [];
    const rejected = [];
    try {
      if (['ready', 'paused'].includes(this.job.status) && Object.keys(this.job.sources).length > 0 && this.job.status === 'ready') {
        return { accepted: [], rejected: files.map((f) => ({ name: f.name, error: 'This audiobook is already prepared. Start a new audiobook to add a different recording.' })) };
      }
      const resumeMode = ['paused', 'cancelled', 'error'].includes(this.job.status) && Object.keys(this.job.sources).length > 0;
      for (const file of files) {
        const temporaryId = `probe-${rand()}`;
        try {
          if (!/\.mp3$/i.test(file.name) && file.type !== 'audio/mpeg') {
            throw new Error('Only prepared MP3 files are supported in this proof. Export WAV/M4A/M4B/FLAC to MP3 first.');
          }
          const info = await this._probeOneWithRetry(temporaryId, file, (p) => {
            if (p.totalBytes) this._setRuntime({ note: `Fingerprinting ${file.name}: ${Math.round((p.bytes / p.totalBytes) * 100)}%` });
          });
          if (resumeMode) {
            const match = Object.values(this.job.sources).find((s) =>
              s.sha256 === info.sha256 && s.fileSize === info.fileSize &&
              this.job.tracks.some((t) => t.sourceId === s.id && t.status !== 'done'));
            if (!match) throw new Error('This recording does not match a source still pending in the paused job. Nothing was replaced.');
            this.files.set(match.id, file);
            accepted.push({ sourceId: match.id, fileName: file.name, resumed: true });
          } else {
            if (Object.values(this.job.sources).some((s) => s.sha256 === info.sha256 && s.fileSize === info.fileSize)) {
              throw new Error('This exact recording is already in the plan.');
            }
            const id = `src-${rand()}`;
            const source = {
              ...info, id, sourceId: id,
              title: titleFromFileName(file.name),
              importedAt: new Date().toISOString(),
            };
            this.job.sources[id] = source;
            this.job.sourceOrder.push(id);
            this.files.set(id, file);
            accepted.push({ sourceId: id, fileName: file.name, resumed: false });
          }
        } catch (error) {
          rejected.push({ name: file.name, error: error instanceof Error ? error.message : String(error) });
        }
      }
      if (!resumeMode && accepted.length) {
        this._rebuildPlan();
        this.job.status = 'planned';
        await persistAudioStorage();
      }
      this.job.updatedAt = new Date().toISOString();
      await saveJob(this.job);
    } finally {
      this.runtime.busy = false;
      this.runtime.note = rejected.length
        ? rejected.map((r) => `${r.name}: ${r.error}`).join(' ')
        : accepted.some((a) => a.resumed) ? 'Recording identity matched. Ready to resume unfinished tracks.' : '';
      this.emit();
    }
    return { accepted, rejected };
  }

  _rebuildPlan() {
    const sources = this.job.sourceOrder.map((id) => this.job.sources[id]);
    const plan = buildAudioPlan(sources, AUDIO_SETTINGS);
    // Keep only tracks whose media already exists if this is a full rebuild;
    // in the normal path there are no completed tracks yet.
    this.job.tracks = plan.tracks;
    this.job.forecast = plan.forecast;
    this.job.planIssues = plan.issues;
    this.job.settings = plan.settings;
    this.job.totalFrames = plan.totalFrames;
    this.job.totalDuration = plan.totalDuration;
    this.job.estimatedBytes = plan.estimatedBytes;
    this.job.limitsStatus = plan.limitsStatus;
  }

  async renameSource(sourceId, title) {
    if (!this.job || this.runtime.running) return;
    if (this.job.tracks.some((t) => t.status === 'done')) return;
    const source = this.job.sources[sourceId];
    if (!source) return;
    source.title = String(title || '').trim() || titleFromFileName(source.fileName);
    this._rebuildPlan();
    this.job.updatedAt = new Date().toISOString();
    await saveJob(this.job);
    this.emit();
  }

  async updateMeta(patch) {
    if (!this.job) return;
    for (const key of ['title', 'author', 'comment']) {
      if (typeof patch[key] === 'string') this.job[key] = patch[key];
    }
    this.job.updatedAt = new Date().toISOString();
    await saveJob(this.job);
    this.emit();
  }

  /** Remove completed tracks from the plan order with up/down (before conversion only). */
  async moveSource(sourceId, direction) {
    if (!this.job || this.runtime.running) return;
    if (this.job.tracks.some((t) => t.status === 'done')) return;
    const order = this.job.sourceOrder;
    const i = order.indexOf(sourceId);
    const j = i + direction;
    if (i < 0 || j < 0 || j >= order.length) return;
    [order[i], order[j]] = [order[j], order[i]];
    this._rebuildPlan();
    await saveJob(this.job);
    this.emit();
  }

  async removeSource(sourceId) {
    if (!this.job || this.runtime.running) return;
    if (this.job.tracks.some((t) => t.status === 'done')) return;
    this.job.sourceOrder = this.job.sourceOrder.filter((id) => id !== sourceId);
    delete this.job.sources[sourceId];
    this.files.delete(sourceId);
    this._rebuildPlan();
    await saveJob(this.job);
    this.emit();
  }

  _workerFor(sourceId, task) {
    return new Promise((resolve, reject) => {
      let worker;
      try { worker = new Worker(workerUrl, { type: 'module' }); } catch (error) { reject(error); return; }
      let settled = false;
      const settle = (fn, value) => { if (settled) return; settled = true; this.workers.delete(sourceId); try { worker.terminate(); } catch { /* ignore */ } fn(value); };
      this.workers.set(sourceId, worker);
      const previous = this.runtime.sourceStats.get(sourceId);
      this.runtime.sourceStats.set(sourceId, { ...(previous || {}), state: 'running', stage: 'Starting worker', detail: task.info.fileName, processed: 0, total: task.info.totalSourceFrames });
      worker.onmessage = async (event) => {
        const message = event.data;
        if (message.type === 'progress' || message.type === 'status') {
          const stat = this.runtime.sourceStats.get(sourceId) || {};
          if (message.stage) stat.stage = message.stage;
          if (message.detail) stat.detail = message.detail;
          if (Number.isFinite(message.processed)) stat.processed = message.processed;
          if (Number.isFinite(message.total)) stat.total = message.total;
          stat.trackId = message.trackId || stat.trackId;
          this.runtime.sourceStats.set(sourceId, stat);
          this.emit();
        } else if (message.type === 'track-done') {
          const track = this.job.tracks.find((t) => t.id === message.result.trackId);
          if (track) {
            Object.assign(track, message.result, { status: 'done' });
            const stat = this.runtime.sourceStats.get(sourceId) || {};
            stat.doneCount = (stat.doneCount || 0) + 1;
            const encoded = this.job.tracks.filter((t) => t.sourceId === sourceId && t.status === 'done').reduce((n, t) => n + t.plannedOutputFrames, 0);
            stat.processed = encoded;
            stat.total = this.job.tracks.filter((t) => t.sourceId === sourceId).reduce((n, t) => n + t.plannedOutputFrames, 0);
            this.runtime.sourceStats.set(sourceId, stat);
            this.job.updatedAt = new Date().toISOString();
            await saveJob(this.job);
            this.emit();
          }
        } else if (message.type === 'done') {
          const stat = this.runtime.sourceStats.get(sourceId) || {};
          stat.state = 'finished'; stat.stage = 'Finished'; stat.processed = stat.total;
          this.runtime.sourceStats.set(sourceId, stat);
          settle(resolve, message);
        } else if (message.type === 'error') {
          settle(reject, new Error(message.message || 'Audio worker failed'));
        }
      };
      worker.onerror = (event) => settle(reject, new Error(`Audio worker could not start${event.message ? `: ${event.message}` : ''}`));
      worker.postMessage({ type: 'run', ...task });
    });
  }

  async _pumpQueue() {
    if (!this.runtime.running || this.cancelRequested) return;
    const concurrency = Math.min(6, Math.max(1, (navigator.hardwareConcurrency || 4) - 2));
    const pendingSources = this.job.sourceOrder.filter((id) =>
      this.job.tracks.some((t) => t.sourceId === id && t.status !== 'done') && !this.workers.has(id) && !this.retrying.has(id));
    let cursor = this.pump || 0;
    while (this.workers.size < concurrency && pendingSources.length) {
      const sourceId = pendingSources.shift();
      if (!sourceId || this.workers.has(sourceId) || this.cancelRequested) continue;
      const file = this.files.get(sourceId);
      const info = this.job.sources[sourceId];
      const tracks = this.job.tracks.filter((t) => t.sourceId === sourceId && t.status !== 'done');
      if (!file || !info) {
        this._fail(new Error(`Reselect source “${info?.fileName || sourceId}” before resuming; it is not kept after a tab closes.`));
        return;
      }
      if (this.job.tracks.some((t) => t.sourceId === sourceId && t.status === 'error')) {
        for (const t of this.job.tracks) if (t.sourceId === sourceId && t.status === 'error') t.status = 'pending';
      }
      const task = {
        job: {
          id: this.job.id, title: this.job.title, author: this.job.author, comment: this.job.comment,
          totalTracks: this.job.tracks.length,
        },
        source: { id: sourceId }, info, tracks, file,
      };
      this._workerFor(sourceId, task).then((message) => {
        this.emit();
      }).catch((error) => {
        if (this.cancelRequested) return;
        const message = error instanceof Error ? error.message : String(error);
        const attempts = this.startRetries.get(sourceId) || 0;
        if (/could not start|failed to start|worker crashed/i.test(message) && attempts < 5) {
          // Chrome can transiently refuse to instantiate a fresh module worker
          // while recently terminated ones are still being reclaimed. Nothing
          // from this attempt was accepted, so retrying the same source is safe.
          this.startRetries.set(sourceId, attempts + 1);
          this.retrying.add(sourceId);
          const stat = this.runtime.sourceStats.get(sourceId) || {};
          stat.state = 'queued'; stat.stage = 'Retrying local worker'; stat.detail = `Browser briefly refused a new worker for ${task.info.fileName} — retry ${attempts + 1}/5`;
          this.runtime.sourceStats.set(sourceId, stat);
          this.emit();
          setTimeout(() => {
            this.retrying.delete(sourceId);
            if (this.runtime.running && !this.cancelRequested) { this._pumpQueue(); this._checkDone(); }
          }, 280 * (attempts + 1));
        } else {
          this._fail(error);
        }
      }).finally(() => {
        this.emit();
        if (this.runtime.running && !this.cancelRequested) this._checkDone();
      });
    }
    this.pump = null;
    this.emit();
  }

  _checkDone() {
    if (!this.runtime.running || this.cancelRequested) return;
    const unfinished = this.job.sourceOrder.some((id) => this.job.tracks.some((t) => t.sourceId === id && t.status !== 'done'));
    const waitingSources = this.job.sourceOrder.some((id) => this.job.tracks.some((t) => t.sourceId === id && t.status !== 'done') && !this.workers.has(id));
    if (waitingSources) {
      // A worker slot opened; fill it from the waiting sources.
      this._pumpQueue();
      return;
    }
    if (!unfinished && this.workers.size === 0) this._finish();
  }

  async _finish() {
    if (!this.runtime.running) return;
    this.runtime.running = false;
    this.job.status = 'ready';
    this.job.updatedAt = new Date().toISOString();
    this.job.finalCards = regroupAfterEncoding(this.job);
    await saveJob(this.job);
    this.emit();
    if (this.resolveRun) this.resolveRun({ status: 'ready' });
    this.resolveRun = null;
    this.runPromise = null;
  }

  async _fail(error) {
    if (!this.runtime.running) return;
    this.cancelRequested = true;
    for (const worker of this.workers.values()) { try { worker.terminate(); } catch { /* ignore */ } }
    this.workers.clear();
    this.runtime.running = false;
    this.job.status = 'error';
    this.job.lastError = error instanceof Error ? error.message : String(error);
    this.job.updatedAt = new Date().toISOString();
    await saveJob(this.job);
    this.emit();
    // A failed/terminated worker can take a moment to release its sync access
    // handle. Keep retrying removal of unfinished outputs so a recoverable
    // write error (for example quota) does not leave a stale partial file.
    this._cleanupPartials(this.job.id, this.job.tracks.filter((t) => t.status !== 'done').map((t) => t.id)).catch(() => {});
    if (this.resolveRun) this.resolveRun({ status: 'error', error: this.job.lastError });
    this.resolveRun = null;
    this.runPromise = null;
  }

  async run() {
    if (!this.job) throw new Error('Add at least one MP3 chapter first.');
    if (this.runtime.running) return this.runPromise;
    if (!this.job.tracks.length) throw new Error('No readable chapters are in the plan.');
    if (this.job.status === 'ready') return { status: 'ready' };
    const missing = this.job.sourceOrder.filter((id) => this.job.tracks.some((t) => t.sourceId === id && t.status !== 'done') && !this.files.has(id));
    if (missing.length) {
      throw new Error(`Reselect the source recording${missing.length > 1 ? 's' : ''} for the unfinished chapters.`);
    }
    this.cancelRequested = false;
    this.startRetries.clear();
    this.retrying.clear();
    this.runtime.running = true;
    this.runtime.startedAt = performance.now();
    this.runtime.error = null;
    this.runtime.sourceStats = new Map();
    this.job.status = 'running';
    this.job.lastError = '';
    for (const track of this.job.tracks) {
      if (track.status === 'error') track.status = 'pending';
    }
    await saveJob(this.job);
    this.emit();
    this.runPromise = new Promise((resolve) => { this.resolveRun = resolve; });
    this._pumpQueue();
    return this.runPromise;
  }

  cancel() {
    if (!this.runtime.running) return;
    this.cancelRequested = true;
    for (const worker of this.workers.values()) { try { worker.terminate(); } catch { /* ignore */ } }
    this.workers.clear();
    this.runtime.running = false;
    this.job.status = 'cancelled';
    this.job.updatedAt = new Date().toISOString();
    saveJob(this.job).catch(() => {});
    this.emit();
    if (this.resolveRun) this.resolveRun({ status: 'cancelled' });
    this.resolveRun = null;
    this.runPromise = null;
    // Remove partial media left by terminated workers; completed track files
    // have matching recorded sizes and are deliberately kept.
    this._cleanupPartials(this.job.id, this.job.tracks.filter((t) => t.status !== 'done').map((t) => t.id)).then(() => this.emit()).catch(() => {});
  }

  /**
   * Terminated workers release OPFS sync handles asynchronously. Retry for a
   * few seconds instead of treating a temporarily locked partial as cleaned.
   * Finished verified tracks are never included in trackIds.
   */
  async _cleanupPartials(jobId, trackIds) {
    let remaining = [...trackIds];
    for (let attempt = 0; attempt < 40 && remaining.length; attempt += 1) {
      const still = [];
      for (const trackId of remaining) {
        try {
          await removeTrackFile(jobId, trackId);
        } catch (error) {
          // NotFound is already handled as success by removeTrackFile.
          still.push(trackId);
        }
      }
      remaining = still;
      if (remaining.length) await new Promise((resolve) => setTimeout(resolve, 100));
    }
    if (remaining.length) console.warn(`TOYO Maker could not remove ${remaining.length} locked partial OPFS file(s): ${remaining.join(', ')}`);
    return remaining.length === 0;
  }

  async exportTrack(trackId) {
    if (!this.job) return;
    const track = this.job.tracks.find((t) => t.id === trackId && t.status === 'done');
    if (!track) throw new Error('That track is not finished yet.');
    downloadBlob(await getTrackFile(this.job.id, trackId), track.outputName);
  }

  async temporaryUsage() {
    return { ...(await temporaryAudioUsage()), ...(await storageEstimate()) };
  }

  async cleanupCurrent({ resetStatuses = true } = {}) {
    if (!this.job) return false;
    if (this.runtime.running) this.cancel();
    await clearJobMedia(this.job.id);
    if (resetStatuses) {
      for (const track of this.job.tracks) {
        track.status = 'pending';
        for (const key of ['size', 'sha256', 'verifiedFrames', 'verifiedSampleRate', 'duration', 'verifiedLufs', 'verifiedPeakDb', 'framesMatch', 'preserved', 'originalLufs', 'originalPeakDb', 'gainDb', 'useLimiter', 'maxAttenuationDb', 'limitedSamples', 'preEncodeLufs', 'preEncodePeakDb', 'reason']) delete track[key];
      }
      this.job.status = 'planned';
      this.job.forecast = buildAudioPlan(this.job.sourceOrder.map((id) => this.job.sources[id]), AUDIO_SETTINGS).forecast;
      this.job.updatedAt = new Date().toISOString();
      await saveJob(this.job);
    }
    this.emit();
    return true;
  }

  async cleanupAll() {
    if (this.runtime.running) this.cancel();
    const count = await clearAllTemporaryAudio();
    if (this.job) {
      for (const track of this.job.tracks) {
        track.status = 'pending';
        for (const key of ['size', 'sha256', 'verifiedFrames', 'verifiedSampleRate', 'duration', 'verifiedLufs', 'verifiedPeakDb', 'framesMatch', 'preserved', 'originalLufs', 'originalPeakDb', 'gainDb', 'useLimiter', 'maxAttenuationDb', 'limitedSamples', 'preEncodeLufs', 'preEncodePeakDb', 'reason']) delete track[key];
      }
      if (this.job.tracks.length) {
        this.job.status = 'planned';
        this.job.forecast = buildAudioPlan(this.job.sourceOrder.map((id) => this.job.sources[id]), AUDIO_SETTINGS).forecast;
      }
      await saveJob(this.job);
    }
    this.emit();
    return count;
  }

  /** Return tracks grouped by card only if every track has verified output. */
  reviewModel() {
    if (!this.job || this.job.status !== 'ready') return null;
    return {
      title: this.job.title, author: this.job.author,
      tracks: this.job.tracks.map((t) => ({
        id: t.id, number: t.number, title: t.title, duration: t.duration, size: t.size,
        sha256: t.sha256, verifiedLufs: t.verifiedLufs, preserved: !!t.preserved,
      })),
      cards: this.job.finalCards || regroupAfterEncoding(this.job),
    };
  }
}

export function titleFromFileName(name) {
  return String(name || 'Untitled chapter')
    .replace(/\.[^.]+$/, '')
    .replace(/^\d+\s*[-_.]\s*/, '')
    .replace(/[_]+/g, ' ')
    .replace(/\s+/g, ' ')
    .trim() || 'Untitled chapter';
}

export function describeLimits() {
  return `${formatDuration(LIMITS.trackMaxSeconds)} / ${Math.round(LIMITS.trackMaxBytes / 1024 / 1024)} MiB per track; ${LIMITS.cardMaxTracks} tracks / ${Math.round(LIMITS.cardMaxBytes / 1024 / 1024)} MiB per card. Provisional baseline.`;
}
