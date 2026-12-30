/*
 * Invented connected-library records. This is a read-only UI model and never
 * opens a loan, downloads audio, stores credentials or calls a provider API.
 */

export const STATUS_META = Object.freeze({
  available: { label: 'Available', tab: 'available' },
  borrowed: { label: 'On loan', tab: 'borrowed' },
  hold: { label: 'On hold', tab: 'hold' },
  expired: { label: 'Loan expired', tab: 'attention' },
  disconnected: { label: 'Account disconnected', tab: 'attention' },
  temporarily_unavailable: { label: 'Temporarily unavailable', tab: 'attention' },
});

/** providerKey is shown with an explicit simulation suffix in the UI. */
export const SAMPLE_LIBRARY = Object.freeze([
  {
    id: 'lib-001', provider: 'Hoopla', providerKey: 'hoopla', simulated: true,
    title: 'The Cartographer’s Tea Shop', author: 'Mira Solano (invented)',
    status: 'available', detail: 'Audiobook · 7h 20m · Sample copy available today.',
    actionKind: 'title',
  },
  {
    id: 'lib-002', provider: 'Libby', providerKey: 'libby', simulated: true,
    title: 'Seven Lanterns for the North Wind', author: 'Elias Fern (invented)',
    status: 'borrowed', detail: 'Audiobook · 9h 05m · Sample loan ends in 6 days.',
    actionKind: 'player', dueLabel: 'Sample due in 6 days',
  },
  {
    id: 'lib-003', provider: 'Hoopla', providerKey: 'hoopla', simulated: true,
    title: 'A Field Guide to Quiet Machines', author: 'Nora Vale (invented)',
    status: 'hold', detail: 'Audiobook · 5h 42m · Sample position 4 of 8.',
    actionKind: 'title', holdLabel: 'Sample hold: 4 of 8',
  },
  {
    id: 'lib-004', provider: 'Libby', providerKey: 'libby', simulated: true,
    title: 'The Glass Orchard at Midnight', author: 'Tomas Wren (invented)',
    status: 'borrowed', detail: 'Ebook · Sample loan ends tomorrow.',
    actionKind: 'player', dueLabel: 'Sample due tomorrow',
  },
  {
    id: 'lib-005', provider: 'Hoopla', providerKey: 'hoopla', simulated: true,
    title: 'Postcards from the Paper Moon', author: 'Vera Linden (invented)',
    status: 'expired', detail: 'Audiobook · Your sample loan expired yesterday. It cannot be opened or imported here.',
    actionKind: 'none',
  },
  {
    id: 'lib-006', provider: 'Libby', providerKey: 'libby', simulated: true,
    title: 'A Small History of Nearly Enough Rain', author: 'Owen Marsh (invented)',
    status: 'disconnected', detail: 'This sample account is disconnected. Reconnecting belongs to the real provider; no login is collected here.',
    actionKind: 'none',
  },
  {
    id: 'lib-007', provider: 'Hoopla', providerKey: 'hoopla', simulated: true,
    title: 'The Midnight Mapmakers’ Club', author: 'June Alder (invented)',
    status: 'temporarily_unavailable', detail: 'The sample provider cannot be reached right now. No loan or hold state was changed.',
    actionKind: 'none',
  },
  {
    id: 'lib-008', provider: 'Libby', providerKey: 'libby', simulated: true,
    title: 'How to Fold a Thundercloud', author: 'Seth Marlow (invented)',
    status: 'available', detail: 'Audiobook · 4h 18m · Sample copy available today.',
    actionKind: 'title',
  },
  {
    id: 'lib-009', provider: 'Hoopla', providerKey: 'hoopla', simulated: true,
    title: 'The Unfinished Atlas of Tomorrow', author: 'Ivy Quill (invented)',
    status: 'hold', detail: 'Ebook · Sample position 2 of 5.',
    actionKind: 'title', holdLabel: 'Sample hold: 2 of 5',
  },
]);

export function providerDisplay(record) {
  return `${record.provider} · sample`;
}

export function libraryCounts(records = SAMPLE_LIBRARY) {
  const counts = { total: records.length, available: 0, borrowed: 0, hold: 0, attention: 0 };
  for (const record of records) {
    const meta = STATUS_META[record.status];
    if (!meta) continue;
    if (meta.tab === 'attention') counts.attention += 1; else counts[meta.tab] += 1;
  }
  return counts;
}

export function filterLibrary(status = 'all', records = SAMPLE_LIBRARY) {
  if (status === 'all') return [...records];
  return records.filter((r) => STATUS_META[r.status]?.tab === status);
}

/**
 * Build an explicit same-origin mock-provider page URL. No streaming URL,
 * session cookie, library token or borrowed audio is ever placed in this link.
 */
export function mockProviderUrl(record) {
  if (!record.actionKind || record.actionKind === 'none') return null;
  const role = record.actionKind === 'player' ? 'player' : 'title';
  const params = new URLSearchParams({
    role, provider: record.provider, title: record.title, author: record.author,
    sample: '1', ref: record.id,
  });
  return `mock-provider.html?${params.toString()}`;
}

/** The only records this model will ever let into an editor: authorized local files. */
export function importDecision(record) {
  return {
    allowed: false,
    reason: record.status === 'available'
      ? 'Even an available library title is not an authorized local file. Borrowed or downloadable library audio never enters Maker. Choose your own local recording or an eligible public-domain file instead.'
      : 'This simulated library title cannot be imported. Maker imports only files you own or may use and that are present locally on your device.',
  };
}
