/*
 * Browser-only pixel finishing for TOYO Maker's Icon Studio.
 *
 * This is a dependency-free JavaScript port of the Classic/Vivid Soft,
 * Balanced, Crisp and Crisp+ recipes in service/iconlab_pixels.py. Canvas in
 * the caller supplies a square resized RGB(A) working image; everything here
 * (weighted median cut, nearest palette, block majority, ink emphasis and
 * rounded RGBA mask) runs locally in the browser with typed arrays.
 *
 * It finishes supplied source illustrations into 16x16 icons. It is not a
 * text-to-image generator and makes no network/model call.
 */

export const ICON_STAGES = Object.freeze([
  { stage: 1, key: 'soft', label: 'Soft', summary: '32 px palette map → 2×2 majority' },
  { stage: 2, key: 'balanced', label: 'Balanced', summary: '48 px palette map → 3×3 majority' },
  { stage: 3, key: 'crisp', label: 'Crisp', summary: 'direct 16-colour block majority' },
  { stage: 4, key: 'crisp_plus', label: 'Crisp+', summary: 'Crisp with dark-edge ink emphasis' },
]);
export const ICON_PALETTES = Object.freeze([
  { key: 'classic', label: 'Classic', summary: 'area-weighted median-cut palette' },
  { key: 'vivid', label: 'Vivid', summary: 'saturation/warmth-weighted cut + colour lift' },
]);
export const ICON_COLOURS = 16;
export const ICON_COLOUR_BOOST = 1.24;
export const ICON_CONTRAST_BOOST = 1.08;
export const ICON_INK_LUMA = 90;
export const ICON_INK_FRACTION = 0.20;

export const RECIPE_KEYS = Object.freeze(ICON_PALETTES.flatMap((p) => ICON_STAGES.map((s) => `${p.key}-${s.key}`)));

export function recipeLabel(stage, palette) {
  const s = ICON_STAGES.find((x) => x.stage === Number(stage));
  const p = ICON_PALETTES.find((x) => x.key === palette);
  return `${s?.label || `Stage ${stage}`} · ${p?.label || palette}`;
}
export function recipeKey(stage, palette) { return `${palette}-${ICON_STAGES.find((x) => x.stage === Number(stage))?.key || stage}`; }

/** Alpha mask for Pillow-style rounded 16×16 corners. 4×4 supersampling gives antialiased edge alpha. */
export function roundedMask(radius = 2) {
  const mask = new Uint8ClampedArray(256);
  const r = Math.max(0, Math.min(7.5, Number(radius) || 0));
  for (let y = 0; y < 16; y += 1) {
    for (let x = 0; x < 16; x += 1) {
      if (!r) { mask[y * 16 + x] = 255; continue; }
      let inside = 0;
      for (let sy = 0; sy < 4; sy += 1) for (let sx = 0; sx < 4; sx += 1) {
        const px = x + (sx + .5) / 4; const py = y + (sy + .5) / 4;
        let dx = 0; let dy = 0;
        if (px < r) dx = r - px; else if (px > 16 - r) dx = px - (16 - r);
        if (py < r) dy = r - py; else if (py > 16 - r) dy = py - (16 - r);
        if (dx * dx + dy * dy <= r * r) inside += 1;
      }
      mask[y * 16 + x] = Math.round(inside / 16 * 255);
    }
  }
  return mask;
}
const MASK_CACHE = new Map();
function maskFor(radius) { if (!MASK_CACHE.has(radius)) MASK_CACHE.set(radius, roundedMask(radius)); return MASK_CACHE.get(radius); }

