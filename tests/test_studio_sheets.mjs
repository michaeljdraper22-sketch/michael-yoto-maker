import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const window = {};
window.window = window;
const context = vm.createContext({ window, console, Date, Math, setTimeout, clearTimeout });
for (const file of ['js/util.js', 'js/model.js', 'js/sheets.js']) {
  vm.runInContext(fs.readFileSync(path.join(root, file), 'utf8'), context, { filename: file });
}
const YM = window.YM;

function designedSheet(label) {
  const sheet = YM.newProject({ name: label });
  sheet.cards[0].bg = '#ffb020';
  sheet.cards[0].layers.push({ id: YM.uid('txt'), type: 'text', text: label, x: 2, y: 2, w: 40, h: 10 });
  return sheet;
}

function testNewBlankCopiesPrintSetupButNotArtwork() {
  const template = designedSheet('My project');
  template._atlas = { page: 3, total: 38 };
  template.page = { preset: 'custom', width: 200, height: 300, margin: 11, gap: 4.5 };
  template.card = { preset: 'custom', width: 55, height: 80, radius: 2.4 };
  template.layout = { auto: false, cols: 2, rows: 2 };
  YM.applyLayout(template);
  const templateBefore = JSON.stringify(template);

  const blank = YM.Sheets.newBlank('My project', template);
  assert.equal(blank.name, 'My project');
  assert.notEqual(blank.id, template.id);
  assert.deepEqual(JSON.parse(JSON.stringify(blank.page)), template.page);
  assert.deepEqual(JSON.parse(JSON.stringify(blank.card)), template.card);
  assert.deepEqual(JSON.parse(JSON.stringify(blank.layout)), template.layout);
  assert.equal(blank.cards.length, 4, 'inherits the manual 2 x 2 grid');
  assert.equal(YM.getLayout(blank).cols, 2);
  assert.equal(YM.getLayout(blank).rows, 2);
  assert.equal(YM.Sheets.countDesigns(blank), 0, 'a new sheet contains no artwork');
  assert.equal(blank._atlas, undefined, 'atlas metadata does not travel to a new blank sheet');
  assert.equal(new Set(blank.cards.map((card) => card.id)).size, 4);
  assert.ok(blank.cards.every((card) => card.layers.length === 0 && card.bg == null));
  assert.equal(JSON.stringify(template), templateBefore, 'making a blank sheet never mutates its template');

  // The clone is independent: editing the new page cannot change the template.
  blank.page.gap = 9;
  blank.card.width = 60;
  blank.layout.rows = 1;
  assert.equal(template.page.gap, 4.5);
  assert.equal(template.card.width, 55);
  assert.equal(template.layout.rows, 2);
}

function testNewBlankKeepsAutomaticLetterGrid() {
  const template = designedSheet('Cards');
  const blank = YM.Sheets.newBlank('Cards', template);
  assert.equal(blank.layout.auto, true);
  assert.equal(blank.cards.length, 9, 'US Letter still fits 9 CR80 cards');
  assert.equal(YM.getLayout(blank).cols, 3);
  assert.equal(YM.getLayout(blank).rows, 3);
  assert.ok(blank.createdAt && blank.updatedAt);
  assert.equal(YM.Sheets.countDesigns(blank), 0);
}

function testDefaultExportSelectionSkipsBlankSheets() {
  const sheets = [YM.newProject(), designedSheet('Two'), YM.newProject(), designedSheet('Four')];
  assert.deepEqual(Array.from(YM.Sheets.defaultExportSelection(sheets, 2)), [1, 3]);
  const blanks = [YM.newProject(), YM.newProject(), YM.newProject()];
  assert.deepEqual(Array.from(YM.Sheets.defaultExportSelection(blanks, 2)), [2], 'all blank: preselect Current sheet');
  assert.deepEqual(Array.from(YM.Sheets.defaultExportSelection(blanks, 999)), [2]);
  assert.deepEqual(Array.from(YM.Sheets.defaultExportSelection([], 0)), []);
}

function testExportSelectionIsSortedAndValidated() {
  assert.deepEqual(Array.from(YM.Sheets.exportSelection(new Set([3, 0, 2]), 5)), [0, 2, 3]);
  assert.deepEqual(Array.from(YM.Sheets.exportSelection([2, 2, -1, 5, 1.5, 1, '3'], 4)), [1, 2]);
  assert.deepEqual(Array.from(YM.Sheets.exportSelection(null, 4)), []);
}

function testPayloadCarriesEverySheetAndActivePage() {
  const sheets = [designedSheet('Doc'), YM.newProject({ name: 'Doc' }), designedSheet('Doc')];
  const payload = YM.Sheets.makePayload(sheets, 7, 'doc_fixed');
  assert.equal(payload.app, 'michael-yoto-maker');
  assert.equal(payload.version, 2);
  assert.equal(payload.name, 'Doc');
  assert.equal(payload.docId, 'doc_fixed');
  assert.equal(payload.activeSheet, 2, 'out-of-range active index clamps to the last page');
  assert.equal(payload.sheets.length, 3);
  assert.equal(payload.sheets, sheets, 'payload stores all pages without duplicating them under .project');
  assert.equal('project' in payload, false);
  assert.ok(!Number.isNaN(Date.parse(payload.savedAt)));
  assert.throws(() => YM.Sheets.makePayload([], 0, 'doc_fixed'), /at least one sheet/);
}

function testDocumentDesignDetectionAndLimit() {
  assert.equal(YM.Sheets.documentHasDesigns([YM.newProject(), YM.newProject()]), false);
  assert.equal(YM.Sheets.documentHasDesigns([YM.newProject(), designedSheet('Taken'), YM.newProject()]), true);
  assert.equal(YM.Sheets.MAX_SHEETS, 30);
}

const tests = [
  testNewBlankCopiesPrintSetupButNotArtwork,
  testNewBlankKeepsAutomaticLetterGrid,
  testDefaultExportSelectionSkipsBlankSheets,
  testExportSelectionIsSortedAndValidated,
  testPayloadCarriesEverySheetAndActivePage,
  testDocumentDesignDetectionAndLimit,
];
for (const test of tests) {
  test();
  console.log(`PASS ${test.name}`);
}
console.log(`${tests.length}/${tests.length} passed`);
