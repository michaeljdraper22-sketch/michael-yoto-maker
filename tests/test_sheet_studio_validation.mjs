import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const studio = path.join(root, 'web', 'sheet-studio');
const window = {};
window.window = window;
const context = vm.createContext({ window, console, setTimeout, clearTimeout, URL, atob, TextEncoder, Uint8Array });
for (const file of ['js/util.js', 'js/model.js', 'js/sheets.js', 'js/validation.js']) {
  vm.runInContext(fs.readFileSync(path.join(studio, file), 'utf8'), context, { filename: file });
}
const YM = window.YM;
const V = YM.StudioValidation;

function readSample() {
  return JSON.parse(fs.readFileSync(path.join(studio, 'sample', 'two-sheet-sample.mym'), 'utf8'));
}
function minimal(overrides = {}) {
  return {
    app: 'michael-yoto-maker', version: 2, name: 'Validation sheet', docId: 'doc_test',
    activeSheet: 0,
    sheets: [{
      id: 'sheet_test', name: 'Validation sheet',
      page: { preset: 'letter', width: 215.9, height: 279.4, margin: 8, gap: 3 },
      card: { preset: 'yoto', width: 53.98, height: 85.6, radius: 3.18 },
      layout: { auto: true, cols: 3, rows: 3 },
      cards: [{ id: 'card_test', bg: null, layers: [] }],
    }],
    ...overrides,
  };
}
function withLayer(layer) {
  const doc = minimal();
  doc.sheets[0].cards[0].layers = [layer];
  return doc;
}
function image(extra = {}) {
  return {
    id: 'img_test', type: 'image', x: 0, y: 0, w: 53.98, h: 85.6, imgW: 100, imgH: 100,
    src: 'https://example.test/cover.png', ...extra,
  };
}
const PNG_1X1 = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Wl2pYQAAAAASUVORK5CYII=';
// Seven-by-five pixel rasters made only for these tests (Pillow, solid colour).
// They cover every permitted format plus the WebP container variants.
const RASTERS_7X5 = {
  png: 'iVBORw0KGgoAAAANSUhEUgAAAAcAAAAFCAIAAAAG+GGPAAAAFElEQVR4nGO85KbBgAGYMIWoIgoAij4BSjZZL0IAAAAASUVORK5CYII=',
  jpeg: '/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAoHBwgHBgoICAgLCgoLDhgQDg0NDh0VFhEYIx8lJCIfIiEmKzcvJik0KSEiMEExNDk7Pj4+JS5ESUM8SDc9Pjv/2wBDAQoLCw4NDhwQEBw7KCIoOzs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozv/wAARCAAFAAcDASIAAhEBAxEB/8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUFBAQAAAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkKFhcYGRolJicoKSo0NTY3ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/8QAHwEAAwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREAAgECBAQDBAcFBAQAAQJ3AAECAxEEBSExBhJBUQdhcRMiMoEIFEKRobHBCSMzUvAVYnLRChYkNOEl8RcYGRomJygpKjU2Nzg5OkNERUZHSElKU1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6goOEhYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3uLm6wsPExcbHyMnK0tPU1dbX2Nna4uPk5ebn6Onq8vP09fb3+Pn6/9oADAMBAAIRAxEAPwDPooorwD7o/9k=',
  jpegProgressive: '/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAoHBwgHBgoICAgLCgoLDhgQDg0NDh0VFhEYIx8lJCIfIiEmKzcvJik0KSEiMEExNDk7Pj4+JS5ESUM8SDc9Pjv/2wBDAQoLCw4NDhwQEBw7KCIoOzs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozv/wgARCAAFAAcDASIAAhEBAxEB/8QAFQABAQAAAAAAAAAAAAAAAAAAAAT/xAAUAQEAAAAAAAAAAAAAAAAAAAAF/9oADAMBAAIQAxAAAAGcHu//xAAUEAEAAAAAAAAAAAAAAAAAAAAA/9oACAEBAAEFAn//xAAUEQEAAAAAAAAAAAAAAAAAAAAA/9oACAEDAQE/AX//xAAUEQEAAAAAAAAAAAAAAAAAAAAA/9oACAECAQE/AX//xAAUEAEAAAAAAAAAAAAAAAAAAAAA/9oACAEBAAY/An//xAAUEAEAAAAAAAAAAAAAAAAAAAAA/9oACAEBAAE/IX//2gAMAwEAAgADAAAAEAv/xAAUEQEAAAAAAAAAAAAAAAAAAAAA/9oACAEDAQE/EH//xAAUEQEAAAAAAAAAAAAAAAAAAAAA/9oACAECAQE/EH//xAAUEAEAAAAAAAAAAAAAAAAAAAAA/9oACAEBAAE/EH//2Q==',
  gif: 'R0lGODdhBwAFAIEAANJGKAAAAAAAAAAAACwAAAAABwAFAAAIDAABCBxIsKDBgwcDAgA7',
  bmp: 'Qk2uAAAAAAAAADYAAAAoAAAABwAAAAUAAAABABgAAAAAAHgAAADEDgAAxA4AAAAAAAAAAAAAKEbSKEbSKEbSKEbSKEbSKEbSKEbSAAAAKEbSKEbSKEbSKEbSKEbSKEbSKEbSAAAAKEbSKEbSKEbSKEbSKEbSKEbSAAAAKEbSKEbSKEbSKEbSAAAAKEbSKEbSKEbSKEbSKEbSAAAAKEbSKEbSKEbSKEbSKEbSAAAA',
  webpLossy: 'UklGRjoAAABXRUJQVlA4IC4AAADQAQCdASoHAAUAAUAmJaACdLoB+AADsAD+6tR//KVeCxu5n/7aH9aH9aH/SgAA',
  webpLossless: 'UklGRh4AAABXRUJQVlA4TBEAAAAvBgABAAdQo0oXpf+BiOh/AAA=',
  webpExtended: 'UklGRl4AAABXRUJQVlA4WAoAAAAQAAAABgAABAAAQUxQSAoAAAABB1C8iAhERP8DVlA4IC4AAADQAQCdASoHAAUAAUAmJaACdLoB+AADsAD+6tR//KVeCxu5n/7aH9aH9aH/SgAA',
};

