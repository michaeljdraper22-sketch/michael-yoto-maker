/* Offline mock-provider + idempotent publish state-machine tests. No browser/Yoto. */
import assert from 'node:assert/strict';
import { MockYotoProvider, MOCK_SCENARIOS } from '../web/maker/js/providers/mock-yoto.js';
import { PublishController } from '../web/maker/js/providers/publish-controller.js';
import { reviewDigest, normaliseReview, ProviderError } from '../web/maker/js/providers/contract.js';

class MemoryStorage { constructor() { this.map = new Map(); } getItem(k) { return this.map.has(k) ? this.map.get(k) : null; } setItem(k, v) { this.map.set(k, String(v)); } removeItem(k) { this.map.delete(k); } clear() { this.map.clear(); } }
let passed = 0;
async function test(name, fn) { try { await fn(); passed += 1; console.log(`PASS ${name}`); } catch (error) { console.error(`FAIL ${name}`); throw error; } }

function makeReview(overrides = {}) {
  return {
    draftId: 'audio-test-book', draftRevision: 'rev-one', accountId: 'invented-lantern', title: 'The Lantern Club', author: 'An Invented Author',
    artwork: { coverName: 'lantern-cover.jpg', coverSha256: 'coverhash123', label: '720×1141 JPG' },
    tracks: [
      { id: 'track-001', number: 1, title: 'First Light', duration: 120.5, size: 1950000, sha256: 'hash-track-one' },
      { id: 'track-002', number: 2, title: 'The Long Way Home', duration: 240.25, size: 3900000, sha256: 'hash-track-two' },
      { id: 'track-003', number: 3, title: 'Morning', duration: 99, size: 1600000, sha256: 'hash-track-three' },
    ],
    cards: [{ index: 1, trackIds: ['track-001', 'track-002'] }, { index: 2, trackIds: ['track-003'] }],
    ...overrides,
  };
}
function fresh() { const storage = new MemoryStorage(); const provider = new MockYotoProvider({ storage, latencyMs: 0 }); const ctrl = new PublishController({ provider, storage }); return { storage, provider, ctrl }; }
async function confirmed(env, review = makeReview()) { await env.ctrl.selectAccount(review.accountId); await env.ctrl.setConfirmed(review, true); return review; }

await test('mock session is explicitly invented and exposes only simulated accounts', async () => {
  const { provider } = fresh(); const session = await provider.getSession();
  assert.equal(session.mode, 'mock'); assert.equal(session.simulated, true); assert.match(session.notice, /Invented|invented/); assert.equal(session.accounts.length, 2);
  assert.ok(session.accounts.every((a) => /^invented-/.test(a.id) && /Invented mock/.test(a.description)));
  assert.deepEqual(MOCK_SCENARIOS.map((s) => s.id), ['normal', 'capability_expired', 'second_track_fails', 'connection_dropped', 'lost_response_after_create', 'temporarily_unavailable']);
});

await test('review digest binds account, artwork, title, track hashes/order and card groups', async () => {
  const base = makeReview(); const digest = await reviewDigest(base); assert.match(digest, /^[0-9a-f]{64}$/);
  assert.equal(digest, await reviewDigest(JSON.parse(JSON.stringify(base))));
  const variants = [
    makeReview({ accountId: 'invented-moss' }), makeReview({ title: 'Changed' }),
    makeReview({ artwork: { ...base.artwork, coverSha256: 'other' } }),
    makeReview({ artwork: { ...base.artwork, iconsDigest: 'browser-icon-digest', iconsCount: 24 } }),
    makeReview({ tracks: [...base.tracks].reverse() }),
    makeReview({ tracks: base.tracks.map((t, i) => i === 1 ? { ...t, sha256: 'changed' } : t) }),
    makeReview({ cards: [{ index: 1, trackIds: ['track-001', 'track-003'] }, { index: 2, trackIds: ['track-002'] }] }),
  ];
  for (const variant of variants) assert.notEqual(await reviewDigest(variant), digest);
});

