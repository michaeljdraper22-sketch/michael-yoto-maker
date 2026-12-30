/* Offline portable-draft ZIP writer tests (store-only, CRC32, UTF-8 names). */
import assert from 'node:assert/strict';
import { writeFileSync, mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { execFileSync } from 'node:child_process';
import { crc32, createStoredZip } from '../web/maker/js/zip.js';

assert.equal(crc32(new TextEncoder().encode('123456789')), 0xcbf43926);
const entries = [
  { name: 'README.txt', data: 'TOYO Maker portable draft\n' },
  { name: 'manifest.json', data: JSON.stringify({ tracks: ['one', 'two'], note: 'café — synthetic' }) },
  { name: 'tracks/0001 - First track.mp3', data: new Blob([new Uint8Array([255, 251, 144, 0, 1, 2, 3, 4, 5])]) },
  { name: 'tracks/0002 - Second track.mp3', data: new Uint8Array(65537).fill(42) },
];
let previous = 0; let callbacks = 0;
const { blob, entries: listing } = await createStoredZip(entries, { onProgress: (v) => { assert.ok(v >= previous); previous = v; callbacks += 1; } });
assert.equal(listing.length, 4); assert.equal(listing[2].size, 9); assert.equal(listing[3].size, 65537); assert.equal(callbacks > 0, true); assert.equal(previous, 1);
const dir = mkdtempSync(join(tmpdir(), 'toyo-zip-test-'));
try {
  const zipPath = join(dir, 'draft.zip'); writeFileSync(zipPath, Buffer.from(await blob.arrayBuffer()));
  const script = 'import sys,zipfile,json; z=zipfile.ZipFile(sys.argv[1]); print(json.dumps({"bad":z.testzip(),"names":z.namelist(),"sizes":{i.filename:i.file_size for i in z.infolist()},"manifest":json.loads(z.read("manifest.json")),"track":list(z.read("tracks/0001 - First track.mp3"))}))';
  let raw; let lastError;
  for (const executable of [process.env.TOYO_PYTHON, 'python', 'python3', 'py'].filter(Boolean)) {
    try { raw = execFileSync(executable, ['-c', script, zipPath], { encoding: 'utf8' }); break; } catch (error) { lastError = error; if (error.code !== 'ENOENT') throw error; }
  }
  if (!raw) throw lastError;
  const checked = JSON.parse(raw);
  assert.equal(checked.bad, null); assert.deepEqual(checked.names, entries.map((e) => e.name)); assert.equal(checked.sizes[entries[3].name], 65537);
  assert.match(checked.manifest.note, /café — synthetic/); assert.deepEqual(checked.track, [255, 251, 144, 0, 1, 2, 3, 4, 5]);
  console.log('PASS CRC32, UTF-8 store-only ZIP, Blob parts, progress, Python zipfile validation');
} finally { rmSync(dir, { recursive: true, force: true }); }
