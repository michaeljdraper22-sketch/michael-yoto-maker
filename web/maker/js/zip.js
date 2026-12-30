/* Store-only ZIP writer (no compression). Keeps media as Blob references. */

const CRC_TABLE = (() => {
  const table = new Uint32Array(256);
  for (let n = 0; n < 256; n += 1) {
    let c = n;
    for (let k = 0; k < 8; k += 1) c = (c & 1) ? (0xedb88320 ^ (c >>> 1)) : (c >>> 1);
    table[n] = c >>> 0;
  }
  return table;
})();

export function crc32Update(crc, bytes) {
  let c = (crc ^ 0xffffffff) >>> 0;
  for (let i = 0; i < bytes.length; i += 1) c = CRC_TABLE[(c ^ bytes[i]) & 0xff] ^ (c >>> 8);
  return (c ^ 0xffffffff) >>> 0;
}

export function crc32(bytes) { return crc32Update(0, bytes); }

async function blobBytes(blob, onChunk) {
  const reader = blob.stream().getReader();
  let total = 0;
  let crc = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    total += value.length;
    crc = crc32Update(crc, value);
    if (onChunk) onChunk(total);
  }
  return { total, crc };
}

function dosDateTime(date) {
  const d = date instanceof Date ? date : new Date(date || Date.now());
  const year = Math.max(1980, d.getFullYear());
  return {
    time: ((d.getHours() & 31) << 11) | ((d.getMinutes() & 63) << 5) | (Math.floor(d.getSeconds() / 2) & 31),
    date: (((year - 1980) & 127) << 9) | (((d.getMonth() + 1) & 15) << 5) | (d.getDate() & 31),
  };
}

/**
 * entries: [{name, data: Blob|Uint8Array|string, date?}]
 * Returns { blob, entries: [{name,size,crc32}] }. No ZIP64 support; refuse
 * individual files or total sizes beyond 4 GiB with a clear error.
 */
export async function createStoredZip(entries, { onProgress = null } = {}) {
  const encoder = new TextEncoder();
  const parts = [];
  const central = [];
  const listing = [];
  let offset = 0;
  let completed = 0;
  const totalBytes = entries.reduce((n, e) => n + (typeof e.data === 'string' ? encoder.encode(e.data).length : e.data.size ?? e.data.byteLength ?? 0), 0);
  for (const entry of entries) {
    const nameBytes = encoder.encode(entry.name.replace(/\\/g, '/').replace(/^\/+/, ''));
    let data = entry.data;
    if (typeof data === 'string') data = encoder.encode(data);
    let size;
    let crc;
    if (data instanceof Uint8Array) {
      size = data.byteLength; crc = crc32(data);
    } else if (data.size > 0xffffffff) {
      throw new Error(`“${entry.name}” is too large for this ZIP writer (over 4 GiB).`);
    } else {
      const counted = await blobBytes(data, (bytes) => { if (onProgress) onProgress((completed + bytes) / Math.max(1, totalBytes)); });
      size = counted.total; crc = counted.crc;
    }
    if (size > 0xffffffff) throw new Error(`“${entry.name}” is too large for this ZIP writer (over 4 GiB).`);
    const { time, date } = dosDateTime(entry.date);
    const local = new Uint8Array(30 + nameBytes.length);
    const dv = new DataView(local.buffer);
    dv.setUint32(0, 0x04034b50, true); dv.setUint16(4, 20, true); dv.setUint16(6, 0x0800, true);
    dv.setUint16(8, 0, true); dv.setUint16(10, time, true); dv.setUint16(12, date, true);
    dv.setUint32(14, crc, true); dv.setUint32(18, size, true); dv.setUint32(22, size, true);
    dv.setUint16(26, nameBytes.length, true); dv.setUint16(28, 0, true); local.set(nameBytes, 30);
    parts.push(local, data);
    const cd = new Uint8Array(46 + nameBytes.length);
    const cv = new DataView(cd.buffer);
    cv.setUint32(0, 0x02014b50, true); cv.setUint16(4, 20, true); cv.setUint16(6, 20, true); cv.setUint16(8, 0x0800, true);
    cv.setUint16(10, 0, true); cv.setUint16(12, time, true); cv.setUint16(14, date, true);
    cv.setUint32(16, crc, true); cv.setUint32(20, size, true); cv.setUint32(24, size, true);
    cv.setUint16(28, nameBytes.length, true); cv.setUint32(42, offset, true); cd.set(nameBytes, 46);
    central.push(cd);
    listing.push({ name: entry.name, size, crc32: crc.toString(16).padStart(8, '0') });
    offset += local.length + size;
    completed += size;
    if (offset > 0xffffffff) throw new Error('The portable bundle would exceed the 4 GiB limit of this ZIP writer.');
  }
  if (entries.length > 65535) throw new Error('Too many files for this ZIP writer.');
  const centralOffset = offset;
  let centralSize = 0;
  for (const c of central) { parts.push(c); centralSize += c.length; }
  const end = new Uint8Array(22); const ev = new DataView(end.buffer);
  ev.setUint32(0, 0x06054b50, true); ev.setUint16(8, entries.length, true); ev.setUint16(10, entries.length, true);
  ev.setUint32(12, centralSize, true); ev.setUint32(16, centralOffset, true);
  parts.push(end);
  if (onProgress) onProgress(1);
  return { blob: new Blob(parts, { type: 'application/zip' }), entries: listing };
}
