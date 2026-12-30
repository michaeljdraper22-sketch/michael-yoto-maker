/*
 * TOYO Maker — shared audio planning rules (browser/Node, no dependencies).
 *
 * These functions mirror service/audio.py so the desktop preparation jobs and
 * the browser proof make the same splitting and packing decisions. The limits
 * below are MYM's provisional baseline until TOYO confirms Yoto's current
 * limits; they are deliberately exported as data, not scattered in the UI.
 */

export const LIMITS = Object.freeze({
  trackMaxBytes: 100 * 1024 * 1024,
  trackMaxSeconds: 60 * 60,
  cardMaxBytes: 500 * 1024 * 1024,
  cardMaxTracks: 100,
  // A chapter over 98% of the time limit is split into equal parts. This is
  // the desktop reference's conservative margin, not a separate browser rule.
  splitThreshold: 0.98,
  status: 'provisional-until-toyo-confirms',
});

export const AUDIO_SETTINGS = Object.freeze({
  format: 'mp3',
  bitrateKbps: 128,
  sampleRate: 44100,
  channels: 1,
  targetLufs: -16.0,
  ceilingDb: -2.0,
  codec: 'LAME 3.100 WASM (single-thread)',
  status: 'provisional-until-toyo-confirms',
});

/** Same rule as service/audio.py split_long_chapters. */
export function splitLongChapters(chapters, options = {}) {
  const maxSeconds = options.maxSeconds ?? LIMITS.trackMaxSeconds;
  const out = [];
  for (const chapter of chapters) {
    const duration = Number(chapter.duration || 0);
    if (duration <= maxSeconds * LIMITS.splitThreshold) {
      out.push({ ...chapter });
      continue;
    }
    const parts = Math.floor(duration / maxSeconds) + 1;
    const partLength = duration / parts;
    for (let index = 0; index < parts; index += 1) {
      out.push({
        ...chapter,
        title: `${chapter.title ?? 'Chapter'} (part ${index + 1})`,
        duration: partLength,
        start: Number(chapter.start || 0) + index * partLength,
        splitFrom: chapter.title ?? '',
      });
    }
  }
  return out;
}

/** Same packing rule as service/audio.py plan_cards. */
export function planCards(tracks, options = {}) {
  const maxTracks = options.maxTracks ?? LIMITS.cardMaxTracks;
  const maxBytes = options.maxBytes ?? LIMITS.cardMaxBytes;
  const cards = [];
  let current = { index: 1, tracks: [], duration: 0, size: 0 };
  for (const track of tracks) {
    const size = Number(track.size || 0);
    const duration = Number(track.duration || 0);
    const wouldOverflow =
      current.tracks.length >= maxTracks || current.size + size > maxBytes;
    if (wouldOverflow && current.tracks.length) {
      cards.push(current);
      current = { index: cards.length + 1, tracks: [], duration: 0, size: 0 };
    }
    current.tracks.push(track);
    current.duration += duration;
    current.size += size;
  }
  if (current.tracks.length) cards.push(current);
  return cards;
}

/** Same estimate as service/audio.py estimate_mp3_bytes. */
export function estimateMp3Bytes(durationSeconds, bitrate = '128k') {
  let kbps = Number.parseInt(String(bitrate).toLowerCase().replace('k', '').replace('bps', ''), 10);
  if (!Number.isFinite(kbps)) kbps = 128;
  return Math.trunc((Number(durationSeconds) * kbps * 1000) / 8 * 1.02);
}

export function fitsSingleCard(tracks) {
  return planCards(tracks).length <= 1;
}

export function formatDuration(seconds) {
  if (!Number.isFinite(seconds) || seconds < 0) return '—';
  const whole = Math.round(seconds);
  const h = Math.floor(whole / 3600);
  const m = Math.floor((whole % 3600) / 60);
  const s = whole % 60;
  return h ? `${h}h ${String(m).padStart(2, '0')}m` : `${m}m ${String(s).padStart(2, '0')}s`;
}

/**
 * Turn probed source files into output tracks and a byte/card forecast.
 * `sources`: [{id,title,fileName,duration,size,sampleRate,channels,bitrateKbps,unsupported?}]
 * A missing/unreadable source is never silently turned into a track.
 */
