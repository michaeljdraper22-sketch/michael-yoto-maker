/*
 * Streaming loudness measurement, gain and peak limiting for the browser proof.
 * Pure JavaScript (no DOM), so Node unit tests can compare it with pyloudnorm
 * and ffmpeg ebur128. All processing is bounded to the incoming chunk.
 */

import { AUDIO_SETTINGS } from './rules.js';

export const TARGET_LUFS = AUDIO_SETTINGS.targetLufs;
export const CEILING_DB = AUDIO_SETTINGS.ceilingDb;

function biquadDeMan(rate) {
  // BS.1770 K-weighting using the De Man / pyloudnorm filter design.
  const shelf = { G: 3.99984385397, Q: 0.7071752369554193, fc: 1681.9744509555319 };
  const K = Math.tan(Math.PI * shelf.fc / rate);
  const Vh = Math.pow(10, shelf.G / 20);
  const Vb = Math.pow(Vh, 0.499666774155);
  const a0 = 1 + K / shelf.Q + K * K;
  const shelfB = [(Vh + Vb * K / shelf.Q + K * K) / a0, 2 * (K * K - Vh) / a0, (Vh - Vb * K / shelf.Q + K * K) / a0];
  const shelfA = [1, 2 * (K * K - 1) / a0, (1 - K / shelf.Q + K * K) / a0];

  const hp = { Q: 0.5003270373253953, fc: 38.13547087613982 };
  const K2 = Math.tan(Math.PI * hp.fc / rate);
  const hpA0 = 1 + K2 / hp.Q + K2 * K2;
  const highPassB = [1, -2, 1];
  const highPassA = [1, 2 * (K2 * K2 - 1) / hpA0, (1 - K2 / hp.Q + K2 * K2) / hpA0];
  return { shelfB, shelfA, highPassB, highPassA };
}

export const K_WEIGHTING_44100 = biquadDeMan(44100);

/**
 * BS.1770-style integrated gated loudness for mono 44.1 kHz chunks.
 * 400 ms blocks, 75% overlap, absolute -70 LUFS and relative -10 LU gates.
 */
export class LoudnessMeter {
  constructor(sampleRate = 44100) {
    this.sampleRate = sampleRate;
    const c = biquadDeMan(sampleRate);
    this.c = c;
    this.shelf = { x1: 0, x2: 0, y1: 0, y2: 0 };
    this.highPass = { x1: 0, x2: 0, y1: 0, y2: 0 };
    this.blockSamples = Math.round(0.4 * sampleRate);
    this.hopSamples = Math.round(0.1 * sampleRate);
    this.binSamples = this.hopSamples;
    this.binIndex = 0;
    this.binEnergy = 0;
    this.bins = [];
    this.sampleCount = 0;
    this.totalEnergy = 0;
  }

  _filter(x, state, b, a) {
    const y = b[0] * x + b[1] * state.x1 + b[2] * state.x2 - a[1] * state.y1 - a[2] * state.y2;
    state.x2 = state.x1; state.x1 = x; state.y2 = state.y1; state.y1 = y;
    return y;
  }

  process(samples) {
    const { shelfB, shelfA, highPassB, highPassA } = this.c;
    for (let i = 0; i < samples.length; i += 1) {
      const x = samples[i];
      if (x !== x) continue; // NaN is not valid programme
      const s1 = this._filter(x, this.shelf, shelfB, shelfA);
      const y = this._filter(s1, this.highPass, highPassB, highPassA);
      const e = y * y;
      this.binEnergy += e;
      this.totalEnergy += e;
      this.binIndex += 1;
      this.sampleCount += 1;
      if (this.binIndex === this.binSamples) {
        this.bins.push(this.binEnergy);
        this.binEnergy = 0;
        this.binIndex = 0;
      }
    }
    return this;
  }

