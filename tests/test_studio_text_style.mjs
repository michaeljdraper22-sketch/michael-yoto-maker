import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const window = {};
window.window = window;
const context = vm.createContext({ window, console, Date, Math, setTimeout, clearTimeout });
for (const file of ['js/util.js', 'js/model.js', 'js/render.js']) {
  vm.runInContext(fs.readFileSync(path.join(root, file), 'utf8'), context, { filename: file });
}
const YM = window.YM;

/** Minimal 2D context that records how text is painted and whether a shadow is attached. */
function recordingContext() {
  const ops = [];
  const stack = [];
  const ctx = {
    _ppmm: 4,
    shadowColor: 'rgba(0, 0, 0, 0)',
    shadowBlur: 0,
    shadowOffsetX: 0,
    shadowOffsetY: 0,
    save() {
      stack.push({
        shadowColor: ctx.shadowColor,
        shadowBlur: ctx.shadowBlur,
        shadowOffsetX: ctx.shadowOffsetX,
        shadowOffsetY: ctx.shadowOffsetY,
      });
    },
    restore() { Object.assign(ctx, stack.pop()); },
    translate() {},
    rotate() {},
    measureText(value) { return { width: String(value).length * 5 }; },
    fillText(value) {
      ops.push({ op: 'fillText', text: value, shadow: ctx.shadowColor, blur: ctx.shadowBlur, offsetY: ctx.shadowOffsetY });
    },
    strokeText(value) {
      ops.push({ op: 'strokeText', text: value, shadow: ctx.shadowColor, blur: ctx.shadowBlur, offsetY: ctx.shadowOffsetY });
    },
    fillRect() {},
    ops,
  };
  return ctx;
}

function titleLayer() {
  const project = YM.newProject();
  const layer = YM.newTextLayer(project.cards[0], project, 'Title');
  layer.shadow = true;
  layer.shadowColor = '#000000';
  layer.shadowBlur = 1.2;
  layer.shadowOffsetX = 0;
  layer.shadowOffsetY = 0.5;
  layer.strokeWidth = 0.45;
  layer.strokeColor = '#111111';
  layer.color = '#ffffff';
  return layer;
}

function testOutlinedTextCastsOneShadowThenDrawsFillUnderOutline() {
  const ctx = recordingContext();
  YM.Render.drawTextLayer(ctx, titleLayer());
  assert.deepEqual(ctx.ops.map((op) => op.op), ['strokeText', 'fillText', 'strokeText']);

  const shadowed = ctx.ops.filter((op) => op.shadow !== 'rgba(0, 0, 0, 0)' && op.shadow != null);
  assert.equal(shadowed.length, 1, 'exactly one paint operation casts the shadow');
  assert.equal(shadowed[0].op, 'strokeText', 'the outer outlined silhouette casts the shadow');
  assert.equal(shadowed[0].shadow, '#000000');
  assert.equal(shadowed[0].blur, 4.8);
  assert.equal(shadowed[0].offsetY, 2);

  const [shadowPass, fill, outline] = ctx.ops;
  assert.equal(shadowPass.op, 'strokeText');
  assert.equal(fill.op, 'fillText');
  assert.equal(outline.op, 'strokeText');
  assert.equal(fill.shadow, 'rgba(0, 0, 0, 0)', 'the visible fill does not also cast a shadow');
  assert.equal(outline.shadow, 'rgba(0, 0, 0, 0)', 'the visible outline does not also cast a shadow');
}

function testTextWithoutOutlineShadowsTheFillOnce() {
  const layer = titleLayer();
  layer.strokeWidth = 0;
  const ctx = recordingContext();
  YM.Render.drawTextLayer(ctx, layer);
  assert.deepEqual(ctx.ops.map((op) => op.op), ['fillText', 'fillText']);
  assert.equal(ctx.ops[0].shadow, '#000000');
  assert.equal(ctx.ops[1].shadow, 'rgba(0, 0, 0, 0)');
}

function testShadowOffLeavesOnlyFillAndCentredOutline() {
  const layer = titleLayer();
  layer.shadow = false;
  const ctx = recordingContext();
  YM.Render.drawTextLayer(ctx, layer);
  assert.deepEqual(ctx.ops.map((op) => op.op), ['fillText', 'strokeText']);
  assert.ok(ctx.ops.every((op) => op.shadow === 'rgba(0, 0, 0, 0)'));
}

const tests = [
  testOutlinedTextCastsOneShadowThenDrawsFillUnderOutline,
  testTextWithoutOutlineShadowsTheFillOnce,
  testShadowOffLeavesOnlyFillAndCentredOutline,
];
for (const test of tests) {
  test();
  console.log(`PASS ${test.name}`);
}
console.log(`${tests.length}/${tests.length} passed`);
