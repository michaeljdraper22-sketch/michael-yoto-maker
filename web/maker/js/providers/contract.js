/*
 * Replaceable provider boundary for TOYO Maker publishing.
 * Pure data helpers — no DOM, credentials or live network calls.
 */

export class ProviderError extends Error {
  constructor(code, message, { retryable = false, unknown = false, trackId = null } = {}) {
    super(message);
    this.name = 'ProviderError';
    this.code = code;
    this.retryable = retryable;
    this.unknown = unknown;
    this.trackId = trackId;
  }
}

export function stableStringify(value) {
  if (value === null || typeof value !== 'object') return JSON.stringify(value);
  if (Array.isArray(value)) return `[${value.map(stableStringify).join(',')}]`;
  return `{${Object.keys(value).sort().map((key) => `${JSON.stringify(key)}:${stableStringify(value[key])}`).join(',')}}`;
}

/** The exact immutable fields the member reviews and confirms. */
export function normaliseReview(review) {
  return {
    draftId: String(review.draftId || ''),
    draftRevision: String(review.draftRevision || ''),
    accountId: String(review.accountId || ''),
    title: String(review.title || ''),
    author: String(review.author || ''),
    artwork: {
      coverName: String(review.artwork?.coverName || ''),
      coverSha256: String(review.artwork?.coverSha256 || ''),
      label: String(review.artwork?.label || ''),
      iconsDigest: String(review.artwork?.iconsDigest || ''),
      iconsCount: Number(review.artwork?.iconsCount || 0),
    },
    tracks: (review.tracks || []).map((t) => ({
      id: String(t.id), number: Number(t.number), title: String(t.title),
      duration: Number(t.duration), size: Number(t.size), sha256: String(t.sha256 || ''),
    })),
    cards: (review.cards || []).map((c) => ({
      index: Number(c.index), trackIds: (c.trackIds || []).map(String),
    })),
  };
}

export async function reviewDigest(review) {
  const canonical = stableStringify(normaliseReview(review));
  const bytes = new TextEncoder().encode(canonical);
  if (globalThis.crypto?.subtle) {
    const digest = await crypto.subtle.digest('SHA-256', bytes);
    return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, '0')).join('');
  }
  // Node unit-test fallback with the same encoding.
  const { createHash } = await import('node:crypto');
  return createHash('sha256').update(bytes).digest('hex');
}

export function bytesLabel(bytes) {
  if (!Number.isFinite(bytes)) return '—';
  if (bytes >= 1024 * 1024) return `${(bytes / 1024 / 1024).toFixed(1)} MiB`;
  if (bytes >= 1024) return `${(bytes / 1024).toFixed(1)} KiB`;
  return `${bytes} B`;
}