/** Pillow-like colour/contrast lift used by the Vivid recipe. */
export function vividEnhance(rgba) {
  const out = new Uint8ClampedArray(rgba.length);
  let sumGray = 0; let pixels = 0;
  for (let i = 0; i < rgba.length; i += 4) {
    const r = rgba[i]; const g = rgba[i + 1]; const b = rgba[i + 2];
    const gray = 0.299 * r + 0.587 * g + 0.114 * b;
    const rr = gray + (r - gray) * ICON_COLOUR_BOOST;
    const gg = gray + (g - gray) * ICON_COLOUR_BOOST;
    const bb = gray + (b - gray) * ICON_COLOUR_BOOST;
    out[i] = Math.max(0, Math.min(255, rr)); out[i + 1] = Math.max(0, Math.min(255, gg)); out[i + 2] = Math.max(0, Math.min(255, bb)); out[i + 3] = 255;
    sumGray += 0.299 * out[i] + 0.587 * out[i + 1] + 0.114 * out[i + 2]; pixels += 1;
  }
  const mean = pixels ? sumGray / pixels : 128;
  for (let i = 0; i < out.length; i += 4) {
    out[i] = Math.max(0, Math.min(255, mean + (out[i] - mean) * ICON_CONTRAST_BOOST));
    out[i + 1] = Math.max(0, Math.min(255, mean + (out[i + 1] - mean) * ICON_CONTRAST_BOOST));
    out[i + 2] = Math.max(0, Math.min(255, mean + (out[i + 2] - mean) * ICON_CONTRAST_BOOST));
  }
  return out;
}

/** Nearest-neighbour 80×80 RGB sample used for palette estimation. */
export function sample80(rgba, width, height) {
  const out = new Uint8Array(80 * 80 * 3); let o = 0;
  for (let y = 0; y < 80; y += 1) { const sy = Math.min(height - 1, Math.floor((y + .5) * height / 80)); for (let x = 0; x < 80; x += 1) { const sx = Math.min(width - 1, Math.floor((x + .5) * width / 80)); const i = (sy * width + sx) * 4; out[o++] = rgba[i]; out[o++] = rgba[i + 1]; out[o++] = rgba[i + 2]; } }
  return out;
}

/**
 * Median-cut palette. With vivid=true, pixels carry saturation + warmth
 * weights exactly in the spirit of the desktop finisher, so gold/peach cues
 * survive large flat regions.
 */
export function medianCutPalette(sampleRgb, colours = ICON_COLOURS, vivid = false) {
  const n = Math.floor(sampleRgb.length / 3);
  const arr = new Float32Array(n * 3); const weights = new Float32Array(n); const baseOrder = new Uint32Array(n);
  for (let i = 0; i < n; i += 1) {
    const r = sampleRgb[i * 3]; const g = sampleRgb[i * 3 + 1]; const b = sampleRgb[i * 3 + 2];
    arr[i * 3] = r; arr[i * 3 + 1] = g; arr[i * 3 + 2] = b; baseOrder[i] = i;
    if (vivid) {
      const mx = Math.max(r, g, b); const mn = Math.min(r, g, b); const sat = (mx - mn) / Math.max(mx, 1);
      const warm = Math.max(0, Math.min(1, (Math.max(r, g) - b) / 255));
      weights[i] = 0.30 + 1.65 * sat + 0.80 * warm;
    } else weights[i] = 1;
  }
  const colourCount = Math.max(2, Math.min(64, Number(colours) || 16));
  let boxes = [baseOrder];
  while (boxes.length < colourCount) {
    let bestIdx = -1; let bestVal = -1; let bestChannel = -1; let bestRanges = null;
    for (let bi = 0; bi < boxes.length; bi += 1) {
      const box = boxes[bi]; if (box.length < 2) continue;
      let minR = 255; let maxR = 0; let minG = 255; let maxG = 0; let minB = 255; let maxB = 0; let wsum = 0;
      for (let j = 0; j < box.length; j += 1) { const p = box[j]; const r = arr[p * 3]; const g = arr[p * 3 + 1]; const b = arr[p * 3 + 2]; if (r < minR) minR = r; if (r > maxR) maxR = r; if (g < minG) minG = g; if (g > maxG) maxG = g; if (b < minB) minB = b; if (b > maxB) maxB = b; wsum += weights[p]; }
      const ranges = [maxR - minR, maxG - minG, maxB - minB]; let ch = 0; if (ranges[1] > ranges[ch]) ch = 1; if (ranges[2] > ranges[ch]) ch = 2;
      const score = ranges[ch] * Math.sqrt(Math.max(0, wsum));
      if (score > bestVal) { bestVal = score; bestIdx = bi; bestChannel = ch; bestRanges = ranges; }
    }
    if (bestIdx < 0 || bestVal <= 0.01) break;
    const box = boxes.splice(bestIdx, 1)[0];
    const sorted = Array.from(box).sort((a, b) => arr[a * 3 + bestChannel] - arr[b * 3 + bestChannel] || a - b);
    let total = 0; for (const p of sorted) total += weights[p];
    const half = total / 2; let cum = 0; let cut = 1;
    for (let j = 0; j < sorted.length; j += 1) { cum += weights[sorted[j]]; if (cum >= half) { cut = j + 1; break; } }
    cut = Math.max(1, Math.min(sorted.length - 1, cut));
    boxes.push(Uint32Array.from(sorted.slice(0, cut))); boxes.push(Uint32Array.from(sorted.slice(cut)));
    void bestRanges;
  }
  const palette = new Uint8Array(boxes.length * 3); let off = 0;
  for (const box of boxes) {
    let sr = 0; let sg = 0; let sb = 0; let sw = 0;
    for (let j = 0; j < box.length; j += 1) { const p = box[j]; const wt = weights[p]; sr += arr[p * 3] * wt; sg += arr[p * 3 + 1] * wt; sb += arr[p * 3 + 2] * wt; sw += wt; }
    const div = Math.max(sw, 1e-6); palette[off++] = Math.max(0, Math.min(255, Math.round(sr / div))); palette[off++] = Math.max(0, Math.min(255, Math.round(sg / div))); palette[off++] = Math.max(0, Math.min(255, Math.round(sb / div)));
  }
  return palette;
}