let passed = 0;
function test(name, fn) {
  fn();
  passed += 1;
  console.log(`PASS ${name}`);
}

test('two-sheet original sample opens with its cards, images and text', () => {
  const raw = readSample();
  assert.equal(raw.sheets.length, 2);
  const doc = V.normalizeDocument(raw);
  assert.equal(doc.sheets.length, 2);
  assert.equal(doc.name, 'Lantern Tales · Sample');
  assert.equal(doc.sheets[0].page.preset, 'letter');
  assert.equal(doc.sheets[1].page.preset, 'a4');
  assert.equal(doc.sheets[0].cards.length, 9);
  assert.equal(doc.sheets[1].cards.length, 9);
  assert.equal(YM.Sheets.countDesigns(doc.sheets[0]), 6);
  assert.equal(YM.Sheets.countDesigns(doc.sheets[1]), 6);
  assert.equal(V.findMissingImages(doc).length, 0);
  assert.equal(doc.sheets[0].cards[0].layers.filter((l) => l.type === 'image').length, 1);
  assert.equal(doc.sheets[0].cards[0].layers.find((l) => l.type === 'text').text, 'Moon Garden');
  assert.equal(doc.sheets[1].cards[0].layers.find((l) => l.type === 'image').assetRef.kind, 'icon');
});

test('invalid documents and unsupported versions fail with a useful error', () => {
  for (const [value, pattern] of [
    [null, /Not a Michael Yoto Maker project/],
    [{ ...minimal(), app: 'some-other-app' }, /not from Michael Yoto Maker/],
    [{ ...minimal(), version: 99 }, /version is not supported/],
    [{ ...minimal(), sheets: [] }, /no sheets/],
    [{ ...minimal(), sheets: Array(31).fill(minimal().sheets[0]) }, /more than 30 sheets/],
  ]) {
    assert.throws(() => V.normalizeDocument(value), pattern);
  }
});

