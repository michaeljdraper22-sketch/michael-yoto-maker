/* Connected-library mock screen. Render only invented records; explicit navigation. */

import { SAMPLE_LIBRARY, STATUS_META, providerDisplay, libraryCounts, filterLibrary, mockProviderUrl, importDecision } from './library-model.js';

let filter = 'all';
let note = '';

export function initLibrary(root, { toast = () => {} } = {}) {
  if (!root) return;
  const render = () => {
    const counts = libraryCounts();
    const rows = filterLibrary(filter);
    root.innerHTML = `
      <div class="library-tabs" role="tablist" aria-label="Filter simulated library records">
        ${[['all', 'All records'], ['available', 'Available'], ['borrowed', 'On loan'], ['hold', 'On hold'], ['attention', 'Needs attention']].map(([id, label]) =>
          `<button type="button" role="tab" aria-selected="${filter === id}" class="lib-tab ${filter === id ? 'active' : ''}" data-lib-filter="${id}">${label} <span aria-hidden="true">${id === 'all' ? counts.total : counts[id]}</span></button>`).join('')}
      </div>
      <div class="library-summary" aria-label="Simulated record counts">
        <div class="lib-stat"><b>${counts.available}</b><small>Available · invented records</small></div>
        <div class="lib-stat"><b>${counts.borrowed}</b><small>On loan · invented records</small></div>
        <div class="lib-stat"><b>${counts.hold}</b><small>On hold · invented records</small></div>
        <div class="lib-stat"><b>${counts.attention}</b><small>Expired, disconnected or unavailable</small></div>
      </div>
      <div class="library-grid" id="libraryGrid">
        ${rows.map((r) => {
          const meta = STATUS_META[r.status];
          const url = mockProviderUrl(r);
          let action = '<span class="muted" style="font-size:10.5px">No provider link in this state</span>';
          if (url) action = `<a class="lib-action" href="${url}" target="_blank" rel="noopener" data-provider-link="${r.id}" data-role="${r.actionKind}">${r.actionKind === 'player' ? 'Open sample provider player ↗' : 'Open sample title page ↗'}</a>`;
          else if (r.status === 'disconnected') action = '<span class="muted" style="font-size:10.5px">Reconnect happens at the provider</span>';
          else if (r.status === 'temporarily_unavailable') action = '<span class="muted" style="font-size:10.5px">No cached state used</span>';
          return `<article class="lib-card" data-library-id="${r.id}" data-status="${r.status}">
            <div class="lib-card-top">
              <div class="lib-provider"><span class="provider-name">${providerDisplay(r)}</span><span class="lib-status ${r.status}">${meta.label}</span></div>
              <h3 class="lib-title">${esc(r.title)}</h3>
              <p class="lib-author">${esc(r.author)}</p>
              <p class="lib-detail">${esc(r.detail)}</p>
            </div>
            <div class="lib-card-bottom">
              <button type="button" class="lib-action import-block" data-import-block="${r.id}">Can I import this?</button>
              ${action}
            </div>
          </article>`;
        }).join('')}
      </div>
      ${note ? `<div class="lib-import-note" role="status" style="display:block">${esc(note)}</div>` : ''}
      <div class="library-foot"><span aria-hidden="true">ⓘ</span><div><b>Simulation notice.</b> Titles, authors, due dates, hold positions and provider states above are invented for interface review. A “sample provider player” is a local placeholder page, not Hoopla, Libby/OverDrive or a playable loan. No library credentials are collected and no borrowed audio is downloaded, captured, streamed through MYM or imported.</div></div>`;
  };
  root.addEventListener('click', (event) => {
    const tab = event.target.closest('[data-lib-filter]');
    if (tab) { filter = tab.dataset.libFilter; note = ''; render(); return; }
    const block = event.target.closest('[data-import-block]');
    if (block) {
      const record = SAMPLE_LIBRARY.find((r) => r.id === block.dataset.importBlock);
      note = importDecision(record).reason;
      render();
      root.querySelector('.lib-import-note')?.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
    }
  });
  root.addEventListener('click', (event) => {
    const link = event.target.closest('[data-provider-link]');
    if (link) toast('Opening a simulated provider page in a new tab. No real library data is involved.');
  });
  render();
}

function esc(value) {
  return String(value ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}