export function nearestPalette(rgba, width, height, palette) {
  const count = Math.floor(palette.length / 3); const out = new Uint8Array(width * height); const pal = new Float32Array(count * 3);
  for (let c = 0; c < count; c += 1) { pal[c * 3] = palette[c * 3]; pal[c * 3 + 1] = palette[c * 3 + 1]; pal[c * 3 + 2] = palette[c * 3 + 2]; }
  for (let p = 0; p < out.length; p += 1) {
    const i = p * 4; const r = rgba[i]; const g = rgba[i + 1]; const b = rgba[i + 2]; let best = 0; let bestD = Infinity;
    for (let c = 0; c < count; c += 1) { const dr = r - pal[c * 3]; const dg = g - pal[c * 3 + 1]; const db = b - pal[c * 3 + 2]; const d = dr * dr + dg * dg + db * db; if (d < bestD) { bestD = d; best = c; } }
    out[p] = best;
  }
  return out;
}

export function blockMajority(indices, width, height, colours) {
  const pw = Math.floor(width / 16); const ph = Math.floor(height / 16); const out = new Uint8Array(256); const counts = new Uint16Array(colours);
  for (let cy = 0; cy < 16; cy += 1) for (let cx = 0; cx < 16; cx += 1) {
    counts.fill(0); let best = 0; let bestCount = -1;
    for (let yy = cy * ph; yy < (cy + 1) * ph; yy += 1) { const row = yy * width + cx * pw; for (let xx = 0; xx < pw; xx += 1) counts[indices[row + xx]] += 1; }
    for (let c = 0; c < colours; c += 1) if (counts[c] > bestCount) { bestCount = counts[c]; best = c; }
    out[cy * 16 + cx] = best;
  }
  return out;
}

/** Grey fraction per 16×16 block on the unboosted working source. */
export function inkMask(rgba, width, height) {
  const pw = Math.floor(width / 16); const ph = Math.floor(height / 16); const mask = new Uint8Array(256);
  for (let cy = 0; cy < 16; cy += 1) for (let cx = 0; cx < 16; cx += 1) {
    let dark = 0; const total = pw * ph;
    for (let yy = cy * ph; yy < (cy + 1) * ph; yy += 1) for (let xx = cx * pw; xx < (cx + 1) * pw; xx += 1) {
      const i = (yy * width + xx) * 4; const lum = 0.2126 * rgba[i] + 0.7152 * rgba[i + 1] + 0.0722 * rgba[i + 2]; if (lum < ICON_INK_LUMA) dark += 1;
    }
    if (dark / total >= ICON_INK_FRACTION) mask[cy * 16 + cx] = 1;
  }
  return mask;
}

export function paletteHex(palette) {
  const out = []; for (let i = 0; i < palette.length; i += 3) out.push(`#${[palette[i], palette[i + 1], palette[i + 2]].map((v) => v.toString(16).padStart(2, '0')).join('')}`); return out;
}

/**
 * Finish one icon.
 * workingRgba: RGBA Uint8ClampedArray of the square source resized by Canvas
 *              (32² for Soft, 48² for Balanced, source 512² for Crisp).
 */