test('oversized layouts and cards fail closed instead of allocating unbounded pages', () => {
  const many = minimal();
  many.sheets[0].page = { preset: 'custom', width: 1000, height: 1000, margin: 0, gap: 0 };
  many.sheets[0].card = { preset: 'custom', width: 50, height: 50, radius: 0 };
  many.sheets[0].layout = { auto: false, cols: 30, rows: 30 };
  assert.throws(() => V.normalizeDocument(many), /more than 100 cards/);

  const tooBig = minimal();
  tooBig.sheets[0].card = { preset: 'custom', width: 300, height: 300, radius: 1 };
  assert.throws(() => V.normalizeDocument(tooBig), /larger than the printable area/);
});

test('unknown fields, unknown layer types and prototype keys do not survive normalization', () => {
  const raw = JSON.parse(JSON.stringify(minimal()));
  raw.extraTopLevel = 'nope';
  raw.sheets[0].html = '<script>alert(1)</script>';
  raw.sheets[0].cards[0].layers = [
    { type: 'script', id: 'bad', src: 'javascript:alert(1)' },
    { type: 'text', id: 'txt', text: 'Hello', extraField: { polluted: true } },
  ];
  raw.__proto__ = { pollutedByProto: true };
  const doc = V.normalizeDocument(raw);
  assert.equal(doc.extraTopLevel, undefined);
  assert.equal(doc.sheets[0].html, undefined);
  assert.equal(doc.sheets[0].cards[0].layers.length, 1);
  assert.equal(doc.sheets[0].cards[0].layers[0].type, 'text');
  assert.equal(doc.sheets[0].cards[0].layers[0].extraField, undefined);
  assert.equal(({}).pollutedByProto, undefined);
  assert.equal(doc.sheets[0].cards[0].layers[0].text, 'Hello');
});

test('strings, geometry, colours and long text are bounded', () => {
  const raw = withLayer({
    id: 'txt_evil', type: 'text', text: 'x'.repeat(5000) + '<img src=x onerror=alert(1)>',
    font: 'Arial"; background:url(javascript:alert(1)); "', size: 99999, color: 'red;background:black',
    x: 1e12, y: -1e12, w: 1e12, h: 0, rot: 1e12, opacity: 87, align: 'justify', strokeWidth: 99,
  });
  const layer = V.normalizeDocument(raw).sheets[0].cards[0].layers[0];
  assert.ok(layer.text.length <= V.LIMITS.maxTextCharacters);
  assert.equal(layer.font, 'Arial');
  assert.ok(layer.size <= 400 && layer.size >= 0.5);
  assert.equal(layer.color, '#ffffff');
  assert.equal(layer.align, 'center');
  assert.ok(layer.opacity >= 0 && layer.opacity <= 1);
  assert.ok(Math.abs(layer.x) <= 5000 && Math.abs(layer.y) <= 5000);
  assert.ok(layer.w <= 5000 && layer.h >= 0.5);
  assert.ok(Math.abs(layer.rot) <= 3600);
  assert.ok(layer.strokeWidth <= 20);
});

test('raster data URLs are accepted only with a matching image signature', () => {
  const ok = withLayer(image({ src: `data:image/png;base64,${PNG_1X1}`, imgW: 1, imgH: 1 }));
  const layer = V.normalizeDocument(ok).sheets[0].cards[0].layers[0];
  assert.ok(layer.src.startsWith('data:image/png;base64,'));
  assert.equal(layer.missingReason, undefined);

  for (const bad of [
    'data:image/svg+xml;base64,PHN2Zz48c2NyaXB0PmFsZXJ0KDEpPC9zY3JpcHQ+PC9zdmc+',
    'data:image/png;base64,QUJDREVGRw==',
    'data:image/png;base64,not-valid***',
    'javascript:alert(1)',
    'blob:https://example.test/123',
  ]) {
    const layerBad = V.normalizeDocument(withLayer(image({ src: bad }))).sheets[0].cards[0].layers[0];
    assert.equal(layerBad.src, '', bad);
    assert.ok(layerBad.missingReason, bad);
  }
});

