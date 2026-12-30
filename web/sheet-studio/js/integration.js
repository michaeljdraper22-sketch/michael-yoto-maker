/* MYM Sheet Studio — standalone shell + TOYO integration seam.
 *
 * Hosts can supply permitted artwork and icon choices in memory:
 *   document.addEventListener('mymstudio:ready', () => {
 *     window.MYMStudio.setAssets({ artwork: [...], icons: [...] });
 *   });
 * or set window.MYM_STUDIO_ASSETS before this script runs. The bundled local
 * sample is used when no host list is present. Preview/fetching starts only
 * when the member opens the picker and chooses a tile.
 */
(function (YM) {
  'use strict';

  const Integration = (YM.StudioIntegration = {});
  const ASSET_KINDS = ['artwork', 'icon'];
  const MIME_EXT = { 'image/png': 'png', 'image/jpeg': 'jpg', 'image/webp': 'webp', 'image/gif': 'gif', 'image/bmp': 'bmp' };

  const state = {
    assets: { artwork: [], icons: [] },
    source: 'none',
    baseUrl: document.baseURI,
  };

  function safeUrl(value, baseUrl, allowData) {
    const raw = String(value == null ? '' : value).trim();
    if (!raw || raw.length > 4096) return '';
    if (allowData && /^data:image\/(?:png|jpeg|webp|gif|bmp);base64,/i.test(raw)) return raw;
    try {
      const u = new URL(raw, baseUrl || document.baseURI);
      if (!['http:', 'https:'].includes(u.protocol) || u.username || u.password) return '';
      // Plain HTTP is only acceptable for this page's own origin (a local
      // static preview). Remote artwork must use HTTPS and permit CORS.
      if (u.protocol === 'http:' && u.origin !== new URL(document.baseURI).origin) return '';
      u.hash = '';
      return u.href;
    } catch (e) {
      return '';
    }
  }

  function normalizeList(list, kind, baseUrl) {
    if (!Array.isArray(list)) return [];
    const seen = new Set();
    const out = [];
    for (const raw of list.slice(0, 80)) {
      if (!raw || typeof raw !== 'object') continue;
      const id = String(raw.id == null ? '' : raw.id);
      if (!/^[A-Za-z0-9._:-]{1,80}$/.test(id) || seen.has(id)) continue;
      const label = String(raw.label || raw.title || id).replace(/[\u0000-\u001f\u007f]+/g, ' ').trim().slice(0, 100) || id;
      const src = safeUrl(raw.src || raw.url || raw.preview || raw.previewUrl, baseUrl, true);
      if (!src) continue;
      const preview = safeUrl(raw.preview || raw.previewUrl || src, baseUrl, true) || src;
      seen.add(id);
      out.push({ id, label, src, preview, kind });
    }
    return out;
  }

  Integration.setAssets = function (config) {
    const c = config && typeof config === 'object' && !Array.isArray(config) ? config : {};
    const baseUrl = c.baseUrl ? safeUrl(c.baseUrl, document.baseURI, false) : document.baseURI;
    state.assets = {
      artwork: normalizeList(c.artwork, 'artwork', baseUrl || document.baseURI),
      icons: normalizeList(c.icons, 'icon', baseUrl || document.baseURI),
    };
    state.source = 'host';
    return Integration.getAssets();
  };

  Integration.getAssets = function () {
    return {
      artwork: state.assets.artwork.map((x) => Object.assign({}, x)),
      icons: state.assets.icons.map((x) => Object.assign({}, x)),
      source: state.source,
    };
  };

  async function loadSampleAssets() {
    if (window.MYM_STUDIO_ASSETS) {
      Integration.setAssets(window.MYM_STUDIO_ASSETS);
      return Integration.getAssets();
    }
    try {
      const url = new URL('./sample/toyo-assets.json', document.baseURI).href;
      const res = await fetch(url, { cache: 'no-store' });
      if (!res.ok) throw new Error('HTTP ' + res.status);
      const data = await res.json();
      Integration.setAssets(Object.assign({ baseUrl: new URL('.', url).href }, data));
      state.source = 'local-sample';
    } catch (e) {
      state.assets = { artwork: [], icons: [] };
      state.source = 'unavailable';
    }
    return Integration.getAssets();
  }

  Integration.loadSample = async function () {
    await YM.App.loadBundledSample({ skipConfirm: false, silentToast: false });
  };

  function findAsset(kind, id) {
    const list = kind === 'icon' ? state.assets.icons : state.assets.artwork;
    return list.find((a) => a.id === id) || null;
  }

  async function assetFile(asset) {
    let res;
    try {
      res = await fetch(asset.src, { credentials: 'omit', cache: 'no-store' });
    } catch (e) {
      throw new Error('The artwork host must allow browser download (CORS) for this asset.');
    }
    if (!res.ok) throw new Error(`Artwork could not be fetched (HTTP ${res.status}).`);
    const declaredLength = Number(res.headers.get('content-length') || 0);
    if (declaredLength > YM.StudioValidation.LIMITS.maxImageDataBytes) {
      throw new Error('That asset is larger than 8 MiB.');
    }
    const blob = await res.blob();
    const type = String(blob.type || '').split(';')[0].toLowerCase();
    if (!Object.prototype.hasOwnProperty.call(MIME_EXT, type)) {
      throw new Error('That asset is not a supported PNG, JPEG, WebP, GIF or BMP image.');
    }
    if (!blob.size || blob.size > YM.StudioValidation.LIMITS.maxImageDataBytes) {
      throw new Error('That asset is empty or larger than 8 MiB.');
    }
    // A host-provided MIME label is not proof of the bytes. Verify the real
    // raster signature and pixel dimensions before the decoder sees them.
    const dataUrl = await YM.readFileAsDataURL(new Blob([blob], { type }));
    const info = YM.StudioValidation.inspectImageDataUrl(dataUrl);
    if (!info.ok) throw new Error('That asset was not accepted: ' + info.reason);
    if (info.mime !== type) throw new Error('That asset is not accepted: its contents do not match the declared image type.');
    const name = asset.label.replace(/[\\/:*?"<>|]+/g, '-').slice(0, 60) || 'artwork';
    return new File([blob], name + '.' + MIME_EXT[type], { type });
  }

  Integration.insertAsset = async function (kind, id, cardIndex) {
    const asset = findAsset(kind, id);
    if (!asset) throw new Error('That artwork is not in the supplied list.');
    const file = await assetFile(asset);
    const project = YM.App.S.project;
    const target = cardIndex == null ? YM.App.S.selectedCard : cardIndex;
    const cardPosition = target == null ? 0 : target;
    if (!Number.isInteger(cardPosition) || cardPosition < 0 || cardPosition >= project.cards.length) {
      throw new Error('That card is not part of the current sheet.');
    }
    const added = await YM.App.addImages([file], cardPosition);
    if (!added) throw new Error('That artwork could not be added. Use a valid raster under 8 MiB and within the image size limit.');
    const s = YM.App.getSel();
    if (!s || !s.layer || s.layer.type !== 'image') throw new Error('The artwork could not be placed on this card.');
    const layer = s.layer;
    layer.name = asset.label.slice(0, 120);
    layer.assetRef = { kind: asset.kind, id: asset.id, label: asset.label.slice(0, 100) };
    if (asset.kind === 'icon') {
      const card = project.card;
      const size = Math.min(22, card.width * 0.4, card.height * 0.3);
      layer.w = size;
      layer.h = size;
      layer.x = (card.width - size) / 2;
      layer.y = Math.max(2.5, card.height * 0.035);
      YM.fitCover(layer);
    }
    YM.App.commit();
    YM.App.buildInspector();
    YM.UI.buildCardNav();
    return { layerId: layer.id, cardIndex: s.cardIndex, kind: asset.kind, id: asset.id };
  };

  Integration.openAssetPicker = function () {
    const body = document.createElement('div');
    body.className = 'asset-picker';
    const intro = document.createElement('p');
    intro.className = 'asset-picker-note';
    intro.textContent = state.source === 'local-sample'
      ? 'Local demo artwork and icons. In a TOYO page this list comes from the host integration.'
      : 'Artwork and icons supplied by the page integration.';
    body.appendChild(intro);
    const status = document.createElement('p');
    status.className = 'asset-picker-status';
    status.setAttribute('role', 'status');
    body.appendChild(status);

    const modal = YM.UI.modal({
      title: 'Artwork & icons',
      subtitle: 'Choose one to place on the selected card. Nothing is fetched until you pick it.',
      body,
      wide: true,
      footer: '<button class="btn" data-close>Close</button>',
    });

    const groups = [['artwork', 'Artwork', 'Fills the card. You can still crop, move or adjust it.'], ['icon', 'Icons', 'Placed as a small badge near the top of the card.']];
    let any = false;
    for (const [kind, heading, note] of groups) {
      const list = kind === 'icon' ? state.assets.icons : state.assets.artwork;
      if (!list.length) continue;
      any = true;
      const h = document.createElement('h3');
      h.textContent = heading;
      body.appendChild(h);
      const line = document.createElement('div');
      line.className = 'asset-picker-hint';
      line.textContent = note;
      body.appendChild(line);
      const grid = document.createElement('div');
      grid.className = 'asset-grid asset-grid--' + kind;
      for (const asset of list) {
        const tile = document.createElement('button');
        tile.type = 'button';
        tile.className = 'asset-tile';
        tile.dataset.kind = kind;
        tile.dataset.assetId = asset.id;
        tile.title = asset.label;
        const img = document.createElement('img');
        img.src = asset.preview;
        img.alt = '';
        img.loading = 'lazy';
        img.addEventListener('error', () => {
          img.remove();
          const unavailable = document.createElement('span');
          unavailable.className = 'asset-preview-missing';
          unavailable.textContent = 'Preview unavailable';
          tile.insertBefore(unavailable, tile.firstChild);
        }, { once: true });
        const label = document.createElement('span');
        label.className = 'asset-tile-label';
        label.textContent = asset.label;
        tile.append(img, label);
        tile.addEventListener('click', async () => {
          if (tile.disabled) return;
          tile.disabled = true;
          status.textContent = 'Adding ' + asset.label + '…';
          try {
            await Integration.insertAsset(kind, asset.id);
            modal.close();
            YM.toast('Added ' + asset.label, 'good', 2000);
          } catch (e) {
            tile.disabled = false;
            status.textContent = e.message || 'Could not add that asset.';
            YM.toast(status.textContent, 'err', 4200);
          }
        });
        grid.appendChild(tile);
      }
      body.appendChild(grid);
    }
    if (!any) {
      const empty = document.createElement('p');
      empty.className = 'asset-picker-empty';
      empty.textContent = 'No artwork or icons have been supplied yet. A TOYO host can call window.MYMStudio.setAssets({ artwork: [...], icons: [...] }).';
      body.appendChild(empty);
    }
    return modal;
  };

  /** App calls this only after safely loading an untrusted project with remote
   * image references. No network request is made until the member picks Load. */
  let cancelPendingRemotePrompt = null;
  Integration.cancelRemoteImages = function () {
    if (cancelPendingRemotePrompt) cancelPendingRemotePrompt();
  };
  Integration.confirmRemoteImages = function (urls) {
    return new Promise((resolve) => {
      let settled = false;
      const finish = (value) => {
        if (settled) return;
        settled = true;
        if (cancelPendingRemotePrompt === cancel) cancelPendingRemotePrompt = null;
        resolve(value);
      };
      const cancel = () => {
        finish(false);
        modal.close();
      };
      const body = document.createElement('div');
      const p = document.createElement('p');
      p.className = 'remote-warning';
      p.textContent = `This project references ${urls.length} remote image${urls.length === 1 ? '' : 's'}. Nothing has been fetched. Only continue if you trust the source and choose to load these images from the internet.`;
      body.appendChild(p);
      const ul = document.createElement('ul');
      ul.className = 'remote-url-list';
      urls.slice(0, 12).forEach((url) => {
        const li = document.createElement('li');
        li.textContent = url;
        ul.appendChild(li);
      });
      body.appendChild(ul);
      if (urls.length > 12) {
        const more = document.createElement('p');
        more.textContent = `…and ${urls.length - 12} more.`;
        body.appendChild(more);
      }
      const modal = YM.UI.modal({
        title: 'Load remote images?',
        body,
        wide: false,
        footer: '<button class="btn" id="remoteKeep">Keep them missing</button><button class="btn primary" id="remoteLoad">Load remote images</button>',
        onClose: () => finish(false),
      });
      modal.root.querySelector('#remoteKeep').addEventListener('click', () => { finish(false); modal.close(); });
      modal.root.querySelector('#remoteLoad').addEventListener('click', () => { finish(true); modal.close(); });
      cancelPendingRemotePrompt = cancel;
    });
  };

  function bindShell() {
    const root = document.getElementById('mymStudio');
    const inspector = document.getElementById('sidebar');
    const openInspector = () => { root.classList.add('inspector-open'); const b = document.getElementById('btnMobileInspector'); if (b) b.setAttribute('aria-expanded', 'true'); };
    const closeInspector = () => { root.classList.remove('inspector-open'); const b = document.getElementById('btnMobileInspector'); if (b) b.setAttribute('aria-expanded', 'false'); };
    const inspectorBtn = document.getElementById('btnMobileInspector');
    if (inspectorBtn) inspectorBtn.addEventListener('click', () => {
      if (root.classList.contains('inspector-open')) closeInspector(); else openInspector();
    });
    const closeBtn = document.getElementById('btnInspectorClose');
    if (closeBtn) closeBtn.addEventListener('click', closeInspector);
    window.addEventListener('keydown', (e) => { if (e.key === 'Escape' && root.classList.contains('inspector-open')) closeInspector(); });
    const artworkBtn = document.getElementById('btnArtwork');
    if (artworkBtn) artworkBtn.addEventListener('click', () => Integration.openAssetPicker());
    const sampleBtn = document.getElementById('btnSample');
    if (sampleBtn) sampleBtn.addEventListener('click', () => Integration.loadSample());
    const clearBtn = document.getElementById('btnClearDraft');
    if (clearBtn) clearBtn.addEventListener('click', () => YM.App.clearLocalDraft());
    // Re-measure the canvas when the mobile inspector drawer opens/closes.
    if (inspector && 'ResizeObserver' in window) {
      try { new ResizeObserver(() => YM.App.requestRender()).observe(document.getElementById('stagewrap')); } catch (e) { /* ignore */ }
    }
  }

  const API = {
    version: '1.0.0',
    setAssets: Integration.setAssets,
    getAssets: Integration.getAssets,
    insertAsset: Integration.insertAsset,
    openAssetPicker: Integration.openAssetPicker,
    getDocument: () => YM.App.documentPayload(),
    loadDocument: (data) => YM.App.loadProjectObj(data),
    loadSample: Integration.loadSample,
    clearAutosave: (opts) => YM.App.clearLocalDraft(Object.assign({ skipConfirm: true }, opts || {})),
    getState: () => ({
      ready: !!(YM.App && YM.App.S && YM.App.S.initialized),
      sheets: YM.App && YM.App.S && YM.App.S.initialized ? YM.App.S.sheets.length : 0,
      selectedCard: YM.App && YM.App.S ? YM.App.S.selectedCard : null,
      assetSource: state.source,
    }),
  };
  Integration.api = API;
  window.MYMStudio = API;

  let started = false;
  document.addEventListener('mymstudio:editor-ready', async () => {
    if (started) return;
    started = true;
    bindShell();
    await loadSampleAssets();
    document.dispatchEvent(new CustomEvent('mymstudio:ready', { detail: API }));
  });
})(window.YM);
