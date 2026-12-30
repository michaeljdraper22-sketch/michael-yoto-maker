/* Offline shared-rule and desktop-parity tests. Run: node tests/test_toyo_rules.mjs */
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import {
  LIMITS, AUDIO_SETTINGS, splitLongChapters, planCards, estimateMp3Bytes, fitsSingleCard,
  buildAudioPlan, regroupAfterEncoding, formatDuration, safeFileName,
} from '../web/maker/js/audio/rules.js';

let passed = 0;
function test(name, fn) { try { fn(); passed += 1; console.log(`PASS ${name}`); } catch (error) { console.error(`FAIL ${name}`); throw error; } }

test('baseline limits are explicit and provisional', () => {
  assert.equal(LIMITS.trackMaxSeconds, 3600);
  assert.equal(LIMITS.trackMaxBytes, 104857600);
  assert.equal(LIMITS.cardMaxTracks, 100);
  assert.equal(LIMITS.cardMaxBytes, 524288000);
  assert.equal(LIMITS.status, 'provisional-until-toyo-confirms');
  assert.equal(AUDIO_SETTINGS.targetLufs, -16);
  assert.equal(AUDIO_SETTINGS.sampleRate, 44100);
  assert.equal(AUDIO_SETTINGS.channels, 1);
});

test('short chapter stays intact; exactly 98% is not split', () => {
  const input = [{ id: 'a', title: 'Short', duration: 59.99 }, { id: 'b', title: 'Edge', duration: 3528 }];
  const out = splitLongChapters(input);
  assert.deepEqual(out, input);
  assert.notEqual(out[0], input[0]);
});

test('chapters over the threshold split into equal contiguous parts like Python', () => {
  const out = splitLongChapters([{ title: 'One hour', duration: 3600 }, { title: 'Two hours', duration: 7200 }]);
  assert.deepEqual(out.map((x) => [x.title, x.start, x.duration]), [
    ['One hour (part 1)', 0, 1800], ['One hour (part 2)', 1800, 1800],
    ['Two hours (part 1)', 0, 2400], ['Two hours (part 2)', 2400, 2400], ['Two hours (part 3)', 4800, 2400],
  ]);
  assert.equal(out[0].splitFrom, 'One hour');
});

test('custom maxSeconds mirrors the reference formula', () => {
  const out = splitLongChapters([{ id: 'x', title: 'X', duration: 25 }], { maxSeconds: 10 });
  assert.equal(out.length, 3);
  assert.ok(Math.abs(out[0].duration - 25 / 3) < 1e-12);
  assert.ok(Math.abs(out[2].start - 2 * 25 / 3) < 1e-12);
});

test('card packing by count, bytes, exact limits, and stable order', () => {
  const tracks = Array.from({ length: 101 }, (_, i) => ({ id: `t${i + 1}`, duration: 1, size: 1 }));
  const cards = planCards(tracks);
  assert.equal(cards.length, 2); assert.equal(cards[0].tracks.length, 100); assert.equal(cards[1].tracks.length, 1);
  assert.deepEqual(cards.flatMap((c) => c.tracks.map((t) => t.id)), tracks.map((t) => t.id));
  assert.deepEqual(cards.map((c) => c.index), [1, 2]);
  const byBytes = planCards([{ id: 'a', size: 60, duration: 2 }, { id: 'b', size: 40, duration: 3 }, { id: 'c', size: 1, duration: 4 }], { maxBytes: 100 });
  assert.deepEqual(byBytes.map((c) => c.tracks.map((t) => t.id)), [['a', 'b'], ['c']]);
  assert.equal(byBytes[0].duration, 5); assert.equal(byBytes[0].size, 100);
  // A single oversized track is still kept whole: packing never cuts a track.
  assert.deepEqual(planCards([{ id: 'big', duration: 1, size: 101 }, { id: 'next', duration: 1, size: 1 }], { maxBytes: 100 }).map((c) => c.tracks.map((t) => t.id)), [['big'], ['next']]);
  assert.deepEqual(planCards([]), []);
});

test('fitsSingleCard and byte estimator', () => {
  assert.equal(fitsSingleCard([{ id: 'a', duration: 1, size: 1 }]), true);
  assert.equal(fitsSingleCard(Array.from({ length: 101 }, () => ({ duration: 1, size: 1 }))), false);
  assert.equal(estimateMp3Bytes(28800, '128k'), 470016000);
  assert.equal(estimateMp3Bytes(1, 'nonsense'), 16320);
});

test('planner flags missing/unreadable and unsupported sources instead of inventing tracks', () => {
  const plan = buildAudioPlan([
    { id: 'ok', title: 'First', fileName: 'first.mp3', duration: 60, size: 1000, sampleRate: 48000, channels: 2 },
    { id: 'missing', title: 'Missing', fileName: 'gone.mp3' },
    { id: 'bad', title: 'M4A', fileName: 'book.m4a', duration: 10, unsupported: 'MP3 only' },
    { id: 'zero', title: 'Zero', fileName: 'zero.mp3', duration: 0 },
  ]);
  assert.equal(plan.tracks.length, 1); assert.equal(plan.tracks[0].sourceId, 'ok');
  assert.equal(plan.issues.length, 3);
  assert.match(plan.issues.join(' '), /missing or unreadable/); assert.match(plan.issues.join(' '), /MP3 only/);
});

