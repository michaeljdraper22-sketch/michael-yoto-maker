/*
 * Streaming stereo-to-mono converter and 44.1 kHz resampler.
 *
 * Decoder chunks are bounded; only a few previous mono samples are retained
 * between chunks. Output sample n is always evaluated at source position
 * n * sourceRate / 44100 using cubic Hermite interpolation, so chunk sizes do
 * not change the result. The desktop reference asks FFmpeg for 44.1 kHz mono.
 */

export class MonoResampler {
  constructor(sourceRate, targetRate = 44100) {
    this.sourceRate = sourceRate;
    this.targetRate = targetRate;
    this.ratio = sourceRate / targetRate;
    this.nextOutput = 0;
    this.received = 0;
    this.started = false;
    this.buffer = new Float32Array(0);
    this.bufferStart = 0;
  }

  /**
   * Push decoder channel arrays. Returns newly available 44.1 kHz mono samples.
   */
  push(left, right) {
    const n = left.length;
    if (!n) return new Float32Array(0);
    const incoming = new Float32Array(n);
    // Stereo -> mono downmix, matching FFmpeg's default coefficient. A mono
    // MP3 is decoded by mpg123 on two identical channels, so this preserves it.
    for (let i = 0; i < n; i += 1) incoming[i] = 0.5 * (left[i] + right[i]);
    let combined;
    if (!this.started) {
      // Two clamped pre-roll samples let the Hermite stencil read x[-1] at n=0.
      combined = new Float32Array(n + 2);
      combined[0] = incoming[0];
      combined[1] = incoming[0];
      combined.set(incoming, 2);
      this.bufferStart = -2;
      this.started = true;
    } else {
      combined = new Float32Array(this.buffer.length + n);
      combined.set(this.buffer, 0);
      combined.set(incoming, this.buffer.length);
    }
    this.received += n;
    const endGlobal = this.bufferStart + combined.length;
    const out = this._produce(combined, endGlobal, false);
    // Retain from the earliest sample needed by the next output.
    const keepGlobal = Math.max(this.bufferStart, Math.floor(this.nextOutput * this.ratio) - 1);
    const cut = Math.min(combined.length, keepGlobal - this.bufferStart);
    this.buffer = combined.slice(cut);
    this.bufferStart += cut;
    return out;
  }

  _produce(buffer, endGlobal, final) {
    const startGlobal = endGlobal - buffer.length;
    const totalOut = Math.round(this.received * this.targetRate / this.sourceRate);
    const out = new Float32Array(final ? Math.max(0, totalOut - this.nextOutput) : Math.ceil(buffer.length / this.ratio) + 2);
    let produced = 0;
    const lastLocal = buffer.length - 1;
    while (true) {
      const pos = this.nextOutput * this.ratio;
      const base = Math.floor(pos);
      const local = base - startGlobal;
      if (local < 0) break;
      if (final) {
        if (this.nextOutput >= totalOut) break;
      } else if (local + 2 > lastLocal) {
        break;
      }
      const xm1 = local - 1 >= 0 ? buffer[local - 1] : buffer[0];
      const x0 = local <= lastLocal ? buffer[local] : buffer[lastLocal];
      const x1 = local + 1 <= lastLocal ? buffer[local + 1] : buffer[lastLocal];
      const x2 = local + 2 <= lastLocal ? buffer[local + 2] : buffer[lastLocal];
      const t = pos - base;
      // Cubic Hermite (Catmull-Rom).
      const a0 = -0.5 * xm1 + 1.5 * x0 - 1.5 * x1 + 0.5 * x2;
      const a1 = xm1 - 2.5 * x0 + 2 * x1 - 0.5 * x2;
      const a2 = -0.5 * xm1 + 0.5 * x1;
      out[produced++] = ((a0 * t + a1) * t + a2) * t + x0;
      this.nextOutput += 1;
    }
    return produced === out.length ? out : out.slice(0, produced);
  }

  /** Return the remaining resampled samples after the last push(). */
  finish() {
    if (!this.started) return new Float32Array(0);
    return this._produce(this.buffer, this.bufferStart + this.buffer.length, true);
  }
}
