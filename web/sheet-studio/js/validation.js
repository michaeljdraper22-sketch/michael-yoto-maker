/* MYM Sheet Studio — untrusted .mym / autosave validation.
 *
 * A .mym is data, never code. This module builds a fresh document containing
 * only known fields, bounded geometry, safe colours and raster-only images.
 * Remote https images are kept as references but are not loaded until the
 * member explicitly allows them.
 */
(function (YM) {
  'use strict';

  const V = (YM.StudioValidation = {});

  const LIMITS = (V.LIMITS = {
    maxFileBytes: 25 * 1024 * 1024,
    maxSheets: 30,
    maxCardsPerSheet: 100,
    maxLayersPerCard: 64,
    maxTotalLayers: 3000,
    maxImageDataBytes: 8 * 1024 * 1024,
    maxImagePixels: 48 * 1000 * 1000,
    maxImageDimension: 12000,
    maxTextCharacters: 2000,
    maxNameCharacters: 160,
  });

  class ValidationError extends Error {
    constructor(code, message) {
      super(message);
      this.name = 'ValidationError';
      this.code = code;
    }
  }
  V.ValidationError = ValidationError;

  const nowIso = () => new Date().toISOString();
  const fail = (code, message) => { throw new ValidationError(code, message); };

  function finite(v, fallback, min, max) {
    const n = Number(v);
    if (!Number.isFinite(n)) return fallback;
    return Math.max(min, Math.min(max, n));
  }

  function text(v, max) {
    return String(v == null ? '' : v)
      .replace(/\r\n?/g, '\n')
      .replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/g, '')
      .trim()
      .slice(0, max);
  }

  function safeName(v, fallback, max) {
    const s = text(v, max == null ? LIMITS.maxNameCharacters : max).replace(/\s+/g, ' ');
    return s || fallback;
  }

  function id(v, prefix, seen) {
    let s = String(v == null ? '' : v);
    if (!/^[A-Za-z0-9_-]{1,80}$/.test(s) || seen.has(s)) s = YM.uid(prefix);
    while (seen.has(s)) s = YM.uid(prefix);
    seen.add(s);
    return s;
  }

  function hex(v, fallback) {
    if (v == null || v === '') return fallback;
    const s = String(v).trim().toLowerCase();
    if (/^#[0-9a-f]{6}$/.test(s)) return s;
    if (/^#[0-9a-f]{3}$/.test(s)) return '#' + s[1] + s[1] + s[2] + s[2] + s[3] + s[3];
    return fallback;
  }

  const IMAGE_MIME = /^image\/(png|jpeg|webp|gif|bmp)$/;
  const BASE64 = /^[A-Za-z0-9+/]+={0,2}$/;

  function base64Prefix(b64, maxBytes) {
    try {
      // The signature needs only a few bytes. JPEG stores its dimensions after
      // variable-length metadata, so callers checking dimensions may ask for a
      // larger (still bounded) prefix.
      const take = Math.min(b64.length, maxBytes ? Math.ceil(maxBytes / 3) * 4 : 64);
      const part = b64.slice(0, Math.ceil(take / 4) * 4).replace(/=+$/, '');
      const padded = part + '='.repeat((4 - (part.length % 4)) % 4);
      const raw = atob(padded);
      const out = new Uint8Array(raw.length);
      for (let i = 0; i < raw.length; i += 1) out[i] = raw.charCodeAt(i);
      return out;
    } catch (e) {
      return new Uint8Array(0);
    }
  }

  function matchesImageSignature(mime, bytes) {
    if (!bytes || bytes.length < 2) return false;
    if (mime === 'image/png') {
      return bytes.length >= 8 && bytes[0] === 0x89 && bytes[1] === 0x50 && bytes[2] === 0x4e && bytes[3] === 0x47
        && bytes[4] === 0x0d && bytes[5] === 0x0a && bytes[6] === 0x1a && bytes[7] === 0x0a;
    }
    if (mime === 'image/jpeg') return bytes[0] === 0xff && bytes[1] === 0xd8 && bytes[2] === 0xff;
    if (mime === 'image/gif') return bytes[0] === 0x47 && bytes[1] === 0x49 && bytes[2] === 0x46;
    if (mime === 'image/webp') {
      return bytes.length >= 12 && bytes[0] === 0x52 && bytes[1] === 0x49 && bytes[2] === 0x46 && bytes[3] === 0x46
        && bytes[8] === 0x57 && bytes[9] === 0x45 && bytes[10] === 0x42 && bytes[11] === 0x50;
    }
    if (mime === 'image/bmp') return bytes[0] === 0x42 && bytes[1] === 0x4d;
    return false;
  }

  function u16be(b, o) { return (b[o] << 8) | b[o + 1]; }
  function u16le(b, o) { return b[o] | (b[o + 1] << 8); }
  function u24le(b, o) { return b[o] | (b[o + 1] << 8) | (b[o + 2] << 16); }
  function u32be(b, o) { return ((b[o] << 24) | (b[o + 1] << 16) | (b[o + 2] << 8) | b[o + 3]) >>> 0; }

  function jpegDimensions(b) {
    let i = 2;
    while (i + 3 < b.length) {
      if (b[i] !== 0xff) { i += 1; continue; }
      while (i < b.length && b[i] === 0xff) i += 1;
      if (i >= b.length) return null;
      const marker = b[i];
      i += 1;
      if (marker === 0xd9 || marker === 0xda) return null; // end of image / start of scan
      if (marker === 0x00 || marker === 0x01 || marker === 0xd8 || (marker >= 0xd0 && marker <= 0xd7)) continue;
      if (i + 1 >= b.length) return null;
      const length = u16be(b, i);
      if (length < 2 || i + length > b.length) return null;
      const isFrame = (marker >= 0xc0 && marker <= 0xc3) || (marker >= 0xc5 && marker <= 0xc7)
        || (marker >= 0xc9 && marker <= 0xcb) || (marker >= 0xcd && marker <= 0xcf);
      if (isFrame && length >= 7) {
        return { width: u16be(b, i + 5), height: u16be(b, i + 3) };
      }
      i += length;
    }
    return null;
  }

  /**
   * Read pixel dimensions from the bounded header of a raster. Untrusted
   * project metadata is not trusted for this: a small compressed file can
   * declare enormous dimensions. Returns null when the header is malformed or
   * not understood.
   */
  function rasterDimensions(mime, b) {
    if (mime === 'image/png') {
      if (b.length < 24 || String.fromCharCode(b[12], b[13], b[14], b[15]) !== 'IHDR') return null;
      return { width: u32be(b, 16), height: u32be(b, 20) };
    }
    if (mime === 'image/gif') {
      if (b.length < 10) return null;
      return { width: u16le(b, 6), height: u16le(b, 8) };
    }
    if (mime === 'image/jpeg') return jpegDimensions(b);
    if (mime === 'image/webp') {
      if (b.length < 30) return null;
      const chunk = String.fromCharCode(b[12], b[13], b[14], b[15]);
      if (chunk === 'VP8 ') {
        if (b[23] !== 0x9d || b[24] !== 0x01 || b[25] !== 0x2a) return null;
        return { width: u16le(b, 26) & 0x3fff, height: u16le(b, 28) & 0x3fff };
      }
      if (chunk === 'VP8L') {
        if (b[20] !== 0x2f) return null;
        const bits = (b[21] | (b[22] << 8) | (b[23] << 16) | (b[24] << 24)) >>> 0;
        return { width: (bits & 0x3fff) + 1, height: ((bits >>> 14) & 0x3fff) + 1 };
      }
      if (chunk === 'VP8X') return { width: u24le(b, 24) + 1, height: u24le(b, 27) + 1 };
      return null;
    }
    if (mime === 'image/bmp') {
      if (b.length < 26) return null;
      const dib = b[14] | (b[15] << 8) | (b[16] << 16) | (b[17] << 24);
      if (dib === 12) return { width: u16le(b, 18), height: u16le(b, 20) };
      if (dib < 40) return null;
      const width = b[18] | (b[19] << 8) | (b[20] << 16) | (b[21] << 24);
      const height = b[22] | (b[23] << 8) | (b[24] << 16) | (b[25] << 24);
      return { width: Math.abs(width), height: Math.abs(height) };
    }
    return null;
  }

  function dataUrlInfo(value) {
    if (typeof value !== 'string') return { ok: false, reason: 'Image data is malformed.' };
    const comma = value.indexOf(',');
    if (comma < 0) return { ok: false, reason: 'Image data is malformed.' };
    const header = value.slice(0, comma).toLowerCase();
    const mime = header.slice('data:'.length).split(';')[0];
    if (!header.startsWith('data:') || !IMAGE_MIME.test(mime) || !/;base64$/.test(header)) {
      return { ok: false, reason: 'Only PNG, JPEG, WebP, GIF or BMP data images are supported.' };
    }
    const b64 = value.slice(comma + 1).replace(/\s+/g, '');
    if (!b64 || !BASE64.test(b64) || b64.length % 4 === 1) {
      return { ok: false, reason: 'Image data is not valid base64.' };
    }
    const padding = b64.endsWith('==') ? 2 : b64.endsWith('=') ? 1 : 0;
    const bytes = Math.floor((b64.length * 3) / 4) - padding;
    if (bytes > LIMITS.maxImageDataBytes) return { ok: false, reason: 'Embedded image is larger than 8 MiB.' };
    const prefix = base64Prefix(b64, 512 * 1024);
    if (!matchesImageSignature(mime, prefix)) {
      return { ok: false, reason: 'Image data does not match a supported raster format.' };
    }
    const dimensions = rasterDimensions(mime, prefix);
    if (!dimensions || !Number.isInteger(dimensions.width) || !Number.isInteger(dimensions.height)
        || dimensions.width < 1 || dimensions.height < 1) {
      return { ok: false, reason: 'Image dimensions could not be read safely.' };
    }
    if (dimensions.width > LIMITS.maxImageDimension || dimensions.height > LIMITS.maxImageDimension
        || dimensions.width * dimensions.height > LIMITS.maxImagePixels) {
      return { ok: false, reason: 'Image dimensions are too large.' };
    }
    return { ok: true, mime, width: dimensions.width, height: dimensions.height, bytes };
  }
  /** Recheck image bytes after a fetch or file read. The declared MIME type
   * alone is never enough: the raster signature and real pixel dimensions are
   * checked from the data. */
  V.inspectImageDataUrl = dataUrlInfo;

  function httpsUrl(value) {
    const raw = String(value || '').trim();
    if (!raw || raw.length > 4096) return null;
    let u;
    try { u = new URL(raw); } catch (e) { return null; }
    if (u.protocol !== 'https:' || !u.hostname || u.username || u.password) return null;
    u.hash = '';
    return u.href;
  }

  /** Return a safe image source descriptor; bad images become visible gaps, not loads. */
  function imageSource(layer) {
    const src = typeof layer.src === 'string' ? layer.src.trim() : '';
    if (src.startsWith('data:')) {
      const info = dataUrlInfo(src);
      if (info.ok) return { src, mime: info.mime, width: info.width, height: info.height, remoteUrl: '', missingReason: '' };
      return { src: '', mime: '', remoteUrl: '', missingReason: info.reason };
    }
    const remote = httpsUrl(src) || httpsUrl(layer.remoteUrl);
    if (remote) {
      // https images are references only until the member explicitly consents.
      return { src: '', mime: '', remoteUrl: remote, missingReason: 'Remote image needs permission before it can load.' };
    }
    if (!src) {
      return { src: '', mime: '', remoteUrl: '', missingReason: text(layer.missingReason, 180) || 'Artwork is missing.' };
    }
    return { src: '', mime: '', remoteUrl: '', missingReason: 'Blocked unsupported image source.' };
  }

  function baseLayer(l, seen) {
    return {
      id: id(l.id, l.type === 'text' ? 'txt' : l.type === 'image' ? 'img' : 'shp', seen),
      type: l.type,
      name: safeName(l.name, l.type === 'text' ? 'Text' : l.type === 'image' ? 'Image' : 'Shape', 120),
      x: finite(l.x, 0, -5000, 5000),
      y: finite(l.y, 0, -5000, 5000),
      w: finite(l.w, 10, 0.5, 5000),
      h: finite(l.h, 10, 0.5, 5000),
      rot: finite(l.rot, 0, -3600, 3600),
      opacity: finite(l.opacity, 1, 0, 1),
      visible: l.visible !== false,
      locked: l.locked === true,
      flipH: l.flipH === true,
      flipV: l.flipV === true,
    };
  }

  function cleanTextLayer(l, seen) {
    const base = baseLayer(l, seen);
    const d = YM.TEXT_DEFAULTS || {};
    const align = ['left', 'center', 'right'].includes(l.align) ? l.align : 'center';
    let font = text(l.font, 80);
    if (!/^[A-Za-z0-9 _-]{1,80}$/.test(font)) font = 'Arial';
    return Object.assign(base, {
      text: text(l.text, LIMITS.maxTextCharacters),
      font,
      size: finite(l.size, d.size == null ? 6 : d.size, 0.5, 400),
      bold: l.bold == null ? (d.bold !== false) : l.bold === true,
      italic: l.italic === true,
      underline: l.underline === true,
      uppercase: l.uppercase === true,
      align,
      lineHeight: finite(l.lineHeight, 1.08, 0.5, 5),
      letterSpacing: finite(l.letterSpacing, 0, -50, 100),
      color: hex(l.color, '#ffffff'),
      strokeColor: hex(l.strokeColor, '#000000'),
      strokeWidth: finite(l.strokeWidth, 0.45, 0, 20),
      bgColor: hex(l.bgColor, null),
      bgPadding: finite(l.bgPadding, 1.2, 0, 100),
      bgRadius: finite(l.bgRadius, 1.4, 0, 100),
      shadow: l.shadow == null ? (d.shadow !== false) : l.shadow === true,
      shadowColor: hex(l.shadowColor, '#000000'),
      shadowBlur: finite(l.shadowBlur, 1.2, 0, 100),
      shadowX: finite(l.shadowX, 0, -100, 100),
      shadowY: finite(l.shadowY, 0.5, -100, 100),
    });
  }

  function cleanFilters(f) {
    const src = f && typeof f === 'object' ? f : {};
    return {
      brightness: finite(src.brightness, 100, 20, 200),
      contrast: finite(src.contrast, 100, 20, 200),
      saturate: finite(src.saturate, 100, 0, 220),
      hue: finite(src.hue, 0, -180, 180),
      blur: finite(src.blur, 0, 0, 3),
      grayscale: finite(src.grayscale, 0, 0, 100),
      sepia: finite(src.sepia, 0, 0, 100),
    };
  }

  function cleanImageLayer(l, seen) {
    const base = baseLayer(l, seen);
    const src = imageSource(l);
    const imgW = Math.round(finite(l.imgW, 1, 1, LIMITS.maxImageDimension));
    const imgH = Math.round(finite(l.imgH, 1, 1, LIMITS.maxImageDimension));
    const declaredHuge = imgW * imgH > LIMITS.maxImagePixels;
    // The bounded header is read again after every fetch, so the actual raster
    // cannot exceed the pixel cap just because its claimed dimensions are small.
    const actual = src.src && src.width && src.height ? { width: src.width, height: src.height } : null;
    const huge = declaredHuge;
    const crop = l.crop && typeof l.crop === 'object' ? l.crop : {};
    const out = Object.assign(base, {
      src: huge ? '' : src.src,
      imgW: huge ? 1 : actual ? actual.width : imgW,
      imgH: huge ? 1 : actual ? actual.height : imgH,
      crop: {
        z: finite(crop.z, 1, 0.02, 1),
        cx: finite(crop.cx, 0.5, 0, 1),
        cy: finite(crop.cy, 0.5, 0, 1),
      },
      filters: cleanFilters(l.filters),
    });
    if (src.remoteUrl) out.remoteUrl = src.remoteUrl;
    if (l.assetRef && typeof l.assetRef === 'object'
        && ['artwork', 'icon'].includes(l.assetRef.kind)
        && /^[A-Za-z0-9._:-]{1,80}$/.test(String(l.assetRef.id || ''))) {
      out.assetRef = {
        kind: l.assetRef.kind,
        id: String(l.assetRef.id),
        label: safeName(l.assetRef.label, '', 100),
      };
    }
    if (src.missingReason || huge) out.missingReason = huge ? 'Image dimensions are too large.' : src.missingReason;
    if (src.missingReason || huge) out.src = '';
    return out;
  }

  function cleanShapeLayer(l, seen) {
    const base = baseLayer(l, seen);
    return Object.assign(base, {
      shape: l.shape === 'ellipse' ? 'ellipse' : 'rect',
      fill: hex(l.fill, '#ffb020'),
      strokeColor: hex(l.strokeColor, null),
      strokeWidth: finite(l.strokeWidth, 0, 0, 20),
      radius: finite(l.radius, 2, 0, 100),
    });
  }

  function cleanLayer(raw, seen, state) {
    if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null;
    const type = raw.type;
    if (!['text', 'image', 'shape'].includes(type)) return null;
    if (state.layers >= LIMITS.maxTotalLayers) fail('TOO_MANY_LAYERS', 'This project has too many layers to open safely.');
    state.layers += 1;
    let layer;
    if (type === 'text') layer = cleanTextLayer(raw, seen);
    else if (type === 'image') layer = cleanImageLayer(raw, seen);
    else layer = cleanShapeLayer(raw, seen);
    return layer;
  }

  function cleanCard(raw, seen, state) {
    const c = raw && typeof raw === 'object' && !Array.isArray(raw) ? raw : {};
    const layers = Array.isArray(c.layers) ? c.layers.slice(0, LIMITS.maxLayersPerCard) : [];
    const out = {
      id: id(c.id, 'card', seen),
      bg: hex(c.bg, null),
      layers: [],
    };
    for (const layer of layers) {
      const clean = cleanLayer(layer, seen, state);
      if (clean) out.layers.push(clean);
    }
    return out;
  }

  function cleanSheet(raw, nameFallback, seen, state) {
    if (!raw || typeof raw !== 'object' || Array.isArray(raw)) fail('INVALID_SHEET', 'A sheet in this project is not valid.');
    const p = raw;
    const page = p.page && typeof p.page === 'object' ? p.page : {};
    const card = p.card && typeof p.card === 'object' ? p.card : {};
    const layout = p.layout && typeof p.layout === 'object' ? p.layout : {};
    const pw = finite(page.width, 215.9, 20, 1000);
    const ph = finite(page.height, 279.4, 20, 1000);
    const margin = finite(page.margin, 8, 0, Math.min(pw, ph) / 2);
    const gap = finite(page.gap, 3, 0, 100);
    const cw = finite(card.width, 53.98, 5, 800);
    const ch = finite(card.height, 85.6, 5, 800);
    if (cw + margin * 2 > pw + 0.01 || ch + margin * 2 > ph + 0.01) {
      fail('CARD_TOO_BIG', 'A card is larger than the printable area of its sheet.');
    }
    const sheet = {
      version: 1,
      id: id(p.id, 'sheet', seen),
      name: safeName(p.name, nameFallback),
      page: {
        preset: safeName(page.preset, 'custom', 40),
        width: pw,
        height: ph,
        margin,
        gap,
      },
      card: {
        preset: safeName(card.preset, 'custom', 40),
        width: cw,
        height: ch,
        radius: finite(card.radius, 3.18, 0, Math.min(cw, ch) / 2),
      },
      layout: {
        auto: layout.auto !== false,
        cols: finite(layout.cols, 3, 1, 30),
        rows: finite(layout.rows, 3, 1, 30),
      },
      cards: [],
      createdAt: typeof p.createdAt === 'string' ? text(p.createdAt, 40) : nowIso(),
      updatedAt: typeof p.updatedAt === 'string' ? text(p.updatedAt, 40) : nowIso(),
    };
    sheet.layout.cols = Math.round(sheet.layout.cols);
    sheet.layout.rows = Math.round(sheet.layout.rows);
    const before = YM.computeGrid(sheet);
    if (before.cols * before.rows > LIMITS.maxCardsPerSheet) {
      fail('TOO_MANY_CARDS', 'This sheet asks for more than 100 cards to open safely.');
    }
    YM.applyLayout(sheet);
    if (sheet.cards.length > LIMITS.maxCardsPerSheet) {
      fail('TOO_MANY_CARDS', 'This sheet asks for more than 100 cards to open safely.');
    }
    const rawCards = Array.isArray(p.cards) ? p.cards : [];
    for (let i = 0; i < sheet.cards.length; i += 1) {
      sheet.cards[i] = cleanCard(rawCards[i] == null ? {} : rawCards[i], seen, state);
    }
    return sheet;
  }

  V.normalizeProject = function (data) {
    if (!data || typeof data !== 'object' || Array.isArray(data)) fail('INVALID_DOCUMENT', 'Not a Michael Yoto Maker project.');
    if (!data.page || !data.card || !Array.isArray(data.cards)) fail('INVALID_SHEET', 'Not a Michael Yoto Maker sheet.');
    return cleanSheet(data, 'Untitled sheet', new Set(), { layers: 0 });
  };

  V.normalizeDocument = function (data) {
    if (!data || typeof data !== 'object' || Array.isArray(data)) fail('INVALID_DOCUMENT', 'Not a Michael Yoto Maker project.');
    if (data.app != null && data.app !== 'michael-yoto-maker') fail('WRONG_APP', 'That file is not from Michael Yoto Maker.');
    if (data.version != null && data.version !== 1 && data.version !== 2) {
      fail('UNSUPPORTED_VERSION', 'That project version is not supported by this Sheet Studio build.');
    }
    const seen = new Set();
    const state = { layers: 0 };
    if (Array.isArray(data.sheets)) {
      const rawSheets = data.sheets;
      if (!rawSheets.length) fail('EMPTY_DOCUMENT', 'The project has no sheets.');
      if (rawSheets.length > LIMITS.maxSheets) fail('TOO_MANY_SHEETS', `This project has more than ${LIMITS.maxSheets} sheets.`);
      const fallbackName = safeName(data.name, 'Untitled sheet');
      const sheets = rawSheets.map((sheet) => cleanSheet(sheet, fallbackName, seen, state));
      const name = safeName(data.name || sheets[0].name, 'Untitled sheet');
      sheets.forEach((sheet) => { sheet.name = name; });
      const activeSheet = Math.max(0, Math.min(sheets.length - 1, Math.round(finite(data.activeSheet, 0, 0, sheets.length - 1))));
      return {
        app: 'michael-yoto-maker',
        version: 2,
        sheets,
        activeSheet,
        docId: id(data.docId, 'doc', seen),
        name,
        multi: true,
      };
    }
    const raw = data.project && typeof data.project === 'object' ? data.project : data;
    const sheet = cleanSheet(raw, 'Untitled sheet', seen, state);
    return {
      app: 'michael-yoto-maker',
      version: 2,
      sheets: [sheet],
      activeSheet: 0,
      docId: id(data.docId, 'doc', seen),
      name: sheet.name,
      multi: false,
    };
  };

  V.findMissingImages = function (documentOrSheets) {
    const sheets = Array.isArray(documentOrSheets) ? documentOrSheets
      : documentOrSheets && Array.isArray(documentOrSheets.sheets) ? documentOrSheets.sheets : [];
    const found = [];
    sheets.forEach((sheet, sheetIndex) => {
      (sheet.cards || []).forEach((card, cardIndex) => {
        (card.layers || []).forEach((layer) => {
          if (layer.type !== 'image') return;
          // A raster can have a valid signature/header and still be truncated
          // or otherwise undecodable. The renderer shows a placeholder for
          // that too, so export warnings must count it as missing artwork.
          const rec = layer.src && YM.peekImage ? YM.peekImage(layer.src) : null;
          const unreadable = !!(rec && (rec.failed || (rec.ready && rec.img && (!rec.img.naturalWidth || !rec.img.naturalHeight))));
          if (!layer.src || unreadable) {
            found.push({
              sheetIndex,
              cardIndex,
              layerId: layer.id,
              name: layer.name || 'Image',
              reason: unreadable ? 'Image data could not be loaded.' : layer.missingReason || 'Artwork is missing.',
              remoteUrl: layer.remoteUrl || '',
            });
          }
        });
      });
    });
    return found;
  };

  V.remoteUrlsForDocument = function (documentOrSheets) {
    return Array.from(new Set(V.findMissingImages(documentOrSheets)
      .map((item) => item.remoteUrl).filter(Boolean)));
  };

  V.allowRemoteImages = function (document, allowedUrls) {
    const allow = new Set(allowedUrls || []);
    let restored = 0;
    const docs = document && Array.isArray(document.sheets) ? document.sheets : Array.isArray(document) ? document : [];
    docs.forEach((sheet) => {
      (sheet.cards || []).forEach((card) => {
        (card.layers || []).forEach((layer) => {
          if (layer.type !== 'image' || !layer.remoteUrl || !allow.has(layer.remoteUrl)) return;
          const url = httpsUrl(layer.remoteUrl);
          if (!url) return;
          layer.src = url;
          delete layer.missingReason;
          restored += 1;
        });
      });
    });
    return restored;
  };
})(window.YM);
