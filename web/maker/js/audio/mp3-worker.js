/*
 * Dedicated browser worker for TOYO Maker's local MP3 preparation.
 *
 * No network access, credentials or desktop tools. Decoding is streamed from
 * Blob slices (512 KiB compressed at a time); PCM is not accumulated for the
 * whole book. Normalized PCM is fed in bounded pieces to the WASM encoder and
 * output frames are written directly into Origin Private File System.
 */

import decodeFactory, { decoder as createDecoder } from '../../vendor/audio/mp3-decode.js';
import createEncoder from '../../vendor/audio/mp3-encode.js';
import { AUDIO_SETTINGS } from './rules.js';
import { LoudnessMeter, GainStage, LookaheadLimiter, chooseGain, peakDb } from './dsp.js';
import { MonoResampler } from './resample.js';
import { Sha256 } from './sha256.js';
import { parseMp3Info } from './mp3info.js';

const SLICE_BYTES = 512 * 1024;
const TARGET_RATE = AUDIO_SETTINGS.sampleRate;
const post = (message) => self.postMessage(message);
const yieldToEvents = () => new Promise((resolve) => setTimeout(resolve, 0));

async function* decodedChunks(file, onBytes = null) {
  const dec = await createDecoder();
  let bytes = 0;
  try {
    for (let offset = 0; offset < file.size; offset += SLICE_BYTES) {
      const buffer = await file.slice(offset, Math.min(file.size, offset + SLICE_BYTES)).arrayBuffer();
      bytes += buffer.byteLength;
      const decoded = dec.decode(new Uint8Array(buffer));
      if (onBytes) onBytes(bytes);
      if (decoded?.channelData?.[0]?.length) yield decoded;
    }
  } finally {
    try { dec.free(); } catch { /* already disposed */ }
  }
}

async function probe(sourceId, file) {
  const prefix = new Uint8Array(await file.slice(0, Math.min(file.size, 2 * 1024 * 1024)).arrayBuffer());
  const info = parseMp3Info(prefix);
  let totalSamples = 0;
  let decodedRate = 0;
  let channelsSeen = 0;
  for await (const decoded of decodedChunks(file, (bytes) => {
    post({ type: 'probe-progress', sourceId, bytes, totalBytes: file.size });
  })) {
    totalSamples += decoded.channelData[0].length;
    decodedRate = decoded.sampleRate || decodedRate;
    channelsSeen = decoded.channelData.length;
  }
  if (!info) throw new Error('Not a readable MP3 stream (no valid MPEG audio frame header was found).');
  if (info.layer !== 3) throw new Error(`MPEG Layer ${info.layer} is not supported; export a standard MP3.`);
  const rate = decodedRate || info.sampleRate;
  if (rate !== 44100 && rate !== 48000 && rate !== 32000 && rate !== 22050 && rate !== 24000 && rate !== 16000 && rate !== 11025 && rate !== 12000 && rate !== 8000) {
    throw new Error(`Unsupported MP3 sample rate (${rate} Hz).`);
  }
  if (!totalSamples) throw new Error('The MP3 contained no decodable audio frames.');
  post({ type: 'status', sourceId, stage: 'Fingerprinting source', detail: `${file.name} — full SHA-256 for resume identity` });
  const sourceHash = new Sha256();
  for (let offset = 0; offset < file.size; offset += 2 * 1024 * 1024) {
    sourceHash.update(new Uint8Array(await file.slice(offset, Math.min(file.size, offset + 2 * 1024 * 1024)).arrayBuffer()));
  }
  return {
    sourceId,
    sha256: sourceHash.digestHex(),
    fileSize: file.size,
    duration: totalSamples / rate,
    totalSourceFrames: totalSamples,
    decodedSampleRate: rate,
    originalChannels: info.channels,
    originalBitrateKbps: info.bitrateKbps,
    originalFormat: `${info.version} Layer III`,
    decodedChannels: channelsSeen,
    fileName: file.name,
    lastModified: file.lastModified || 0,
  };
}

