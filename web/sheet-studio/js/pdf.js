/* Michael Yoto Maker — export: exact-size PDF (lossless) and PNG */
(function (YM) {
  'use strict';

  const E = (YM.Export = {});

  E.safeName = (name) =>
    (name || 'yoto-sheet')
      .replace(/[\\/:*?"<>|]+/g, '')
      .replace(/\s+/g, ' ')
      .trim()
      .slice(0, 70) || 'yoto-sheet';

  E.dateStamp = () => {
    const d = new Date();
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
  };

  E.fileBase = (project, opts = {}) => {
    const stamp = E.dateStamp();
    const card = opts.cardIndex != null ? ` card ${opts.cardIndex + 1}` : '';
    return `${E.safeName(project.name)}${card} ${stamp}`;
  };

  /** Shared name for a multi-sheet PDF or image set. */
  E.collectionBase = (docName, sheetNumbers, totalSheets) => {
    const numbers = Array.isArray(sheetNumbers) ? sheetNumbers : [];
    const stamp = E.dateStamp();
    let which = '';
    if (totalSheets > 1) {
      if (numbers.length === totalSheets) which = ' - all sheets';
      else if (numbers.length === 1) which = ` - sheet ${numbers[0]}`;
      else which = ` - sheets ${numbers.join(', ')}`;
    }
    return `${E.safeName(docName)}${which} ${stamp}`;
  };

  E.loadAllImages = async (project) => {
    const jobs = [];
    for (const card of project.cards) {
      for (const layer of card.layers) {
        if (layer.type === 'image' && layer.src) jobs.push(YM.ensureImage(layer.src).catch(() => null));
      }
    }
    await Promise.all(jobs);
    try { await document.fonts.ready; } catch (e) { /* ignore */ }
  };

  E.renderToCanvas = async (project, dpi, opts = {}) => {
    await E.loadAllImages(project);
    const ppmm = dpi / 25.4;
    const cardOnly = opts.cardIndex != null;
    const rect = cardOnly ? YM.cardRect(project, opts.cardIndex) : { x: 0, y: 0, w: project.page.width, h: project.page.height };
    const w = Math.max(1, Math.round(rect.w * ppmm));
    const h = Math.max(1, Math.round(rect.h * ppmm));
    const canvas = document.createElement('canvas');
    canvas.width = w;
    canvas.height = h;
    const ctx = canvas.getContext('2d');
    ctx.save();
    ctx.scale(w / rect.w, h / rect.h);
    ctx._ppmm = w / rect.w;
    if (cardOnly) {
      // Keep only this card's own artwork — the neighbouring cards must not
      // leak into an individual card export.
      YM.roundRect(ctx, 0, 0, rect.w, rect.h, project.card.radius);
      ctx.clip();
      ctx.translate(-rect.x, -rect.y);
    }
    YM.Render.drawPage(ctx, project, {
      ppmm: w / rect.w,
      forExport: true,
      cutGuides: cardOnly ? false : !!opts.cutGuides,
      cutGuideColor: opts.cutGuideColor || '#c2c2c2',
      pageColor: '#ffffff',
      showGuides: false,
    });
    ctx.restore();
    return canvas;
  };

  E.canvasToBlob = (canvas, type, quality) =>
    new Promise((resolve, reject) => {
      canvas.toBlob((b) => (b ? resolve(b) : reject(new Error('Could not create image'))), type, quality);
    });

  E.renderImageBlob = async (project, dpi, format, opts = {}) => {
    const canvas = await E.renderToCanvas(project, dpi, opts);
    return format === 'jpg'
      ? E.canvasToBlob(canvas, 'image/jpeg', 0.95)
      : E.canvasToBlob(canvas, 'image/png');
  };

  E.exportPNG = async (project, dpi, opts = {}) => {
    const blob = await E.renderImageBlob(project, dpi, 'png', opts);
    YM.download(opts.filename || `${E.fileBase(project, opts)} ${dpi}dpi.png`, blob);
    return blob.size;
  };

  E.exportJPEG = async (project, dpi, opts = {}) => {
    const blob = await E.renderImageBlob(project, dpi, 'jpg', opts);
    YM.download(opts.filename || `${E.fileBase(project, opts)} ${dpi}dpi.jpg`, blob);
    return blob.size;
  };

  /* ---------------- minimal ZIP writer (stored files) ---------------- */

  const CRC_TABLE = (() => {
    const table = new Uint32Array(256);
    for (let n = 0; n < 256; n++) {
      let c = n;
      for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
      table[n] = c >>> 0;
    }
    return table;
  })();

  function crc32(bytes) {
    let c = 0xffffffff;
    for (let i = 0; i < bytes.length; i++) c = CRC_TABLE[(c ^ bytes[i]) & 0xff] ^ (c >>> 8);
    return (c ^ 0xffffffff) >>> 0;
  }

  /**
   * Package already-compressed PNG/JPG files for one-click multi-sheet
   * download. Method 0 (store) is intentional: the images are compressed, so
   * a ZIP needs no extra CPU or external library and opens in every extractor.
   */
  E.buildZip = (files, when) => {
    if (!Array.isArray(files) || !files.length) throw new Error('No files to package');
    const d = when || new Date();
    const dosTime = ((d.getHours() & 31) << 11) | ((d.getMinutes() & 63) << 5) | (Math.floor(d.getSeconds() / 2) & 31);
    const dosDate = (((Math.max(1980, d.getFullYear()) - 1980) & 127) << 9) | (((d.getMonth() + 1) & 15) << 5) | (d.getDate() & 31);
    const local = [];
    const central = [];
    let offset = 0;
    let centralSize = 0;
    for (const file of files) {
      const name = enc.encode(file.name);
      const data = file.data instanceof Uint8Array ? file.data : new Uint8Array(file.data);
      const crc = crc32(data);
      const header = new Uint8Array(30 + name.length);
      const hv = new DataView(header.buffer);
      hv.setUint32(0, 0x04034b50, true);
      hv.setUint16(4, 20, true);
      hv.setUint16(6, 0x0800, true); // UTF-8 names
      hv.setUint16(8, 0, true); // stored
      hv.setUint16(10, dosTime, true);
      hv.setUint16(12, dosDate, true);
      hv.setUint32(14, crc, true);
      hv.setUint32(18, data.length, true);
      hv.setUint32(22, data.length, true);
      hv.setUint16(26, name.length, true);
      hv.setUint16(28, 0, true);
      header.set(name, 30);
      local.push(header, data);

      const dir = new Uint8Array(46 + name.length);
      const dv = new DataView(dir.buffer);
      dv.setUint32(0, 0x02014b50, true);
      dv.setUint16(4, 20, true);
      dv.setUint16(6, 20, true);
      dv.setUint16(8, 0x0800, true);
      dv.setUint16(10, 0, true);
      dv.setUint16(12, dosTime, true);
      dv.setUint16(14, dosDate, true);
      dv.setUint32(16, crc, true);
      dv.setUint32(20, data.length, true);
      dv.setUint32(24, data.length, true);
      dv.setUint16(28, name.length, true);
      dv.setUint32(42, offset, true);
      dir.set(name, 46);
      central.push(dir);
      centralSize += dir.length;
      offset += header.length + data.length;
    }
    const end = new Uint8Array(22);
    const ev = new DataView(end.buffer);
    ev.setUint32(0, 0x06054b50, true);
    ev.setUint16(8, files.length, true);
    ev.setUint16(10, files.length, true);
    ev.setUint32(12, centralSize, true);
    ev.setUint32(16, offset, true);
    const total = offset + centralSize + end.length;
    const out = new Uint8Array(total);
    let pos = 0;
    for (const part of local) { out.set(part, pos); pos += part.length; }
    for (const part of central) { out.set(part, pos); pos += part.length; }
    out.set(end, pos);
    return out;
  };

  /**
   * Save one or more whole sheets as PNG/JPG. One chosen sheet downloads an
   * image directly; several chosen sheets arrive as a single ZIP (one file
   * per sheet, original sheet numbers in their names).
   * `entries` = [{ project, number }], where number is the 1-based sheet number.
   */
  E.exportImageSet = async (entries, dpi, format, opts = {}) => {
    if (!Array.isArray(entries) || !entries.length) throw new Error('Choose at least one sheet');
    const ext = format === 'jpg' ? 'jpg' : 'png';
    const stamp = E.dateStamp();
    const doc = opts.docName || entries[0].project.name;
    if (entries.length === 1) {
      const blob = await E.renderImageBlob(entries[0].project, dpi, ext, { cutGuides: !!opts.cutGuides });
      const fallback = `${E.collectionBase(doc, [entries[0].number], opts.totalSheets || 1)} ${dpi}dpi.${ext}`;
      YM.download(opts.filename || fallback, blob);
      return { size: blob.size, files: 1 };
    }
    const files = [];
    for (const entry of entries) {
      const blob = await E.renderImageBlob(entry.project, dpi, ext, { cutGuides: !!opts.cutGuides });
      const name = `${E.safeName(doc)} - Sheet ${entry.number} ${stamp} ${dpi}dpi.${ext}`;
      files.push({ name, data: new Uint8Array(await blob.arrayBuffer()) });
    }
    const bytes = E.buildZip(files);
    const zipName = `${E.collectionBase(doc, entries.map((entry) => entry.number), opts.totalSheets || entries.length)} ${dpi}dpi.zip`;
    YM.download(opts.zipName || zipName, new Blob([bytes], { type: 'application/zip' }));
    return { size: bytes.length, files: files.length };
  };

  /* ---------------- minimal PDF writer ---------------- */

  const enc = new TextEncoder();
  const fmt = (n) => {
    const r = Math.round(n * 1000) / 1000;
    return String(r);
  };

  async function deflateBytes(bytes) {
    if (typeof CompressionStream === 'undefined') return null;
    try {
      const stream = new Blob([bytes]).stream().pipeThrough(new CompressionStream('deflate'));
      const buf = await new Response(stream).arrayBuffer();
      return new Uint8Array(buf);
    } catch (e) {
      return null;
    }
  }

  /**
   * Build a real multi-page PDF. Each page owns three objects: the page
   * dictionary, its image-drawing content stream, and its RGB image XObject.
   * Object 1 is the catalog and object 2 is the shared page tree.
   */
  E.buildPDFPages = (pages, title) => {
    if (!Array.isArray(pages) || !pages.length) throw new Error('A PDF needs at least one page');
    // Highest object number: catalog (1), page tree (2), then 3 per page.
    const objectCount = 2 + pages.length * 3;
    const parts = [];
    let length = 0;
    const offsets = new Array(objectCount + 1).fill(0);
    const push = (data) => {
      const b = typeof data === 'string' ? enc.encode(data) : data;
      parts.push(b);
      length += b.length;
    };
    const startObj = (n) => {
      offsets[n] = length;
      push(`${n} 0 obj\n`);
    };
    const endObj = () => push('endobj\n');

    // Binary-safe header
    push('%PDF-1.4\n');
    push(new Uint8Array([0x25, 0xe2, 0xe3, 0xcf, 0xd3, 0x0a]));

    startObj(1);
    push('<< /Type /Catalog /Pages 2 0 R >>\n');
    endObj();

    startObj(2);
    const kids = pages.map((_, i) => `${3 + i * 3} 0 R`).join(' ');
    push(`<< /Type /Pages /Kids [${kids}] /Count ${pages.length} >>\n`);
    endObj();

    pages.forEach((page, i) => {
      const pageObj = 3 + i * 3;
      const contentObj = pageObj + 1;
      const imageObj = pageObj + 2;
      const wPt = YM.mmToPt(page.pageWMM);
      const hPt = YM.mmToPt(page.pageHMM);
      startObj(pageObj);
      push(
        `<< /Type /Page /Parent 2 0 R /MediaBox [0 0 ${fmt(wPt)} ${fmt(hPt)}] ` +
          `/Resources << /XObject << /Im0 ${imageObj} 0 R >> /ProcSet [/PDF /ImageC] >> ` +
          `/Contents ${contentObj} 0 R >>\n`
      );
      endObj();

      const content = `q\n${fmt(wPt)} 0 0 ${fmt(hPt)} 0 0 cm\n/Im0 Do\nQ\n`;
      const contentBytes = enc.encode(content);
      startObj(contentObj);
      push(`<< /Length ${contentBytes.length} >>\nstream\n`);
      push(contentBytes);
      push('endstream\n');
      endObj();

      startObj(imageObj);
      push(
        `<< /Type /XObject /Subtype /Image /Width ${page.imgW} /Height ${page.imgH} ` +
          `/ColorSpace /DeviceRGB /BitsPerComponent 8 ` +
          (page.compressed ? '/Filter /FlateDecode ' : '') +
          `/Length ${page.rgbBytes.length} >>\nstream\n`
      );
      push(page.rgbBytes);
      push('\nendstream\n');
      endObj();
    });

    const xrefStart = length;
    let xref = `xref\n0 ${objectCount + 1}\n0000000000 65535 f \n`;
    for (let i = 1; i <= objectCount; i++) {
      xref += String(offsets[i]).padStart(10, '0') + ' 00000 n \n';
    }
    push(xref);
    const info = title
      ? ` /Info << /Title (${title.replace(/[()\\]/g, '')}) /Producer (Michael Yoto Maker) >>`
      : ` /Info << /Producer (Michael Yoto Maker) >>`;
    push(`trailer\n<< /Size ${objectCount + 1} /Root 1 0 R${info} >>\nstartxref\n${xrefStart}\n%%EOF\n`);

    // concat
    const total = parts.reduce((s, p) => s + p.length, 0);
    const out = new Uint8Array(total);
    let off = 0;
    for (const p of parts) {
      out.set(p, off);
      off += p.length;
    }
    return out;
  };

  /** Backwards-compatible one-page wrapper. */
  E.buildPDF = (pageWMM, pageHMM, rgbBytes, imgW, imgH, compressed, title) =>
    E.buildPDFPages([{ pageWMM, pageHMM, rgbBytes, imgW, imgH, compressed }], title);

  async function rasterizePDFPage(project, dpi, opts) {
    const canvas = await E.renderToCanvas(project, dpi, opts);
    const w = canvas.width;
    const h = canvas.height;
    const ctx = canvas.getContext('2d', { willReadFrequently: true });
    const data = ctx.getImageData(0, 0, w, h).data;
    const rgb = new Uint8Array(w * h * 3);
    // Composite onto white: a single-card export has transparent rounded
    // corners, and PDF has no alpha channel.
    for (let i = 0, j = 0; i < data.length; i += 4) {
      const a = data[i + 3] / 255;
      rgb[j++] = Math.round(data[i] * a + 255 * (1 - a));
      rgb[j++] = Math.round(data[i + 1] * a + 255 * (1 - a));
      rgb[j++] = Math.round(data[i + 2] * a + 255 * (1 - a));
    }
    let compressed = await deflateBytes(rgb);
    let useCompressed = true;
    if (!compressed) {
      compressed = rgb;
      useCompressed = false;
    }
    const pageW = opts.cardIndex != null ? project.card.width : project.page.width;
    const pageH = opts.cardIndex != null ? project.card.height : project.page.height;
    return {
      pageWMM: pageW,
      pageHMM: pageH,
      rgbBytes: compressed,
      imgW: w,
      imgH: h,
      compressed: useCompressed,
    };
  }

  /**
   * Export several sheets, in document order, as pages of one print-ready PDF.
   * opts.filename can override the download name (used to distinguish a chosen
   * subset such as "sheet 2" or "sheets 1, 3").
   */
  E.exportPDFPages = async (projects, dpi, opts = {}) => {
    if (!Array.isArray(projects) || !projects.length) throw new Error('Choose at least one sheet');
    const pages = [];
    for (const project of projects) pages.push(await rasterizePDFPage(project, dpi, opts));
    const title = opts.title || E.safeName(projects[0].name);
    const bytes = E.buildPDFPages(pages, title);
    const blob = new Blob([bytes], { type: 'application/pdf' });
    YM.download(opts.filename || `${E.fileBase(projects[0], opts)} ${dpi}dpi.pdf`, blob);
    return { size: blob.size, w: pages[0].imgW, h: pages[0].imgH, pages: pages.length };
  };

  E.exportPDF = async (project, dpi, opts = {}) => E.exportPDFPages([project], dpi, opts);
})(window.YM);
