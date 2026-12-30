import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const window = {};
window.window = window;
const context = vm.createContext({ window, console, Date, Math, setTimeout, clearTimeout });
for (const file of ['js/util.js', 'js/model.js']) {
  vm.runInContext(fs.readFileSync(path.join(root, file), 'utf8'), context, { filename: file });
}
const YM = window.YM;

function sheet() {
  const project = YM.newProject();
  project.layout.auto = false;
  project.layout.cols = 3;
  project.layout.rows = 3;
  YM.applyLayout(project);
  return project;
}

function textCard(text) {
  return {
    id: YM.uid('card'),
    bg: '#f4e6c8',
    layers: [{
      id: YM.uid('txt'),
      type: 'text',
      text,
      name: text,
      x: 3.25,
      y: 5.5,
      w: 47.5,
      h: 18.25,
      rot: -2.5,
      size: 7.5,
      color: '#ffffff',
      bgColor: '#243f5a',
      bgRadius: 2.4,
      _metrics: { lines: [text], widths: [30], lineCount: 1 },
    }],
  };
}

function testNearestEmptyPrefersTheSpaceNextDoor() {
  const project = sheet();
  project.cards[0] = textCard('Front');
  project.cards[1] = textCard('Already used');
  // The old "next empty" action skipped to card 3. Card 4 is directly below.
  assert.equal(YM.nearestEmptyCard(project, 0), 3);
}

function testNearestEmptyDoesNotWrapToTheFarCorner() {
  const project = sheet();
  project.cards[8] = textCard('Bottom right');
  for (let i = 0; i < 8; i++) project.cards[i] = textCard(`Used ${i}`);
  project.cards[0] = YM.newCard();
  project.cards[5] = YM.newCard();
  project.cards[7] = YM.newCard();
  // Above and left are equally close; reading order picks index 5 (Card 6).
  assert.equal(YM.nearestEmptyCard(project, 8), 5);
  project.cards[5] = textCard('Now used');
  assert.equal(YM.nearestEmptyCard(project, 8), 7);
}

function testNearestEmptyUsesGridDistanceAndReadingOrder() {
  const project = sheet();
  project.cards[4] = textCard('Centre');
  // All four neighbours are one cell away; reading order picks above (index 1).
  assert.equal(YM.nearestEmptyCard(project, 4), 1);
  project.cards[3] = textCard('Filled');
  for (let i = 0; i < project.cards.length; i++) {
    if (i !== 4) project.cards[i] = textCard(`Filled ${i}`);
  }
  assert.equal(YM.nearestEmptyCard(project, 4), -1);
}

function testPlainWhiteAndHiddenArtworkCountAsEmpty() {
  const project = sheet();
  const card = project.cards[0];
  const textLayer = { id: 'txt_check', type: 'text', text: 'Check', opacity: 1, visible: true };

  card.bg = '#ffffff';
  card.layers = [];
  assert.equal(YM.hasContent(card), false, 'plain white background is an empty sticker space');

  card.bg = '#FFF';
  assert.equal(YM.hasContent(card), false, 'short white hex is also empty');

  card.bg = null;
  card.layers = [{ ...textLayer, visible: false, opacity: 1 }];
  assert.equal(YM.hasContent(card), false, 'hidden layer is empty');

  card.layers = [{ ...textLayer, visible: true, opacity: 0 }];
  assert.equal(YM.hasContent(card), false, 'fully transparent layer is empty');

  card.layers = [{ ...textLayer, visible: true, opacity: 0.2 }];
  assert.equal(YM.hasContent(card), true, 'visible artwork still counts as a design');

  card.layers = [];
  card.bg = '#123456';
  assert.equal(YM.hasContent(card), true, 'colored card background still counts as a design');
}

function testExplicitSelectedDestinationOverridesNearestEmpty() {
  const project = sheet();
  for (let i = 0; i < project.cards.length; i++) project.cards[i] = textCard(`Used ${i}`);
  project.cards[0] = textCard('Finished front');
  // These are blank cards left behind after deleting atlas artwork: white bg remains.
  project.cards[3] = { id: 'card_blank_3', bg: '#ffffff', layers: [] };
  project.cards[8] = { id: 'card_blank_8', bg: '#ffffff', layers: [] };
  assert.equal(YM.nearestEmptyCard(project, 0), 3);
  assert.equal(YM.duplicateCardTarget(project, 0, [0, 8]), 8, 'Ctrl-clicked destination wins over closer card 4');
  assert.equal(YM.duplicateCardTarget(project, 0, [8, 0]), 8, 'selection order does not matter');
  assert.equal(YM.duplicateCardTarget(project, 0, [0, 3]), 3);
  assert.equal(YM.duplicateCardTarget(project, 0, [0]), 3, 'single selection falls back to nearest empty');
  assert.equal(YM.duplicateCardTarget(project, 0, [0, 1]), 3, 'a filled Ctrl-click partner is not a destination');
  assert.equal(YM.duplicateCardTarget(project, 0, []), 3);
  assert.equal(YM.duplicateCardTarget(project, 3, [3, 0]), -1, 'an empty card cannot be the source');
  project.cards[3] = textCard('Now used');
  project.cards[8] = textCard('Now used');
  assert.equal(YM.duplicateCardTarget(project, 0, [0, 3, 8]), -1);
}