  finish() {
    const sampleRate = this.sampleRate;
    const binsPerBlock = 4;
    const fullBins = Math.floor(this.sampleCount / this.hopSamples);
    const blockEnergies = [];
    // Each 400 ms block at a 100 ms hop spans four complete 100 ms bins.
    // pyloudnorm uses round(((T-0.4)/(0.1))+1) blocks; for exact 100 ms bins
    // this is the same as the last complete four-bin window.
    const numBlocks = Math.max(0, fullBins - binsPerBlock + 1);
    for (let j = 0; j < numBlocks; j += 1) {
      let e = 0;
      for (let k = 0; k < binsPerBlock; k += 1) e += this.bins[j + k];
      blockEnergies.push(e / (0.4 * sampleRate));
    }
    // Shorter-than-400ms clips have no gated block. Report their ungated level
    // as a clearly flagged approximation so the UI never pretends it measured
    // a valid programme loudness.
    if (!blockEnergies.length) {
      if (!this.sampleCount || this.totalEnergy === 0) return { lufs: -Infinity, blocks: 0, shortClip: true };
      const z = this.totalEnergy / this.sampleCount;
      return { lufs: -0.691 + 10 * Math.log10(z), blocks: 0, shortClip: true };
    }
    const absZ = Math.pow(10, (-70 + 0.691) / 10);
    const aboveAbs = blockEnergies.filter((z) => z >= absZ);
    if (!aboveAbs.length) return { lufs: -Infinity, blocks: numBlocks, shortClip: false };
    const absMean = aboveAbs.reduce((a, b) => a + b, 0) / aboveAbs.length;
    const relZ = absMean * 0.1; // 10 LU below the absolute-gated mean
    const gated = blockEnergies.filter((z) => z >= absZ && z > relZ);
    if (!gated.length) return { lufs: -Infinity, blocks: numBlocks, shortClip: false };
    const mean = gated.reduce((a, b) => a + b, 0) / gated.length;
    return { lufs: -0.691 + 10 * Math.log10(mean), blocks: numBlocks, shortClip: false };
  }
}

export function peakDb(samples) {
  let peak = 0;
  for (let i = 0; i < samples.length; i += 1) {
    const a = Math.abs(samples[i]);
    if (a > peak) peak = a;
  }
  return peak > 0 ? 20 * Math.log10(peak) : -Infinity;
}

/**
 * Look-ahead peak limiter. The returned samples have the same count as the
 * input once flush() has been called. It is a sample-peak safety limiter, not
 * a claim of true-peak compliance; encoded outputs are measured after decode.
 */
export class LookaheadLimiter {
  constructor({ ceiling = Math.pow(10, CEILING_DB / 20), sampleRate = 44100, lookaheadMs = 5, releaseMs = 80 } = {}) {
    this.ceiling = ceiling;
    this.lookahead = Math.max(1, Math.round(sampleRate * lookaheadMs / 1000));
    this.window = this.lookahead + 1;
    this.release = 1 - Math.exp(-1 / (sampleRate * releaseMs / 1000));
    // Ring buffers and an O(1)-amortized monotonic deque for the sliding
    // minimum of required attenuation across the look-ahead window.
    this.req = new Float32Array(this.window);
    this.delayed = new Float32Array(this.window);
    this.dequeIdx = new Uint32Array(this.window + 1);
    this.dequeSlot = new Uint32Array(this.window + 1);
    this.head = 0;
    this.dcount = 0;
    this.k = 0;
    this.env = 1;
    this.total = 0;
    this.limitedSamples = 0;
    this.maxAttenuationDb = 0;
  }