test('plan allocates split parts, exact total frames, and forecast cards', () => {
  const plan = buildAudioPlan([
    { id: 'short', title: 'Short', fileName: 'short.mp3', duration: 10, size: 100, sampleRate: 44100, channels: 1 },
    { id: 'hour', title: 'One Hour', fileName: 'hour.mp3', duration: 3600, size: 1000, sampleRate: 48000, channels: 2 },
  ]);
  assert.deepEqual(plan.sourceOrder, ['short', 'hour']);
  assert.equal(plan.tracks.length, 3);
  assert.deepEqual(plan.tracks.map((t) => t.number), [1, 2, 3]);
  assert.equal(plan.tracks[0].sourceId, 'short');
  assert.equal(plan.tracks[1].title, 'One Hour (part 1)');
  assert.equal(plan.tracks[2].title, 'One Hour (part 2)');
  assert.equal(plan.tracks[1].splitIndex, 1); assert.equal(plan.tracks[1].splitCount, 2);
  assert.equal(plan.tracks[2].splitIndex, 2);
  assert.equal(plan.tracks.reduce((n, t) => n + t.plannedOutputFrames, 0), plan.totalFrames);
  assert.equal(plan.totalDuration, 3610);
  assert.equal(plan.forecast.length, 1);
  assert.deepEqual(plan.forecast[0].trackIds, plan.tracks.map((t) => t.id));
  assert.equal(plan.settings.status, 'provisional-until-toyo-confirms');
  // Duplicate stable IDs are rejected, not silently folded together.
  const dup = buildAudioPlan([{ id: 'x', duration: 1, title: 'a' }, { id: 'x', duration: 1, title: 'b' }]);
  assert.equal(dup.tracks.length, 1); assert.ok(dup.issues.some((x) => /supplied twice/.test(x)));
});

test('forecast vs actual regrouping uses encoded byte sizes', () => {
  const plan = buildAudioPlan([{ id: 's', title: 'S', duration: 60, size: 100, sampleRate: 44100, channels: 1 }]);
  plan.tracks[0].status = 'done'; plan.tracks[0].size = 700; plan.tracks[0].duration = 59.999;
  const cards = regroupAfterEncoding(plan);
  assert.equal(cards.length, 1); assert.equal(cards[0].size, 700); assert.equal(cards[0].duration, 59.999);
});

test('duration and safe filename formatting', () => {
  assert.equal(formatDuration(0), '0m 00s'); assert.equal(formatDuration(3661), '1h 01m');
  assert.equal(safeFileName('  A/B:C*D?  '), 'ABCD'); assert.equal(safeFileName('...'), 'Untitled'); assert.equal(safeFileName('...', 5), 'Untit');
});

test('shared rules match service/audio.py on the golden matrix', () => {
  const vectors = {
    chapters: [
      { title: 'short', duration: 30 }, { title: 'at 98 percent', duration: 3528 },
      { title: 'one hour', duration: 3600 }, { title: 'over two hours', duration: 7301.25 },
    ],
    trackPacks: [
      [{ duration: 1, size: 10 }, { duration: 2, size: 90 }, { duration: 3, size: 1 }],
      Array.from({ length: 103 }, () => ({ duration: .5, size: 1024 })),
    ],
    estimates: [[0, '128k'], [3600, '128k'], [28800, '192k'], [1.5, 'bogus']],
  };
  const script = [
    'import json,sys',
    'sys.path.insert(0, ".")',
    'from service import audio',
    'v=json.loads(sys.argv[1])',
    'print(json.dumps({"chapters":audio.split_long_chapters(v["chapters"]),"packs":[audio.plan_cards(p) for p in v["trackPacks"]],"estimates":[audio.estimate_mp3_bytes(*x) for x in v["estimates"]]}))',
  ].join('\n');
  let raw;
  let lastError;
  for (const executable of [process.env.TOYO_PYTHON, 'python', 'python3', 'py'].filter(Boolean)) {
    try { raw = execFileSync(executable, ['-c', script, JSON.stringify(vectors)], { cwd: fileURLToPath(new URL('..', import.meta.url)), encoding: 'utf8', env: { ...process.env, PYTHONIOENCODING: 'utf-8' } }); break; } catch (error) { lastError = error; if (error.code !== 'ENOENT') throw error; }
  }
  if (!raw) throw lastError || new Error('No Python executable found'); 
  const py = JSON.parse(raw);
  assert.deepEqual(splitLongChapters(vectors.chapters), py.chapters);
  assert.deepEqual(vectors.trackPacks.map((p) => planCards(p)), py.packs.map((pack) => pack.map((card) => ({ ...card, tracks: card.tracks }))));
  assert.deepEqual(vectors.estimates.map(([d, b]) => estimateMp3Bytes(d, b)), py.estimates);
});

console.log(`\n${passed} rule tests passed.`);