export function renderPixelIcon(workingRgba, width, height, { stage = 2, palette = 'vivid', colours = ICON_COLOURS, roundingRadius = 2 } = {}) {
  if (![1, 2, 3, 4].includes(Number(stage))) throw new Error('Stage must be Soft(1), Balanced(2), Crisp(3) or Crisp+(4).');
  if (!['classic', 'vivid'].includes(palette)) throw new Error('Palette must be classic or vivid.');
  const dimsValid = width === height && Number.isInteger(width) && width % 16 === 0 && width >= 32;
  if (!dimsValid) throw new Error('The square working source must be at least 32 px and divisible by 16.');
  const requested = Math.max(2, Math.min(64, Number(colours) || ICON_COLOURS));
  const unboosted = workingRgba instanceof Uint8ClampedArray ? workingRgba : new Uint8ClampedArray(workingRgba);
  const vivid = palette === 'vivid';
  const working = vivid ? vividEnhance(unboosted) : unboosted;
  const sample = sample80(working, width, height);
  const pal = medianCutPalette(sample, requested, vivid);
  const idx = nearestPalette(working, width, height, pal);
  const coloursUsed = Math.floor(pal.length / 3);
  const out = blockMajority(idx, width, height, coloursUsed);
  let inkMaskCells = 0;
  if (Number(stage) === 4) {
    const mask = inkMask(unboosted, width, height);
    let darkest = 0; let darkestSum = Infinity;
    if (vivid) { for (let c = 0; c < coloursUsed; c += 1) { const sum = pal[c * 3] + pal[c * 3 + 1] + pal[c * 3 + 2]; if (sum < darkestSum) { darkestSum = sum; darkest = c; } } }
    else {
      const used = new Uint8Array(coloursUsed); for (let i = 0; i < idx.length; i += 1) used[idx[i]] = 1;
      for (let c = 0; c < coloursUsed; c += 1) if (used[c]) { const sum = pal[c * 3] + pal[c * 3 + 1] + pal[c * 3 + 2]; if (sum < darkestSum) { darkestSum = sum; darkest = c; } }
    }
    for (let i = 0; i < 256; i += 1) if (mask[i]) { out[i] = darkest; inkMaskCells += 1; }
  }
  const alphaMask = maskFor(Math.max(0, Math.min(7.5, Number(roundingRadius) || 0)));
  const rgba = new Uint8ClampedArray(16 * 16 * 4); const unique = new Set(); let satSum = 0; let lumaSum = 0; let darkCount = 0; let opaque = 0;
  for (let i = 0; i < 256; i += 1) {
    const c = out[i]; const r = pal[c * 3]; const g = pal[c * 3 + 1]; const b = pal[c * 3 + 2]; const a = alphaMask[i];
    rgba[i * 4] = r; rgba[i * 4 + 1] = g; rgba[i * 4 + 2] = b; rgba[i * 4 + 3] = a;
    if (a >= 128) { opaque += 1; unique.add(`${r},${g},${b}`); const mx = Math.max(r, g, b); const mn = Math.min(r, g, b); satSum += (mx - mn) / Math.max(mx, 1); const lum = 0.2126 * r + 0.7152 * g + 0.0722 * b; lumaSum += lum; if (lum < ICON_INK_LUMA) darkCount += 1; }
  }
  const info = {
    stage: Number(stage), stageKey: ICON_STAGES.find((x) => x.stage === Number(stage)).key, palette, requestedColours: requested,
    workingSize: width, paletteUsed: new Set(Array.from(out)).size, paletteHex: paletteHex(pal), inkBoost: Number(stage) === 4, inkMaskCells,
    opaqueColours: unique.size, meanSaturation: opaque ? Number((satSum / opaque).toFixed(4)) : 0, meanLuma: opaque ? Number((lumaSum / opaque).toFixed(2)) : 0, darkFraction: opaque ? Number((darkCount / opaque).toFixed(4)) : 0,
    roundingRadius: Number(roundingRadius) || 0, ...(vivid ? { colourBoost: ICON_COLOUR_BOOST, contrastBoost: ICON_CONTRAST_BOOST, paletteMethod: 'saturation-warmth weighted median cut' } : {}),
  };
  return { rgba, info };
}