  _step(sample) {
    const W = this.window;
    const k = this.k;
    const slot = k % W;
    const abs = Math.abs(sample);
    const req = abs > this.ceiling ? this.ceiling / abs : 1;
    // Drop indices that have left the window before reusing this ring slot.
    while (this.dcount && this.dequeIdx[this.head] + W <= k) {
      this.head = (this.head + 1) % (W + 1);
      this.dcount -= 1;
    }
    // Monotonic increasing deque of required gains.
    while (this.dcount) {
      const tail = (this.head + this.dcount - 1) % (W + 1);
      if (this.req[this.dequeSlot[tail]] <= req) break;
      this.dcount -= 1;
    }
    const tail = (this.head + this.dcount) % (W + 1);
    this.dequeIdx[tail] = k;
    this.dequeSlot[tail] = slot;
    this.dcount += 1;
    this.req[slot] = req;
    let y = null;
    if (k >= this.lookahead) {
      const readSlot = (k - this.lookahead) % W;
      const delayedSample = this.delayed[readSlot];
      const target = this.req[this.dequeSlot[this.head]];
      this.env = Math.min(target, this.env + (1 - this.env) * this.release);
      y = delayedSample * this.env;
      if (this.env < 0.999999) {
        this.limitedSamples += 1;
        const db = -20 * Math.log10(this.env);
        if (db > this.maxAttenuationDb) this.maxAttenuationDb = db;
      }
      this.total += 1;
    }
    this.delayed[slot] = sample;
    this.k += 1;
    return y;
  }

  /** Process a Float32Array, returning a new Float32Array of the same size. */
  process(input) {
    // A zero-length result is possible while the look-ahead buffer fills.
    const out = new Float32Array(input.length);
    let o = 0;
    for (let i = 0; i < input.length; i += 1) {
      const y = this._step(input[i]);
      if (y !== null) out[o++] = y;
    }
    return out.subarray(0, o);
  }

  /** Flush the look-ahead delay, returning exactly the remaining samples. */
  flush() {
    const remaining = Math.max(0, this.k - this.total);
    const out = new Float32Array(remaining);
    let o = 0;
    let guard = 0;
    while (o < remaining && guard < this.lookahead + 2) {
      const y = this._step(0);
      if (y !== null) out[o++] = y;
      guard += 1;
    }
    return out;
  }
}

/** Apply static gain and optionally the limiter. Streaming, chunk-boundary safe. */
export class GainStage {
  constructor(gainDb, useLimiter, ceilingDb = CEILING_DB) {
    this.gain = Math.pow(10, gainDb / 20);
    this.useLimiter = useLimiter;
    this.limiter = useLimiter ? new LookaheadLimiter({ ceiling: Math.pow(10, ceilingDb / 20) }) : null;
    this.emitted = 0;
  }

  process(input) {
    const scaled = new Float32Array(input.length);
    for (let i = 0; i < input.length; i += 1) scaled[i] = input[i] * this.gain;
    const out = this.useLimiter ? this.limiter.process(scaled) : scaled;
    this.emitted += out.length;
    return out;
  }

  flush() {
    if (!this.useLimiter) return new Float32Array(0);
    const out = this.limiter.flush();
    this.emitted += out.length;
    return out;
  }
}

/**
 * Decide gain and whether the limiter is needed from a raw measurement.
 * Static gain is preferred when predicted peaks stay under the ceiling.
 */
export function chooseGain(rawLufs, rawPeakDb, targetLufs = TARGET_LUFS, ceilingDb = CEILING_DB) {
  if (!Number.isFinite(rawLufs)) return { gainDb: 0, useLimiter: false, reason: 'Silent or unmeasurable programme; left unchanged.' };
  const gainDb = targetLufs - rawLufs;
  const predictedPeak = rawPeakDb + gainDb;
  if (predictedPeak <= ceilingDb) {
    return { gainDb, useLimiter: false, reason: `Static gain ${gainDb.toFixed(2)} dB reaches ${targetLufs.toFixed(1)} LUFS; predicted peak ${predictedPeak.toFixed(2)} dBFS stays below ${ceilingDb.toFixed(1)} dBFS.` };
  }
  return { gainDb, useLimiter: true, reason: `Gain ${gainDb.toFixed(2)} dB would peak at ${predictedPeak.toFixed(2)} dBFS; look-ahead limiter engaged at ${ceilingDb.toFixed(1)} dBFS.` };
}