function testPairResolvesFromEitherActiveCard() {
  const project = sheet();
  project.cards[0] = textCard('Finished');
  project.cards[3] = { id: 'blank3', bg: '#ffffff', layers: [] };
  project.cards[6] = { id: 'blank6', bg: '#ffffff', layers: [] };
  // Ctrl-click order can put the empty card last (and therefore active).
  assert.deepEqual({ ...YM.resolveCardDuplicate(project, 6, [0, 6]) }, { source: 0, target: 6 });
  // Right-clicking the finished card makes it active; destination stays card 7.
  assert.deepEqual({ ...YM.resolveCardDuplicate(project, 0, [6, 0]) }, { source: 0, target: 6 });
  // A single empty card has no finished source, but a pair with a finished card does.
  assert.deepEqual({ ...YM.resolveCardDuplicate(project, 3, [3]) }, { source: -1, target: -1 });
  assert.deepEqual({ ...YM.resolveCardDuplicate(project, 3, [3, 0]) }, { source: 0, target: 3 });
  // Normal single-card use still chooses the nearest automatically.
  assert.deepEqual({ ...YM.resolveCardDuplicate(project, 0, [0]) }, { source: 0, target: 1 });
}

function testCloneCardIsExactButIndependentlyEditable() {
  const project = sheet();
  const source = {
    id: 'card_front',
    bg: '#123456',
    layers: [
      {
        id: 'img_front_art',
        type: 'image',
        name: 'Front artwork',
        x: -0.75,
        y: 1.25,
        w: 54.5,
        h: 92,
        rot: 3.5,
        opacity: 0.82,
        src: 'data:image/png;base64,AAAA',
        imgW: 2400,
        imgH: 3600,
        crop: { z: 0.61, cx: 0.37, cy: 0.58 },
        filters: { brightness: 108, contrast: 93, saturate: 121, hue: -9, blur: 0.15, grayscale: 4, sepia: 6 },
        flipH: true,
        palette: ['#112233', '#aabbcc'],
      },
      { id: 'txt_front_title', type: 'text', text: 'The Front', x: 4.25, y: 8.5, w: 45, h: 22, size: 8 },
      { id: 'shp_front_rule', type: 'shape', shape: 'ellipse', x: 10, y: 35, w: 34, h: 13, radius: 3.75 },
    ],
  };
  project.cards[0] = source;
  const sourceBefore = JSON.stringify(source);
  const copy = YM.cloneCard(source);

  assert.notEqual(copy, source);
  assert.notEqual(copy.id, source.id);
  assert.equal(copy.layers.length, 3);
  assert.equal(new Set(copy.layers.map((layer) => layer.id)).size, 3);
  for (const layer of copy.layers) {
    assert.ok(!source.layers.some((original) => original.id === layer.id));
  }
  const withoutIds = (card) => JSON.parse(JSON.stringify(card, (key, value) => (key === 'id' ? undefined : value)));
  assert.deepEqual(withoutIds(copy), withoutIds(source));

  copy.bg = '#000000';
  copy.layers[0].crop.cx = 0.1;
  copy.layers[0].filters.hue = 45;
  copy.layers[0].palette.push('#ffffff');
  copy.layers[1].text = 'The Back';
  copy.layers[2].x += 9;
  copy.layers.push({ id: 'extra', type: 'shape', shape: 'rect' });
  assert.equal(JSON.stringify(source), sourceBefore);
}

const tests = [
  testNearestEmptyPrefersTheSpaceNextDoor,
  testNearestEmptyDoesNotWrapToTheFarCorner,
  testNearestEmptyUsesGridDistanceAndReadingOrder,
  testPlainWhiteAndHiddenArtworkCountAsEmpty,
  testExplicitSelectedDestinationOverridesNearestEmpty,
  testPairResolvesFromEitherActiveCard,
  testCloneCardIsExactButIndependentlyEditable,
];
for (const test of tests) {
  test();
  console.log(`PASS ${test.name}`);
}
console.log(`${tests.length}/${tests.length} passed`);
