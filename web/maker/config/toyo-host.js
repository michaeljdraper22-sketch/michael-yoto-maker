/*
 * TOYO deployment seam. TOYO should replace these local-sample values with
 * its own approved catalogue URL (same-origin or CORS-enabled HTTPS) when it
 * hosts Maker. The catalogue only supplies artwork/icon metadata; it never
 * carries account credentials or upload actions.
 */
window.TOYO_MAKER_CONFIG = Object.assign({
  mode: 'local-sample',
  artworkCatalogUrl: 'config/artwork-catalog.json',
  sheetStudioUrl: '../sheet-studio/',
  coverMaster: { width: 720, height: 1141, status: 'proposal-until-toyo-confirms' },
}, window.TOYO_MAKER_CONFIG || {});