export function buildAudioPlan(sources, settings = AUDIO_SETTINGS) {
  const issues = [];
  const unique = new Set();
  const ordered = [];
  sources.forEach((source, position) => {
    if (!source || !source.id) {
      issues.push(`Source ${position + 1} has no stable id.`);
      return;
    }
    if (unique.has(source.id)) {
      issues.push(`Source ${source.fileName || source.id} was supplied twice.`);
      return;
    }
    unique.add(source.id);
    if (source.unsupported) {
      issues.push(`${source.fileName || source.title || source.id}: ${source.unsupported}`);
      return;
    }
    if (!Number.isFinite(Number(source.duration)) || Number(source.duration) <= 0) {
      issues.push(`${source.fileName || source.title || source.id}: duration is missing or unreadable.`);
      return;
    }
    ordered.push(source);
  });

  const expanded = splitLongChapters(
    ordered.map((source) => ({
      id: source.id,
      title: source.title || source.fileName || 'Untitled chapter',
      duration: Number(source.duration),
      start: 0,
      sourceId: source.id,
      sourceName: source.fileName || '',
      originalDuration: Number(source.duration),
    })),
  );

  let offset = 0;
  // Allocate the source's total output frames across its split pieces so the
  // sum is exact even when equal part durations land on half samples.
  const sourceTotals = new Map(
    ordered.map((source) => [source.id, Math.max(1, Math.round(Number(source.duration) * settings.sampleRate))]),
  );
  const allocated = new Map();
  const tracks = expanded.map((piece, index) => {
    const used = allocated.get(piece.sourceId) || 0;
    const remainingParts = expanded
      .slice(index + 1)
      .filter((candidate) => candidate.sourceId === piece.sourceId).length;
    const frames = remainingParts === 0
      ? sourceTotals.get(piece.sourceId) - used
      : Math.max(1, Math.round(Number(piece.duration) * settings.sampleRate));
    allocated.set(piece.sourceId, used + frames);
    const track = {
      id: `track-${String(index + 1).padStart(3, '0')}`,
      number: index + 1,
      title: piece.title,
      sourceId: piece.sourceId,
      sourceName: piece.sourceName,
      splitFrom: piece.splitFrom || '',
      splitIndex: piece.splitFrom ? Number(/\(part (\d+)\)$/.exec(piece.title)?.[1] || 1) : 0,
      splitCount: piece.splitFrom
        ? expanded.filter((x) => x.sourceId === piece.sourceId).length
        : 0,
      plannedStartSeconds: Number(piece.start || 0),
      plannedDuration: Number(piece.duration),
      plannedOutputFrames: frames,
      frameStart: offset,
      frameEnd: offset + frames,
      estimatedBytes: estimateMp3Bytes(Number(piece.duration), `${settings.bitrateKbps}k`),
      status: 'pending',
      outputName: `${String(index + 1).padStart(4, '0')} - ${safeFileName(piece.title, 70)}.mp3`,
    };
    offset += frames;
    return track;
  });
  const forecast = planCards(tracks);
  return {
    issues,
    sourceOrder: ordered.map((s) => s.id),
    tracks,
    forecast: forecast.map((card) => ({
      index: card.index,
      trackIds: card.tracks.map((t) => t.id),
      duration: tracks.filter((t) => card.tracks.some((c) => c.id === t.id)).reduce((n, t) => n + t.plannedDuration, 0),
      estimatedBytes: card.tracks.reduce((n, t) => n + t.estimatedBytes, 0),
    })),
    totalDuration: tracks.reduce((n, t) => n + t.plannedDuration, 0),
    totalFrames: offset,
    estimatedBytes: tracks.reduce((n, t) => n + t.estimatedBytes, 0),
    settings: { ...settings },
    limitsStatus: LIMITS.status,
    createdAt: new Date().toISOString(),
  };
}

export function safeFileName(value, max = 80) {
  let out = String(value ?? '').normalize('NFKD').replace(/[<>:"/\\|?*\u0000-\u001f]/g, '').replace(/\s+/g, ' ').trim().replace(/[. ]+$/g, '');
  if (!out) out = 'Untitled';
  if (out.length > max) out = out.slice(0, max).trim();
  return out;
}

/** Return the two audio tracks for the encoded tracks that changed size since forecast. */
export function regroupAfterEncoding(plan) {
  const ready = plan.tracks.filter((t) => t.status === 'done' && Number.isFinite(t.size));
  const cards = planCards(ready);
  return cards.map((card) => ({
    index: card.index,
    trackIds: card.tracks.map((t) => t.id),
    duration: card.duration,
    size: card.size,
  }));
}
