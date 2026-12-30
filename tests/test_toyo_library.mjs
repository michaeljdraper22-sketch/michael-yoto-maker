/* Offline test of invented connected-library states and explicit hand-offs. */
import assert from 'node:assert/strict';
import { SAMPLE_LIBRARY, STATUS_META, libraryCounts, filterLibrary, providerDisplay, mockProviderUrl, importDecision } from '../web/maker/js/library-model.js';
let passed = 0;
function test(name, fn) { try { fn(); passed += 1; console.log(`PASS ${name}`); } catch (e) { console.error(`FAIL ${name}`); throw e; } }

test('all six required states are represented with invented records', () => {
  const states = new Set(SAMPLE_LIBRARY.map((r) => r.status));
  assert.deepEqual([...states].sort(), ['available', 'borrowed', 'disconnected', 'expired', 'hold', 'temporarily_unavailable']);
  assert.equal(SAMPLE_LIBRARY.length, 9);
  assert.ok(SAMPLE_LIBRARY.every((r) => r.simulated === true && /\(invented\)/.test(r.author) && r.title && r.provider && STATUS_META[r.status]));
  assert.ok(SAMPLE_LIBRARY.every((r) => /sample/.test(providerDisplay(r))));
});
test('counts and filters agree', () => {
  const counts = libraryCounts(); assert.deepEqual(counts, { total: 9, available: 2, borrowed: 2, hold: 2, attention: 3 });
  for (const [tab, expected] of [['available', 2], ['borrowed', 2], ['hold', 2], ['attention', 3], ['all', 9]]) {
    const found = filterLibrary(tab); assert.equal(found.length, expected); assert.equal(libraryCounts(found).total, expected);
    if (tab !== 'all') assert.ok(found.every((r) => STATUS_META[r.status].tab === tab));
  }
});
test('current loans open the sample provider player; holds and available open a title page', () => {
  for (const r of SAMPLE_LIBRARY.filter((x) => x.status === 'borrowed')) {
    const url = mockProviderUrl(r); assert.ok(url); const q = new URLSearchParams(url.split('?')[1]); assert.equal(q.get('role'), 'player'); assert.equal(q.get('sample'), '1'); assert.equal(q.get('title'), r.title);
  }
  for (const r of SAMPLE_LIBRARY.filter((x) => x.status === 'hold' || x.status === 'available')) {
    const url = mockProviderUrl(r); assert.ok(url); const q = new URLSearchParams(url.split('?')[1]); assert.equal(q.get('role'), 'title'); assert.equal(q.get('sample'), '1');
  }
});
test('expired, disconnected and unavailable records never expose a provider link', () => {
  for (const r of SAMPLE_LIBRARY.filter((x) => ['expired', 'disconnected', 'temporarily_unavailable'].includes(x.status))) assert.equal(mockProviderUrl(r), null);
});
test('hand-off URLs are local placeholders carrying only non-secret display fields', () => {
  for (const r of SAMPLE_LIBRARY) { const url = mockProviderUrl(r); if (!url) continue; assert.ok(url.startsWith('mock-provider.html?')); assert.ok(!/^[a-z]+:/i.test(url)); assert.ok(!/token|password|cookie|session|stream/i.test(url)); }
});
test('no simulated library title can be imported as borrowed audio', () => {
  for (const r of SAMPLE_LIBRARY) { const decision = importDecision(r); assert.equal(decision.allowed, false); assert.match(decision.reason, /cannot be imported|never enters Maker|only files/i); }
});
console.log(`\n${passed} library model tests passed.`);
