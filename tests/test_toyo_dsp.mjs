/* Offline hash, resampling, loudness and limiter tests. No browser required. */
import assert from 'node:assert/strict';
import { createHash, randomBytes } from 'node:crypto';
import { Sha256, sha256Hex } from '../web/maker/js/audio/sha256.js';
import { MonoResampler } from '../web/maker/js/audio/resample.js';
import { LoudnessMeter, LookaheadLimiter, GainStage, chooseGain, peakDb, TARGET_LUFS, CEILING_DB } from '../web/maker/js/audio/dsp.js';

let passed = 0;
function test(name, fn) { try { fn(); passed += 1; console.log(`PASS ${name}`); } catch (error) { console.error(`FAIL ${name}`); throw error; } }
function sine(sr, seconds, freq, amp = 0.5) { const a = new Float32Array(Math.round(sr * seconds)); for (let i = 0; i < a.length; i += 1) a[i] = amp * Math.sin(2 * Math.PI * freq * i / sr); return a; }

test('incremental SHA-256 matches Node crypto across arbitrary chunking', () => {
  assert.equal(sha256Hex(new TextEncoder().encode('abc')), 'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad');
  assert.equal(sha256Hex(new Uint8Array(0)), 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855');
  for (const size of [1, 55, 56, 63, 64, 65, 1000, 1000000]) {
    const data = size === 1000000 ? new Uint8Array(size).fill(7) : randomBytes(size);
    const expected = createHash('sha256').update(data).digest('hex');
    const h = new Sha256();
    for (let i = 0; i < data.length; i += size === 1000000 ? 65537 : 13) h.update(data.subarray(i, Math.min(data.length, i + (size === 1000000 ? 65537 : 13))));
    assert.equal(h.digestHex(), expected, `size ${size}`);
    assert.equal(sha256Hex(data), expected);
  }
});

test('same-rate resampler is identity and chunk-boundary independent', () => {
  const source = sine(44100, .2, 997, .5);
  for (const chunk of [1, 17, 1024, 44100]) {
    const r = new MonoResampler(44100, 44100); const parts = [];
    for (let i = 0; i < source.length; i += chunk) parts.push(r.push(source.subarray(i, Math.min(source.length, i + chunk)), source.subarray(i, Math.min(source.length, i + chunk))));
    parts.push(r.finish());
    const out = new Float32Array(parts.reduce((n, p) => n + p.length, 0)); let off = 0;
    for (const p of parts) { out.set(p, off); off += p.length; }
    assert.equal(out.length, source.length);
    let max = 0; for (let i = 0; i < out.length; i += 1) max = Math.max(max, Math.abs(out[i] - source[i]));
    assert.ok(max < 1e-6, `chunk ${chunk}: ${max}`);
  }
});

test('48k to 44.1k resampler has correct length, high quality and deterministic chunks', () => {
  const sr = 48000; const N = sr * 2; const f = 997; const source = new Float32Array(N);
  for (let i = 0; i < N; i += 1) source[i] = .5 * Math.sin(2 * Math.PI * f * i / sr);
  const expectedLength = Math.round(N * 44100 / sr);
  const runs = [];
  for (const chunk of [1, 999, 4096, 100000]) {
    const r = new MonoResampler(48000, 44100); const parts = [];
    for (let i = 0; i < N; i += chunk) parts.push(r.push(source.subarray(i, Math.min(N, i + chunk)), source.subarray(i, Math.min(N, i + chunk))));
    parts.push(r.finish());
    const out = new Float32Array(parts.reduce((n, p) => n + p.length, 0)); let off = 0;
    for (const p of parts) { out.set(p, off); off += p.length; }
    assert.equal(out.length, expectedLength); runs.push(out);
  }
  // Mathematical resampled sine at output sample positions; skip the two clamped edges.
  let err = 0; let maxInterior = 0;
  for (let n = 100; n < expectedLength - 100; n += 1) { const e = runs[0][n] - .5 * Math.sin(2 * Math.PI * f * n / 44100); err += e * e; maxInterior = Math.max(maxInterior, Math.abs(e)); }
  const snr = 10 * Math.log10(0.125 / (err / (expectedLength - 200)));
  // Cubic Hermite is a fast spoken-word resampler, not a mastering SRC. At
  // 997 Hz, 48k -> 44.1k it measures ~91.7 dB SNR here; report that rather
  // than claiming mastering-grade fidelity.
  assert.ok(snr > 88, `SNR ${snr}`); assert.ok(maxInterior < 6e-4, `max interior ${maxInterior}`);
  for (const run of runs.slice(1)) for (let i = 0; i < expectedLength; i += 1) assert.equal(run[i], runs[0][i]);
});

test('downmix is average of left and right; resampler handles very short input', () => {
  const r = new MonoResampler(44100, 44100); const l = Float32Array.from([1, 1, 1, 1]); const rr = Float32Array.from([-1, -1, -1, -1]);
  const out = [r.push(l, rr), r.finish()].flatMap((x) => [...x]); assert.equal(out.length, 4); assert.ok(out.every((x) => Math.abs(x) < 1e-7));
  for (const N of [1, 2, 3, 5]) { const x = new Float32Array(N).fill(.25); const q = new MonoResampler(48000, 44100); const y = [...q.push(x, x), ...q.finish()]; assert.equal(y.length, Math.round(N * 44100 / 48000)); }
});

test('mono K-weighted gated loudness matches calibrated 997 Hz reference', () => {
  const sr = 44100; const a = sine(sr, 5, 997, .5); const m = new LoudnessMeter();
  for (let i = 0; i < a.length; i += 4410) m.process(a.subarray(i, Math.min(a.length, i + 4410)));
  const out = m.finish(); assert.equal(out.shortClip, false); assert.equal(out.blocks, 47);
  assert.ok(Math.abs(out.lufs - (-9.028111)) < 0.002, `lufs ${out.lufs}`);
  // Purely digital-silence blocks are below the -70 LUFS absolute gate. Blocks
  // straddling the programme/silence boundary still contain signal and can
  // move the integrated value by a few tenths of a LU, as a gated meter does.
  const padded = new Float32Array(sr * 8); padded.set(a, 0); const m2 = new LoudnessMeter();
  for (let i = 0; i < padded.length; i += 1000) m2.process(padded.subarray(i, Math.min(padded.length, i + 1000)));
  assert.ok(Math.abs(m2.finish().lufs - out.lufs) < 0.2);
});

test('loudness handles silence and clips shorter than a 400ms block honestly', () => {
  const silent = new LoudnessMeter(); silent.process(new Float32Array(50000)); assert.equal(silent.finish().lufs, -Infinity);
  const shortMeter = new LoudnessMeter(); shortMeter.process(sine(44100, .1, 440, .1)); const s = shortMeter.finish(); assert.equal(s.shortClip, true); assert.equal(s.blocks, 0); assert.ok(Number.isFinite(s.lufs));
});

test('look-ahead limiter preserves length/finite output and never exceeds ceiling', () => {
  const sr = 44100;
  for (const N of [1, 10, 220, 221, 222, 1000, 50000]) {
    const lim = new LookaheadLimiter(); const input = new Float32Array(N);
    for (let i = 0; i < N; i += 1) input[i] = 1.7 * Math.sin(i / 17) + (i === Math.floor(N / 2) ? .8 : 0);
    const chunks = []; for (let i = 0; i < N; i += 123) chunks.push(lim.process(input.subarray(i, Math.min(N, i + 123))));
    chunks.push(lim.flush());
    const length = chunks.reduce((n, c) => n + c.length, 0); assert.equal(length, N, `length ${N}`);
    let max = 0; for (const c of chunks) for (const x of c) { assert.ok(Number.isFinite(x)); max = Math.max(max, Math.abs(x)); }
    assert.ok(max <= Math.pow(10, CEILING_DB / 20) + 1e-6, `N=${N} max=${max}`); assert.ok(lim.limitedSamples > 0);
  }
});

test('limiter is transparent below ceiling and does not depend on chunk size', () => {
  const a = sine(44100, .1, 440, .3); // below .794 ceiling
  const lim = new LookaheadLimiter(); const out = [...lim.process(a), ...lim.flush()]; assert.equal(out.length, a.length); assert.equal(lim.limitedSamples, 0);
  for (let i = 0; i < a.length; i += 1) assert.ok(Math.abs(out[i] - a[i]) < 1e-6);
  const sr = 44100; const src = new Float32Array(9000); for (let i = 0; i < src.length; i += 1) src[i] = Math.sin(i / 11) * (i % 97 === 0 ? 1.4 : .18);
  const runs = [];
  for (const chunk of [1, 7, 4096]) { const g = new GainStage(4.2, true, CEILING_DB); const parts = []; for (let i = 0; i < src.length; i += chunk) parts.push(g.process(src.subarray(i, Math.min(src.length, i + chunk)))); parts.push(g.flush()); const outG = new Float32Array(parts.reduce((n, p) => n + p.length, 0)); let o = 0; for (const p of parts) { outG.set(p, o); o += p.length; } runs.push(outG); assert.equal(outG.length, src.length); }
  for (const run of runs.slice(1)) for (let i = 0; i < run.length; i += 1) assert.ok(Math.abs(run[i] - runs[0][i]) < 1e-6);
});

test('chooseGain: static when peaks allow, limiter when predicted peak exceeds ceiling', () => {
  const a = chooseGain(-24, -12); assert.equal(a.useLimiter, false); assert.ok(Math.abs(a.gainDb - 8) < 1e-9); assert.ok(-12 + 8 <= CEILING_DB);
  const b = chooseGain(-30, -1); assert.equal(b.useLimiter, true);
  const c = chooseGain(-Infinity, -Infinity); assert.equal(c.gainDb, 0); assert.equal(c.useLimiter, false);
});

test('streaming static gain reaches target LUFS within meter tolerance', () => {
  const sr = 44100; const a = sine(sr, 4, 997, .02); const rawMeter = new LoudnessMeter(); rawMeter.process(a); const raw = rawMeter.finish(); assert.ok(Number.isFinite(raw.lufs) && raw.lufs < -30);
  const choice = chooseGain(raw.lufs, peakDb(a)); assert.equal(choice.useLimiter, false);
  const g = new GainStage(choice.gainDb, false); const out = g.process(a); assert.equal(out.length, a.length);
  const meter = new LoudnessMeter(); for (let i = 0; i < out.length; i += 333) meter.process(out.subarray(i, Math.min(out.length, i + 333)));
  const measured = meter.finish().lufs; assert.ok(Math.abs(measured - TARGET_LUFS) < 0.01, `measured ${measured}`); assert.ok(peakDb(out) < CEILING_DB);
});

console.log(`\n${passed} DSP/hash tests passed.`);