test('remote images become explicit pending references, never automatic fetches', () => {
  const raw = withLayer(image({ src: 'https://Images.example.test/art.png#part' }));
  raw.sheets[0].cards[0].layers.push(image({ id: 'img_http', src: 'http://insecure.example.test/x.png' }));
  raw.sheets[0].cards[0].layers.push(image({ id: 'img_creds', src: 'https://user:pass@example.test/x.png' }));
  const doc = V.normalizeDocument(raw);
  const layers = doc.sheets[0].cards[0].layers;
  assert.equal(layers[0].src, '');
  assert.equal(layers[0].remoteUrl, 'https://images.example.test/art.png');
  assert.match(layers[0].missingReason, /permission/);
  assert.deepEqual(Array.from(V.remoteUrlsForDocument(doc)), ['https://images.example.test/art.png']);
  assert.equal(layers[1].remoteUrl, undefined);
  assert.equal(layers[1].src, '');
  assert.equal(layers[2].remoteUrl, undefined);
  const restored = V.allowRemoteImages(doc, ['https://other.example.test/art.png']);
  assert.equal(restored, 0);
  assert.equal(layers[0].src, '');
  assert.equal(V.allowRemoteImages(doc, V.remoteUrlsForDocument(doc)), 1);
  assert.equal(layers[0].src, 'https://images.example.test/art.png');
  assert.equal(V.findMissingImages(doc).length, 2);
});

test('huge declared image dimensions become a visible missing-art reason', () => {
  const layer = V.normalizeDocument(withLayer(image({ src: `data:image/png;base64,${PNG_1X1}`, imgW: 12000, imgH: 12000 })))
    .sheets[0].cards[0].layers[0];
  assert.equal(layer.src, '');
  assert.match(layer.missingReason, /dimensions are too large/);
  assert.equal(layer.imgW, 1);
});

test('more than 30 sheets and malformed active index are handled predictably', () => {
  const base = minimal().sheets[0];
  const ok = minimal({ sheets: Array(30).fill(base), activeSheet: 999 });
  assert.equal(V.normalizeDocument(ok).activeSheet, 29);
  assert.throws(() => V.normalizeDocument(minimal({ sheets: Array(31).fill(base) })), /more than 30/);
});

test('every permitted raster header is parsed and the real dimensions replace untrusted metadata', () => {
  for (const [kind, b64] of Object.entries(RASTERS_7X5)) {
    const mime = kind.startsWith('jpeg') ? 'image/jpeg' : kind.startsWith('webp') ? 'image/webp' : 'image/' + kind;
    const raw = withLayer(image({ src: `data:${mime};base64,${b64}`, imgW: 999, imgH: 1 }));
    const layer = V.normalizeDocument(raw).sheets[0].cards[0].layers[0];
    assert.equal(layer.missingReason, undefined, kind);
    assert.equal(layer.imgW, 7, kind);
    assert.equal(layer.imgH, 5, kind);
  }
});

test('actual oversized or unreadable raster headers are rejected before the browser decodes them', () => {
  const png = Buffer.from(RASTERS_7X5.png, 'base64');
  const wide = Buffer.from(png);
  wide.writeUInt32BE(V.LIMITS.maxImageDimension + 1, 16);
  const manyPixels = Buffer.from(png);
  manyPixels.writeUInt32BE(10000, 16);
  manyPixels.writeUInt32BE(10000, 20);
  const corrupt = Buffer.concat([png.subarray(0, 8), Buffer.alloc(40)]);
  for (const [bytes, pattern] of [
    [wide, /dimensions are too large/],
    [manyPixels, /dimensions are too large/], // 100 MP exceeds 48 MP even though each side is under 12,000
    [corrupt, /could not be read safely/],
  ]) {
    const data = 'data:image/png;base64,' + bytes.toString('base64');
    const layer = V.normalizeDocument(withLayer(image({ src: data, imgW: 1, imgH: 1 }))).sheets[0].cards[0].layers[0];
    assert.equal(layer.src, '');
    assert.match(layer.missingReason, pattern);
  }
  // A valid PNG hidden behind a JPEG MIME label is not accepted.
  const mislabeled = V.normalizeDocument(withLayer(image({ src: `data:image/jpeg;base64,${RASTERS_7X5.png}`, imgW: 7, imgH: 5 })))
    .sheets[0].cards[0].layers[0];
  assert.equal(mislabeled.src, '');
  assert.match(mislabeled.missingReason, /does not match/);
});

console.log(`${passed}/${passed} passed`);