await test('publish requires destination selection and exact confirmation', async () => {
  const env = fresh(); const review = makeReview();
  await assert.rejects(() => env.ctrl.publish(review), (e) => e instanceof ProviderError && e.code === 'account_unconfirmed');
  await env.ctrl.selectAccount('invented-lantern');
  await assert.rejects(() => env.ctrl.publish(review), (e) => e.code === 'confirmation_required');
  await env.ctrl.setConfirmed(review, true); assert.equal(await env.ctrl.isConfirmedFor(review), true);
  assert.equal(await env.ctrl.isConfirmedFor(makeReview({ artwork: { ...review.artwork, coverSha256: 'new' } })), false);
  assert.equal(env.provider._publishedCount(), 0);
});

await test('happy path uploads in order, commits once, and reuses created playlist on repeated confirmation', async () => {
  const env = fresh(); const review = await confirmed(env); const calls = []; const originalUpload = env.provider.uploadTrack.bind(env.provider);
  env.provider.uploadTrack = async (...args) => { calls.push(args[1]); return originalUpload(...args); };
  const result = await env.ctrl.publish(review);
  assert.equal(result.outcome, 'success'); assert.match(result.playlistId, /^mock-playlist-/); assert.deepEqual(calls, ['track-001', 'track-002', 'track-003']);
  assert.equal(env.provider._publishedCount(), 1); assert.equal(env.provider._debugRecord(result.idempotencyKey).uploads.every((u) => u.status === 'complete'), true);
  assert.equal(env.ctrl.state.confirm, null, 'confirmation clears after success');
  // Reconfirming the same unchanged review and publishing again returns the existing playlist.
  await env.ctrl.setConfirmed(review, true); const again = await env.ctrl.publish(review);
  assert.equal(again.outcome, 'success'); assert.equal(again.playlistId, result.playlistId); assert.equal(again.idempotencyKey, result.idempotencyKey); assert.equal(env.provider._publishedCount(), 1); assert.equal(calls.length, 3);
});

await test('double-clicking publish concurrently shares one flight and creates one playlist', async () => {
  const storage = new MemoryStorage(); const provider = new MockYotoProvider({ storage, latencyMs: 6 }); const ctrl = new PublishController({ provider, storage }); const env = { provider, ctrl };
  const review = await confirmed(env); let commits = 0; const originalCommit = provider.commitPublish.bind(provider); provider.commitPublish = async (...a) => { commits += 1; return originalCommit(...a); };
  const [a, b, c] = await Promise.all([ctrl.publish(review), ctrl.publish(review), ctrl.publish(review)]);
  assert.equal(a.outcome, 'success'); assert.equal(b.playlistId, a.playlistId); assert.equal(c.playlistId, a.playlistId); assert.equal(commits, 1); assert.equal(provider._publishedCount(), 1);
  assert.equal(Object.keys(provider._load().publishes).length, 1);
});

await test('expired upload capability is refreshed and only missing work is resumed', async () => {
  const env = fresh(); const review = await confirmed(env); env.provider.setScenario('capability_expired');
  const first = await env.ctrl.publish(review);
  assert.equal(first.outcome, 'recoverable'); assert.equal(first.code, 'capability_expired'); assert.equal(first.retryable, true);
  assert.equal(env.ctrl.state.pending.phase, 'uploading'); assert.equal(env.ctrl.state.pending.uploads['track-001'], 'expired'); assert.equal(env.provider._publishedCount(), 0);
  const refreshed = []; let uploads = []; const originalRefresh = env.provider.refreshUpload.bind(env.provider); env.provider.refreshUpload = async (...a) => { refreshed.push(a[1]); return originalRefresh(...a); };
  const originalUpload = env.provider.uploadTrack.bind(env.provider); env.provider.uploadTrack = async (...a) => { uploads.push(a[1]); return originalUpload(...a); };
  const retry = await env.ctrl.publish(review);
  assert.equal(retry.outcome, 'success'); assert.equal(retry.idempotencyKey, first.idempotencyKey); assert.deepEqual(refreshed, ['track-001']); assert.deepEqual(uploads, ['track-001', 'track-002', 'track-003']); assert.equal(env.provider._publishedCount(), 1);
});

