/* Minimal MPEG audio frame-header reader used for honest source descriptions. */

const BITRATES = {
  // [versionGroup][layer][index] in kbps. versionGroup 1 = MPEG-1, 2 = MPEG-2/2.5
  1: {
    1: [0, 32, 64, 96, 128, 160, 192, 224, 256, 288, 320, 352, 384, 416, 448],
    2: [0, 32, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 384],
    3: [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320],
  },
  2: {
    1: [0, 32, 48, 56, 64, 80, 96, 112, 128, 144, 160, 176, 192, 224, 256],
    2: [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160],
    3: [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160],
  },
};
const SAMPLE_RATES = { 3: [44100, 48000, 32000], 2: [22050, 24000, 16000], 0: [11025, 12000, 8000] };

export function parseMp3Header(bytes, offset = 0) {
  if (offset + 4 > bytes.length) return null;
  if (bytes[offset] !== 0xff || (bytes[offset + 1] & 0xe0) !== 0xe0) return null;
  const b1 = bytes[offset + 1];
  const b2 = bytes[offset + 2];
  const versionBits = (b1 >> 3) & 3;
  const layerBits = (b1 >> 1) & 3;
  if (versionBits === 1 || layerBits === 0) return null;
  const layer = 4 - layerBits;
  const bitrateIndex = (b2 >> 4) & 15;
  const sampleRateIndex = (b2 >> 2) & 3;
  if (bitrateIndex === 0 || bitrateIndex === 15 || sampleRateIndex === 3) return null;
  const group = versionBits === 3 ? 1 : 2;
  const bitrateKbps = BITRATES[group][layer][bitrateIndex];
  const sampleRate = SAMPLE_RATES[versionBits][sampleRateIndex];
  if (!bitrateKbps || !sampleRate) return null;
  const padding = (b2 >> 1) & 1;
  const samplesPerFrame = versionBits === 3 ? 1152 : 576;
  const frameLength = Math.floor(((versionBits === 3 ? 144 : 72) * bitrateKbps * 1000) / sampleRate) + padding;
  const channelMode = (bytes[offset + 3] >> 6) & 3;
  return {
    version: versionBits === 3 ? 'MPEG-1' : versionBits === 2 ? 'MPEG-2' : 'MPEG-2.5',
    layer,
    bitrateKbps,
    sampleRate,
    channels: channelMode === 3 ? 1 : 2,
    channelMode,
    frameLength,
    samplesPerFrame,
    hasCrc: (b1 & 1) === 0,
    offset,
  };
}

/** Locate the first valid frame after ID3v2/leading zero bytes in a prefix. */
export function parseMp3Info(bytes) {
  let start = 0;
  // ID3v2: "ID3", version, flags, 4-byte synchsafe size; optional footer.
  while (start + 10 <= bytes.length && bytes[start] === 0x49 && bytes[start + 1] === 0x44 && bytes[start + 2] === 0x33) {
    const size = ((bytes[start + 6] & 0x7f) << 21) | ((bytes[start + 7] & 0x7f) << 14) | ((bytes[start + 8] & 0x7f) << 7) | (bytes[start + 9] & 0x7f);
    const flags = bytes[start + 5];
    start += 10 + size + (flags & 0x10 ? 10 : 0);
  }
  const limit = Math.min(bytes.length - 4, start + 1024 * 1024);
  for (let i = start; i <= limit; i += 1) {
    if (bytes[i] !== 0xff) continue;
    const header = parseMp3Header(bytes, i);
    if (!header) continue;
    // Validate a second header (or enough trailing bytes) to avoid a stray
    // 0xFF in an image or junk prefix being labelled as audio.
    if (i + header.frameLength + 4 <= bytes.length) {
      const next = parseMp3Header(bytes, i + header.frameLength);
      if (!next) continue;
      header.nextMatches = next.sampleRate === header.sampleRate && next.layer === header.layer;
    }
    return header;
  }
  return null;
}