async function measureRaw(file, sourceRate) {
  const resampler = new MonoResampler(sourceRate, TARGET_RATE);
  const meter = new LoudnessMeter(TARGET_RATE);
  let peak = 0;
  let frames = 0;
  let sourceFrames = 0;
  const consume = (chunk) => {
    if (!chunk.length) return;
    frames += chunk.length;
    for (let i = 0; i < chunk.length; i += 1) {
      const a = Math.abs(chunk[i]);
      if (a > peak) peak = a;
    }
    meter.process(chunk);
  };
  for await (const decoded of decodedChunks(file)) {
    sourceFrames += decoded.channelData[0].length;
    consume(resampler.push(decoded.channelData[0], decoded.channelData[1] || decoded.channelData[0]));
  }
  consume(resampler.finish());
  const loud = meter.finish();
  return { frames, sourceFrames, lufs: loud.lufs, shortClip: loud.shortClip, blocks: loud.blocks, peakDb: peak > 0 ? 20 * Math.log10(peak) : -Infinity };
}

async function measureGain(file, sourceRate, gainDb, useLimiter) {
  const resampler = new MonoResampler(sourceRate, TARGET_RATE);
  const stage = new GainStage(gainDb, useLimiter, AUDIO_SETTINGS.ceilingDb);
  const meter = new LoudnessMeter(TARGET_RATE);
  let peak = 0;
  let frames = 0;
  let sourceFrames = 0;
  const consume = (chunk) => {
    if (!chunk.length) return;
    frames += chunk.length;
    for (let i = 0; i < chunk.length; i += 1) {
      const a = Math.abs(chunk[i]);
      if (a > peak) peak = a;
    }
    meter.process(chunk);
  };
  for await (const decoded of decodedChunks(file)) {
    sourceFrames += decoded.channelData[0].length;
    const mono = resampler.push(decoded.channelData[0], decoded.channelData[1] || decoded.channelData[0]);
    consume(stage.process(mono));
  }
  consume(stage.process(resampler.finish()));
  consume(stage.flush());
  const loud = meter.finish();
  return {
    frames, sourceFrames, lufs: loud.lufs, shortClip: loud.shortClip, blocks: loud.blocks,
    peakDb: peak > 0 ? 20 * Math.log10(peak) : -Infinity,
    maxAttenuationDb: stage.limiter?.maxAttenuationDb || 0,
    limitedSamples: stage.limiter?.limitedSamples || 0,
  };
}

function shouldPreserve(info, raw, plannedDuration, tracksForSource) {
  const reasons = [];
  if (tracksForSource.length !== 1) reasons.push('the chapter needs splitting');
  if (info.sampleRate !== 44100) reasons.push(`sample rate ${info.sampleRate} Hz`);
  if (info.channels !== 1) reasons.push(`${info.channels} channels`);
  const avgKbps = (info.fileSize * 8) / (plannedDuration * 1000);
  if (avgKbps < 120 || avgKbps > 136) reasons.push(`average bitrate ${avgKbps.toFixed(1)} kbps`);
  if (!Number.isFinite(raw.lufs) || Math.abs(raw.lufs - AUDIO_SETTINGS.targetLufs) > 0.5) reasons.push(`loudness ${Number.isFinite(raw.lufs) ? raw.lufs.toFixed(2) : 'unmeasurable'} LUFS`);
  if (!Number.isFinite(raw.peakDb) || raw.peakDb > -1.5) reasons.push(`peak ${Number.isFinite(raw.peakDb) ? raw.peakDb.toFixed(2) : 'unmeasurable'} dBFS`);
  return { preserve: reasons.length === 0, reasons };
}

async function getTrackDirectory(jobId) {
  const root = await navigator.storage.getDirectory();
  const maker = await root.getDirectoryHandle('toyo-maker', { create: true });
  const audio = await maker.getDirectoryHandle('audio-tracks', { create: true });
  return audio.getDirectoryHandle(jobId, { create: true });
}

async function openTrackWriter(dir, trackId) {
  const fileName = `${trackId}.mp3`;
  try { await dir.removeEntry(fileName); } catch (error) { if (error?.name !== 'NotFoundError') throw error; }
  const handle = await dir.getFileHandle(fileName, { create: true });
  const writer = await handle.createSyncAccessHandle();
  return {
    handle, writer, written: 0, hash: new Sha256(), closed: false,
    write(bytes) {
      if (!bytes?.length) return;
      const n = this.writer.write(bytes, { at: this.written });
      if (n !== bytes.length) throw new Error(`Short OPFS write (${n}/${bytes.length} bytes)`);
      this.written += n;
      this.hash.update(bytes);
    },
    async close() {
      if (this.closed) return;
      this.writer.flush();
      this.writer.close();
      this.closed = true;
    },
    abort() {
      if (this.closed) return;
      try { this.writer.flush(); } catch { /* best effort */ }
      try { this.writer.close(); } catch { /* best effort */ }
      this.closed = true;
    },
  };
}