await test('second track failure keeps the first upload; retry skips it and reuses the same key', async () => {
  const env = fresh(); const review = await confirmed(env); env.provider.setScenario('second_track_fails');
  const first = await env.ctrl.publish(review);
  assert.equal(first.outcome, 'recoverable'); assert.equal(first.code, 'upload_failed'); assert.equal(first.retryable, true);
  const pending = env.ctrl.state.pending; assert.equal(pending.phase, 'uploading'); assert.deepEqual(pending.uploads, { 'track-001': 'complete', 'track-002': 'pending', 'track-003': 'pending' });
  assert.equal(env.provider._debugRecord(pending.idempotencyKey).status, 'prepared'); assert.equal(env.provider._publishedCount(), 0);
  let uploads = []; const originalUpload = env.provider.uploadTrack.bind(env.provider); env.provider.uploadTrack = async (...a) => { uploads.push(a[1]); return originalUpload(...a); };
  const retry = await env.ctrl.publish(review);
  assert.equal(retry.outcome, 'success'); assert.equal(retry.idempotencyKey, pending.idempotencyKey); assert.deepEqual(uploads, ['track-002', 'track-003']); assert.equal(env.provider._publishedCount(), 1);
});

await test('connection drop mid-upload survives a controller reload from persisted state', async () => {
  const storage = new MemoryStorage(); const provider = new MockYotoProvider({ storage, latencyMs: 0 }); const ctrl = new PublishController({ provider, storage }); const env = { provider, ctrl };
  const review = await confirmed(env); provider.setScenario('connection_dropped'); const first = await ctrl.publish(review); assert.equal(first.outcome, 'recoverable'); assert.equal(first.code, 'connection_dropped'); assert.equal(first.uploads['track-001'], 'complete');
  // Simulate a browser reload: new controller reads same local state/storage/provider.
  const ctrl2 = new PublishController({ provider, storage }); assert.equal(await ctrl2.isConfirmedFor(review), true); assert.equal(ctrl2.state.pending.idempotencyKey, first.idempotencyKey);
  provider.setScenario('normal'); const retry = await ctrl2.publish(review); assert.equal(retry.outcome, 'success'); assert.equal(retry.idempotencyKey, first.idempotencyKey); assert.equal(provider._publishedCount(), 1); assert.equal(ctrl2.busy, false);
});

await test('lost response after creation reconciles immediately and never creates a second playlist', async () => {
  const env = fresh(); const review = await confirmed(env); env.provider.setScenario('lost_response_after_create');
  let commits = 0; let reconciles = 0; const oc = env.provider.commitPublish.bind(env.provider); env.provider.commitPublish = async (...a) => { commits += 1; return oc(...a); }; const or = env.provider.reconcile.bind(env.provider); env.provider.reconcile = async (...a) => { reconciles += 1; return or(...a); };
  const result = await env.ctrl.publish(review);
  assert.equal(result.outcome, 'success'); assert.match(result.playlistId, /^mock-playlist-/); assert.equal(commits, 1); assert.equal(reconciles, 1); assert.equal(env.provider._publishedCount(), 1); assert.equal(env.ctrl.state.pending.phase, 'created');
});

await test('unknown outcome stays unknown when reconcile is unavailable; retry reconciles again without recommitting', async () => {
  const env = fresh(); const review = await confirmed(env); env.provider.setScenario('lost_response_after_create');
  let commits = 0; const oc = env.provider.commitPublish.bind(env.provider); env.provider.commitPublish = async (...a) => { commits += 1; return oc(...a); };
  const originalReconcile = env.provider.reconcile.bind(env.provider); let failFirst = true;
  env.provider.reconcile = async (...a) => { if (failFirst) { failFirst = false; throw new ProviderError('temporarily_unavailable', 'Mock reconcile unavailable'); } return originalReconcile(...a); };
  const first = await env.ctrl.publish(review);
  assert.equal(first.outcome, 'recoverable'); assert.equal(first.code, 'temporarily_unavailable'); assert.equal(env.ctrl.state.pending.phase, 'unknown'); assert.equal(commits, 1); assert.equal(env.provider._publishedCount(), 1);
  const second = await env.ctrl.publish(review);
  assert.equal(second.outcome, 'success'); assert.equal(second.idempotencyKey, first.idempotencyKey); assert.equal(commits, 1, 'no blind second create'); assert.equal(env.provider._publishedCount(), 1);
});

