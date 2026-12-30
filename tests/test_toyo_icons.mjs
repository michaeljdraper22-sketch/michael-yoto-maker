/* Offline tests for the browser pixel finisher's pure typed-array recipes. */
import assert from 'node:assert/strict';
import { ICON_STAGES, ICON_PALETTES, RECIPE_KEYS, recipeKey, recipeLabel, roundedMask, vividEnhance, medianCutPalette, nearestPalette, blockMajority, renderPixelIcon } from '../web/maker/js/icon-pixel.js';

let passed = 0;
function test(name, fn) { try { fn(); passed += 1; console.log(`PASS ${name}`); } catch (e) { console.error(`FAIL ${name}`); throw e; } }
function synthetic(side) {
  const a = new Uint8ClampedArray(side * side * 4);
  for (let y = 0; y < side; y += 1) for (let x = 0; x < side; x += 1) {
    const i = (y * side + x) * 4; const u = x / side; const v = y / side;
    let r = 24 + 180 * u; let g = 30 + 120 * v; let b = 80 + 100 * (1 - u);
    if (u > .25 && u < .72 && v > .2 && v < .8) { r = 248; g = 198; b = 78; }
    if (u > .39 && u < .6 && v > .37 && v < .58) { r = 15; g = 24; b = 40; }
    if (u > .72 && v > .69) { r = 16; g = 103; b = 87; }
    a[i] = r; a[i + 1] = g; a[i + 2] = b; a[i + 3] = 255;
  }
  return a;
}
test('recipe ladder is four sharpness stages × two palettes', () => {
  assert.equal(ICON_STAGES.length, 4); assert.equal(ICON_PALETTES.length, 2); assert.equal(RECIPE_KEYS.length, 8); assert.equal(new Set(RECIPE_KEYS).size, 8);
  assert.equal(recipeKey(3, 'vivid'), 'vivid-crisp'); assert.equal(recipeLabel(2, 'classic'), 'Balanced · Classic'); assert.ok(RECIPE_KEYS.includes('classic-crisp_plus'));
});
test('rounded mask is opaque centrally and transparent at corners', () => {
  const m = roundedMask(2); assert.equal(m.length, 256); assert.ok(m[0] < 128 && m[255] < 128); assert.equal(m[8 * 16 + 8], 255); assert.ok(m[1] < 255 || m[16] < 255); assert.equal(roundedMask(0)[0], 255);
});
test('vivid enhancement changes saturation/contrast without poisoning alpha or range', () => {
  const a = synthetic(32); const e = vividEnhance(a); assert.equal(e.length, a.length);
  let diff = 0; for (let i = 0; i < a.length; i += 4) { assert.ok(e[i] >= 0 && e[i] <= 255 && e[i + 1] >= 0 && e[i + 1] <= 255 && e[i + 2] >= 0 && e[i + 2] <= 255); assert.equal(e[i + 3], 255); diff += Math.abs(e[i] - a[i]) + Math.abs(e[i + 1] - a[i + 1]) + Math.abs(e[i + 2] - a[i + 2]); }
  assert.ok(diff > 0);
});
test('median cut creates requested palette size and nearest mapping preserves block majorities', () => {
  const rgba = synthetic(32); const palette = medianCutPalette((() => { const n = 32 * 32 * 3; const out = new Uint8Array(n); for (let i = 0, j = 0; i < rgba.length; i += 4) { out[j++] = rgba[i]; out[j++] = rgba[i + 1]; out[j++] = rgba[i + 2]; } return out; })(), 16, true);
  assert.equal(palette.length, 16 * 3); assert.ok(palette.some((v) => v > 200));
  const idx = nearestPalette(rgba, 32, 32, palette); assert.equal(idx.length, 1024); assert.ok(idx.every((x) => x < 16));
  const out = blockMajority(idx, 32, 32, 16); assert.equal(out.length, 256); assert.ok(new Set(out).size > 3);
});
test('all eight recipes return deterministic 16×16 RGBA and believable stats', () => {
  for (const stage of [1, 2, 3, 4]) {
    const side = stage <= 2 ? (stage === 1 ? 32 : 48) : 64; const src = synthetic(side);
    for (const palette of ['classic', 'vivid']) {
      const a = renderPixelIcon(src, side, side, { stage, palette }); const b = renderPixelIcon(src, side, side, { stage, palette });
      assert.deepEqual(a.rgba, b.rgba); assert.equal(a.rgba.length, 1024); assert.equal(a.info.workingSize, side); assert.ok(a.info.paletteUsed >= 2 && a.info.paletteUsed <= 16); assert.ok(a.info.opaqueColours >= 2); assert.ok(a.info.meanLuma > 0); assert.equal(a.info.darkFraction >= 0 && a.info.darkFraction <= 1, true);
      assert.ok(a.rgba[3] < 128); assert.equal(a.rgba[8 * 16 * 4 + 8 * 4 + 3], 255);
      if (stage === 4) { assert.equal(a.info.inkBoost, true); assert.ok(a.info.inkMaskCells > 0); } else assert.equal(a.info.inkMaskCells, 0);
      if (palette === 'vivid') { assert.equal(a.info.paletteMethod, 'saturation-warmth weighted median cut'); assert.equal(a.info.colourBoost, 1.24); }
    }
  }
});
test('invalid recipes fail closed', () => {
  const src = synthetic(32); assert.throws(() => renderPixelIcon(src, 31, 31)); assert.throws(() => renderPixelIcon(src, 32, 32, { stage: 0 })); assert.throws(() => renderPixelIcon(src, 32, 32, { palette: 'neon' }));
});
console.log(`\n${passed} browser icon-pixel tests passed.`);