async function verifyOutput(dir, trackId, expectedFrames) {
  const handle = await dir.getFileHandle(`${trackId}.mp3`);
  const file = await handle.getFile();
  const hash = new Sha256();
  // Read once for the digest, then use MediaBunny-free mpg123 streaming to
  // verify duration, decoded loudness and peak.
  for (let offset = 0; offset < file.size; offset += 2 * 1024 * 1024) {
    hash.update(new Uint8Array(await file.slice(offset, Math.min(file.size, offset + 2 * 1024 * 1024)).arrayBuffer()));
  }
  let frames = 0;
  let peak = 0;
  const meter = new LoudnessMeter(44100);
  let sampleRate = 0;
  for await (const decoded of decodedChunks(file)) {
    const mono = decoded.channelData[0];
    sampleRate = decoded.sampleRate;
    frames += mono.length;
    for (let i = 0; i < mono.length; i += 1) {
      const a = Math.abs(mono[i]);
      if (a > peak) peak = a;
    }
    meter.process(mono);
  }
  const loud = meter.finish();
  return {
    size: file.size, sha256: hash.digestHex(), verifiedFrames: frames, verifiedSampleRate: sampleRate,
    duration: sampleRate ? frames / sampleRate : 0,
    verifiedLufs: loud.lufs, verifiedPeakDb: peak > 0 ? 20 * Math.log10(peak) : -Infinity,
    framesMatch: frames === expectedFrames,
  };
}