await test('temporarily unavailable provider is recoverable without changing key', async () => {
  const env = fresh(); const review = await confirmed(env); env.provider.setScenario('temporarily_unavailable');
  const first = await env.ctrl.publish(review); assert.equal(first.outcome, 'recoverable'); assert.equal(first.code, 'temporarily_unavailable'); assert.equal(env.ctrl.state.pending.phase, 'preparing'); assert.equal(env.ctrl.state.pending.lastError.length > 0, true); assert.equal(Object.keys(env.provider._load().publishes).length, 0);
  env.provider.setScenario('normal'); const retry = await env.ctrl.publish(review); assert.equal(retry.outcome, 'success'); assert.equal(retry.idempotencyKey, first.idempotencyKey); assert.equal(env.provider._publishedCount(), 1);
});

await test('changing destination account revokes confirmation and abandons old prepared uploads', async () => {
  const env = fresh(); const review = await confirmed(env); env.provider.setScenario('second_track_fails');
  const failed = await env.ctrl.publish(review); assert.equal(failed.outcome, 'recoverable'); const oldKey = failed.idempotencyKey; assert.equal(env.ctrl.state.pending.uploads['track-001'], 'complete');
  await env.ctrl.selectAccount('invented-moss');
  assert.equal(env.ctrl.state.pending, null); assert.equal(env.ctrl.state.confirm, null); assert.equal(await env.ctrl.isConfirmedFor(review), false);
  await assert.rejects(() => env.ctrl.publish(review), (e) => e.code === 'account_unconfirmed');
  const moss = makeReview({ accountId: 'invented-moss' }); await env.ctrl.setConfirmed(moss, true); env.provider.setScenario('normal'); let uploads = []; const ou = env.provider.uploadTrack.bind(env.provider); env.provider.uploadTrack = async (...a) => { uploads.push(a[1]); return ou(...a); };
  const result = await env.ctrl.publish(moss); assert.equal(result.outcome, 'success'); assert.notEqual(result.idempotencyKey, oldKey); assert.equal(env.provider._debugRecord(result.idempotencyKey).accountId, 'invented-moss'); assert.equal(env.provider._debugRecord(oldKey).status, 'prepared'); assert.equal(env.provider._debugRecord(oldKey).accountId, 'invented-lantern'); assert.deepEqual(uploads, ['track-001', 'track-002', 'track-003']); assert.equal(env.provider._publishedCount(), 1);
});

await test('changing reviewed content after failure requires fresh confirmation and a fresh key', async () => {
  const env = fresh(); const review = await confirmed(env); env.provider.setScenario('second_track_fails'); const failed = await env.ctrl.publish(review); assert.equal(failed.outcome, 'recoverable');
  const changed = makeReview({ title: 'The Lantern Club — Revised' });
  assert.equal(await env.ctrl.isConfirmedFor(changed), false); await assert.rejects(() => env.ctrl.publish(changed), (e) => e.code === 'confirmation_required');
  await env.ctrl.setConfirmed(changed, true); env.provider.setScenario('normal'); const result = await env.ctrl.publish(changed); assert.equal(result.outcome, 'success'); assert.notEqual(result.idempotencyKey, failed.idempotencyKey); assert.equal(env.provider._publishedCount(), 1);
});

await test('forgetAttempt mints a new key; provider.reset erases invented state only', async () => {
  const env = fresh(); const review = await confirmed(env); const first = await env.ctrl.publish(review); assert.equal(first.outcome, 'success'); env.ctrl.forgetAttempt(); assert.equal(env.ctrl.state.pending, null); assert.equal(env.ctrl.state.confirm, null);
  await env.ctrl.setConfirmed(review, true); const second = await env.ctrl.publish(review); assert.equal(second.outcome, 'success'); assert.notEqual(second.idempotencyKey, first.idempotencyKey); assert.notEqual(second.playlistId, first.playlistId); assert.equal(env.provider._publishedCount(), 2);
  env.provider.reset(); assert.equal(env.provider._publishedCount(), 0); assert.equal(env.provider.getScenario(), 'normal');
});

console.log(`\n${passed} publish/provider tests passed.`);
