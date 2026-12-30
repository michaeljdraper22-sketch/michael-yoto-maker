import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const window = {};
window.window = window;
const context = vm.createContext({ window, console, Date, Math, setTimeout, clearTimeout, TextEncoder, Uint8Array, Uint32Array, DataView });
for (const file of ['js/util.js', 'js/model.js', 'js/pdf.js']) {
  vm.runInContext(fs.readFileSync(path.join(root, file), 'utf8'), context, { filename: file });
}
const YM = window.YM;
const E = YM.Export;

function ascii(bytes) {
  return Buffer.from(bytes).toString('latin1');
}

function testMultiPagePDFHasValidObjectsAndXref() {
  const pages = [
    { pageWMM: 215.9, pageHMM: 279.4, rgbBytes: new Uint8Array([255, 0, 0]), imgW: 1, imgH: 1, compressed: false },
    { pageWMM: 210, pageHMM: 297, rgbBytes: new Uint8Array([0, 255, 0, 0, 0, 255]), imgW: 2, imgH: 1, compressed: false },
    { pageWMM: 215.9, pageHMM: 279.4, rgbBytes: new Uint8Array([10, 20, 30]), imgW: 1, imgH: 1, compressed: true },
  ];
  const bytes = E.buildPDFPages(pages, 'Three sheets');
  const text = ascii(bytes);
  assert.ok(text.startsWith('%PDF-1.4\n'));

  // Highest object = 2 + 3 per page = 11, so xref has entries 0..11 and /Size is 12.
  assert.match(text, /\/Type \/Pages \/Kids \[3 0 R 6 0 R 9 0 R\] \/Count 3/);
  assert.match(text, /trailer\n<< \/Size 12 \/Root 1 0 R/);
  const xrefAt = text.lastIndexOf('\nxref\n') + 1;
  assert.ok(xrefAt > 0);
  assert.ok(text.slice(xrefAt).startsWith('xref\n0 12\n0000000000 65535 f \n'));
  const startxref = Number(text.match(/startxref\n(\d+)\n%%EOF\n$/)[1]);
  assert.equal(startxref, xrefAt);

  const entries = text.slice(xrefAt).split('trailer\n')[0].trim().split('\n').slice(3);
  assert.equal(entries.length, 11);
  for (let n = 1; n <= 11; n++) {
    const offset = Number(entries[n - 1].slice(0, 10));
    assert.equal(text.slice(offset, offset + `${n} 0 obj\n`.length), `${n} 0 obj\n`, `xref offset for object ${n}`);
  }
  assert.match(text, /3 0 obj\n<< \/Type \/Page .*\/MediaBox \[0 0 612 792\] .*\/Im0 5 0 R .*\/Contents 4 0 R/);
  assert.match(text, /6 0 obj\n<< \/Type \/Page .*\/MediaBox \[0 0 595\.276 841\.89\] .*\/Im0 8 0 R .*\/Contents 7 0 R/);
  assert.match(text, /9 0 obj\n<< \/Type \/Page .*\/Im0 11 0 R .*\/Contents 10 0 R/);
  assert.match(text, /\/Filter \/FlateDecode \/Length 3/);
  assert.match(text, /\/Title \(Three sheets\)/);

  // One-page backwards-compatible wrapper keeps the same valid object layout.
  const single = ascii(E.buildPDF(215.9, 279.4, new Uint8Array([1, 2, 3]), 1, 1, false, 'One'));
  assert.match(single, /\/Count 1/);
  assert.match(single, /trailer\n<< \/Size 6 \/Root 1 0 R/);
  assert.ok(single.includes('xref\n0 6\n'));
  assert.throws(() => E.buildPDFPages([], 'Empty'), /at least one page/);
}

function testZipIsStoredValidAndRecoverable() {
  const now = new Date(2026, 11, 29, 17, 30, 20);
  const hello = new TextEncoder().encode('hello');
  const world = new Uint8Array([0, 1, 2, 253, 254, 255]);
  const zip = E.buildZip([
    { name: 'Sheet 1.txt', data: hello },
    { name: 'Sheet 2.bin', data: world },
  ], now);
  const view = new DataView(zip.buffer, zip.byteOffset, zip.byteLength);
  const text = ascii(zip);
  assert.equal(view.getUint32(0, true), 0x04034b50);
  assert.equal(view.getUint16(6, true), 0x0800, 'UTF-8 filename flag');
  assert.equal(view.getUint16(8, true), 0, 'stored, no extra compression');
  assert.equal(view.getUint32(14, true), 0x3610a686, 'known CRC-32 for "hello"');
  assert.equal(view.getUint32(18, true), hello.length);
  assert.equal(view.getUint32(22, true), hello.length);
  assert.ok(text.includes('Sheet 1.txt'));
  assert.equal(text.slice(text.indexOf('hello'), text.indexOf('hello') + 5), 'hello');

  const eocd = zip.length - 22;
  assert.equal(view.getUint32(eocd, true), 0x06054b50);
  assert.equal(view.getUint16(eocd + 8, true), 2);
  assert.equal(view.getUint16(eocd + 10, true), 2);
  const centralOffset = view.getUint32(eocd + 16, true);
  assert.equal(view.getUint32(centralOffset, true), 0x02014b50);
  assert.equal(view.getUint32(centralOffset + 42, true), 0, 'first central entry points at local header 0');
  assert.equal(view.getUint32(centralOffset + 16, true), 0x3610a686);
  assert.ok(centralOffset < eocd);

  assert.throws(() => E.buildZip([]), /No files/);
  // CRC of all 256 byte values plus final wrapping byte catches byte-order bugs.
  const all = E.buildZip([{ name: 'a', data: new Uint8Array(Array.from({ length: 256 }, (_, i) => i)) }], now);
  const allView = new DataView(all.buffer, all.byteOffset, all.byteLength);
  assert.equal(allView.getUint32(14, true), 0x29058c73);
}

const tests = [testMultiPagePDFHasValidObjectsAndXref, testZipIsStoredValidAndRecoverable];
for (const test of tests) {
  test();
  console.log(`PASS ${test.name}`);
}
console.log(`${tests.length}/${tests.length} passed`);