async function runTask(task) {
  const { job, source, info, tracks, file } = task;
  const sourceId = source.id;
  const sourceRate = info.decodedSampleRate;
  const progress = (stage, processed, total, extra = {}) => post({ type: 'progress', jobId: job.id, sourceId, stage, processed, total, ...extra });
  progress('Measuring source loudness', 0, info.totalSourceFrames);
  post({ type: 'status', jobId: job.id, sourceId, stage: 'Measuring source loudness', detail: `${info.fileName} — first pass (decoding only)` });
  const raw = await measureRaw(file, sourceRate);
  await yieldToEvents();
  const choice = chooseGain(raw.lufs, raw.peakDb, AUDIO_SETTINGS.targetLufs, AUDIO_SETTINGS.ceilingDb);

  const preserve = shouldPreserve({ ...info, channels: info.originalChannels, sampleRate: info.decodedSampleRate, fileSize: info.fileSize }, raw, info.duration, tracks);
  const dir = await getTrackDirectory(job.id);
  let gainDb = choice.gainDb;
  let useLimiter = choice.useLimiter;
  let finalMeasure = { frames: raw.frames, lufs: raw.lufs, peakDb: raw.peakDb, maxAttenuationDb: 0, limitedSamples: 0 };
  let gainNote = choice.reason;

  if (!preserve.preserve && !choice.useLimiter && Number.isFinite(raw.lufs)) {
    finalMeasure = { frames: raw.frames, lufs: raw.lufs + gainDb, peakDb: raw.peakDb + gainDb, maxAttenuationDb: 0, limitedSamples: 0 };
  } else if (!preserve.preserve && choice.useLimiter) {
    for (let iteration = 1; iteration <= 5; iteration += 1) {
      post({ type: 'status', jobId: job.id, sourceId, stage: 'Balancing peak and loudness', detail: `${info.fileName} — limiter calibration ${iteration}` });
      finalMeasure = await measureGain(file, sourceRate, gainDb, useLimiter);
      const difference = AUDIO_SETTINGS.targetLufs - finalMeasure.lufs;
      if (Math.abs(difference) <= 0.08) break;
      gainDb += Math.max(-6, Math.min(6, difference));
    }
    gainNote += ` Limiter calibration finished at pre-gain ${gainDb.toFixed(2)} dB, measured ${finalMeasure.lufs.toFixed(2)} LUFS.`;
  }

  const results = [];
  if (preserve.preserve) {
    post({ type: 'status', jobId: job.id, sourceId, stage: 'Preserving compliant MP3', detail: `${info.fileName} already meets the provisional target; copying bytes without re-encoding.` });
    const track = tracks[0];
    const writer = await openTrackWriter(dir, track.id);
    try {
      const reader = file.stream().getReader();
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        writer.write(value);
      }
      await writer.close();
    } catch (error) { writer.abort(); throw error; }
    const verified = await verifyOutput(dir, track.id, track.plannedOutputFrames);
    const result = { trackId: track.id, ...verified, preserved: true, reason: `Preserved without re-encoding: MP3, mono, 44.1 kHz, ${((file.size * 8) / (info.duration * 1000)).toFixed(1)} kbps average, measured ${raw.lufs.toFixed(2)} LUFS and peak ${raw.peakDb.toFixed(2)} dBFS (already within the provisional target).`, originalLufs: raw.lufs, gainDb: 0 };
    results.push(result);
    post({ type: 'track-done', jobId: job.id, result });
  } else {
    // The planner's frame ranges are relative to the whole resampled source.
    // Recompute only if the actual decoded count differs by rounding.
    const actualFrames = finalMeasure.frames || raw.frames;
    // job.tracks[*].frameEnd is global to the whole audiobook; each source
    // worker encodes its own stream from zero, so derive local boundaries.
    const localEnds = [];
    let localTotal = 0;
    for (const localTrack of tracks) {
      localTotal += localTrack.plannedOutputFrames;
      localEnds.push(localTotal);
    }
    for (const track of tracks) {
      progress('Encoding', 0, actualFrames, { trackId: track.id });
    }
    const resampler = new MonoResampler(sourceRate, TARGET_RATE);
    const stage = new GainStage(gainDb, useLimiter, AUDIO_SETTINGS.ceilingDb);
    let consumed = 0;
    let trackIndex = 0;
    let encoder = null;
    let writer = null;
    let trackBytesStart = 0;
    let trackEnd = localEnds[0];

    const openCurrent = async () => {
      const track = tracks[trackIndex];
      writer = await openTrackWriter(dir, track.id);
      const meta = {
        title: track.title,
        album: job.title || 'Untitled audiobook',
        artist: job.author || '',
        albumartist: job.author || '',
        track: `${track.number}/${job.totalTracks}`,
        comment: job.comment || 'Prepared locally in TOYO Maker. Settings are provisional until TOYO confirms them.',
      };
      encoder = await createEncoder({
        sampleRate: TARGET_RATE, channels: 1, bitrate: AUDIO_SETTINGS.bitrateKbps, stream: true,
        frames: track.plannedOutputFrames, meta,
      });
      // Update the routing boundary from the actual planner values.
      trackEnd = localEnds[trackIndex];
      trackBytesStart = writer.written;
      post({ type: 'status', jobId: job.id, sourceId, stage: 'Encoding', detail: `Track ${track.number}/${job.totalTracks}: ${track.title}`, trackId: track.id });
    };
    const encodeTake = (take) => {
      if (!take.length) return;
      let off = 0;
      while (off < take.length) {
        if (!encoder) throw new Error('Encoder was not opened.');
        const room = trackEnd - consumed;
        const length = Math.min(room, take.length - off);
        const piece = take.subarray(off, off + length);
        const bytes = encoder.encode([piece]);
        writer.write(bytes);
        consumed += length;
        off += length;
        if (consumed === trackEnd) {
          const tail = encoder.flush();
          writer.write(tail);
          encoder.free?.();
          encoder = null;
          // Synchronous flush/close lets us publish this result before the next track.
          const currentWriter = writer;
          const currentTrack = tracks[trackIndex];
          const expectedBytes = currentWriter.written - trackBytesStart;
          currentWriter.writer.flush();
          currentWriter.writer.close();
          currentWriter.closed = true;
          writer = null;
          post({ type: 'track-encoded', jobId: job.id, sourceId, trackId: currentTrack.id, size: expectedBytes, sha256: currentWriter.hash.digestHex() });
          trackIndex += 1;
          if (trackIndex < tracks.length) {
            // openCurrent is async; encodeTake is sync, so schedule opening
            // through pendingOpen awaited by the async consume loop.
            pendingNextTrack = true;
          }
        }
      }
    };
    let pendingNextTrack = false;
    const consume = async (chunk) => {
      let off = 0;
      while (off < chunk.length) {
        if (!encoder) await openCurrent();
        // Feed at most the current track's remaining samples per call.
        const end = Math.min(chunk.length, off + (trackEnd - consumed));
        encodeTake(chunk.subarray(off, end));
        off = end;
        if (pendingNextTrack) {
          pendingNextTrack = false;
          if (trackIndex < tracks.length) await openCurrent();
        }
      }
    };
    try {
      await openCurrent();
      let lastProgress = 0;
      for await (const decoded of decodedChunks(file)) {
        const mono = resampler.push(decoded.channelData[0], decoded.channelData[1] || decoded.channelData[0]);
        const gained = stage.process(mono);
        await consume(gained);
        if (consumed - lastProgress >= TARGET_RATE * 2) {
          lastProgress = consumed;
          progress('Encoding', consumed, actualFrames, { trackIndex });
          await yieldToEvents();
        }
      }
      await consume(stage.process(resampler.finish()));
      await consume(stage.flush());
      if (encoder) throw new Error('Internal planning mismatch: encoder still open after all audio.');
      if (consumed !== actualFrames) throw new Error(`Resampled length mismatch: produced ${consumed} samples, measured ${actualFrames}.`);
    } catch (error) {
      try { encoder?.free?.(); } catch { /* ignore */ }
      try { writer?.abort(); } catch { /* ignore */ }
      throw error;
    }
    progress('Verifying outputs', actualFrames, actualFrames, { trackIndex: tracks.length });
    for (const track of tracks) {
      post({ type: 'status', jobId: job.id, sourceId, stage: 'Verifying output', detail: `Decoding track ${track.number}/${job.totalTracks} to verify duration and loudness` });
      await yieldToEvents();
      const verified = await verifyOutput(dir, track.id, track.plannedOutputFrames);
      if (!verified.framesMatch) throw new Error(`${track.title}: output decoded to ${verified.verifiedFrames} frames, expected ${track.plannedOutputFrames}.`);
      if (verified.verifiedSampleRate !== TARGET_RATE) throw new Error(`${track.title}: output sample rate ${verified.verifiedSampleRate}, expected ${TARGET_RATE}.`);
      const result = {
        trackId: track.id, ...verified, preserved: false, originalLufs: raw.lufs, originalPeakDb: raw.peakDb,
        gainDb, useLimiter, maxAttenuationDb: finalMeasure.maxAttenuationDb || 0, limitedSamples: finalMeasure.limitedSamples || 0,
        preEncodeLufs: finalMeasure.lufs, preEncodePeakDb: finalMeasure.peakDb, reason: gainNote,
      };
      results.push(result);
      post({ type: 'track-done', jobId: job.id, result });
    }
  }
  post({ type: 'done', jobId: job.id, sourceId, results });
}

self.onmessage = async (event) => {
  const message = event.data;
  if (message?.type === 'ping') {
    post({ type: 'pong', id: message.id });
    return;
  }
  try {
    if (message.type === 'probe') {
      const info = await probe(message.sourceId, message.file);
      post({ type: 'probe-done', sourceId: message.sourceId, info });
    } else if (message.type === 'run') {
      await runTask(message);
    } else {
      throw new Error(`Unknown worker message: ${message.type}`);
    }
  } catch (error) {
    const quotaProblem = error?.name === 'QuotaExceededError' || /quota|disk is full|not enough space/i.test(String(error?.message || ''));
    const text = quotaProblem
      ? 'Browser storage is full or over quota. Completed verified tracks are kept; free storage or clear stored audio, then resume unfinished tracks.'
      : error instanceof Error ? error.message : String(error);
    post({ type: 'error', requestType: message?.type, jobId: message?.job?.id || message?.jobId, sourceId: message?.sourceId || message?.source?.id, trackId: message?.trackId, message: text, stack: error instanceof Error ? error.stack : '' });
  }
};

// Export nothing: this file is loaded only as a module Worker. The references
// below keep the unused decoder names from being accidentally optimized into
// the public surface by a future bundler.
void decodeFactory; void LookaheadLimiter; void peakDb;
