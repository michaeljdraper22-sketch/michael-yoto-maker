/* Michael Yoto Maker — Find audio panel.
 *
 * Search public-domain catalogues (LibriVox, Internet Archive) and YouTube,
 * check what your library has on Libby, download + prepare + publish. Library
 * loans are search-and-open only: the panel deep-links into Libby, and any
 * file you already have on disk goes in through "Add my own files".
 *
 * A card is not always one book. The card basket collects picks — a YouTube
 * playlist of short stories, a few LibriVox tales, single chapters — and the
 * "One card" latch turns the whole basket into one multi-track card.
 */
(function (YM) {
  'use strict';

  const $ = YM.$;
  const esc = YM.esc;
  const S = {
    open: false,
    query: '',
    field: 'auto',
    filter: 'all',
    searchSeq: 0,
    results: null,
    hoopla: undefined,
    hooplaCaptureAvailable: true,
    hooplaCaptures: {},
    spotifyCaptures: {},
    spotifyCapturePolling: {},
    capturePolling: {},
    libbyDownloads: [],
    loading: false,
    resolvingLinks: false,
    error: '',
    jobs: [],
    config: null,
    expanded: {},
    pollTimer: null,
    note: '',
    busy: {},
    saved: [],
    libbyLoans: null,
    libbyHolds: null,
    libbyFailed: false,
    borrowedLoading: false,
    borrowedRefreshing: false,
    borrowedLoaded: false,
    borrowedOpen: false,
    borrowedPoll: null,
    queueFolded: false,
    // The basket survives a reload: choosing twenty stories takes a while.
    basket: [],
    basketOpen: false,
    // "One card" latch: while it is on, Make this card collects a pick into
    // the basket instead of starting a card of its own.
    collect: false,
    collectName: '',
    building: false,
  };

  const SRC_LABEL = {
    librivox: 'LibriVox',
    archive: 'Internet Archive',
    youtube: 'YouTube',
    spotify: 'Spotify',
    abb: 'AudioBookBay',
    mam: 'MyAnonamouse',
    stremio: 'Stremio',
    epic: 'Epic!',
    overdrive: 'Libby',
    hoopla: 'Hoopla',
    local: 'My files',
    compile: 'Compilation',
  };

  const BASKET_KEY = 'library.basket';
  const COLLECT_KEY = 'library.collect';
  const COLLECT_NAME_KEY = 'library.collectName';
  const BASKET_MAX = 200;

  // Source chips are real services (not bundled "accounts" or "library"
  // buckets). A selected chip is also sent to the API so a narrow search
  // does not keep querying every other source in the background.
  const SEARCH_SOURCES = [
    'librivox', 'archive', 'youtube', 'spotify', 'abb', 'mam',
    'stremio', 'epic', 'overdrive', 'hoopla',
  ];
  const FILTER_SOURCES = {
    all: SEARCH_SOURCES,
    librivox: ['librivox'],
    archive: ['archive'],
    youtube: ['youtube'],
    spotify: ['spotify'],
    overdrive: ['overdrive'],
    hoopla: ['hoopla'],
    abb: ['abb'],
    mam: ['mam'],
    stremio: ['stremio'],
    epic: ['epic'],
    saved: [],
  };
  const FILTER_LABEL = {
    all: 'All sources',
    librivox: 'LibriVox',
    archive: 'Internet Archive',
    youtube: 'YouTube',
    spotify: 'Spotify',
    overdrive: 'Libby',
    hoopla: 'Hoopla',
    abb: 'AudioBookBay',
    mam: 'MyAnonamouse',
    stremio: 'Stremio',
    epic: 'Epic!',
    saved: 'Saved',
  };

  // Every playable source can share one card. Stremio episodes and torrent
  // books are queued through the debrid account inside the compile.
  const MIXABLE_SOURCES = ['youtube', 'archive', 'librivox', 'stremio', 'abb', 'mam'];

  // Sources that need a debrid account: their rows live in their own
  // section and make a card through the torrent → provider path.
  const ACCOUNT_SOURCES = ['abb', 'mam'];

  const SPEEDS = [0.5, 0.75, 1, 1.25, 1.5, 1.75, 2, 2.5, 3];

  // Ported from the audiobook player: off / end of chapter / N minutes.
  const SLEEP_CHOICES = [
    { value: 0, label: 'Sleep: off' },
    { value: -1, label: 'Sleep: end of chapter' },
    { value: 15, label: 'Sleep: 15 min' },
    { value: 30, label: 'Sleep: 30 min' },
    { value: 45, label: 'Sleep: 45 min' },
    { value: 60, label: 'Sleep: 60 min' },
  ];

  const HOOPLA_KIND = {
    audiobook: 'Audiobook',
    ebook: 'Ebook',
    comic: 'Comic',
    music: 'Music',
    video: 'Video',
  };

  const PROVIDER_LABEL = {
    torbox: 'TorBox',
    premiumize: 'Premiumize',
  };

  /* hoopla's audiobooks only play in hoopla's own player, so they can never
   * feed this app's <audio> element. Libby's player is just a page and does run
   * inside the panel. So when a hoopla title also lives at the user's library,
   * the card leads with the Libby copy — that is the one that actually plays
   * in here. */

  function titleKey(text) {
    return String(text || '')
      .toLowerCase()
      .split(':')[0]
      .replace(/\(.*?\)/g, ' ')
      .replace(/\b(a novel|unabridged|audiobook)\b/g, ' ')
      .replace(/[^a-z0-9 ]+/g, ' ')
      .replace(/\s+/g, ' ')
      .trim()
      .replace(/^(the|a|an)\s+/, '');
  }

  function authorKey(text) {
    const words = String(text || '')
      .toLowerCase()
      .replace(/[^a-z ]+/g, ' ')
      .split(/\s+/)
      .filter((w) => w.length > 2);
    return words.sort((a, b) => b.length - a.length)[0] || '';
  }

  /** The Libby result for a hoopla title, when the library has the audiobook. */
  function libbyTwin(item) {
    const library = (S.results && S.results.library) || [];
    if (!library.length || (item.mediaType || '') !== 'audiobook') return null;
    const key = titleKey(item.title);
    if (!key) return null;
    const same = library.filter(
      (r) => (r.mediaType || '') === 'audiobook' && titleKey(r.title) === key
    );
    if (!same.length) return null;
    const who = authorKey(item.author);
    const byAuthor = who ? same.filter((r) => authorKey(r.author) === who) : [];
    return (byAuthor.length ? byAuthor : same)[0];
  }

  function api(path, opts) {
    return fetch(path, Object.assign({ headers: { 'Content-Type': 'application/json' } }, opts))
      .then(async (res) => {
        const text = await res.text();
        let data = {};
        try { data = text ? JSON.parse(text) : {}; } catch (e) { data = { error: text.slice(0, 200) }; }
        if (!res.ok) {
          const err = new Error(data.error || ('Request failed (' + res.status + ')'));
          err.status = res.status;
          err.data = data;
          throw err;
        }
        return data;
      });
  }

  function fmtDur(seconds) {
    const s = Math.round(Number(seconds) || 0);
    if (!s) return '';
    const h = Math.floor(s / 3600);
    const m = Math.round((s % 3600) / 60);
    return h ? `${h}h ${String(m).padStart(2, '0')}m` : `${m}m`;
  }

  function fmtSize(bytes) {
    const n = Number(bytes) || 0;
    if (!n) return '';
    if (n > 1024 * 1024 * 1024) return (n / 1073741824).toFixed(1) + ' GB';
    return Math.max(1, Math.round(n / 1048576)) + ' MB';
  }

  /* ------------------------------------------------------------------ */
  /* shell                                                              */
  /* ------------------------------------------------------------------ */

  function build() {
    if ($('#libPanel')) return;
    const panel = document.createElement('div');
    panel.id = 'libPanel';
    panel.className = 'lib-panel hidden';
    panel.innerHTML = `
      <div class="lib-inner">
        <header class="lib-head">
          <div class="lib-title">
            <h1>Discover audio</h1>
            <p>Search titles or authors, source by source — or bring your own files. Everything you pick becomes a card.</p>
          </div>
          <div class="lib-head-actions">
            <button class="btn" id="libImport" title="Add audio files you already have on this PC">
              <svg viewBox="0 0 24 24" width="15" height="15"><path d="M12 16V4m0 0L7.5 8.5M12 4l4.5 4.5M4 16v2.5A1.5 1.5 0 0 0 5.5 20h13a1.5 1.5 0 0 0 1.5-1.5V16" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"/></svg>
              Add my own files
            </button>
            <button class="iconbtn" id="libSettings" title="Settings" aria-label="Settings">
              <svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="3.2" fill="none" stroke="currentColor" stroke-width="1.8"/><path d="M12 3.5v2M12 18.5v2M3.5 12h2M18.5 12h2M6 6l1.4 1.4M16.6 16.6 18 18M18 6l-1.4 1.4M7.4 16.6 6 18" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>
            </button>
            <button class="iconbtn" id="libClose" title="Close (Esc)" aria-label="Close">
              <svg viewBox="0 0 24 24"><path d="M6 6l12 12M18 6 6 18" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"/></svg>
            </button>
          </div>
        </header>

        <div class="lib-searchbar">
          <svg class="lib-searchicon" viewBox="0 0 24 24"><circle cx="11" cy="11" r="6.4" fill="none" stroke="currentColor" stroke-width="2"/><path d="m16 16 4 4" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>
          <input id="libQuery" type="search" spellcheck="false" autocomplete="off"
                 placeholder="Title, author, or paste/drag a YouTube, Spotify, AudioBookBay, MAM, Libby or OverDrive link">
          <select id="libField" class="lib-field" aria-label="Search by" title="Search titles and authors together, or narrow to authors only">
            <option value="auto">Title or author</option>
            <option value="author">Author only</option>
          </select>
          <button class="iconbtn" id="libLinksBtn" title="Paste YouTube, Spotify, AudioBookBay, MAM, Libby, or OverDrive links"
                  aria-label="Paste YouTube, Spotify, AudioBookBay, MAM, Libby, or OverDrive links">
            <svg viewBox="0 0 24 24"><path d="M10.5 13.5a4 4 0 0 0 5.7 0l2.6-2.6a4 4 0 0 0-5.7-5.7l-1.4 1.4M13.5 10.5a4 4 0 0 0-5.7 0l-2.6 2.6a4 4 0 0 0 5.7 5.7l1.4-1.4" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"/></svg>
          </button>
          <button class="btn primary" id="libGo">Search</button>
        </div>

        <div class="lib-filters" id="libFilters">
          <button class="chip on" data-filter="all">All sources</button>
          <button class="chip" data-filter="librivox">LibriVox</button>
          <button class="chip" data-filter="archive">Internet Archive</button>
          <button class="chip" data-filter="youtube">YouTube</button>
          <button class="chip" data-filter="spotify">Spotify</button>
          <button class="chip" data-filter="overdrive">Libby</button>
          <button class="chip" data-filter="hoopla">Hoopla</button>
          <button class="chip" data-filter="abb">AudioBookBay</button>
          <button class="chip" data-filter="mam">MyAnonamouse</button>
          <button class="chip" data-filter="stremio">Stremio</button>
          <button class="chip" data-filter="epic">Epic!</button>
          <button class="chip" data-filter="saved" id="libSavedChip">Saved</button>
          <button class="linkbtn lib-hint" id="libHint" type="button"></button>
          <button class="lib-collect" id="libCollect" aria-pressed="false"
                  title="Collect YouTube, LibriVox and Internet Archive files into one card">
            <span class="lib-collect-tick" aria-hidden="true"></span>
            <span>One card</span>
            <span class="lib-collect-count" id="libCollectCount"></span>
          </button>
        </div>

        <div class="lib-basket hidden" id="libBasket"></div>

        <div class="lib-columns" id="libColumns">
          <section class="lib-results" id="libResults"></section>
          <button class="queue-arrow" id="libQueueArrow" title="Hide the queue" aria-label="Hide the queue">
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 5.5 15.5 12 9 18.5" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/></svg>
          </button>
          <aside class="lib-queue" id="libQueue">
            <div class="lib-queue-head">
              <span>Queue</span>
              <span class="muted" id="libQueueCount"></span>
            </div>
            <div id="libLibbyDownloads" class="lib-libby-downloads"></div>
            <div id="libJobs" class="lib-jobs"></div>
          </aside>
        </div>

        <div class="lib-embed hidden" id="libEmbed">
          <div class="lib-embed-bar">
            <strong id="libEmbedTitle">Library</strong>
            <span class="lib-embed-note">Search, borrow and listen without leaving this app</span>
            <span class="lib-embed-spacer"></span>
            <button class="btn small" id="libEmbedBack">Back</button>
            <button class="btn small" id="libEmbedExternal">Pop out</button>
            <button class="iconbtn" id="libEmbedClose" title="Close (Esc)" aria-label="Close">
              <svg viewBox="0 0 24 24"><path d="M6 6l12 12M18 6 6 18" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"/></svg>
            </button>
          </div>
          <iframe id="libEmbedFrame" class="lib-embed-frame" src="about:blank"
                  allow="autoplay; encrypted-media; fullscreen; clipboard-write"
                  referrerpolicy="no-referrer"></iframe>
        </div>

        <div class="player hidden" id="libPlayer">
          <div class="pl-controls">
            <button class="pl-btn" id="plPrev" title="Previous track" aria-label="Previous track">
              <svg viewBox="0 0 24 24"><path d="M18 6v12L9 12l9-6ZM6 5v14" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linejoin="round" stroke-linecap="round"/></svg>
            </button>
            <button class="pl-btn play" id="plToggle" title="Play / pause" aria-label="Play">
              <svg viewBox="0 0 24 24" class="ic-play"><path d="M8 5.5v13l10-6.5-10-6.5Z" fill="currentColor"/></svg>
              <svg viewBox="0 0 24 24" class="ic-pause"><path d="M8 5h3v14H8zM13 5h3v14h-3z" fill="currentColor"/></svg>
            </button>
            <button class="pl-btn" id="plNext" title="Next track" aria-label="Next track">
              <svg viewBox="0 0 24 24"><path d="M6 6v12l9-6-9-6ZM18 5v14" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linejoin="round" stroke-linecap="round"/></svg>
            </button>
            <button class="pl-btn rec" id="plRec" title="Record what is playing" aria-label="Record what is playing">
              <svg viewBox="0 0 24 24" class="ic-rec"><circle cx="12" cy="12" r="6" fill="currentColor"/></svg>
              <svg viewBox="0 0 24 24" class="ic-stop"><rect x="7" y="7" width="10" height="10" rx="1.8" fill="currentColor"/></svg>
            </button>
            <button class="pl-btn" id="plChapters" title="Chapters / files (C)" aria-label="Chapters">
              <svg viewBox="0 0 24 24"><path d="M4 6.5h16M4 12h16M4 17.5h10" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"/></svg>
            </button>
            <button class="pl-btn pl-rate" id="plSpeed" title="Playback speed" aria-label="Playback speed">1×</button>
            <button class="pl-btn" id="plSleep" title="Sleep timer" aria-label="Sleep timer">
              <svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="8" fill="none" stroke="currentColor" stroke-width="1.8"/><path d="M12 7.5V12l3 1.8" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>
            </button>
          </div>
          <div class="pl-menu hidden" id="plMenu" role="menu"></div>
          <div class="pl-meta">
            <div class="pl-title" id="plTitle">Nothing playing</div>
            <div class="pl-sub" id="plSub"></div>
          </div>
          <div class="pl-scrub">
            <input type="range" id="plSeek" min="0" max="1000" value="0" step="1" aria-label="Seek">
          </div>
          <div class="pl-recbadge" id="plRecBadge" title="Recording — press the red button to stop">
            <span class="dot" aria-hidden="true"></span><span id="plRecTime">0:00</span>
          </div>
          <div class="pl-time" id="plTime">0:00 / 0:00</div>
          <button class="pl-btn pl-close" id="plClose" title="Stop" aria-label="Stop and close player">
            <svg viewBox="0 0 24 24"><path d="M6 6l12 12M18 6 6 18" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"/></svg>
          </button>
        </div>
        <div class="pl-menu hidden" id="libMenu" role="menu"></div>
      </div>`;
    // The panel is a view now, not a modal. It lives inside Discover so the
    // nav rail and the rest of the app stay put while searching.
    const host = $('#discoverHost');
    if (host) {
      panel.classList.add('embedded');
      host.appendChild(panel);
    } else {
      document.body.appendChild(panel);
    }
    // The transport bar is global: a preview keeps playing while you walk
    // over to My Cards to look at the cover.
    const player = $('#libPlayer');
    const dock = $('#playerDock');
    if (player && dock) dock.appendChild(player);
    // The chapters/speed/sleep menus are position:fixed and must not inherit
    // display:none from a hidden Discover view.
    const libMenu = $('#libMenu');
    if (libMenu) document.body.appendChild(libMenu);

    $('#libClose').addEventListener('click', () => close());
    $('#libEmbedClose').addEventListener('click', closeLibraryEmbed);
    $('#libEmbedExternal').addEventListener('click', () => {
      if (embedUrl) window.open(embedUrl, '_blank', 'noopener');
    });
    $('#libEmbedBack').addEventListener('click', () => {
      if (!embedHome) return;
      const frame = $('#libEmbedFrame');
      // Already home: Back means leave the library.
      if (frame.src === embedHome) { closeLibraryEmbed(); return; }
      frame.src = embedHome;
      embedUrl = embedHome;
    });
    $('#libGo').addEventListener('click', () => runSearch());
    $('#libQuery').addEventListener('keydown', (e) => {
      if (e.key === 'Enter') { e.preventDefault(); runSearch(); }
      e.stopPropagation();
    });
    $('#libField').addEventListener('change', () => {
      S.field = $('#libField').value === 'author' ? 'author' : 'auto';
      paintSearchControls();
      // Changing how to search an existing query should apply it right away.
      const input = $('#libQuery');
      if (input && input.value.trim() && !/^https?:\/\//i.test(input.value.trim())) {
        runSearch();
      }
    });
    $('#libImport').addEventListener('click', importLocal);
    $('#libLinksBtn').addEventListener('click', openLinksDialog);
    $('#libSettings').addEventListener('click', openSettings);
    $('#libBasket').addEventListener('click', onBasketClick);
    $('#libBasket').addEventListener('input', (e) => {
      const field = e.target.closest('[data-basket-name]');
      if (!field) return;
      S.collectName = field.value;
      prefsSet(COLLECT_NAME_KEY, field.value);
    });
    $('#libBasket').addEventListener('keydown', (e) => {
      if (!e.target.closest('[data-basket-name]')) return;
      e.stopPropagation();
      if (e.key === 'Enter') { e.preventDefault(); buildFromBasket(); }
    });
    $('#libCollect').addEventListener('click', () => toggleCollect());
    $('#libFilters').addEventListener('click', (e) => {
      const chip = e.target.closest('[data-filter]');
      if (!chip) return;
      const next = chip.dataset.filter;
      if (!Object.prototype.hasOwnProperty.call(FILTER_SOURCES, next)) return;
      const changed = S.filter !== next;
      S.filter = next;
      paintFilters();
      const input = $('#libQuery');
      // A source chip narrows the actual search, not just the rows already
      // fetched. Saved is local, so it never needs another request.
      if (changed && next !== 'saved' && S.query) {
        runSearch((input && input.value.trim()) || S.query);
      } else {
        renderResults();
      }
    });
    // Drag a URL from a browser tab (or the Libby web app) onto Discover,
    // or paste it into the box. Libby / OverDrive, YouTube, Spotify and
    // AudioBookBay / MAM links are resolved by the service as exact lookups
    // instead of being searched as text — dropping one runs the lookup right
    // away; a pasted link runs when Search/Enter is pressed.
    const searchbar = panel.querySelector('.lib-searchbar');
    const urlFromDrop = (dt) => {
      if (!dt) return '';
      const uri = String(dt.getData('text/uri-list') || '')
        .split(/\r?\n/).map((x) => x.trim())
        .find((x) => x && !x.startsWith('#'));
      if (uri) return uri;
      const text = String(dt.getData('text/plain') || '').trim();
      if (text) return text;
      const html = String(dt.getData('text/html') || '');
      const m = html.match(/href=["']([^"']+)["']/i)
        || html.match(/https?:\/\/[^\s"'<>]+/i);
      return m ? (m[1] || m[0]) : '';
    };
    if (searchbar) {
      const clearDrop = () => searchbar.classList.remove('lib-drop');
      panel.addEventListener('dragover', (e) => {
        const dt = e.dataTransfer;
        if (!dt) return;
        const types = Array.from(dt.types || []);
        if (types.includes('text/uri-list') || types.includes('text/plain')
            || types.includes('text/html')) {
          e.preventDefault();
          try { dt.dropEffect = 'copy'; } catch (err) { /* ignore */ }
          searchbar.classList.add('lib-drop');
        }
      });
      panel.addEventListener('dragleave', (e) => {
        if (!panel.contains(e.relatedTarget)) clearDrop();
      });
      panel.addEventListener('drop', (e) => {
        const dt = e.dataTransfer;
        if (!dt) return;
        e.preventDefault();
        clearDrop();
        const text = urlFromDrop(dt).trim();
        if (!text) return;
        const input = $('#libQuery');
        if (input) input.value = text;
        runSearch(text);
      });
    }
    // Links can be pasted straight into the main search bar; pressing
    // Search/Enter resolves them through the same link reader as the
    // "Paste links" dialog.

    bindPlayer();
    const queueArrow = $('#libQueueArrow');
    if (queueArrow) queueArrow.addEventListener('click', () => toggleQueue());
  }

  function open() {
    build();
    const panel = $('#libPanel');
    panel.classList.remove('hidden');
    S.open = true;
    S.basket = loadBasket();
    S.collect = !!prefsGet(COLLECT_KEY, false);
    S.collectName = String(prefsGet(COLLECT_NAME_KEY, '') || '');
    paintBasket();
    paintFilters();
    paintSearchControls();
    YM.App.exitCrop && YM.App.exitCrop();
    refreshConfig().then(() => {
      renderResults();
      renderHint();
      loadLibbyLoans();
    });
    refreshJobs();
    refreshLibbyDownloads();
    refreshSaved();
    startPolling();
    // Downloads has its own screen now, so Discover starts with the queue
    // folded; the edge arrow still opens it for a quick glance.
    if (!S.queueFolded) toggleQueue(true);
    setTimeout(() => {
      const input = $('#libQuery');
      if (input && !input.value) input.focus();
    }, 40);
  }

  // Leaving Discover must not stop a preview: the transport bar is global.
  function suspend() {
    if (!S.open) return;
    S.open = false;
    stopPolling();
  }

  function close() {
    if (!S.open) return;
    const panel = $('#libPanel');
    if (panel) panel.classList.add('hidden');
    S.open = false;
    stopPolling();
    // Finish any take first: closing the panel hides the only stop button.
    if (R.recorder) stopRecording();
    // Pause rather than keep playing behind the editor, where there is no
    // visible control to stop it.
    if (P.audio && !P.audio.paused) P.audio.pause();
    // The embedded library player keeps its own audio; tearing the frame
    // down is the only way to stop it when the panel closes.
    closeLibraryEmbed();
  }

  /* ------------------------------------------------------------------ */
  /* in-app library browser (Libby / hoopla)                            */
  /* ------------------------------------------------------------------ */

  let embedUrl = '';
  let embedHome = '';

  // A framed library is a different origin, so its `history` is unreadable and
  // untouchable. "Back" therefore steps out to the provider's own landing
  // screen (and closes the embed when we are already there) rather than
  // silently doing nothing.
  function providerHome(url) {
    try {
      const parsed = new URL(url);
      if (/(^|\.)libbyapp\.com$/i.test(parsed.hostname)) {
        const slug = S.config && S.config.library && S.config.library.slug;
        return slug ? 'https://libbyapp.com/library/' + encodeURIComponent(slug) : 'https://libbyapp.com/';
      }
      if (/(^|\.)hoopladigital\.com$/i.test(parsed.hostname)) return 'https://www.hoopladigital.com/';
      return parsed.origin + '/';
    } catch (err) {
      return url;
    }
  }

  function openLibraryEmbed(url, label) {
    const box = $('#libEmbed');
    const frame = $('#libEmbedFrame');
    if (!box || !frame) return;
    // OverDrive media pages send `frame-ancestors 'self'`; Libby's web app
    // and hoopla's site do not, so route those through the framed app.
    let target = url;
    if (/\.overdrive\.com/i.test(target)) target = 'https://libbyapp.com/';
    embedUrl = target;
    embedHome = providerHome(target);
    const title = $('#libEmbedTitle');
    if (title) title.textContent = label || 'Library';
    frame.src = target;
    box.classList.remove('hidden');
    // Keep the keyboard here: keys pressed inside the frame never reach this
    // document, so Esc only works while the app itself has focus.
    const close = $('#libEmbedClose');
    if (close) close.focus({ preventScroll: true });
  }

  function closeLibraryEmbed() {
    const box = $('#libEmbed');
    const frame = $('#libEmbedFrame');
    if (!box || !frame) return;
    box.classList.add('hidden');
    frame.src = 'about:blank';
    embedUrl = '';
    embedHome = '';
  }

  function isEmbedOpen() {
    const box = $('#libEmbed');
    return !!box && !box.classList.contains('hidden');
  }

  // hoopla cannot be used inside the frame: its consent cookie and its session
  // cookies are SameSite=Lax/Strict, and a browser never sends those from a
  // third-party iframe — the banner can't be dismissed and a valid login
  // bounces straight back to signed-out. So the service opens hoopla as a
  // chromeless Chrome app window: top-level, so everything works, and still
  // no tabs or address bar.
  async function openHooplaWindow(url) {
    try {
      await api('/api/library/window', { method: 'POST', body: JSON.stringify({ url }) });
    } catch (err) {
      // Service missing or Chrome not found — a plain window is still usable.
      if (!window.open(url, 'yoto-hoopla', 'popup=yes,width=640,height=680')) {
        YM.toast('Allow pop-ups for this page to open hoopla', 'err', 3200);
      }
    }
  }

  async function openSpotifyWindow(url) {
    try {
      await api('/api/library/window', { method: 'POST', body: JSON.stringify({ url }) });
    } catch (err) {
      if (!window.open(url, 'yoto-spotify', 'popup=yes,width=720,height=760')) {
        YM.toast('Allow pop-ups for this page to open Spotify', 'err', 3200);
      }
    }
  }

  function toggle() { S.open ? close() : open(); }

  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && S.open) {
      if (isEmbedOpen()) { e.stopPropagation(); closeLibraryEmbed(); return; }
      const modal = $('#modalRoot .modal-backdrop');
      if (!modal) { e.stopPropagation(); close(); }
    }
  }, true);

  /* ------------------------------------------------------------------ */
  /* search                                                             */
  /* ------------------------------------------------------------------ */

  function paintFilters() {
    YM.$$('#libFilters .chip[data-filter]').forEach((chip) => {
      chip.classList.toggle('on', chip.dataset.filter === S.filter);
    });
  }

  function paintSearchControls() {
    const select = $('#libField');
    if (select) select.value = S.field === 'author' ? 'author' : 'auto';
    const input = $('#libQuery');
    if (!input) return;
    input.placeholder = S.field === 'author'
      ? 'Author name — e.g. Harry Allard'
      : 'Title, author, or paste/drag a YouTube, Spotify, AudioBookBay, MAM, Libby or OverDrive link';
  }

  function filterSources(filter) {
    return FILTER_SOURCES[filter] || SEARCH_SOURCES;
  }

  const LINK_PATTERNS = {
    youtube: /^https?:\/\/(?:[\w-]+\.)?(?:youtube\.com|youtu\.be|youtube-nocookie\.com)\//i,
    spotify: /^(?:https?:\/\/(?:open|play|embed)\.spotify\.com\/|https?:\/\/(?:spotify\.link|spoti\.fi)\/|spotify:(?:audiobook|show|episode|album|track):)/i,
    abb: /^https?:\/\/[^/\s]*audiobookbay\.[^/\s]+\/abss\//i,
    mam: /^https?:\/\/[^/\s]*myanonamouse\.net\//i,
    libby: /^https?:\/\/[^/\s]*(?:libbyapp|overdrive)\.com\//i,
  };

  function classifyLinkText(text) {
    const tokens = String(text || '').split(/\s+/).map((t) => t.trim()
      .replace(/^[<("']+/, '').replace(/[>)"',.;]+$/, '')).filter(Boolean);
    const groups = { youtube: [], spotify: [], torrent: [], libby: [], other: [], hasAny: false };
    for (const token of tokens) {
      if (/^\/abss\//i.test(token)) {
        groups.hasAny = true;
        groups.torrent.push(token);
        continue;
      }
      if (!/^(?:https?:\/\/|spotify:)/i.test(token)) continue;
      groups.hasAny = true;
      if (LINK_PATTERNS.youtube.test(token)) groups.youtube.push(token);
      else if (LINK_PATTERNS.spotify.test(token)) groups.spotify.push(token);
      else if (LINK_PATTERNS.abb.test(token) || LINK_PATTERNS.mam.test(token)) groups.torrent.push(token);
      else if (LINK_PATTERNS.libby.test(token)) groups.libby.push(token);
      else groups.other.push(token);
    }
    return groups;
  }

  function addPickRows(rows, source) {
    let added = 0;
    for (const row of rows || []) {
      if (S.basket.length >= BASKET_MAX) break;
      const id = String(row.sourceId || row.id || '');
      if (!id || basketHas(source, id)) continue;
      S.basket.push({
        source, id,
        title: row.title || '',
        author: row.author || '',
        duration: Number(row.duration) || 0,
      });
      added += 1;
    }
    return added;
  }

  async function resolveLinksText(text) {
    const groups = classifyLinkText(text);
    if (!groups.hasAny) return null;
    const result = {
      query: text, field: S.field, directLink: 'links', tried: [],
      own: [], accounts: [], library: [], videos: [], stremio: [], epic: [],
      youtube: { available: true }, hoopla: null, spotify: null, errors: [],
    };
    const errors = result.errors;
    let addedYt = 0;
    let addedTorrent = 0;
    if (groups.youtube.length) {
      try {
        const data = await api('/api/youtube/links', {
          method: 'POST',
          body: JSON.stringify({ urls: groups.youtube.join('\n') }),
        });
        const videos = data.videos || [];
        result.videos.push(...videos);
        errors.push(...(data.errors || []));
        addedYt = addPickRows(videos, 'youtube');
      } catch (err) {
        result.youtube = { available: true, error: err.message };
        errors.push('YouTube: ' + err.message);
      }
    }
    for (const link of groups.torrent) {
      if (S.basket.length >= BASKET_MAX) {
        errors.push('The basket is full.');
        break;
      }
      try {
        const data = await api('/api/search?q=' + encodeURIComponent(link));
        const row = (data.accounts || [])[0];
        if (!row) {
          errors.push((data.errors && data.errors[0])
            || ('No release found for ' + link));
          continue;
        }
        result.accounts.push(row);
        addedTorrent += addPickRows([row], row.source);
      } catch (err) {
        errors.push(err.message);
      }
    }
    if (groups.spotify.length) {
      try {
        const data = await api('/api/search?q=' + encodeURIComponent(groups.spotify.join(' ')));
        result.spotify = data.spotify || { items: [] };
        errors.push(...(data.errors || []));
      } catch (err) {
        result.spotify = { items: [], error: err.message };
        errors.push('Spotify: ' + err.message);
      }
    }
    if (groups.libby.length) {
      try {
        const data = await api('/api/search?q=' + encodeURIComponent(groups.libby[0]));
        result.library.push(...(data.library || []));
        errors.push(...(data.errors || []));
      } catch (err) {
        errors.push('Libby: ' + err.message);
      }
    }
    if (groups.other.length) {
      errors.push('Not a supported link: ' + groups.other[0]);
    }
    if (addedYt || addedTorrent) {
      S.collect = true;
      prefsSet(COLLECT_KEY, true);
      S.basketOpen = true;
      saveBasket();
    }
    return { result, addedYt, addedTorrent };
  }

  function linkResultToast(outcome) {
    const result = outcome.result;
    const added = (outcome.addedYt || 0) + (outcome.addedTorrent || 0);
    if (added) {
      const bits = [];
      if (outcome.addedYt) bits.push(outcome.addedYt + ' YouTube');
      if (outcome.addedTorrent) bits.push(outcome.addedTorrent + ' torrent');
      YM.toast('Added ' + bits.join(' + ') + ' pick' + (added === 1 ? '' : 's') + ' to the card', 'good', 3200);
      return;
    }
    const spotifyRows = (result.spotify && result.spotify.items) || [];
    if (spotifyRows.length) {
      YM.toast('Resolved ' + spotifyRows.length + ' Spotify item' + (spotifyRows.length === 1 ? '' : 's'), 'good', 2800);
    } else if ((result.videos || []).length) {
      YM.toast('Those YouTube picks are already in the card', '', 2800);
    } else if ((result.library || []).length) {
      YM.toast('Resolved the library link', 'good', 2600);
    } else if (!(result.errors || []).length) {
      YM.toast('Resolved the pasted link', '', 2400);
    }
  }

  async function runSearch(forced) {
    const input = $('#libQuery');
    const q = (forced || (input && input.value) || '').trim();
    if (!q) {
      YM.toast('Type a title or author first', 'err', 2200);
      if (input) input.focus();
      return;
    }
    const select = $('#libField');
    S.field = select && select.value === 'author' ? 'author' : 'auto';
    const groups = classifyLinkText(q);
    const onlyLibbyLink = groups.hasAny && groups.libby.length
      && !groups.youtube.length && !groups.spotify.length
      && !groups.torrent.length && !groups.other.length;
    if (groups.hasAny && !onlyLibbyLink) {
      const seq = ++S.searchSeq;
      S.filter = 'all';
      paintFilters();
      paintSearchControls();
      S.query = q;
      S.hoopla = undefined;
      S.hooplaUnavailable = false;
      S.loading = true;
      S.resolvingLinks = true;
      S.error = '';
      renderResults();
      try {
        const outcome = await resolveLinksText(q);
        if (seq !== S.searchSeq) return;
        S.results = outcome ? outcome.result : null;
        S.error = '';
        if (outcome) linkResultToast(outcome);
      } catch (err) {
        if (seq !== S.searchSeq) return;
        S.results = null;
        S.error = err.message;
      } finally {
        if (seq === S.searchSeq) {
          S.loading = false;
          S.resolvingLinks = false;
          renderResults();
          renderHint();
          hydrateSpotifyCaptures();
        }
      }
      return;
    }
    const isLink = /^https?:\/\//i.test(q) || /^\/abss\//i.test(q);
    // Pasted links are exact lookups and must not be hidden by a source chip
    // left over from the previous search.
    if (isLink) S.filter = 'all';
    // Saved is a local view. Starting a new search from it returns to results.
    if (S.filter === 'saved') S.filter = 'all';
    paintFilters();
    paintSearchControls();
    const seq = ++S.searchSeq;
    S.query = q;
    S.hoopla = undefined;
    S.hooplaUnavailable = false;
    S.loading = true;
    S.error = '';
    renderResults();
    try {
      const params = new URLSearchParams({ q, limit: '24' });
      if (!isLink) params.set('sources', filterSources(S.filter).join(','));
      params.set('field', S.field);
      const data = await api('/api/search?' + params.toString());
      if (seq !== S.searchSeq) return;
      S.results = data;
      if (data.errors && data.errors.length) S.error = data.errors.join(' · ');
    } catch (err) {
      if (seq !== S.searchSeq) return;
      S.results = null;
      S.error = err.message;
    } finally {
      if (seq === S.searchSeq) {
        S.loading = false;
        renderResults();
        renderHint();
        hydrateSpotifyCaptures();
        // A pasted torrent post link is handled by the exact-lookup path;
        // Hoopla has nothing to say about a URL (and its search drives a
        // hidden Chrome, so don't start one for it).
        const showHoopla = S.filter === 'all' || S.filter === 'hoopla';
        if (!isLink && showHoopla) loadHoopla(q, S.field, seq);
      }
    }
  }

  // Hoopla's catalogue is rendered, not an API: the service drives a hidden
  // Chrome and hands back the cards. Slow enough to keep off the main search.
  async function loadHoopla(query, field, seq) {
    try {
      const params = new URLSearchParams({ q: query, limit: '24' });
      if (field === 'author') params.set('field', 'author');
      const data = await api('/api/hoopla?' + params.toString());
      if (seq !== S.searchSeq) return;
      S.hoopla = data.results || [];
      S.hooplaUnavailable = data.available === false;
      S.hooplaCaptureAvailable = data.captureAvailable !== false;
    } catch (err) {
      if (seq !== S.searchSeq) return;
      S.hoopla = null;
      S.hooplaUnavailable = false;
    }
    renderResults();
  }

  function libbyDownloadFor(id) {
    return (S.libbyDownloads || []).find((d) => String(d.id) === String(id)) || null;
  }

  function libbyDownloadLabel(st) {
    const pct = Math.round((Number(st && st.progress) || 0) * 100);
    if (st && st.stage && pct > 0 && pct < 100) return `${st.stage} \u00b7 ${pct}%`;
    return `${(st && st.stage) || 'Downloading'}\u2026`;
  }

  function libbyDueInfo(iso) {
    if (!iso) return null;
    const t = Date.parse(iso);
    if (!t) return null;
    const diff = t - Date.now();
    const days = Math.ceil(diff / 86400000);
    const date = new Date(t).toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
    let text = `Due ${date}`;
    if (diff < 0 && days < 0) text = `Overdue \u00b7 ${date}`;
    else if (diff < 0) text = `Due today`;
    else if (days === 1) text = `Due tomorrow`;
    else if (days <= 0) text = `Due today`;
    return {
      text,
      days,
      title: 'Loan ends ' + new Date(t).toLocaleString(),
      urgent: days <= 2 || diff < 0,
    };
  }

  function updateBorrowedBadge() {
    const el = $('#railBorrowedCount');
    if (!el) return;
    const n = Array.isArray(S.libbyLoans) ? S.libbyLoans.length : 0;
    el.textContent = n ? String(n) : '';
  }

  async function loadLibbyLoans() {
    const cfg = S.config && S.config.library;
    const sources = cfg && Array.isArray(cfg.sources) ? cfg.sources : [];
    const hasCard = sources.length
      ? sources.some((s) => s.hasCard && s.hasPin)
      : !!(cfg && cfg.hasCard && cfg.slug);
    if (!cfg || !hasCard) {
      S.libbyLoans = null;
      S.libbyHolds = null;
      S.libbyFailed = false;
      updateBorrowedBadge();
      if (document.body.dataset.view === 'borrowed') renderBorrowedView();
      if (!S.results && S.open) renderResults();
      return;
    }
    try {
      const data = await api('/api/libby/loans');
      S.libbyLoans = data.loans || [];
      S.libbyHolds = data.holds || [];
      S.libbyFailed = false;
    } catch (err) {
      // Keep the last list visible when a refresh fails; only a first load
      // with nothing cached shows the empty error state.
      S.libbyFailed = true;
      if (!S.libbyLoans) S.libbyHolds = null;
    }
    updateBorrowedBadge();
    if (document.body.dataset.view === 'borrowed') renderBorrowedView();
    if (!S.results && S.open) renderResults();
  }

  function libbyDownloadButton(r, dl) {
    const id = esc(r.sourceId);
    const slugAttr = r.librarySlug ? ` data-slug="${esc(r.librarySlug)}"` : '';
    if (dl && dl.status === 'running') {
      return `<button class="btn primary small" disabled
        title="Working in the background — you can keep browsing">
        <span class="spin"></span>${esc(libbyDownloadLabel(dl))}</button>`;
    }
    if (dl && dl.status === 'done' && dl.jobId) {
      return `<button class="btn primary small" data-act="libby-open-card"
        data-job="${esc(dl.jobId)}"
        title="Card created — open it in My Cards">Open card</button>`;
    }
    if (dl && dl.status === 'done' && dl.path) {
      const failed = !!dl.cardError;
      const title = failed
        ? 'Card creation failed: ' + dl.cardError + ' — try again using the saved MP3'
        : 'Make a card from the MP3 already saved on this PC';
      return `<button class="btn primary small" data-act="libby-download" data-id="${id}"${slugAttr}
        title="${esc(title)}">${failed ? 'Retry card' : 'Make card'}</button>`;
    }
    if (dl && dl.status === 'error') {
      return `<button class="btn primary small" data-act="libby-download" data-id="${id}"${slugAttr}
        title="Try downloading it again and making the card">Retry download</button>`;
    }
    return `<button class="btn primary small" data-act="libby-download" data-id="${id}"${slugAttr}
      title="Download the MP3 to your folder and make a card in My Cards">Download &amp; Make Card</button>`;
  }

  function libbyLoansSection() {
    const rows = S.libbyLoans || [];
    const holds = S.libbyHolds || [];
    if (!rows.length && !holds.length) return '';
    let html = '';
    if (rows.length) {
      html += `<div class="lib-section-head lib-section-lib">
          <span>On your Libby shelf</span><span class="muted">${rows.length}</span>
        </div>` + rows.map((r) => resultCard(r, 'library')).join('') +
        `<p class="lib-note dim"><b>Download &amp; Make Card</b> saves the MP3 and
          puts the card in My Cards; <b>Return</b> gives the title back to Libby.
          See every active loan in <b>Borrowed</b> on the left.</p>`;
    }
    if (holds.length) {
      html += `<div class="lib-section-head lib-section-lib">
          <span>On hold at Libby</span><span class="muted">${holds.length}</span>
        </div>` + holds.map((r) => resultCard(r, 'library')).join('') +
        `<p class="lib-note dim">Holds are checked automatically when the app opens
          and every few hours. A ready audiobook is borrowed, downloaded and turned
          into a card in My Cards.</p>`;
    }
    return html;
  }

  function borrowedTaskRecords(loanIds) {
    return (S.libbyDownloads || []).filter((d) => {
      if (!d || !d.id) return false;
      if (d.status === 'running') return true;
      if ((d.status === 'error' || d.cardError) && loanIds.has(String(d.id))) return true;
      return false;
    });
  }

  function renderBorrowedView() {
    const box = $('#viewBorrowed');
    if (!box) return;
    const cfg = (S.config && S.config.library) || {};
    const ready = Array.isArray(cfg.sources)
      ? cfg.sources.some((s) => s.hasCard && s.hasPin)
      : !!(cfg.hasCard && cfg.slug);
    const rows = S.libbyLoans || [];
    const holds = S.libbyHolds || [];
    const loanIds = new Set(rows.map((r) => String(r.sourceId))
      .concat(holds.map((r) => String(r.sourceId))));
    const tasks = borrowedTaskRecords(loanIds).sort(
      (a, b) => Number(b.startedAt || 0) - Number(a.startedAt || 0));
    const sorted = rows.slice().sort((a, b) => {
      const ta = Date.parse(a.loanExpires) || Number.MAX_SAFE_INTEGER;
      const tb = Date.parse(b.loanExpires) || Number.MAX_SAFE_INTEGER;
      return ta - tb;
    });

    const head = `<div class="page-head">
      <div>
        <div class="eyebrow"><span class="pip"></span>Your library card</div>
        <h1>Borrowed${rows.length ? `<span class="count">${rows.length} on loan</span>` : ''}</h1>
        <p class="lede">Libby titles on your library card that are not back yet.
          Borrow a title in Discover, then press <b>Download &amp; Make Card</b> to
          save its MP3 and turn it into a card. Return anything you are finished
          with so it goes back to the library.</p>
      </div>
      <div class="head-actions">
        <button class="btn" data-borrowed="refresh"${S.borrowedRefreshing ? ' disabled' : ''}>${S.borrowedRefreshing ? 'Refreshing\u2026' : 'Refresh'}</button>
        <button class="btn primary" data-borrowed="discover">Find audio</button>
      </div>
    </div>`;

    let body;
    if (!S.borrowedLoaded && !S.config) {
      body = `<div class="panel"><div class="panel-body">
        <div class="lib-empty"><div class="spinner"></div><p>Checking your library card\u2026</p></div>
      </div></div>`;
    } else if (!ready) {
      body = `<div class="empty">
        <div class="ic"><svg viewBox="0 0 24 24"><path d="M6.5 4.5h11A1.5 1.5 0 0 1 19 6v14l-7-4.2L5 20V6a1.5 1.5 0 0 1 1.5-1.5Z" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"/></svg></div>
        <h3>Add your Libby card</h3>
        <p>Save your library, card number and PIN in Settings and every book you
           borrow will show up here until you return it.</p>
        <button class="btn primary" data-borrowed="settings" data-section="library">Open Settings</button>
      </div>`;
    } else {
      const parts = [];
      if (S.libbyFailed) {
        parts.push(`<div class="lib-error">${rows.length
          ? 'Could not refresh Libby just now \u2014 showing the last list of loans.'
          : 'Could not reach Libby just now. Check your connection, then press Refresh.'}</div>`);
      }
      if (S.borrowedLoading && !rows.length && !S.libbyFailed) {
        parts.push(`<div class="panel"><div class="panel-body">
          <div class="lib-empty"><div class="spinner"></div><p>Checking what is borrowed on your library card\u2026</p></div>
        </div></div>`);
      }
      if (tasks.length) {
        parts.push(`<div class="panel borrowed-tasks">
          <div class="panel-head"><h2>Downloading &amp; making cards</h2>
            <span class="muted">${tasks.length} task${tasks.length === 1 ? '' : 's'}</span></div>
          <div class="panel-body flush">${tasks.map(libbyDownloadCard).join('')}</div>
        </div>`);
      }
      if (rows.length) {
        parts.push(`<div class="panel">
          <div class="panel-head"><h2>On loan \u00b7 not yet returned</h2>
            <span class="muted">${rows.length} title${rows.length === 1 ? '' : 's'} \u00b7 soonest due first</span></div>
          <div class="panel-body flush loans-list">${sorted.map((r) => resultCard(r, 'library')).join('')}</div>
        </div>`);
      } else if (!S.borrowedLoading && !holds.length) {
        parts.push(`<div class="empty">
          <div class="ic"><svg viewBox="0 0 24 24"><path d="M6.5 4.5h11A1.5 1.5 0 0 1 19 6v14l-7-4.2L5 20V6a1.5 1.5 0 0 1 1.5-1.5Z" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"/></svg></div>
          <h3>No books borrowed right now</h3>
          <p>Everything you borrow from Libby stays on this page until you return
             it, with its due date and buttons to download, make a card, or send it back.</p>
          <button class="btn primary" data-borrowed="discover">Find audio to borrow</button>
        </div>`);
      } else if (!rows.length && !S.borrowedLoading) {
        parts.push(`<div class="panel"><div class="panel-body">
          <div class="lib-empty small"><p>No books are currently on loan.</p></div>
        </div></div>`);
      }
      if (holds.length) {
        parts.push(`<div class="panel">
          <div class="panel-head"><h2>On hold \u00b7 waiting</h2>
            <span class="muted">${holds.length} title${holds.length === 1 ? '' : 's'}</span></div>
          <div class="panel-body flush loans-list">${holds.map((r) => resultCard(r, 'library')).join('')}</div>
          <p class="loan-footnote">A ready hold is borrowed, downloaded and turned into
            a card in My Cards automatically. These are not borrowed yet.</p>
        </div>`);
      }
      body = parts.join('');
    }
    box.innerHTML = `<div class="page">${head}${body}</div>`;
  }

  function showBorrowed() {
    S.borrowedOpen = true;
    S.borrowedLoading = !S.libbyLoans;
    if (!S.libbyLoans) S.borrowedRefreshing = false;
    renderBorrowedView();
    YM.App && YM.App.exitCrop && YM.App.exitCrop();
    refreshLibbyDownloads();
    refreshConfig().then(() => {
      S.borrowedLoaded = true;
      return loadLibbyLoans();
    }).finally(() => {
      S.borrowedLoading = false;
      S.borrowedRefreshing = false;
      if (document.body.dataset.view === 'borrowed') renderBorrowedView();
    });
    if (S.borrowedPoll) clearInterval(S.borrowedPoll);
    S.borrowedPoll = setInterval(() => {
      if (document.body.dataset.view !== 'borrowed') {
        clearInterval(S.borrowedPoll);
        S.borrowedPoll = null;
        return;
      }
      refreshLibbyDownloads();
    }, 1500);
  }

  function onBorrowedClick(btn) {
    const act = btn.dataset.borrowed;
    if (act === 'discover') { YM.Shell && YM.Shell.go('discover'); return; }
    if (act === 'settings') { openSettings(btn.dataset.section || 'library'); return; }
    if (act === 'refresh') {
      S.borrowedRefreshing = true;
      renderBorrowedView();
      refreshLibbyDownloads();
      refreshConfig().then(() => {
        S.borrowedLoaded = true;
        return loadLibbyLoans();
      }).finally(() => {
        S.borrowedRefreshing = false;
        if (document.body.dataset.view === 'borrowed') renderBorrowedView();
      });
    }
  }

  async function borrowLibby(btn) {
    const id = btn.dataset.id;
    const format = btn.dataset.format || 'audiobook';
    const old = btn.textContent;
    btn.disabled = true;
    btn.textContent = 'Borrowing\u2026';
    try {
      const data = await api('/api/libby/borrow', {
        method: 'POST',
        body: JSON.stringify({ id, format, slug: btn.dataset.slug || '' }),
      });
      YM.toast('Borrowed from Libby \u2014 now press Download & Make Card', 'good', 3600);
      // Swap the row to its borrowed state at once instead of re-running a
      // slow multi-source search before the second button appears.
      const loan = data && data.loan;
      if (loan && S.results && Array.isArray(S.results.library)) {
        for (const row of S.results.library) {
          if (String(row.sourceId) !== String(id)) continue;
          if (loan.librarySlug && row.librarySlug && row.librarySlug !== loan.librarySlug) continue;
          Object.assign(row, loan, { held: false });
        }
      }
      if (S.open && S.results) renderResults();
      await loadLibbyLoans();
    } catch (err) {
      YM.toast(err.message, 'err', 5200);
      btn.disabled = false;
      btn.textContent = old;
    }
  }

  async function placeHoldLibby(btn) {
    const id = btn.dataset.id;
    const old = btn.textContent;
    btn.disabled = true;
    btn.textContent = 'Placing hold\u2026';
    try {
      await api('/api/libby/hold', {
        method: 'POST',
        body: JSON.stringify({ id, slug: btn.dataset.slug || '' }),
      });
      YM.toast('Hold placed \u2014 ready holds become cards automatically', 'good', 4200);
      if (S.open && S.query) await runSearch(S.query);
      await loadLibbyLoans();
      if (S.open && S.results) renderResults();
    } catch (err) {
      YM.toast(err.message, 'err', 5200);
      btn.disabled = false;
      btn.textContent = old;
    }
  }

  async function cancelHoldLibby(btn) {
    const id = btn.dataset.id;
    const title = btn.dataset.title || 'this title';
    const ok = await confirmDialog({
      title: 'Cancel this hold?',
      body: `<p>Cancel the hold on <b>${esc(title)}</b>?</p>
             <p class="dim">You will lose your place in the queue.</p>`,
      confirm: 'Cancel hold',
    });
    if (!ok) return;
    const old = btn.textContent;
    btn.disabled = true;
    btn.textContent = 'Cancelling\u2026';
    try {
      await api('/api/libby/hold/cancel', {
        method: 'POST',
        body: JSON.stringify({ id }),
      });
      YM.toast('Hold cancelled', 'good', 2800);
      if (S.open && S.query) await runSearch(S.query);
      await loadLibbyLoans();
      if (S.open && S.results) renderResults();
    } catch (err) {
      YM.toast(err.message, 'err', 5200);
      btn.disabled = false;
      btn.textContent = old;
    }
  }

  async function returnLibby(btn) {
    const id = btn.dataset.id;
    const title = btn.dataset.title || 'this title';
    const ok = await confirmDialog({
      title: 'Return to Libby?',
      body: `<p>Return <b>${esc(title)}</b> to your library?</p>
             <p class="dim">You can borrow it again whenever you need it.</p>`,
      confirm: 'Return',
    });
    if (!ok) return;
    const old = btn.textContent;
    btn.disabled = true;
    btn.textContent = 'Returning\u2026';
    try {
      await api('/api/libby/return', {
        method: 'POST',
        body: JSON.stringify({ id }),
      });
      YM.toast('Returned to Libby', 'good', 2800);
      if (S.open && S.query) await runSearch(S.query);
      await loadLibbyLoans();
      if (S.open && S.results) renderResults();
    } catch (err) {
      YM.toast(err.message, 'err', 5200);
      btn.disabled = false;
      btn.textContent = old;
    }
  }

  function upsertLibbyDownload(st) {
    if (!st || !st.id || st.status === 'none') return;
    const list = S.libbyDownloads || [];
    const idx = list.findIndex((d) => String(d.id) === String(st.id));
    if (idx >= 0) list[idx] = Object.assign({}, list[idx], st);
    else list.unshift(st);
    S.libbyDownloads = list;
  }

  function updateLibbyButtons(id, st) {
    if (!st || st.status !== 'running') return;
    document.querySelectorAll('[data-act="libby-download"]').forEach((el) => {
      if (String(el.dataset.id) !== String(id)) return;
      el.disabled = true;
      el.innerHTML = '<span class="spin"></span>' + esc(libbyDownloadLabel(st));
    });
  }

  function rerenderLibbyUi() {
    renderLibbyDownloads();
    if (document.body.dataset.view === 'borrowed') {
      renderBorrowedView();
    } else if (S.open && S.results && !S.loading && S.filter !== 'saved') {
      const box = $('#libResults');
      const top = box ? box.scrollTop : 0;
      renderResults();
      if (box) box.scrollTop = top;
    }
  }

  async function downloadLibby(btn) {
    const id = btn.dataset.id;
    if (!id) return;
    btn.disabled = true;
    btn.innerHTML = '<span class="spin"></span>Starting\u2026';
    // Unfold the Discover queue so the download and card steps are visible.
    if (S.open) toggleQueue(false);
    try {
      let st = await api('/api/libby/download', {
        method: 'POST',
        body: JSON.stringify({ id, makeCard: true }),
      });
      upsertLibbyDownload(st);
      renderLibbyDownloads();
      if (document.body.dataset.view === 'borrowed') renderBorrowedView();
      else updateLibbyButtons(id, st);
      while (st.status === 'running') {
        await new Promise((resolve) => setTimeout(resolve, 900));
        st = await api('/api/libby/download?id=' + encodeURIComponent(id));
        upsertLibbyDownload(st);
        renderLibbyDownloads();
        if (document.body.dataset.view === 'borrowed') renderBorrowedView();
        else updateLibbyButtons(id, st);
      }
      if (st.status === 'done' && st.jobId) {
        YM.toast('Card created: ' + (st.title || 'Libby audiobook') + ' \u2014 it is in My Cards', 'good', 6000);
        await refreshJobs();
        if (YM.Shell && YM.Shell.loadJobs) YM.Shell.loadJobs();
      } else if (st.status === 'done') {
        if (st.cardError) YM.toast('MP3 saved, but the card failed: ' + st.cardError, 'err', 7000);
        else YM.toast('MP3 saved to ' + (st.path || 'your MP3 folder'), 'good', 6000);
      } else if (st.status === 'error') {
        throw new Error(st.error || 'Download failed');
      }
      rerenderLibbyUi();
    } catch (err) {
      YM.toast(err.message, 'err', 5500);
    } finally {
      await refreshLibbyDownloads();
      rerenderLibbyUi();
    }
  }

  /* Hoopla capture: a borrowed title plays mute in a background browser and
     its decoded audio is recorded in real time; it then becomes a normal job
     with Hoopla's chapter titles. */
  function captureActive(st) {
    return !!st && ['starting', 'running', 'stopping', 'finalizing'].includes(st.status);
  }

  function captureQueued(st) {
    return !!st && st.status === 'queued';
  }

  function captureTracked(st) {
    return captureActive(st) || captureQueued(st);
  }

  function captureTime(seconds) {
    const s = Math.max(0, Math.floor(Number(seconds) || 0));
    const h = Math.floor(s / 3600);
    const m = Math.floor((s % 3600) / 60);
    const sec = s % 60;
    return h
      ? `${h}:${String(m).padStart(2, '0')}:${String(sec).padStart(2, '0')}`
      : `${m}:${String(sec).padStart(2, '0')}`;
  }

  function captureLabel(st) {
    if (!st || st.status === 'none') return 'Capture';
    if (st.status === 'queued') {
      const pos = Math.max(0, Number(st.queuePosition) || 0);
      return pos ? `Queued #${pos}` : 'Queued';
    }
    if (st.status === 'starting') {
      const stage = String(st.stage || '').trim();
      if (stage && stage !== 'Starting capture') return stage + '…';
      return 'Starting capture…';
    }
    if (st.status === 'running') {
      const pct = Math.round((Number(st.progress) || 0) * 100);
      if (pct > 0 && pct < 100) return `Stop · ${pct}%`;
      return `Stop · ${captureTime(st.elapsed)}`;
    }
    if (st.status === 'stopping') return 'Stopping…';
    if (st.status === 'finalizing') return 'Building card…';
    if (st.status === 'done') return 'Capture again';
    if (st.status === 'error') return 'Retry capture';
    return 'Capture';
  }

  function hooplaCaptureButton(r, primary) {
    const id = String(r.sourceId || '');
    if (S.hooplaCaptureAvailable === false) {
      return `<button class="btn small" disabled
                title="Hoopla capture needs Microsoft Edge or Google Chrome on this PC">Capture unavailable</button>`;
    }
    const st = S.hooplaCaptures[id];
    const active = captureActive(st);
    const label = captureLabel(st);
    const busy = !!st && (st.status === 'stopping' || st.status === 'finalizing');
    let title;
    if (active) {
      title = st.duration
        ? `Capturing ${captureTime(st.elapsed)} / ${captureTime(st.duration)} — click to stop and save`
        : 'Click to stop and save the capture';
    } else if (st && st.status === 'error') {
      title = st.error || 'Capture failed — try again';
    } else if (st && st.status === 'done') {
      title = 'Capture this title again (borrows it again if needed)';
    } else if (r.catalogOnly) {
      title = "Found in Hoopla's full catalogue — Capture borrows it if your Hoopla library offers it, plays it muted in the background and records it into a card";
    } else {
      title = 'Borrows this title at hoopla if needed, plays it muted in the background and records it in real time into a card';
    }
    const cls = primary && !active ? 'btn primary small' : 'btn small';
    return `<button class="${cls}" data-act="hoopla-capture" data-id="${esc(id)}"
              data-primary="${primary ? '1' : '0'}"
              ${busy ? 'disabled' : ''} title="${esc(title)}">${esc(label)}</button>`;
  }

  function paintCaptureButton(id, btn) {
    const st = S.hooplaCaptures[id];
    const active = captureActive(st);
    let targets = [];
    try {
      targets = Array.from(document.querySelectorAll(
        '[data-act="hoopla-capture"][data-id="' + String(id).replace(/"/g, '') + '"]'));
    } catch (err) { targets = []; }
    if (!targets.length && btn && document.body.contains(btn)) targets = [btn];
    for (const el of targets) {
      el.textContent = captureLabel(st);
      const busy = !!st && (st.status === 'stopping' || st.status === 'finalizing');
      el.classList.toggle('primary', !active && !busy && el.dataset.primary === '1');
      el.disabled = busy;
      if (active) {
        el.title = st.duration
          ? `Capturing ${captureTime(st.elapsed)} / ${captureTime(st.duration)} — click to stop and save`
          : 'Click to stop and save the capture';
      } else if (st && st.status === 'error') {
        el.title = st.error || 'Capture failed — try again';
      } else if (st && st.status === 'done') {
        el.title = 'Capture this title again (borrows it again if needed)';
      } else {
        el.title = 'Borrows this title at hoopla if needed, plays it muted in the background and records it in real time into a card';
      }
    }
  }

  async function captureHoopla(btn) {
    const id = String(btn.dataset.id || '');
    if (!id) return;
    const cur = S.hooplaCaptures[id];
    if (captureActive(cur)) {
      if (cur.status === 'stopping' || cur.status === 'finalizing') return;
      btn.disabled = true;
      try {
        const st = await api('/api/hoopla/capture/stop', {
          method: 'POST',
          body: JSON.stringify({ id }),
        });
        S.hooplaCaptures[id] = st;
        paintCaptureButton(id, btn);
        pollCapture(id, btn);
      } catch (err) {
        btn.disabled = false;
        YM.toast(err.message, 'err', 5200);
      }
      return;
    }
    const row = (S.hoopla || []).find((r) => String(r.sourceId) === id) || {};
    btn.disabled = true;
    try {
      const st = await api('/api/hoopla/capture', {
        method: 'POST',
        body: JSON.stringify({
          id,
          title: row.title || '',
          author: row.author || '',
          cover: row.cover || '',
          url: row.deepLink || '',
        }),
      });
      S.hooplaCaptures[id] = st;
      paintCaptureButton(id, btn);
      pollCapture(id, btn);
    } catch (err) {
      btn.disabled = false;
      if (S.hooplaCaptures[id]) S.hooplaCaptures[id].status = 'error';
      YM.toast(err.message, 'err', 6000);
    }
  }

  async function pollCapture(id, btn) {
    if (S.capturePolling[id]) return;
    S.capturePolling[id] = true;
    try {
      for (;;) {
        let st = S.hooplaCaptures[id];
        if (!st || !captureActive(st)) {
          if (st && st.status === 'done') {
            YM.toast('“' + (st.title || 'Hoopla title') + '” captured — added to Downloads', 'good', 6000);
            await refreshJobs();
          } else if (st && st.status === 'error') {
            YM.toast(st.error || 'Hoopla capture failed', 'err', 7000);
          }
          paintCaptureButton(id, btn);
          break;
        }
        paintCaptureButton(id, btn);
        await new Promise((resolve) => setTimeout(resolve, 1000));
        try {
          const next = await api('/api/hoopla/capture?id=' + encodeURIComponent(id));
          if (next && String(next.id) === id) S.hooplaCaptures[id] = next;
        } catch (err) { /* keep polling */ }
        paintCaptureButton(id, btn);
      }
    } finally {
      delete S.capturePolling[id];
      paintCaptureButton(id, btn);
    }
  }

  /* Spotify capture: plays the item in a muted headless copy of the saved
     Spotify sign-in and records its decoded audio in real time into a job,
     the same way Hoopla capture works. */
  function spotifyCaptureButton(r, primary) {
    const id = String(r.sourceId || '');
    const st = S.spotifyCaptures[id];
    const active = captureActive(st);
    const queued = captureQueued(st);
    const label = captureLabel(st);
    const busy = !!st && (st.status === 'stopping' || st.status === 'finalizing');
    let title;
    if (queued) {
      const pos = Math.max(0, Number(st.queuePosition) || 0);
      title = `Queued${pos ? ' #' + pos : ''} to capture after the current item finishes — click to remove from the queue`;
    } else if (active) {
      title = st.duration
        ? `Capturing ${captureTime(st.elapsed)} / ${captureTime(st.duration)} — click to stop and save`
        : 'Click to stop and save the capture';
    } else if (st && st.status === 'error') {
      title = st.error || 'Capture failed — try again';
    } else if (st && st.status === 'done') {
      title = 'Capture this Spotify item again';
    } else {
      title = 'Plays this on Spotify muted in the background and records it in real time into a card (needs Spotify sign-in in Settings)';
    }
    const cls = primary && !active && !queued ? 'btn primary small' : 'btn small';
    return `<button class="${cls}" data-act="spotify-capture" data-id="${esc(id)}"
              data-primary="${primary ? '1' : '0'}"
              ${busy ? 'disabled' : ''} title="${esc(title)}">${esc(label)}</button>`;
  }

  function paintSpotifyCaptureButton(id, btn) {
    const st = S.spotifyCaptures[id];
    const active = captureActive(st);
    const queued = captureQueued(st);
    let targets = [];
    try {
      targets = Array.from(document.querySelectorAll(
        '[data-act="spotify-capture"][data-id="' + String(id).replace(/"/g, '') + '"]'));
    } catch (err) { targets = []; }
    if (!targets.length && btn && document.body.contains(btn)) targets = [btn];
    for (const el of targets) {
      el.textContent = captureLabel(st);
      const busy = !!st && (st.status === 'stopping' || st.status === 'finalizing');
      el.classList.toggle('primary', !active && !queued && !busy && el.dataset.primary === '1');
      el.disabled = busy;
      if (queued) {
        const pos = Math.max(0, Number(st.queuePosition) || 0);
        el.title = `Queued${pos ? ' #' + pos : ''} to capture after the current item finishes — click to remove from the queue`;
      } else if (active) {
        el.title = 'Click to stop and save the capture';
      } else if (st && st.status === 'error') {
        el.title = st.error || 'Capture failed — try again';
      } else if (st && st.status === 'done') {
        el.title = 'Capture this Spotify item again';
      } else {
        el.title = 'Plays this on Spotify muted in the background and records it in real time into a card (needs Spotify sign-in in Settings)';
      }
    }
  }

  async function captureSpotify(btn) {
    const id = String(btn.dataset.id || '');
    if (!id) return;
    const cur = S.spotifyCaptures[id];
    if (captureQueued(cur)) {
      btn.disabled = true;
      try {
        const st = await api('/api/spotify/capture/stop', {
          method: 'POST',
          body: JSON.stringify({ id }),
        });
        S.spotifyCaptures[id] = st;
        paintSpotifyCaptureButton(id, btn);
        YM.toast('Removed from the Spotify capture queue', '', 2600);
      } catch (err) {
        btn.disabled = false;
        YM.toast(err.message, 'err', 5200);
      }
      return;
    }
    if (captureActive(cur)) {
      if (cur.status === 'stopping' || cur.status === 'finalizing') return;
      btn.disabled = true;
      try {
        const st = await api('/api/spotify/capture/stop', {
          method: 'POST',
          body: JSON.stringify({ id }),
        });
        S.spotifyCaptures[id] = st;
        paintSpotifyCaptureButton(id, btn);
        pollSpotifyCapture(id, btn);
      } catch (err) {
        btn.disabled = false;
        YM.toast(err.message, 'err', 5200);
      }
      return;
    }
    const rows = (S.results && S.results.spotify && S.results.spotify.items) || [];
    const row = rows.find((r) => String(r.sourceId) === id) || {};
    btn.disabled = true;
    try {
      const st = await api('/api/spotify/capture', {
        method: 'POST',
        body: JSON.stringify({
          id,
          title: row.title || '',
          author: row.author || '',
          cover: row.cover || '',
          url: row.deepLink || '',
        }),
      });
      S.spotifyCaptures[id] = st;
      if (st && st.status === 'queued') {
        const pos = Math.max(0, Number(st.queuePosition) || 0);
        YM.toast(
          'Added to the Spotify capture queue' + (pos ? ' (#' + pos + ')' : '')
          + ' — it will start automatically when the current capture finishes',
          '', 3600
        );
      }
      paintSpotifyCaptureButton(id, btn);
      pollSpotifyCapture(id, btn);
    } catch (err) {
      btn.disabled = false;
      if (S.spotifyCaptures[id]) S.spotifyCaptures[id].status = 'error';
      YM.toast(err.message, 'err', 6000);
    }
  }

  async function pollSpotifyCapture(id, btn) {
    if (S.spotifyCapturePolling[id]) return;
    S.spotifyCapturePolling[id] = true;
    try {
      for (;;) {
        let st = S.spotifyCaptures[id];
        if (!st || !captureTracked(st)) {
          if (st && st.status === 'done') {
            YM.toast('“' + (st.title || 'Spotify item') + '” captured — added to Downloads', 'good', 6000);
            await refreshJobs();
          } else if (st && st.status === 'error') {
            YM.toast(st.error || 'Spotify capture failed', 'err', 7000);
          }
          paintSpotifyCaptureButton(id, btn);
          break;
        }
        paintSpotifyCaptureButton(id, btn);
        await new Promise((resolve) => setTimeout(resolve, 1000));
        try {
          const next = await api('/api/spotify/capture?id=' + encodeURIComponent(id));
          if (next && String(next.id) === id) S.spotifyCaptures[id] = next;
        } catch (err) { /* keep polling */ }
        paintSpotifyCaptureButton(id, btn);
      }
    } finally {
      delete S.spotifyCapturePolling[id];
      paintSpotifyCaptureButton(id, btn);
    }
  }

  // A reload clears S.spotifyCaptures, so re-read the server's capture/queue
  // state for visible Spotify rows. That keeps an already-running or queued
  // item showing Stop / Queued #N instead of looking untouched.
  async function hydrateSpotifyCaptures() {
    const rows = (S.results && S.results.spotify && S.results.spotify.items) || [];
    for (const row of rows) {
      const id = String(row.sourceId || '');
      if (!id) continue;
      const cur = S.spotifyCaptures[id];
      if (cur && captureTracked(cur)) {
        if (!S.spotifyCapturePolling[id]) pollSpotifyCapture(id);
        continue;
      }
      try {
        const st = await api('/api/spotify/capture?id=' + encodeURIComponent(id));
        if (!st || String(st.id) !== id || !st.status || st.status === 'none') continue;
        S.spotifyCaptures[id] = st;
        paintSpotifyCaptureButton(id);
        if (captureTracked(st)) pollSpotifyCapture(id);
      } catch (err) { /* status refresh is best-effort */ }
    }
  }

  function renderHint() {
    const el = $('#libHint');
    if (!el) return;
    const cfg = S.config;
    if (!cfg) { el.textContent = ''; el.classList.add('hidden'); return; }
    const bits = [];
    const lib = cfg.library || {};
    const sources = Array.isArray(lib.sources) ? lib.sources : [];
    const hooplaReady = !!(cfg.hoopla && cfg.hoopla.configured);
    if (!sources.length && !hooplaReady) bits.push('add a Libby or Hoopla library in Settings');
    if (!cfg.yoto || !cfg.yoto.connected) bits.push('connect Yoto before publishing');
    if (cfg.debrid && !cfg.debrid.configured) bits.push('add a TorBox or Premiumize key to search torrent sources');
    el.textContent = bits.length ? bits[0] : '';
    el.classList.toggle('hidden', !bits.length);
  }

  function resultCard(r, kind, twin) {
    const isLibrary = kind === 'library';
    const isHoopla = kind === 'hoopla';
    const isAccount = kind === 'account';
    const isStremio = kind === 'stremio';
    const isYoutube = kind === 'youtube';
    const isEpic = kind === 'epic';
    const isSpotify = kind === 'spotify';
    const foreign = isLibrary || isHoopla || isSpotify;  // play in the provider, never ours
    const cfgSlug = String((S.config && S.config.library && S.config.library.slug) || '').toLowerCase();
    const rowSlug = String(r.librarySlug || '').toLowerCase();
    const otherLibby = isLibrary && !!rowSlug && !!cfgSlug && rowSlug !== cfgSlug;
    // A Series row is not a file: it opens the episode picker instead.
    const isSeries = isStremio && r.format === 'Series';
    const pickable = !foreign && !isSeries && MIXABLE_SOURCES.includes(r.source);
    const inCard = pickable && basketHas(r.source, r.sourceId);
    const pickBox = pickable
      ? `<label class="lib-pick" data-act="toggle" data-source="${esc(r.source)}" data-id="${esc(r.sourceId)}"
                title="${inCard ? 'Unselect — it will not go on the card' : 'Select for the card'}">
           <input type="checkbox" data-act="toggle" data-source="${esc(r.source)}" data-id="${esc(r.sourceId)}" ${inCard ? 'checked' : ''}
                  aria-label="Select ${esc(r.title)} for the card">
         </label>`
      : '';
    const cover = r.cover
      ? `<img class="lib-cover" src="${esc(r.cover)}" alt="" loading="lazy" referrerpolicy="no-referrer" onerror="this.replaceWith(Object.assign(document.createElement('div'),{className:'lib-cover blank',textContent:''}))">`
      : `<div class="lib-cover blank">${esc((r.title || '?').slice(0, 1))}</div>`;

    const meta = [];
    if (r.author) meta.push(esc(r.author));
    if (r.year) meta.push(esc(r.year));
    if (!foreign) {
      if (!isStremio && r.duration) meta.push(fmtDur(r.duration));
      // A YouTube row is a video, not an edition: the chapter count is only
      // known once the video is read, so it is not guessed here.
      if (!isYoutube && !isStremio && r.chapters) {
        meta.push(r.chapters + ' chapter' + (r.chapters === 1 ? '' : 's'));
      }
      // Torrent rows carry format/size instead: durations are unknown until
      // the file is actually probed.
      if (isAccount) {
        if (r.narrator) meta.push('read by ' + esc(r.narrator));
      }
      // Epic read-to-me rows have pages instead of a duration.
      if (isEpic && r.size) meta.push(esc(r.size));
    } else if (isSpotify) {
      if (r.publisher) meta.push(esc(r.publisher));
      if (r.duration) meta.push(fmtDur(r.duration));
      if (r.narrator) meta.push('read by ' + esc(r.narrator));
    } else {
      if (r.mediaType) {
        meta.push(isHoopla
          ? (HOOPLA_KIND[r.mediaType] || r.mediaType)
          : (r.mediaType === 'audiobook' ? 'Audiobook' : 'eBook'));
      }
      if (r.narrator) meta.push('read by ' + esc(r.narrator));
    }

    const tags = [];
    if (isLibrary) {
      const a = r.availability || {};
      if (r.borrowed) {
        tags.push('<span class="tag good">On loan</span>');
        const due = libbyDueInfo(r.loanExpires);
        if (due) tags.push(`<span class="tag${due.urgent ? ' warn' : ''}" title="${esc(due.title)}">${esc(due.text)}</span>`);
      }
      else if (r.held) {
        if (r.holdReady || a.available) tags.push('<span class="tag good">Hold ready</span>');
        else if (r.holdPosition) tags.push(`<span class="tag warn">On hold \u00b7 #${esc(String(r.holdPosition))}</span>`);
        else tags.push('<span class="tag warn">On hold</span>');
      }
      else if (a.available) tags.push('<span class="tag good">Available now</span>');
      else if (a.waitDays) tags.push(`<span class="tag warn">~${a.waitDays} day wait</span>`);
      else if (a.holds) tags.push(`<span class="tag warn">${a.holds} on hold</span>`);
      else tags.push('<span class="tag">Not available</span>');
      if (r.mediaType === 'audiobook') tags.push('<span class="tag">MP3 download</span>');
      if (r.borrowed && r.mediaType === 'ebook') {
        tags.push('<span class="tag" title="This is an eBook loan — ebooks have no MP3 download. Return it in Libby or here, then borrow or hold the audiobook edition.">eBook loan — no MP3</span>');
      }
      if (otherLibby) {
        tags.push(`<span class="tag" title="This copy is from another Libby library you added in Settings.">${esc(r.libraryName || r.librarySlug)}</span>`);
      }
      tags.push('<span class="tag">Libby</span>');
    } else if (isHoopla) {
      tags.push('<span class="tag src">hoopla</span>');
      if (r.catalogOnly) {
        tags.push('<span class="tag" title="Found in Hoopla\'s full catalogue, but not at your signed-in Hoopla library. Capture can still borrow it if your library offers it.">Full Hoopla catalogue</span>');
      }
      if (/on hold/i.test(r.availability || '')) {
        tags.push(`<span class="tag warn" title="Your Hoopla hold — Capture borrows it if the hold is ready">On hold</span>`);
      }
      if (twin) {
        const a = twin.availability || {};
        tags.push(
          a.available
            ? '<span class="tag good">Also at Libby — plays in this app</span>'
            : `<span class="tag">Also at Libby${a.waitDays ? ` · ~${a.waitDays} day wait` : ''}</span>`
        );
      }
      if (r.language && !/^english$/i.test(r.language)) {
        tags.push(`<span class="tag warn">${esc(r.language)}</span>`);
      }
    } else if (isStremio) {
      tags.push('<span class="tag src">Stremio</span>');
      if (r.format) tags.push(`<span class="tag">${esc(r.format)}</span>`);
      tags.push('<span class="tag">Audio from video</span>');
    } else if (isAccount) {
      tags.push(`<span class="tag src">${esc(SRC_LABEL[r.source] || r.source)}</span>`);
      if (r.format) tags.push(`<span class="tag">${esc(r.format)}</span>`);
      if (r.size) tags.push(`<span class="tag">${esc(r.size)}</span>`);
      tags.push('<span class="tag">Debrid</span>');
    } else if (isEpic) {
      tags.push('<span class="tag src">Epic!</span>');
      if (r.format) tags.push(`<span class="tag">${esc(r.format)}</span>`);
      if (r.size) tags.push(`<span class="tag">${esc(r.size)}</span>`);
    } else if (isYoutube) {
      tags.push('<span class="tag src">YouTube</span>');
      if (inCard) tags.push('<span class="tag good">In the card</span>');
    } else if (isSpotify) {
      tags.push('<span class="tag spotify">Spotify</span>');
      if (r.mediaType) tags.push(`<span class="tag">${esc(r.mediaType)}</span>`);
      tags.push('<span class="tag">Capturable</span>');
    } else {
      tags.push(`<span class="tag src">${esc(SRC_LABEL[r.source] || r.source)}</span>`);
      if (r.license) tags.push(`<span class="tag">${esc(r.license)}</span>`);
      if (inCard) tags.push('<span class="tag good">In the card</span>');
    }

    // One button decides the mode: collecting adds a pick, otherwise the
    // press starts a card of its own. Stremio films and torrent books use the
    // same button, so every source can join the card being built.
    const cardButton = (S.collect && pickable)
      ? `<button class="btn small ${inCard ? 'in-card' : ''}" data-act="toggle"
                 data-source="${esc(r.source)}" data-id="${esc(r.sourceId)}"
                 title="${inCard ? 'Unselect — it will not go on the card' : 'Add to the card being built'}">${inCard ? '✓ Added' : '+ Add to card'}</button>`
      : `<button class="btn primary small" data-act="get" data-source="${esc(r.source)}" data-id="${esc(r.sourceId)}">Make this card</button>`;

    const libbyCfg = (S.config && S.config.library) || {};
    const rowSource = (libbyCfg.sources || []).find((s) => String(s.slug || '').toLowerCase() === rowSlug);
    const libbyHasCard = rowSlug
      ? !!(rowSource && rowSource.hasCard && rowSource.hasPin)
      : !!(libbyCfg.hasCard && libbyCfg.hasPin && libbyCfg.slug);
    const noCredsTitle = 'Add this library\u2019s card number and PIN in Settings';
    const libbySlug = esc(r.librarySlug || '');
    let libbyActions = `<button class="btn small" data-act="libby" data-link="${esc(r.deepLink || r.webLink || '')}">Open in Libby</button>`;
    if (isLibrary && (r.mediaType === 'audiobook' || r.mediaType === 'ebook')) {
      const a = r.availability || {};
      const slugAttr = libbySlug ? ` data-slug="${libbySlug}"` : '';
      if (r.borrowed && libbyHasCard) {
        libbyActions =
          (r.mediaType === 'audiobook'
            ? libbyDownloadButton(r, libbyDownloadFor(r.sourceId))
            : '') +
          (r.returnable !== false
            ? `<button class="btn small" data-act="libby-return" data-id="${esc(r.sourceId)}"${slugAttr}
                       data-title="${esc(r.title)}">Return</button>`
            : '') +
          libbyActions;
      } else if (r.held && libbyHasCard) {
        const ready = !!(r.holdReady || a.available);
        libbyActions =
          (ready
            ? `<button class="btn primary small" data-act="libby-borrow" data-id="${esc(r.sourceId)}"${slugAttr}
                       data-format="${esc(r.mediaType || 'audiobook')}"
                       title="Borrow this ready hold now">Borrow now</button>`
            : '') +
          `<button class="btn small" data-act="libby-cancel-hold" data-id="${esc(r.sourceId)}"${slugAttr}
                   data-title="${esc(r.title)}">Cancel hold</button>` +
          libbyActions;
      } else if (!r.borrowed && !r.held) {
        const canBorrow = !!a.available;
        const canHold = !canBorrow && a.holdable !== false;
        if (canBorrow && r.mediaType === 'audiobook') {
          libbyActions =
            `<button class="btn primary small" data-act="libby-borrow" data-id="${esc(r.sourceId)}"${slugAttr}
                     data-format="audiobook"
                     ${libbyHasCard ? '' : `disabled title="${esc(noCredsTitle)}"`}
                     title="${libbyHasCard ? 'Borrow the audiobook — then Download &amp; Make Card' : esc(noCredsTitle)}">Borrow</button>` +
            libbyActions;
        } else if (canBorrow && r.mediaType === 'ebook') {
          libbyActions =
            `<button class="btn primary small" data-act="libby-borrow" data-id="${esc(r.sourceId)}"${slugAttr}
                     data-format="ebook"
                     ${libbyHasCard ? '' : `disabled title="${esc(noCredsTitle)}"`}
                     title="${libbyHasCard ? 'Borrow the eBook — read in Libby; no MP3 download' : esc(noCredsTitle)}">Borrow eBook</button>` +
            libbyActions;
        } else if (canHold) {
          libbyActions =
            `<button class="btn primary small" data-act="libby-hold" data-id="${esc(r.sourceId)}"${slugAttr}
                     data-title="${esc(r.title)}"
                     ${libbyHasCard ? '' : `disabled title="${esc(noCredsTitle)}"`}>Place hold</button>` +
            libbyActions;
        } else if (r.mediaType === 'audiobook') {
          libbyActions =
            `<button class="btn primary small" disabled
                     title="${libbyHasCard ? 'No copies available right now' : esc(noCredsTitle)}">Not available</button>` +
            libbyActions;
        }
      }
    }
    const actions = isLibrary
      ? libbyActions
      : isHoopla
      ? (twin
        ? `<button class="btn primary small" data-act="libby" data-link="${esc(twin.deepLink || twin.webLink || '')}">Play in this app</button>
           ${hooplaCaptureButton(r, false)}
           <button class="btn small" data-act="hoopla" data-link="${esc(r.deepLink || '')}"
                   title="opens in hoopla's own window">Play in hoopla</button>`
        : `${hooplaCaptureButton(r, true)}
           <button class="btn small" data-act="hoopla" data-link="${esc(r.deepLink || '')}"
                   title="opens in hoopla's own window">Play in hoopla</button>`)
      : isSeries
      ? `<button class="btn primary small" data-act="episodes" data-id="${esc(r.sourceId)}">Choose episodes…</button>`
      : isEpic
      ? cardButton
      : isSpotify
      ? `${spotifyCaptureButton(r, true)}
         <button class="btn small" data-act="spotify" data-link="${esc(r.deepLink || '')}"
                 title="opens in Spotify's own window">Play in Spotify</button>`
      : isAccount
      ? `<button class="iconbtn tiny" data-act="preview" data-source="${esc(r.source)}" data-id="${esc(r.sourceId)}" title="Play the first chapter" aria-label="Preview first chapter">
           <svg viewBox="0 0 24 24" width="13" height="13"><path d="M8 5.5v13l10-6.5-10-6.5Z" fill="currentColor"/></svg>
         </button>
         <button class="btn small" data-act="links" data-source="${esc(r.source)}" data-id="${esc(r.sourceId)}"
                 title="See the debrid streams, file sizes and seeds">Links…</button>
         ${cardButton}`
      : `<button class="iconbtn tiny" data-act="preview" data-source="${esc(r.source)}" data-id="${esc(r.sourceId)}" title="Play the first chapter" aria-label="Preview first chapter">
           <svg viewBox="0 0 24 24" width="13" height="13"><path d="M8 5.5v13l10-6.5-10-6.5Z" fill="currentColor"/></svg>
         </button>
         ${isStremio ? `<button class="btn small" data-act="links" data-source="stremio" data-id="${esc(r.sourceId)}"
                 title="See every Stremio release for this film">Links…</button>` : ''}
         ${cardButton}`;

    return `<article class="lib-result${inCard ? ' picked' : ''}" data-key="${esc(r.id)}">
      ${pickBox}
      ${cover}
      <div class="lib-result-main">
        <div class="lib-result-title">${esc(r.title)}${r.subtitle ? ` <span class="sub">— ${esc(r.subtitle)}</span>` : ''}</div>
        <div class="lib-result-meta">${meta.join(' · ')}</div>
        <div class="lib-result-tags">${tags.join('')}</div>
      </div>
      <div class="lib-result-actions">${actions}</div>
    </article>`;
  }

  // The service reports a source that failed as "Label: reason" alongside
  // the results the other sources returned. Those footnotes belong under
  // the section they name, so a Stremio search cannot show a LibriVox error.
  const ERROR_SECTIONS = {
    'LibriVox': 'librivox', 'Internet Archive': 'archive',
    'YouTube': 'youtube',
    'Spotify': 'spotify',
    'AudioBookBay': 'abb', 'MyAnonamouse': 'mam',
    'Stremio': 'stremio', 'Epic!': 'epic', 'Libby': 'overdrive',
  };

  function searchErrors() {
    return (S.error || '').split(' · ').filter(Boolean);
  }

  function nothingFound() {
    const r = S.results || {};
    return !((r.own || []).length || (r.accounts || []).length
      || (r.library || []).length || (r.videos || []).length
      || (r.stremio || []).length || (r.epic || []).length
      || ((r.spotify && r.spotify.items) || []).length
      || (S.hoopla || []).length);
  }

  function errorLabel(line) {
    const cut = line.indexOf(':');
    return cut > 0 ? line.slice(0, cut) : '';
  }

  // With nothing on screen the banner already says it all; repeating it as a
  // footnote under every empty section would be noise.
  function sectionErrorNote(section) {
    if (nothingFound()) return '';
    const mine = searchErrors().filter((line) => ERROR_SECTIONS[errorLabel(line)] === section);
    return mine.length
      ? `<p class="lib-note dim">${mine.map(esc).join(' · ')}</p>` : '';
  }

  function strayErrorNote() {
    if (nothingFound()) return '';
    const stray = searchErrors().filter((line) => !ERROR_SECTIONS[errorLabel(line)]);
    return stray.length
      ? `<p class="lib-note dim">${stray.map(esc).join(' · ')}</p>` : '';
  }

  function sectionHead(label, count, cls) {
    return `<div class="lib-section-head${cls ? ' ' + cls : ''}">
        <span>${label}</span>
        <span class="muted">${count}</span>
      </div>`;
  }

  function countLabel(rows, empty) {
    return rows.length ? String(rows.length) : (empty || 'none found');
  }

  // In the combined view, keep a quiet source to one line so the services
  // that did find matches stay near the top. Its fuller setup/help text is
  // still there as soon as you narrow to that source's chip.
  function sourceEmpty(shortHtml, detailHtml) {
    if (S.filter === 'all') {
      return `<p class="lib-note dim lib-source-empty-inline">${shortHtml}</p>`;
    }
    return `<div class="lib-empty small"><p>${shortHtml}</p>${
      detailHtml ? `<p class="dim">${detailHtml}</p>` : ''}</div>`;
  }

  function renderResults() {
    const box = $('#libResults');
    if (!box) return;

    if (S.loading) {
      if (S.resolvingLinks) {
        box.innerHTML = `<div class="lib-empty"><div class="spinner"></div>
          <p>Reading the pasted link${(S.query || '').split(/\s+/).length > 1 ? 's' : ''}…</p></div>`;
        return;
      }
      const where = S.filter === 'all' ? 'all sources' : (FILTER_LABEL[S.filter] || 'sources');
      const how = S.field === 'author' ? 'authors only' : 'titles and authors';
      box.innerHTML = `<div class="lib-empty"><div class="spinner"></div>
        <p>Searching ${esc(where)} — ${how}…</p></div>`;
      return;
    }
    if (!S.results) {
      box.innerHTML = (S.error ? `<div class="lib-error">${esc(S.error)}</div>` : '')
        + (S.saved.length ? savedSection() : '')
        + `<div class="discover-intro">
          <div class="di-mark">
            <svg viewBox="0 0 24 24"><circle cx="11" cy="11" r="6.4" fill="none" stroke="currentColor" stroke-width="1.9"/><path d="m16 16 4 4" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"/></svg>
          </div>
          <h3>Search once. Build one card.</h3>
          <p>Type a title or author above, or switch <b>Title or author</b> to
             <b>Author only</b> to narrow the results to one writer's works. Choose a
             service chip to search just that source. You can also paste/drag a YouTube,
             Spotify, AudioBookBay, MAM, Libby or OverDrive link — pasted links run
             when you press <b>Search</b> or <b>Enter</b>.</p>
          <div class="di-suggest">
            <span>Try</span>
            <button data-try="Winnie-the-Pooh">Winnie-the-Pooh</button>
            <button data-try="Alice in Wonderland">Alice in Wonderland</button>
            <button data-try="The Hobbit">The Hobbit</button>
            <button data-try="Dr. Seuss">Dr. Seuss</button>
            <button data-try="Harry Allard">Harry Allard</button>
          </div>
          <div class="di-steps">
            <div><span>1</span><b>Pick from any source</b><em>Books, videos, files, torrents — one search box.</em></div>
            <div><span>2</span><b>One card or many</b><em>Turn on <b>One card</b>, tick stories, name it, then <b>Make card</b>.</em></div>
            <div><span>3</span><b>Art, then publish</b><em>Every card lands in My Cards for its cover, icons and upload.</em></div>
          </div>
          <p class="di-note">Author only searches author indexes and filters the other
             catalogues by author. LibriVox titles are literal, so hyphenation counts:
             try <b>Winnie-the-Pooh</b> rather than “Winnie the Pooh”.</p>
        </div>` + libbyLoansSection();
      return;
    }

    const own = S.results.own || [];
    const accounts = S.results.accounts || [];
    const library = S.results.library || [];
    const videos = S.results.videos || [];
    const stremio = S.results.stremio || [];
    const parts = [];

    if (S.filter === 'saved') {
      // Saved books are local; a source footnote from the last search has
      // nothing to do with this view.
      box.innerHTML = savedSection();
      return;
    }

    if (S.results.directLink) {
      const dl = S.results.directLink;
      if (dl === 'links') {
        const r = S.results;
        const videos = r.videos || [];
        const accounts = r.accounts || [];
        const lib = r.library || [];
        const spotifyRows = (r.spotify && r.spotify.items) || [];
        const errors = r.errors || [];
        if (videos.length) {
          parts.push(`<div class="lib-section-head lib-section-videos">
              <span>YouTube — pasted link${videos.length === 1 ? '' : 's'}</span>
              <span class="muted">${videos.length}</span>
            </div>`);
          parts.push(videos.map((row) => resultCard(row, 'youtube')).join(''));
          parts.push(`<p class="lib-note dim">${videos.length} entr${videos.length === 1 ? 'y was' : 'ies were'}
            added to the card basket above — tick or untick rows to adjust, then press <b>Make card</b>.</p>`);
        }
        if (spotifyRows.length) {
          parts.push(`<div class="lib-section-head lib-section-videos">
              <span>Spotify — pasted link</span>
              <span class="muted">${spotifyRows.length}</span>
            </div>`);
          parts.push(spotifyRows.map((row) => resultCard(row, 'spotify')).join(''));
          parts.push(`<p class="lib-note dim">Resolved from the link. Press <b>Capture</b>
            to record it into a card, or <b>Play in Spotify</b> to open it.</p>`);
        }
        if (accounts.length) {
          parts.push(`<div class="lib-section-head lib-section-accounts">
              <span>Pasted torrent link${accounts.length === 1 ? '' : 's'}</span>
              <span class="muted">${accounts.length}</span>
            </div>`);
          parts.push(accounts.map((row) => resultCard(row, 'account')).join(''));
        }
        if (lib.length) {
          parts.push(`<div class="lib-section-head lib-section-lib">
              <span>Libby — pasted link</span>
              <span class="muted">${lib.length}</span>
            </div>`);
          parts.push(lib.map((row) => resultCard(row, 'library')).join(''));
        }
        if (errors.length) {
          parts.push(`<p class="lib-note job-err">${errors.map(esc).join(' · ')}</p>`);
        }
        if (!videos.length && !accounts.length && !lib.length && !spotifyRows.length) {
          parts.push(`<div class="lib-error">${esc(errors[0]
            || 'That pasted link did not resolve to anything playable.')}</div>`);
        }
        box.innerHTML = parts.join('');
        return;
      }
      if (dl === 'youtube') {
        const videos = S.results.videos || [];
        if (videos.length) {
          parts.push(`<div class="lib-section-head lib-section-videos">
              <span>YouTube — pasted link</span>
              <span class="muted">${videos.length}</span>
            </div>`);
          parts.push(videos.map((row) => resultCard(row, 'youtube')).join(''));
        }
        if (S.error) parts.push(`<p class="lib-note job-err">${esc(S.error)}</p>`);
        if (!videos.length && !S.error) {
          parts.push('<div class="lib-error">That YouTube link did not resolve to any videos.</div>');
        }
        box.innerHTML = parts.join('');
        return;
      }
      if (dl === 'spotify') {
        const rows = (S.results.spotify && S.results.spotify.items) || [];
        if (rows.length) {
          parts.push(`<div class="lib-section-head lib-section-videos">
              <span>Spotify — pasted link</span>
              <span class="muted">${rows.length}</span>
            </div>`);
          parts.push(rows.map((row) => resultCard(row, 'spotify')).join(''));
          parts.push(`<p class="lib-note dim">Resolved from the link. Press <b>Capture</b>
            to record it into a card, or <b>Play in Spotify</b> to open it.</p>`);
        }
        if (S.error) parts.push(`<p class="lib-note job-err">${esc(S.error)}</p>`);
        if (!rows.length && !S.error) {
          parts.push('<div class="lib-error">That Spotify link did not resolve to a playable item.</div>');
        }
        box.innerHTML = parts.join('');
        return;
      }
      const lib = S.results.library || [];
      if (lib.length) {
        parts.push(`<div class="lib-section-head lib-section-lib">
            <span>Libby \u2014 pasted link</span>
            <span class="muted">${lib.length}</span>
          </div>`);
        parts.push(lib.map((r) => resultCard(r, 'library')).join(''));
        parts.push(`<p class="lib-note dim">Resolved from the link.
          <b>Borrow</b>, <b>Download &amp; Make Card</b> and <b>Return</b> work here;
          drag or paste another Libby / OverDrive link for a different book.</p>`);
        if (S.error) {
          parts.push(`<p class="lib-note dim">${esc(S.error)}</p>`);
        }
      } else {
        parts.push(`<div class="lib-error">${esc(S.error || 'That libby link did not match a playable title.')}</div>`);
      }
      box.innerHTML = parts.join('');
      return;
    }

    // One source failing while the others answer is a footnote on ITS
    // section (sectionErrorNote), never a red banner over a search that
    // worked. Red stays for a search that came back with nothing at all.
    if (S.error && nothingFound()) {
      parts.push(`<div class="lib-error">${esc(S.error)}</div>`);
    }
    parts.push(strayErrorNote());

    if (S.filter === 'all' || S.filter === 'librivox') {
      const rows = own.filter((r) => r.source === 'librivox');
      parts.push(sectionHead('LibriVox', countLabel(rows)));
      parts.push(sectionErrorNote('librivox'));
      if (rows.length) {
        parts.push(rows.map((r) => resultCard(r, 'own')).join(''));
      } else {
        const short = S.field === 'author'
          ? `No LibriVox audiobooks matched author “${esc(S.query)}”.`
          : `Nothing matched “${esc(S.query)}” on LibriVox.`;
        const detail = S.field === 'author'
          ? `LibriVox only offers public-domain recordings. Switch to
             <b>Title or author</b> or try another source chip above.`
          : `LibriVox matches titles literally, so hyphenation counts. Try
             <button class="linkbtn" data-try="Winnie the Pooh">Winnie the Pooh</button> or
             <button class="linkbtn" data-try="Alice in Wonderland">Alice in Wonderland</button>.`;
        parts.push(sourceEmpty(short, detail));
      }
    }

    if (S.filter === 'all' || S.filter === 'archive') {
      const rows = own.filter((r) => r.source === 'archive');
      parts.push(sectionHead('Internet Archive', countLabel(rows)));
      parts.push(sectionErrorNote('archive'));
      if (rows.length) {
        parts.push(rows.map((r) => resultCard(r, 'own')).join(''));
      } else {
        const short = S.field === 'author'
          ? `No Internet Archive audio matched author “${esc(S.query)}”.`
          : `Nothing matched “${esc(S.query)}” on Internet Archive.`;
        parts.push(sourceEmpty(short,
          `Internet Archive searches downloadable audio recordings.
           Try fewer words or another source chip above.`));
      }
    }

    if (S.filter === 'all' || S.filter === 'youtube') {
      const yt = S.results.youtube || {};
      const label = videos.length ? String(videos.length)
        : (yt.available === false ? 'yt-dlp missing'
          : (yt.error ? 'error' : 'none found'));
      parts.push(sectionHead('YouTube', label, 'lib-section-videos'));
      parts.push(sectionErrorNote('youtube'));
      if (videos.length) {
        parts.push(videos.map((r) => resultCard(r, 'youtube')).join(''));
        parts.push(`<p class="lib-note dim">Tick a box and that episode joins the card
          being collected at the top; <b>Make card</b> turns the whole set into
          one multi-track card.</p>`);
      } else if (yt.available === false) {
        parts.push(sourceEmpty(
          'YouTube search needs yt-dlp.',
          'Install it once: <code>python -m pip install yt-dlp</code> — then reopen the app and search again.'));
      } else if (yt.error) {
        parts.push(sourceEmpty(esc(yt.error), ''));
      } else if (!('youtube' in S.results)) {
        // An older local service is still running: it does not search YouTube
        // and has no /api/compile. Say so instead of pretending nothing matched.
        parts.push(sourceEmpty(
          'Restart Michael Yoto Maker to enable YouTube and the card basket.', ''));
      } else {
        parts.push(sourceEmpty(
          `Nothing on YouTube matched “${esc(S.query)}”.`,
          `Try fewer words, or paste a playlist or channel URL with
           the link button in the search bar.`));
      }
    }

    if (S.filter === 'all' || S.filter === 'spotify') {
      const sp = S.results.spotify || {};
      const rows = sp.items || [];
      const configured = sp.configured === true;
      const signedIn = sp.signedIn === true;
      const ready = configured || signedIn;
      const searchLink = sp.searchUrl
        || ('https://open.spotify.com/search/' + encodeURIComponent(S.query));
      const openSearch = `<button class="linkbtn" data-act="spotify-search"
        data-link="${esc(searchLink)}" type="button">Open on Spotify</button>`;
      const addSpotify = `<button class="linkbtn" data-act="settings"
        data-section="spotify" type="button">Spotify sign-in / credentials</button>`;
      parts.push(sectionHead(
        'Spotify', countLabel(rows, ready ? 'none found' : 'not connected'),
        'lib-section-videos'));
      parts.push(sectionErrorNote('spotify'));
      const spotifyFailed = searchErrors().some(
        (line) => ERROR_SECTIONS[errorLabel(line)] === 'spotify');
      if (rows.length) {
        parts.push(rows.map((r) => resultCard(r, 'spotify')).join(''));
        parts.push(`<p class="lib-note dim"><b>Capture</b> plays the item muted
          in a background browser and records it in real time into a card
          (needs Spotify sign-in in Settings). ${openSearch}</p>`);
      } else if (!ready) {
        parts.push(sourceEmpty(
          `Spotify is not connected. ${addSpotify} — open Spotify sign-in and sign
           in there, or add API credentials. ${openSearch}`,
          `Open <b>Settings → Spotify</b> and press <b>Open Spotify sign-in</b>;
           sign in to your Spotify account in the window that opens. With that
           login, Spotify search and Capture work on this PC without any
           developer credentials. Alternatively create a free app in the
           <a href="https://developer.spotify.com/dashboard"
           target="_blank" rel="noopener">Spotify Developer Dashboard</a> and
           paste its Client ID and Client Secret. ${openSearch}`));
      } else if (spotifyFailed) {
        parts.push(sourceEmpty(
          `Spotify could not be searched. ${openSearch}`,
          `Check the Spotify sign-in and credentials in
           <b>Settings → Spotify</b>, then search again. ${addSpotify} ${openSearch}`));
      } else {
        parts.push(sourceEmpty(
          `Nothing on Spotify matched “${esc(S.query)}”. ${openSearch}`,
          `Try fewer words, check the Spotify market in Settings, or open the
           search directly in Spotify. ${openSearch}`));
      }
    }

    if (S.filter === 'all' || S.filter === 'abb') {
      const debridReady = !!(S.config && S.config.debrid && S.config.debrid.configured);
      const rows = accounts.filter((r) => r.source === 'abb');
      parts.push(sectionHead(
        'AudioBookBay', countLabel(rows, debridReady ? 'none found' : 'no debrid key set'),
        'lib-section-accounts'));
      parts.push(sectionErrorNote('abb'));
      if (rows.length) {
        parts.push(rows.map((r) => resultCard(r, 'account')).join(''));
      } else {
        parts.push(sourceEmpty(
          debridReady
            ? (S.field === 'author'
              ? `No AudioBookBay titles matched author “${esc(S.query)}”.`
              : 'AudioBookBay had no matches.')
            : 'Add a TorBox or Premiumize key in Settings to search torrent sources.',
          `A book that is already cached on your account downloads
           straight away; one that is not gets queued on the provider and the
           job waits for it, then continues on its own.`));
      }
    }

    if (S.filter === 'all' || S.filter === 'mam') {
      const debridReady = !!(S.config && S.config.debrid && S.config.debrid.configured);
      const mamReady = !!(S.config && S.config.mam && S.config.mam.configured);
      const rows = accounts.filter((r) => r.source === 'mam');
      const emptyLabel = !mamReady ? 'sign-in needed'
        : (debridReady ? 'none found' : 'no debrid key set');
      parts.push(sectionHead('MyAnonamouse', countLabel(rows, emptyLabel),
        'lib-section-accounts'));
      parts.push(sectionErrorNote('mam'));
      if (rows.length) {
        parts.push(rows.map((r) => resultCard(r, 'account')).join(''));
      } else {
        parts.push(sourceEmpty(
          !mamReady
            ? 'Sign in to MyAnonamouse in Settings to search its catalogue.'
            : (debridReady
              ? 'MyAnonamouse had no matches.'
              : 'Add a TorBox or Premiumize key in Settings to use MyAnonamouse results.'),
          `MyAnonamouse is a member-only audiobook catalogue. Search
           uses your own account and resolves the chosen release through your
           TorBox or Premiumize account.`));
      }
    }

    if (S.filter === 'all' || S.filter === 'stremio') {
      const debridReady = !!(S.config && S.config.debrid && S.config.debrid.configured);
      parts.push(sectionHead(
        'Stremio — film &amp; TV',
        countLabel(stremio, debridReady ? 'none found' : 'no debrid key set'),
        'lib-section-accounts'));
      parts.push(sectionErrorNote('stremio'));
      if (stremio.length) {
        parts.push(stremio.map((r) => resultCard(r, 'stremio')).join(''));
        parts.push(`<p class="lib-note dim">The release's video file is
          downloaded, then ffmpeg keeps only its audio for the card — a
          400 MB episode becomes a ~20 MB track. <b>Links…</b> lists every
          release; <b>Make this card</b> picks the best cached one. Series
          ask which episode first.</p>`);
      } else {
        parts.push(sourceEmpty(
          debridReady
            ? 'Stremio had no catalog matches.'
            : 'Add a TorBox or Premiumize key in Settings to use Stremio.',
          `Stremio search reads the installed Stremio's stream
           addons (Torrentio, Debridio, …) and resolves the chosen release
           through your own debrid account.`));
      }
    }

    if (S.filter === 'all' || S.filter === 'epic') {
      const epic = S.results.epic || [];
      const ready = !!(S.config && S.config.epic && S.config.epic.configured);
      parts.push(`<div class="lib-section-head">
          <span>Epic! — audiobooks &amp; read-to-me</span>
          <span class="muted">${epic.length ? epic.length : (ready ? 'none found' : 'sign-in needed')}</span>
        </div>`);
      parts.push(sectionErrorNote('epic'));
      if (epic.length) {
        parts.push(epic.map((r) => resultCard(r, 'epic')).join(''));
        parts.push(`<p class="lib-note dim">An <b>Audiobook</b> downloads chapter by
          chapter; a <b>Read to Me</b> book is joined page by page into one track.</p>`);
      } else {
        parts.push(sourceEmpty(
          ready
            ? 'Epic! had no matches.'
            : 'Add your Epic! email and password in Settings to search it.',
          `Epic is a kids' subscription library: audiobooks and
           read-to-me picture books, pulled down through your own account.`));
      }
    }

    if (S.filter === 'all' || S.filter === 'overdrive') {
      const libCfg = (S.config && S.config.library) || {};
      const libSources = Array.isArray(libCfg.sources) ? libCfg.sources : [];
      const libConfigured = libSources.length > 0;
      parts.push(sectionHead(
        'Libby', countLabel(library, libConfigured ? 'none found' : 'not configured'),
        'lib-section-lib'));
      parts.push(sectionErrorNote('overdrive'));
      if (library.length) {
        parts.push(library.map((r) => resultCard(r, 'library')).join(''));
        parts.push(`<p class="lib-note dim">Two steps: <b>Borrow</b> checks the
          title out on your library card, then <b>Download &amp; Make Card</b>
          saves the MP3 and turns it into a card in My Cards. <b>Place hold</b>
          queues a title that is checked out, and <b>Return</b> gives it back to
          Libby. Everything you borrow stays listed in <b>Borrowed</b> on the
          left until you return it. When a held audiobook becomes ready it is
          borrowed, downloaded and made into a card automatically. All Libby
          libraries you added in Settings are searched together; borrows use
          the card for that library. You can also search inside Libby and drag
          or paste the book's URL into the search box above.</p>`);
      } else {
        parts.push(sourceEmpty(
          libConfigured
            ? (S.field === 'author'
              ? `No Libby copies matched author “${esc(S.query)}”.`
              : 'No Libby copies matched this search.')
            : 'Add a Libby library to search what your library has.',
          `Search your library's Libby catalog above, then borrow
           an audiobook and press <b>Download &amp; Make Card</b>. Return it
           when you are done; active loans stay in <b>Borrowed</b>.
           Any file you already have also goes in through <b>Add my own files</b>.
           ${libConfigured ? '' : '<button class="btn small" data-act="settings" data-section="library" type="button">Add a Libby library</button>'}`));
      }
    }

    if (S.filter === 'all' || S.filter === 'hoopla') {
      const hooplaStatus = S.hoopla === undefined ? 'searching…'
        : (S.hoopla === null || S.hooplaUnavailable ? 'unavailable'
          : (S.hoopla.length ? String(S.hoopla.length) : 'none found'));
      parts.push(sectionHead('Hoopla', hooplaStatus, 'lib-section-lib'));
      if (S.hoopla && S.hoopla.length) {
        parts.push(S.hoopla.map((r) => resultCard(r, 'hoopla', libbyTwin(r))).join(''));
        parts.push(`<p class="lib-note dim">Hoopla results merge <b>your Hoopla library</b>
          with Hoopla's <b>full catalogue</b>. <b>Full Hoopla catalogue</b> rows were
          not found at the library your Hoopla window is signed into, so Capture
          only succeeds when that library offers them.</p>`);
      } else if (S.hoopla !== undefined) {
        parts.push(sourceEmpty(
          S.hooplaUnavailable
            ? 'Hoopla search needs Chrome and the websocket-client package.'
            : (S.hoopla === null
              ? 'Hoopla could not be searched just now.'
              : 'Nothing at Hoopla matched this search.'),
          `<b>Capture</b> borrows the title at Hoopla if needed,
           plays it muted in a background browser and records it into a card —
           chapter names included. Titles on hold/waitlist can't be borrowed
           until a copy is available. When a title is also at your library, the
           card says <b>Play in this app</b>.
           ${S.config && S.config.hoopla && S.config.hoopla.configured
             ? '' : '<button class="btn small" data-act="settings" data-section="hoopla" type="button">Connect Hoopla</button>'}`));
      }
    }

    box.innerHTML = parts.join('');
  }

  function findResult(source, id) {
    if (!S.results) return null;
    const pools = [S.results.own || [], S.results.videos || [],
                   S.results.accounts || [], S.results.stremio || [],
                   S.results.epic || [],
                   (S.results.spotify && S.results.spotify.items) || []];
    for (const pool of pools) {
      const hit = pool.find((r) => r.source === source && String(r.sourceId) === String(id));
      if (hit) return hit;
    }
    return null;
  }

  function onResultsClick(e) {
    const tryBtn = e.target.closest('[data-try]');
    if (tryBtn) {
      const input = $('#libQuery');
      if (input) input.value = tryBtn.dataset.try;
      runSearch(tryBtn.dataset.try);
      return;
    }
    const btn = e.target.closest('[data-act]');
    if (!btn) return;
    if (btn.dataset.act === 'settings') { openSettings(btn.dataset.section || 'library'); return; }
    if (btn.dataset.act === 'hoopla-capture') { captureHoopla(btn); return; }
    if (btn.dataset.act === 'spotify-capture') { captureSpotify(btn); return; }
    if (btn.dataset.act === 'libby-borrow') { borrowLibby(btn); return; }
    if (btn.dataset.act === 'libby-hold') { placeHoldLibby(btn); return; }
    if (btn.dataset.act === 'libby-cancel-hold') { cancelHoldLibby(btn); return; }
    if (btn.dataset.act === 'libby-return') { returnLibby(btn); return; }
    if (btn.dataset.act === 'libby-download') { downloadLibby(btn); return; }
    if (btn.dataset.act === 'libby-open-card') {
      if (btn.dataset.job && YM.Shell) YM.Shell.go('cards', btn.dataset.job);
      return;
    }
    if (btn.dataset.act === 'spotify' || btn.dataset.act === 'spotify-search') {
      const link = btn.dataset.link || '';
      if (!/^https:\/\/open\.spotify\.com\//i.test(link)) {
        YM.toast('No Spotify link available for that result', 'err');
        return;
      }
      if (btn.dataset.act === 'spotify') { openSpotifyWindow(link); return; }
      window.open(link, '_blank', 'noopener,noreferrer');
      return;
    }
    if (btn.dataset.act === 'libby' || btn.dataset.act === 'hoopla') {
      const link = btn.dataset.link;
      if (!link) { YM.toast('No link available for that title', 'err'); return; }
      if (btn.dataset.act === 'hoopla') { openHooplaWindow(link); return; }
      openLibraryEmbed(link, 'Libby');
      return;
    }
    if (btn.dataset.act === 'links') {
      openLinks(btn.dataset.source, btn.dataset.id, btn);
      return;
    }
    if (btn.dataset.act === 'episodes') {
      openEpisodes(btn.dataset.id);
      return;
    }
    if (btn.dataset.act === 'play-saved') {
      playSaved(btn.dataset.key);
      return;
    }
    if (btn.dataset.act === 'remove-saved') {
      removeSaved(btn.dataset.key);
      return;
    }
    if (btn.dataset.act === 'preview') {
      previewResult(btn.dataset.source, btn.dataset.id, btn);
      return;
    }
    if (btn.dataset.act === 'add' || btn.dataset.act === 'toggle') {
      const row = findResult(btn.dataset.source, btn.dataset.id);
      if (row) togglePick(row);
      return;
    }
    if (btn.dataset.act === 'get') {
      // The latch can still be on for a row drawn before it was pressed.
      const row = MIXABLE_SOURCES.includes(btn.dataset.source)
        ? findResult(btn.dataset.source, btn.dataset.id) : null;
      if (S.collect && row) {
        togglePick(row);
        return;
      }
      startJob(btn.dataset.source, btn.dataset.id, btn);
    }
  }

  /* ------------------------------------------------------------------ */
  /* jobs                                                               */
  /* ------------------------------------------------------------------ */

  async function startJob(source, id, btn, provider) {
    if (btn) { btn.disabled = true; btn.textContent = 'Starting…'; }
    try {
      const job = await api('/api/job', {
        method: 'POST',
        body: JSON.stringify({ source, id, provider: provider || '',
          options: S.config ? S.config.options : {} }),
      });
      YM.toast('Downloading “' + job.title + '”', 'good', 2600);
      await refreshJobs();
      openQueueFocus();
    } catch (err) {
      YM.toast(err.message, 'err', 4200);
      if (btn) { btn.disabled = false; btn.textContent = 'Make this card'; }
    }
  }

  async function importLocal() {
    const btn = $('#libImport');
    if (btn) btn.disabled = true;
    try {
      const job = await api('/api/import/pick', { method: 'POST', body: JSON.stringify({}) });
      if (job && job.cancelled) return;
      if (job && job.id) {
        YM.toast('Adding “' + job.title + '”', 'good', 2600);
        await refreshJobs();
        openQueueFocus();
      }
    } catch (err) {
      YM.toast(err.message, 'err', 4200);
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  /* ------------------------------------------------------------------ */
  /* card basket — many picks, one card                                 */
  /* ------------------------------------------------------------------ */

  function loadBasket() {
    try {
      const raw = prefsGet(BASKET_KEY, []);
      // An older build stored the list as a JSON string inside the pref;
      // accept both shapes so an existing basket is never lost.
      const list = typeof raw === 'string' ? JSON.parse(raw) : raw;
      return Array.isArray(list) ? list.filter((p) => p && p.source && p.id) : [];
    } catch (err) {
      return [];
    }
  }

  function saveBasket() {
    prefsSet(BASKET_KEY, S.basket);
    paintBasket();
  }

  function saveCollect() {
    prefsSet(COLLECT_KEY, !!S.collect);
    paintBasket();
  }

  /** The One card latch: on collects picks, off makes single cards again. */
  function toggleCollect() {
    S.collect = !S.collect;
    saveCollect();
    if (S.results) renderResults();
    YM.toast(S.collect
      ? 'One card on — picks collect instead of making their own card'
      : 'One card off — Make this card makes single cards again', '', 2600);
  }

  function setBasketOpen(open) {
    S.basketOpen = open;
    paintBasket();
  }

  function pickKey(pick) {
    return pick.source + ':' + pick.id;
  }

  function basketHas(source, id) {
    return S.basket.some((p) => p.source === source && p.id === id);
  }

  function togglePick(row) {
    const source = row.source;
    const id = row.sourceId || row.id;
    if (!source || !id) return;
    const at = S.basket.findIndex((p) => p.source === source && p.id === id);
    if (at >= 0) {
      S.basket.splice(at, 1);
      YM.toast('Unselected — it will not go on the card', '', 1600);
    } else {
      if (!MIXABLE_SOURCES.includes(source)) {
        YM.toast('That source can’t go on a card yet', 'err', 3000);
        return;
      }
      if (S.basket.length >= BASKET_MAX) {
        YM.toast('That basket is full (' + BASKET_MAX + ' picks)', 'err', 3000);
        return;
      }
      S.basket.push({
        source,
        id: String(id),
        title: row.title || '',
        author: row.author || '',
        duration: Number(row.duration) || 0,
      });
      // Ticking a box is half the gesture: the latch comes on with it, so
      // the next Make this card collects instead of starting a card.
      if (!S.collect) { S.collect = true; prefsSet(COLLECT_KEY, true); }
    }
    saveBasket();
    if (S.results) renderResults();
  }

  function paintBasket() {
    const bar = $('#libBasket');
    if (!bar) return;
    const latch = $('#libCollect');
    if (latch) {
      latch.setAttribute('aria-pressed', S.collect ? 'true' : 'false');
      latch.classList.toggle('on', !!S.collect);
    }
    const countChip = $('#libCollectCount');
    if (countChip) {
      countChip.textContent = S.basket.length ? String(S.basket.length) : '';
      countChip.classList.toggle('hidden', !S.basket.length);
    }

    // The bar is the latch made visible: it shows while collecting, and it
    // stays while picks are held even after the latch is switched off, so a
    // half-built card is never stranded.
    if (!S.collect && !S.basket.length) {
      bar.classList.add('hidden');
      bar.innerHTML = '';
      return;
    }
    bar.classList.remove('hidden');
    bar.classList.toggle('live', !!S.collect);

    const total = S.basket.reduce((sum, p) => sum + (Number(p.duration) || 0), 0);
    const sources = new Set(S.basket.map((p) => p.source));
    const suggested = !S.basket.length ? ''
      : S.basket.length === 1
        ? (S.basket[0].title || 'My card')
        : (S.basket[0].title || 'Compilation') + ' + ' + (S.basket.length - 1) + ' more';
    const rows = S.basket.map((pick, index) => `<div class="lib-basket-item">
        <span class="lib-basket-name" title="${esc(pick.title)}">${esc(pick.title || pick.id)}</span>
        <span class="lib-basket-src">${esc(SRC_LABEL[pick.source] || pick.source)}</span>
        <span class="lib-basket-dur">${pick.duration ? fmtDur(pick.duration) : '—'}</span>
        <button class="iconbtn tiny" data-basket="up" data-key="${esc(pickKey(pick))}"
                title="Move earlier" aria-label="Move earlier" ${index === 0 ? 'disabled' : ''}>↑</button>
        <button class="iconbtn tiny" data-basket="down" data-key="${esc(pickKey(pick))}"
                title="Move later" aria-label="Move later" ${index === S.basket.length - 1 ? 'disabled' : ''}>↓</button>
        <button class="iconbtn tiny" data-basket="remove" data-key="${esc(pickKey(pick))}"
                title="Unselect this file" aria-label="Unselect">×</button>
      </div>`).join('');

    bar.innerHTML = `
      <div class="lib-basket-main">
        <button class="lib-basket-head" data-basket="toggle" aria-expanded="${S.basketOpen}">
          <svg class="lib-basket-chev ${S.basketOpen ? 'open' : ''}" viewBox="0 0 24 24" aria-hidden="true">
            <path d="M9 5.5 15.5 12 9 18.5" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>
          </svg>
          <span class="lib-basket-count">${S.basket.length} file${S.basket.length === 1 ? '' : 's'}</span>
          <span class="lib-basket-meta">${esc([total ? fmtDur(total) : '', sources.size > 1 ? 'mixed sources' : ''].filter(Boolean).join(' · '))}</span>
        </button>
        <input class="lib-basket-title" data-basket-name id="libBcName" maxlength="120"
               value="${esc(S.collectName)}" placeholder="${esc(suggested || 'Name this card…')}"
               aria-label="Card name" spellcheck="false" autocomplete="off">
        <div class="lib-basket-actions">
          <button class="linkbtn" data-basket="clear" ${S.basket.length ? '' : 'disabled'}>Clear</button>
          <button class="btn primary small" data-basket="build" ${S.basket.length ? '' : 'disabled'}>Make card</button>
          <button class="iconbtn tiny lib-basket-stop" data-basket="stop"
                  title="${S.collect ? 'Stop collecting into one card' : 'Finish with this card'}"
                  aria-label="Stop collecting">×</button>
        </div>
      </div>
      ${S.basket.length ? '' : `<p class="lib-basket-tip">Tick the files below — every tick becomes one track,
         in the order shown. YouTube, LibriVox, Internet Archive, Stremio
         episodes and torrent books can all share this card.</p>`}
      ${S.basketOpen && S.basket.length ? `<div class="lib-basket-list">${rows}</div>` : ''}`;
  }

  function onBasketClick(e) {
    const btn = e.target.closest('[data-basket]');
    if (!btn) return;
    const action = btn.dataset.basket;
    if (action === 'toggle') {
      S.basketOpen = !S.basketOpen;
      paintBasket();
      return;
    }
    if (action === 'clear') {
      S.basket = [];
      S.basketOpen = false;
      saveBasket();
      if (S.results) renderResults();
      return;
    }
    if (action === 'remove') {
      const key = btn.dataset.key;
      S.basket = S.basket.filter((p) => pickKey(p) !== key);
      if (!S.basket.length) S.basketOpen = false;
      saveBasket();
      if (S.results) renderResults();
      return;
    }
    if (action === 'up' || action === 'down') {
      // Track order is the card order: the sheet and the player both read
      // top to bottom, so the basket must be reorderable.
      const key = btn.dataset.key;
      const at = S.basket.findIndex((p) => pickKey(p) === key);
      const to = action === 'up' ? at - 1 : at + 1;
      if (at < 0 || to < 0 || to >= S.basket.length) return;
      const [moved] = S.basket.splice(at, 1);
      S.basket.splice(to, 0, moved);
      saveBasket();
      if (S.results) renderResults();
      return;
    }
    if (action === 'stop') {
      S.collect = false;
      prefsSet(COLLECT_KEY, false);
      if (!S.basket.length) S.basketOpen = false;
      saveBasket();
      if (S.results) renderResults();
      return;
    }
    if (action === 'build') buildFromBasket();
  }

  async function buildFromBasket() {
    if (!S.basket.length || S.building) return;
    const first = S.basket[0];
    const suggested = S.basket.length === 1
      ? (first.title || 'My card')
      : (first.title || 'Compilation') + ' + ' + (S.basket.length - 1) + ' more';
    // The bar's own field is the name; the ticket is not a dialog on purpose.
    const title = String(S.collectName || '').trim() || suggested;
    S.building = true;
    const btn = $('[data-basket="build"]');
    if (btn) { btn.disabled = true; btn.textContent = 'Starting…'; }
    try {
      const job = await api('/api/compile', {
        method: 'POST',
        body: JSON.stringify({
          items: S.basket.map((p) => ({
            source: p.source, id: p.id, title: p.title,
            author: p.author, duration: p.duration,
          })),
          title,
          author: '',
          options: S.config ? S.config.options : {},
        }),
      });
      // Unselect everything and start the next card with a clean name; the
      // latch stays on, ready for the next batch.
      S.basket = [];
      S.basketOpen = false;
      S.collectName = '';
      prefsSet(COLLECT_NAME_KEY, '');
      saveBasket();
      if (S.results) renderResults();
      YM.toast('Card “' + job.title + '” started — tick files for the next one', 'good', 3600);
      await refreshJobs();
      openQueueFocus();
    } catch (err) {
      YM.toast(err.message, 'err', 4800);
    } finally {
      S.building = false;
      paintBasket();
    }
  }

  async function openLinksDialog() {
    const modal = YM.UI.modal({
      title: 'Paste links',
      subtitle: 'YouTube, Spotify, AudioBookBay, MAM torrents, or a Libby / OverDrive link — each link resolves to its title.',
      wide: true,
      body: `<div class="settings">
        <section>
          <div class="row">
            <label>Links</label>
            <textarea id="ylLinks" class="textarea" rows="8" spellcheck="false"
              placeholder="https://www.youtube.com/playlist?list=…&#10;https://open.spotify.com/album/…&#10;https://audiobookbay.lu/abss/…&#10;https://www.myanonamouse.net/t/…&#10;https://libbyapp.com/library/…"></textarea>
          </div>
          <p class="dim">YouTube playlists add up to 200 entries and channel URLs work too
             (public videos only — private or age-restricted ones need a cookies.txt
             export in Settings). Spotify audiobook, show, episode, album and track
             links resolve straight to a result you can <b>Capture</b> (or open in
             Spotify). An AudioBookBay post link or a MAM torrent link is looked up
             exactly, which also finds releases whose title search is broken; MAM needs
             your account in Settings. A Libby or OverDrive link resolves to that book
             so you can borrow it, download its MP3 or open it in Libby.</p>
          <p class="dim">Tip: you can also paste these links straight into the
             main search bar and press <b>Search</b> or <b>Enter</b>.</p>
          <div id="ylResult" class="dim"></div>
        </section>
      </div>`,
      footer: `<button class="btn primary" id="ylGo">Read the links</button>
               <button class="btn" data-close>Close</button>`,
    });

    $('#ylGo', modal.root).addEventListener('click', async () => {
      const out = $('#ylResult', modal.root);
      const text = $('#ylLinks', modal.root).value.trim();
      if (!text) {
        YM.toast('Paste at least one link', 'err', 2200);
        return;
      }
      const groups = classifyLinkText(text);
      if (!groups.hasAny) {
        out.innerHTML = `<span class="job-err">${esc('No YouTube, Spotify, AudioBookBay, MAM, Libby, or OverDrive links in that text.')}</span>`;
        return;
      }
      // Use the same resolver as the main search bar so both paths produce
      // the same result menu, card picks and messages.
      modal.close();
      const input = $('#libQuery');
      if (input) input.value = text;
      await runSearch(text);
    });
  }

  function openQueueFocus() {
    const box = $('#libJobs');
    if (box) box.scrollTop = 0;
  }

  async function refreshJobs() {
    try {
      const data = await api('/api/jobs');
      const before = new Map(S.jobs.map((j) => [j.id, j.status]));
      S.jobs = data.jobs || [];
      for (const job of S.jobs) {
        const prev = before.get(job.id);
        if (prev && prev !== job.status) {
          if (job.status === 'ready') YM.toast('“' + job.title + '” is ready to publish', 'good', 3200);
          if (job.status === 'error') YM.toast(job.title + ': ' + (job.error || 'failed'), 'err', 5000);
          if (job.status === 'published') YM.toast('Published “' + job.title + '” to Yoto', 'good', 3600);
        }
      }
      renderJobs();
    } catch (err) { /* server restarting — polling continues */ }
  }

  function startPolling() {
    stopPolling();
    S.pollTimer = setInterval(() => {
      if (!S.open) return;
      refreshJobs();
      refreshLibbyDownloads();
    }, 1500);
  }

  function stopPolling() {
    if (S.pollTimer) clearInterval(S.pollTimer);
    S.pollTimer = null;
  }

  function statusLine(job) {
    if (job.status === 'error') return `<span class="job-err">${esc(job.error || 'Failed')}</span>`;
    if (job.status === 'paused') return '<span class="job-dim">Paused</span>';
    if (job.status === 'ready') {
      const cards = job.cards || [];
      const cardBit = cards.length > 1
        ? `${cards.length} cards · ` : '';
      return `<span class="job-dim">${cardBit}${fmtDur(job.duration)} · ${fmtSize(job.size)}</span>`;
    }
    if (job.status === 'published') {
      return '<span class="job-ok">In your Yoto library</span>';
    }
    return `<span class="job-dim">${esc(job.stage || '')}${job.message ? ' · ' + esc(job.message) : ''}</span>`;
  }

  /**
   * Everything jobCard() draws. The poll compares this so an unchanged queue
   * is not re-rendered, and a running job only replaces its own card.
   */
  function jobSignature(job) {
    return JSON.stringify([
      job.status,
      Math.round((Number(job.progress) || 0) * 1000),
      job.stage || '',
      job.message || '',
      job.error || '',
      job.title || '',
      job.author || '',
      job.source || '',
      job.kind || '',
      job.coverUrl || '',
      job.duration || 0,
      job.size || 0,
      (job.tracks || []).length,
      (job.cards || []).length,
      (job.picks || []).length,
      (job.skipped || []).length,
      (job.yoto && (job.yoto.contentIds || []).join(',')) || '',
      S.expanded[job.id] ? 1 : 0,
    ]);
  }

  function jobCard(job) {
    const active = ['queued', 'fetching', 'downloading', 'preparing', 'publishing'].includes(job.status);
    const pct = Math.round((Number(job.progress) || 0) * 100);
    const expanded = !!S.expanded[job.id];
    const cover = job.coverUrl
      ? `<img class="job-cover" src="${esc(job.coverUrl)}" alt="">`
      : `<div class="job-cover blank">${esc((job.title || '?').slice(0, 1))}</div>`;

    const actions = [];
    if (active) actions.push(`<button class="btn small" data-job="${esc(job.id)}" data-act="pause">Pause</button>`);
    if (job.status === 'paused' || (job.status === 'error' && job.error)) {
      actions.push(`<button class="btn small" data-job="${esc(job.id)}" data-act="resume">Resume</button>`);
    }
    if (job.status === 'ready' || job.status === 'published') {
      actions.push(`<button class="btn small" data-job="${esc(job.id)}" data-act="sheet">Add to sheet</button>`);
      if (job.tracks && job.tracks.length) {
        actions.push(`<button class="btn small" data-job="${esc(job.id)}" data-act="preview" title="Play — continues where you left off">▶</button>`);
      }
    }
    if ((job.status === 'ready' || job.status === 'published') && (job.cards || []).length) {
      actions.push(`<button class="btn small" data-job="${esc(job.id)}" data-act="icon"
        title="Edit the 16×16 pictures shown on the player screen">Add pixel icon</button>`);
    }
    if (job.status === 'ready') {
      actions.push(`<button class="btn primary small" data-job="${esc(job.id)}" data-act="publish">Publish to Yoto</button>`);
    }
    if (job.status === 'published') {
      const ids = (job.yoto && job.yoto.contentIds) || [];
      actions.push(`<span class="job-badge">${ids.length} item${ids.length === 1 ? '' : 's'}</span>`);
    }
    actions.push(`<button class="iconbtn tiny" data-job="${esc(job.id)}" data-act="more" title="More">···</button>`);

    const detail = expanded ? renderJobDetail(job) : '';
    const sourceLabel = job.kind === 'compile' && job.source === 'compile'
      ? `${(job.picks || []).length} pick${(job.picks || []).length === 1 ? '' : 's'}`
      : (SRC_LABEL[job.source] || job.source);

    return `<article class="job ${active ? 'active' : ''} ${job.status}" data-id="${esc(job.id)}"
      data-sig="${esc(jobSignature(job))}">
      <div class="job-top">
        ${cover}
        <div class="job-main">
          <div class="job-title" title="${esc(job.title)}">${esc(job.title)}</div>
          <div class="job-sub">${esc(sourceLabel)}${job.author ? ' · ' + esc(job.author) : ''}</div>
        </div>
      </div>
      ${active || job.status === 'error' ? `<div class="job-bar"><i style="width:${pct}%"></i></div>` : ''}
      <div class="job-status">${statusLine(job)}</div>
      <div class="job-actions">${actions.join('')}</div>
      ${detail}
    </article>`;
  }

  function renderJobDetail(job) {
    const tracks = (job.tracks || []).slice(0, 60);
    const cards = job.cards || [];
    const rows = tracks.map((t) => `<li data-job="${esc(job.id)}" data-track="${t.number}" title="Play this track">
        <span>${t.number}</span>${esc(t.title)}<em>${fmtDur(t.duration)}</em></li>`).join('');
    const cardInfo = cards.length > 1
      ? `<p class="job-note">Splits across <b>${cards.length} cards</b> at chapter boundaries: ${cards.map((c) => 'Card ' + c.index + ' (' + c.tracks.length + ' tracks)').join(', ')}.</p>`
      : `<p class="job-note">Fits on one Yoto card${cards.length ? ' — ' + cards[0].tracks.length + ' tracks' : ''}.</p>`;
    const links = `<div class="job-links">
        <a href="/api/job/${encodeURIComponent(job.id)}/manifest" target="_blank" rel="noopener">manifest.json</a>
      </div>`;
    // A basket of twenty can lose one to a dead link; say which, so the card
    // is not silently missing a story.
    const skipped = (job.skipped || []).length
      ? `<p class="job-note job-err">Skipped ${job.skipped.length}: ${esc(job.skipped.slice(0, 4).join(' · '))}${job.skipped.length > 4 ? ' …' : ''}</p>`
      : '';
    return `<div class="job-detail">${skipped}${cardInfo}<ol class="job-tracks">${rows}</ol>${links}</div>`;
  }

  /* ------------------------------------------------------------------ */
  /* saved books (stream, no download)                                  */
  /* ------------------------------------------------------------------ */

  async function refreshSaved() {
    try {
      const data = await api('/api/library');
      S.saved = data.books || [];
    } catch (err) {
      S.saved = [];
    }
    updateSavedChip();
    if (!S.results || S.filter === 'saved') renderResults();
  }

  function toggleQueue(force) {
    S.queueFolded = force === undefined ? !S.queueFolded : !!force;
    const cols = $('#libColumns');
    if (cols) cols.classList.toggle('queue-folded', S.queueFolded);
    const arrow = $('#libQueueArrow');
    if (arrow) {
      const label = S.queueFolded ? 'Show the queue' : 'Hide the queue';
      arrow.title = label;
      arrow.setAttribute('aria-label', label);
    }
  }

  function updateSavedChip() {
    const chip = $('#libSavedChip');
    if (chip) chip.textContent = S.saved.length ? `Saved (${S.saved.length})` : 'Saved';
  }

  function savedCard(book) {
    const cover = book.cover
      ? `<img class="lib-cover" src="${esc(book.cover)}" alt="" loading="lazy" referrerpolicy="no-referrer">`
      : `<div class="lib-cover blank">${esc((book.title || '?').slice(0, 1))}</div>`;
    const chapters = (book.chapters || []).length;
    const meta = [book.author, `${chapters} chapter${chapters === 1 ? '' : 's'}`]
      .filter(Boolean).map(esc).join(' · ');
    return `<article class="lib-result" data-key="${esc(book.key)}">
      ${cover}
      <div class="lib-result-main">
        <div class="lib-result-title">${esc(book.title)}</div>
        <div class="lib-result-meta">${meta}</div>
        <div class="lib-result-tags">
          <span class="tag src">${esc(SRC_LABEL[book.source] || book.source)}</span>
          <span class="tag">${esc(PROVIDER_LABEL[book.provider] || book.provider || 'debrid')}</span>
          ${book.format ? `<span class="tag">${esc(book.format)}</span>` : ''}
        </div>
      </div>
      <div class="lib-result-actions">
        <button class="iconbtn tiny" data-act="play-saved" data-key="${esc(book.key)}" title="Play" aria-label="Play">
          <svg viewBox="0 0 24 24" width="13" height="13"><path d="M8 5.5v13l10-6.5-10-6.5Z" fill="currentColor"/></svg>
        </button>
        <button class="iconbtn tiny" data-act="remove-saved" data-key="${esc(book.key)}" title="Remove from saved" aria-label="Remove from saved">✕</button>
      </div>
    </article>`;
  }

  function savedSection() {
    if (!S.saved.length) {
      return `<div class="lib-section-head"><span>Saved books</span><span class="muted">none</span></div>
        <div class="lib-empty small">
          <p>Nothing saved yet.</p>
          <p class="dim">Open <b>Links…</b> on a result from your accounts and choose
             <b>Save to library</b> — saved books stream without downloading anything.</p>
        </div>`;
    }
    return `<div class="lib-section-head"><span>Saved books</span><span class="muted">${S.saved.length}</span></div>`
      + S.saved.map(savedCard).join('');
  }

  /** Play a saved book: each chapter resolves through the same-origin relay. */
  function playSaved(key) {
    const book = S.saved.find((b) => b.key === key);
    if (!book) { YM.toast('That saved book is gone', 'err', 2600); return; }
    playLibraryBook(book);
  }

  async function removeSaved(key) {
    try {
      await api(`/api/library/${encodeURIComponent(key)}`, { method: 'DELETE' });
      await refreshSaved();
      YM.toast('Removed from saved books', '', 2200);
    } catch (err) {
      YM.toast(err.message, 'err', 3600);
    }
  }

  /** Save a release for streaming (no download, no card). */
  async function saveRelease(source, id, provider) {
    const book = await api('/api/library', {
      method: 'POST',
      body: JSON.stringify({ source, id, provider: provider || '' }),
    });
    await refreshSaved();
    return book;
  }

  /* ------------------------------------------------------------------ */
  /* Links dialog — the debrid streams behind a release                 */
  /* ------------------------------------------------------------------ */

  async function openEpisodes(sourceId) {
    const imdb = String(sourceId).split('|')[1] || '';
    let data;
    try {
      data = await api('/api/stremio/episodes?imdb=' + encodeURIComponent(imdb));
    } catch (err) {
      YM.toast(err.message, 'err', 4200);
      return;
    }
    const seasons = data.seasons || [];
    const titles = {};

    // Ticking is the whole gesture: the episode lands on the card at once, so
    // closing this dialog leaves the bar ready for "Make card". While the
    // latch is off the row keeps its single-episode button.
    const rowActions = (id) => {
      const picked = basketHas('stremio', id);
      if (!S.collect) {
        return `<button class="btn primary small" data-ep-get="${esc(id)}">Make this card</button>`;
      }
      return `<button class="btn small ${picked ? 'in-card' : ''}" data-ep-toggle="${esc(id)}"
                title="${picked ? 'Take it off the card' : 'Put it on the card being built'}">${picked ? '✓ In card' : '+ Add to card'}</button>`;
    };

    const blocks = seasons.map(([season, episodes]) => {
      const head = `<div class="lib-section-head"><span>${
        season === 0 ? 'Specials' : 'Season ' + season
      }</span><span class="muted">${episodes.length}</span></div>`;
      const rows = episodes.map(([episode, title]) => {
        const id = `s|${imdb}|${season}|${episode}`;
        const label = `S${String(season).padStart(2, '0')}E${String(episode).padStart(2, '0')}`;
        titles[id] = title ? `${label} — ${title}` : label;
        const picked = basketHas('stremio', id);
        return `<div class="link-row" data-ep-row="${esc(id)}">
          <div class="link-head">
            <label class="lib-pick" title="Select this episode for the card">
              <input type="checkbox" data-ep-pick="${esc(id)}" ${picked ? 'checked' : ''}
                     aria-label="Select ${esc(titles[id])} for the card">
            </label>
            <strong>${label}</strong>
            <span class="link-facts">${esc(title)}</span>
            <span class="tag good ${picked ? '' : 'hidden'}" data-ep-tag>In the card</span>
          </div>
          <div class="link-actions" data-ep-actions="${esc(id)}">
            <button class="btn small" data-ep-links="${esc(id)}">Links…</button>
            ${rowActions(id)}
          </div>
        </div>`;
      }).join('');
      return head + rows;
    }).join('');
    const modal = YM.UI.modal({
      title: 'Choose episodes — ' + (data.title || 'Stremio'),
      subtitle: 'Tick episodes and they go straight onto the One card. Close this, '
        + 'then press Make card in the bar. “Make this card” still makes a '
        + 'single-episode card.',
      wide: true,
      body: `<div class="links">${blocks || '<p class="lib-empty small">No episode list for this show.</p>'}</div>`,
      footer: `<span class="dim" id="epFoot"></span>
               <button class="btn primary" data-close>Done</button>`,
    });

    const addEpisode = (id) => {
      if (basketHas('stremio', id)) return;
      if (S.basket.length >= BASKET_MAX) {
        YM.toast('That card is full (' + BASKET_MAX + ' files)', 'err', 3000);
        return;
      }
      S.basket.push({
        source: 'stremio', id, title: titles[id] || id,
        author: data.title || '', duration: 0,
      });
      // A tick is a collecting gesture: arm the latch so the bar appears and
      // the next result joins the same card. The result rows behind the
      // dialog draw their button from the latch, so they must be repainted
      // now — otherwise they still offer "Make this card" while it is on.
      if (!S.collect) {
        S.collect = true;
        prefsSet(COLLECT_KEY, true);
        if (S.results) renderResults();
      }
      saveBasket();
    };
    const removeEpisode = (id) => {
      S.basket = S.basket.filter((p) => !(p.source === 'stremio' && p.id === id));
      saveBasket();
    };
    const syncAll = () => {
      YM.$$('[data-ep-row]', modal.root).forEach((row) => {
        const id = row.dataset.epRow;
        const picked = basketHas('stremio', id);
        const box = row.querySelector('[data-ep-pick]');
        if (box) box.checked = picked;
        const tag = row.querySelector('[data-ep-tag]');
        if (tag) tag.classList.toggle('hidden', !picked);
        const actions = row.querySelector('[data-ep-actions]');
        if (actions) {
          actions.innerHTML = `<button class="btn small" data-ep-links="${esc(id)}">Links…</button>${rowActions(id)}`;
        }
      });
      const count = YM.$$('[data-ep-pick]', modal.root).filter((box) => box.checked).length;
      const foot = $('#epFoot', modal.root);
      if (foot) {
        foot.textContent = count
          ? `${count} episode${count === 1 ? '' : 's'} on the card — press Make card in the bar.`
          : 'Tick episodes — each one becomes a track on the card.';
      }
    };

    modal.root.addEventListener('change', (e) => {
      const box = e.target.closest('[data-ep-pick]');
      if (!box) return;
      if (box.checked) addEpisode(box.dataset.epPick);
      else removeEpisode(box.dataset.epPick);
      syncAll();
    });
    modal.root.addEventListener('click', (e) => {
      const toggle = e.target.closest('[data-ep-toggle]');
      if (toggle) {
        const id = toggle.dataset.epToggle;
        if (basketHas('stremio', id)) removeEpisode(id);
        else addEpisode(id);
        syncAll();
        return;
      }
      const get = e.target.closest('[data-ep-get]');
      if (get) {
        modal.close();
        startJob('stremio', get.dataset.epGet, null);
        return;
      }
      const links = e.target.closest('[data-ep-links]');
      if (links) {
        modal.close();
        openLinks('stremio', links.dataset.epLinks, null);
      }
    });
    syncAll();
  }

  async function openLinks(source, id, btn) {
    if (btn) btn.disabled = true;
    try {
      const data = await api(`/api/streams?source=${encodeURIComponent(source)}&id=${encodeURIComponent(id)}`);
      renderLinks(data);
    } catch (err) {
      YM.toast(err.message, 'err', 4200);
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  function linkStateTag(row) {
    if (row.state === 'cached') return '<span class="tag good">Cached</span>';
    if (row.state === 'downloading') {
      return `<span class="tag warn">Downloading ${Math.round(row.progress || 0)}%</span>`;
    }
    if (row.state === 'stalled') return '<span class="tag warn">Stalled — no seeds</span>';
    if (row.state === 'paused') return '<span class="tag warn">Paused</span>';
    if (row.state === 'error') return '<span class="tag warn">Error</span>';
    if (row.state === 'queued') return '<span class="tag">Queued</span>';
    if (row.state === 'checking') return '<span class="tag">Checking…</span>';
    if (row.state === 'unconfigured') return '<span class="tag">No key</span>';
    return '<span class="tag">Not on your account</span>';
  }

  function linkFacts(row) {
    const bits = [];
    if (row.fileCount) bits.push(`${row.fileCount} file${row.fileCount === 1 ? '' : 's'}`);
    if (row.bytesTotal) bits.push(fmtSize(row.bytesTotal));
    if (row.seeds !== null && row.seeds !== undefined) {
      bits.push(`${row.seeds} seed${row.seeds === 1 ? '' : 's'}`);
    }
    if (row.peers !== null && row.peers !== undefined) {
      bits.push(`${row.peers} peer${row.peers === 1 ? '' : 's'}`);
    }
    return bits.join(' · ');
  }

  function linkRow(data, row) {
    const facts = linkFacts(row);
    const files = row.files || [];
    const fileList = files.length
      ? `<details class="fold link-files"><summary>Files (${row.fileCount})</summary><ol>
           ${files.map((f) => `<li><span class="ft">${esc(f.type || '')}</span>${esc(f.name)}<em>${fmtSize(f.size)}</em></li>`).join('')}
         </ol></details>`
      : '';
    let actions = '';
    if (row.cached) {
      actions = `<button class="btn primary small" data-link-act="play" data-provider="${esc(row.provider)}">Play</button>
                 <button class="btn small" data-link-act="save" data-provider="${esc(row.provider)}">Save to library</button>
                 <button class="btn small" data-link-act="card" data-provider="${esc(row.provider)}">Make card</button>`;
    } else if (row.configured) {
      actions = `<button class="btn small" data-link-act="check" data-provider="${esc(row.provider)}">Check availability</button>
                 <button class="btn small" data-link-act="card" data-provider="${esc(row.provider)}">Make card</button>`;
    }
    let note = '';
    if (row.error) note = `<p class="link-note warn">${esc(row.error)}</p>`;
    else if (row.state === 'stalled') {
      note = '<p class="link-note warn">Nobody is seeding this release — pick another one from the results.</p>';
    } else if (row.cached && !row.fileCount) {
      note = '<p class="link-note">Cached — it gets added to your account when you play or save it.</p>';
    }
    return `<div class="link-row" data-provider="${esc(row.provider)}">
      <div class="link-head">
        <strong>${esc(row.label)}</strong>
        ${linkStateTag(row)}
        <span class="link-facts">${esc(facts)}</span>
      </div>
      ${note}
      ${actions ? `<div class="link-actions">${actions}</div>` : ''}
      ${fileList}
    </div>`;
  }

  function renderStremioLinks(data) {
    const rows = data.streams || [];
    const body = rows.map((row) => {
      const name = (row.files && row.files[0] && row.files[0].name) || '';
      const facts = [row.bytesTotal ? fmtSize(row.bytesTotal) : '',
                     name].filter(Boolean).join(' · ');
      const state = row.cached
        ? '<span class="tag good">Cached</span>'
        : '<span class="tag">Provider may need to download</span>';
      return `<div class="link-row">
        <div class="link-head">
          <strong>${esc(row.label)}</strong>${state}
          <span class="link-facts">${esc(facts)}</span>
        </div>
        <div class="link-actions">
          <button class="btn primary small" data-stremio-id="${esc(row.id)}">Make this card</button>
        </div>
      </div>`;
    }).join('');
    const modal = YM.UI.modal({
      title: 'Releases — ' + data.title,
      subtitle: esc([data.format, rows.length + ' releases']
        .filter(Boolean).join(' · ')),
      wide: true,
      body: `<div class="links">${body || '<p class="lib-empty small">No torrent releases found for this title.</p>'}</div>`,
      footer: '<button class="btn" data-close>Close</button>',
    });
    YM.$$('[data-stremio-id]', modal.root).forEach((btn) => {
      btn.addEventListener('click', () => {
        const id = btn.dataset.stremioId;
        modal.close();
        startJob('stremio', id, null);
      });
    });
  }

  function renderLinks(data) {
    if (data.kind === 'stremio') {
      renderStremioLinks(data);
      return;
    }
    const subtitle = [data.format, data.sizeText, SRC_LABEL[data.source] || data.source]
      .filter(Boolean).join(' · ');
    const modal = YM.UI.modal({
      title: `Links — ${data.title}`,
      subtitle: esc(subtitle),
      wide: true,
      body: `<div class="links">${data.streams.map((row) => linkRow(data, row)).join('')}</div>`,
      footer: '<button class="btn" data-close>Close</button>',
    });

    YM.$$('[data-link-act]', modal.root).forEach((btn) => {
      btn.addEventListener('click', async () => {
        const kind = btn.dataset.linkAct;
        const provider = btn.dataset.provider || '';
        if (kind === 'card') {
          modal.close();
          startJob(data.source, data.sourceId, null, provider);
          return;
        }
        if (kind === 'check') {
          btn.disabled = true;
          btn.textContent = 'Checking…';
          try {
            const fresh = await api('/api/streams/queue', {
              method: 'POST',
              body: JSON.stringify({ source: data.source, id: data.sourceId, provider }),
            });
            modal.close();
            renderLinks(fresh);
            const added = (fresh.streams || []).find((s) => s.provider === (fresh.queued || provider));
            if (added && added.state === 'stalled') {
              YM.toast('Added — but the provider reports no seeds', 'err', 4200);
            } else {
              YM.toast('Added to ' + (PROVIDER_LABEL[fresh.queued] || fresh.queued || provider), 'good', 3000);
            }
          } catch (err) {
            YM.toast(err.message, 'err', 4200);
            btn.disabled = false;
            btn.textContent = 'Check availability';
          }
          return;
        }
        // Play / Save resolve the release into the streaming library.
        btn.disabled = true;
        try {
          const book = await saveRelease(data.source, data.sourceId, provider);
          modal.close();
          if (kind === 'play') playLibraryBook(book);
          else YM.toast('Saved to your library', 'good', 2400);
        } catch (err) {
          YM.toast(err.message, 'err', 4200);
          btn.disabled = false;
        }
      });
    });
  }

  function libbyDownloadCard(d) {
    const active = d.status === 'running';
    const done = d.status === 'done';
    const carded = done && !!d.jobId;
    const pct = Math.max(0, Math.min(100, Math.round((Number(d.progress) || 0) * 100)));
    const cover = `<div class="job-cover blank">${esc((d.title || '?').slice(0, 1))}</div>`;
    const sub = [d.libraryName || d.librarySlug || '', done && d.size ? fmtSize(d.size) : '']
      .filter(Boolean).map(esc).join(' · ');
    let status;
    if (active) {
      status = esc(d.stage || 'Downloading') + (pct > 0 && pct < 100 ? ' · ' + pct + '%' : '')
        + (d.message && pct > 0 && pct < 100 ? ' · ' + esc(d.message) : '');
    } else if (carded) {
      status = '<span class="job-ok">Card created \u2014 it is in My Cards</span>';
    } else if (done && d.path) {
      status = d.cardError
        ? `<span class="job-err">MP3 saved, but the card failed: ${esc(d.cardError)}</span>`
        : `<span class="job-ok">MP3 saved to ${esc(d.path)}</span>`;
    } else {
      status = `<span class="job-err">${esc(d.error || 'Download failed')}</span>`;
    }
    const actions = [];
    if (carded) {
      actions.push(`<button class="btn primary small" data-libdl="open" data-id="${esc(d.id)}"
        data-job="${esc(d.jobId)}">Open card</button>`);
    } else if (done && d.path) {
      actions.push(`<button class="btn primary small" data-libdl="card" data-id="${esc(d.id)}">${d.cardError ? 'Retry card' : 'Make card'}</button>`);
    } else if (!active) {
      actions.push(`<button class="btn small" data-libdl="retry" data-id="${esc(d.id)}">Retry</button>`);
    }
    return `<article class="job libby-dl ${active ? 'active' : ''} ${carded ? 'published' : (active || done ? '' : 'error')}" data-libdl-id="${esc(d.id)}">
      <div class="job-top">${cover}<div class="job-main">
        <div class="job-title" title="${esc(d.title || '')}">${esc(d.title || 'Libby audiobook')}</div>
        <div class="job-sub">${sub}</div>
      </div></div>
      ${active ? `<div class="job-bar"><i style="width:${pct}%"></i></div>` : ''}
      <div class="job-status">${status}</div>
      ${actions.length ? `<div class="job-actions">${actions.join('')}</div>` : ''}
    </article>`;
  }

  function renderLibbyDownloads() {
    const box = $('#libLibbyDownloads');
    if (!box) return;
    const list = S.libbyDownloads || [];
    box.innerHTML = list.length
      ? `<div class="lib-dl-head"><span>Libby downloads &amp; cards</span><span class="muted">${list.length}</span></div>`
        + list.map(libbyDownloadCard).join('')
      : '';
  }

  async function refreshLibbyDownloads() {
    const beforeRunning = (S.libbyDownloads || []).some((d) => d.status === 'running');
    try {
      const data = await api('/api/libby/downloads');
      S.libbyDownloads = data.downloads || [];
    } catch (err) { /* older service or transient error */ }
    renderLibbyDownloads();
    if (document.body.dataset.view === 'borrowed') renderBorrowedView();
    const afterRunning = (S.libbyDownloads || []).some((d) => d.status === 'running');
    if (beforeRunning && !afterRunning && YM.Shell && YM.Shell.loadJobs) {
      YM.Shell.loadJobs();
    }
  }

  async function onLibbyDownloadsClick(e) {
    const btn = e.target.closest('[data-libdl]');
    if (!btn) return;
    const act = btn.dataset.libdl;
    if (act === 'open') {
      if (btn.dataset.job && YM.Shell) YM.Shell.go('cards', btn.dataset.job);
      return;
    }
    if (act === 'card' || act === 'retry') {
      downloadLibby(btn);
    }
  }

  function renderJobs() {
    const box = $('#libJobs');
    if (!box) return;
    const count = $('#libQueueCount');
    if (count) count.textContent = S.jobs.length ? String(S.jobs.length) : '';
    if (!S.jobs.length) {
      box.innerHTML = `<div class="lib-empty small"><p>Nothing queued yet.</p>
        <p class="dim">Pick a result and it lands here with progress.</p></div>`;
      box.dataset.ids = '';
      return;
    }

    // The queue poll runs every 1.5 s. Replacing all 95 cards each time reset
    // .lib-jobs scroll to the top, so a book you had scrolled to jumped away
    // before you could press its button. Rebuild only when the set or order of
    // jobs changed; otherwise replace just the cards whose contents changed.
    const ids = S.jobs.map((j) => j.id).join('\u0001');
    if (box.dataset.ids === ids && box.children.length === S.jobs.length) {
      const byId = new Map();
      for (const el of box.children) byId.set(el.dataset.id, el);
      for (const job of S.jobs) {
        const el = byId.get(job.id);
        if (!el) continue;
        if (el.dataset.sig !== jobSignature(job)) el.outerHTML = jobCard(job);
      }
      return;
    }

    const top = box.scrollTop;
    box.innerHTML = S.jobs.map(jobCard).join('');
    box.dataset.ids = ids;
    // Restoring is only meaningful when the list grew/shrank; it keeps the
    // reading position instead of snapping to the first book.
    box.scrollTop = top;
  }

  async function onJobsClick(e) {
    const btn = e.target.closest('[data-job]');
    if (!btn) return;
    const id = btn.dataset.job;
    const act = btn.dataset.act;
    const job = S.jobs.find((j) => j.id === id);
    if (!job) return;

    if (btn.dataset.track) {
      playJob(job, Number(btn.dataset.track));
      return;
    }

    if (act === 'pause') {
      await api(`/api/job/${id}/cancel`, { method: 'POST', body: '{}' });
      refreshJobs();
    } else if (act === 'resume') {
      await api(`/api/job/${id}/resume`, { method: 'POST', body: '{}' });
      refreshJobs();
    } else if (act === 'sheet') {
      await addToSheet(job);
    } else if (act === 'icon') {
      if (YM.Icons) YM.Icons.open(job, { onClose: refreshJobs });
      else YM.toast('The icon studio did not load — reload the app.', 'err', 4200);
    } else if (act === 'preview') {
      // No explicit track: the card's ▶ means "keep listening", so playJob
      // consults the saved resume point. Chapter rows pass a number instead.
      playJob(job);
    } else if (act === 'publish') {
      await publishJob(job);
    } else if (act === 'more') {
      openJobMenu(job, btn);
    } else if (act === 'delete') {
      openDeleteConfirm(job);
    }
  }

  function openDeleteConfirm(job) {
    const meta = job.debrid || {};
    const torrent = meta.torrent || {};
    const provider = meta.provider || torrent.provider || '';
    const hasProviderCopy = !!provider && !!(torrent.transferId || meta.infoHash);
    const label = PROVIDER_LABEL[provider] || provider || 'your provider';
    const modal = YM.UI.modal({
      title: 'Remove this job?',
      subtitle: esc(job.title),
      body: `<p class="muted">The downloaded audio and manifest for this job are removed.
          Anything already published to Yoto stays in your library.</p>
        ${hasProviderCopy ? `<label class="check"><input type="checkbox" id="delTorrent">
          Also delete this torrent from ${esc(label)}</label>` : ''}`,
      footer: `<button class="btn danger" id="delYes">Remove job</button>
               <button class="btn" data-close>Cancel</button>`,
    });
    $('#delYes', modal.root).addEventListener('click', async () => {
      const also = $('#delTorrent', modal.root);
      // Default OFF: touching the provider is always a deliberate choice.
      const extra = also && also.checked ? '&torrent=1' : '';
      try {
        const res = await api(`/api/job/${encodeURIComponent(job.id)}?keep=0${extra}`,
          { method: 'DELETE' });
        modal.close();
        if (res && res.note) YM.toast(res.note, 'good', 3800);
        refreshJobs();
      } catch (err) {
        YM.toast(err.message, 'err', 4000);
      }
    });
  }

  async function publishJob(job) {
    if (!S.config || !S.config.yoto.connected) {
      const go = await confirmDialog({
        title: 'Connect Yoto first',
        body: '<p>Publishing needs a one-time sign-in to your Yoto account. It opens in a new tab and comes straight back here.</p>',
        confirm: 'Connect Yoto',
      });
      if (go) await connectYoto();
      return;
    }
    const cards = job.cards || [];
    if (cards.length > 1) {
      const go = await confirmDialog({
        title: `Publish all ${cards.length} cards?`,
        body: `<p>This book is too long for one card, so it was split at chapter boundaries.
          Each part becomes its own playlist in your Yoto library.</p>`,
        confirm: 'Publish all',
      });
      if (!go) return;
    }
    try {
      YM.toast('Uploading to Yoto…', '', 2400);
      await api(`/api/job/${job.id}/publish`, { method: 'POST', body: '{}' });
      refreshJobs();
    } catch (err) {
      YM.toast(err.message, 'err', 5000);
    }
  }

  async function connectYoto() {
    // One sign-in flow for every entry point (Home, Yoto Library, Settings,
    // Publish). Shell owns the popup, callback message and status polling.
    if (YM.Shell && YM.Shell.connectYoto) return YM.Shell.connectYoto();
  }

  /* ------------------------------------------------------------------ */
  /* card design → the sheet                                            */
  /* ------------------------------------------------------------------ */

  async function addToSheet(job) {
    let design;
    try {
      design = await api(`/api/job/${job.id}/design`);
    } catch (err) {
      YM.toast(err.message, 'err', 4000);
      return;
    }
    return placeDesign(design);
  }

  // A Yoto card that was not made here still has a cover and a chapter list;
  // that is enough for the printable front and back.
  async function addCloudToSheet(cardId) {
    let design;
    try {
      design = await api(`/api/yoto/card/${encodeURIComponent(cardId)}/design`);
    } catch (err) {
      YM.toast(err.message, 'err', 4800);
      return;
    }
    return placeDesign(design);
  }

  async function placeDesign(design) {
    const designs = design.designs || [];
    if (!designs.length) {
      YM.toast('No design to place', 'err');
      return;
    }

    const app = YM.App;
    const project = app.S.project;
    if (!project) return;

    const needed = designs.reduce((n, d) => n + 1 + (d.back && d.back.length ? 1 : 0), 0);
    let targets = [];
    for (let i = 0; i < project.cards.length; i++) {
      if (!YM.hasContent(project.cards[i])) targets.push(i);
    }

    if (targets.length < needed) {
      const go = await confirmDialog({
        title: 'Not enough empty cards',
        body: `<p>This needs ${needed} cards but only ${targets.length} are empty on the sheet.
          Continue and overwrite the remaining cards from the end?</p>`,
        confirm: 'Overwrite',
      });
      if (!go) return;
      const all = project.cards.map((_, i) => i);
      targets = targets.concat(all.filter((i) => !targets.includes(i)).reverse());
    }

    // Inline the cover so the sheet stays self-contained once the job is gone.
    const coverCache = new Map();
    async function inlineCover(url) {
      if (coverCache.has(url)) return coverCache.get(url);
      try {
        const res = await fetch(url);
        const blob = await res.blob();
        const dataUrl = await new Promise((resolve, reject) => {
          const reader = new FileReader();
          reader.onload = () => resolve(reader.result);
          reader.onerror = reject;
          reader.readAsDataURL(blob);
        });
        coverCache.set(url, dataUrl);
        return dataUrl;
      } catch (e) {
        return url;
      }
    }

    // Build every card first, then decode, then commit: the renderer skips
    // images that have not loaded yet, so assigning before decode paints a
    // blank card.
    const staged = [];
    for (const item of designs) {
      for (const side of [item.front, item.back]) {
        if (!side || !side.length) continue;
        const layers = [];
        for (const raw of side) {
          const layer = YM.clone(raw);
          layer.id = YM.uid(layer.type === 'text' ? 'txt' : layer.type === 'image' ? 'img' : 'shp');
          if (layer.type === 'image' && layer.src) {
            layer.src = await inlineCover(layer.src);
            layer.imgW = layer.imgW || 1000;
            layer.imgH = layer.imgH || 1000;
          }
          layers.push(layer);
        }
        staged.push(layers);
      }
    }

    const imageSources = new Set();
    staged.forEach((layers) => layers.forEach((l) => {
      if (l.type === 'image' && l.src) imageSources.add(l.src);
    }));
    await Promise.all(Array.from(imageSources).map(
      (src) => YM.ensureImage(src).catch(() => null)
    ));

    app.pushHistory();
    let cursor = 0;
    for (const layers of staged) {
      const index = targets[cursor++];
      if (index == null) break;
      const card = project.cards[index];
      card.layers = layers;
      card.bg = null;
    }

    if (design.title && project.name === 'Untitled sheet' && app.renameDocument) {
      app.renameDocument(design.title, { history: false });
    }

    app.commit();
    YM.toast('Card design added to your sheet', 'good', 2600);
    close();
    const target = targets[0] || 0;
    const reveal = () => {
      if (app.activateStudio) app.activateStudio();
      app.selectCard(target);
      requestAnimationFrame(() => {
        app.ensureCardVisible && app.ensureCardVisible(target);
        window.dispatchEvent(new Event('resize'));
      });
    };
    if (YM.Shell) {
      YM.Shell.go('studio');
      // The hash route paints the studio on the next tick. Selecting before
      // that measures a hidden (0x0) stage and corrupts the pan.
      let tries = 0;
      const wait = () => {
        if (document.body.dataset.view === 'studio') reveal();
        else if (tries++ < 40) setTimeout(wait, 50);
        else reveal();
      };
      wait();
    } else {
      reveal();
    }
  }

  /* ------------------------------------------------------------------ */
  /* settings                                                           */
  /* ------------------------------------------------------------------ */

  async function refreshConfig() {
    try {
      S.config = await api('/api/config');
      const hint = $('#libHint');
      if (hint) renderHint();
      return S.config;
    } catch (err) {
      return null;
    }
  }

  function openSettings(section) {
    const cfg = S.config || { deepseek: {}, yoto: {}, library: {}, hoopla: {}, archive: {}, options: {}, torbox: {}, premiumize: {}, debrid: {}, abb: {}, mam: {}, youtube: {}, epic: {}, spotify: {}, diagnostics: {} };
    cfg.youtube = cfg.youtube || {};
    cfg.epic = cfg.epic || {};
    cfg.spotify = cfg.spotify || {};
    cfg.diagnostics = cfg.diagnostics || {};
    let libraryDirty = false;
    let spotifyDirty = false;
    const modal = YM.UI.modal({
      title: 'Settings',
      subtitle: 'Keys are stored outside the project folder and never shown again.',
      wide: true,
      onClose: () => {
        if (!libraryDirty && !spotifyDirty) return;
        if (S.results && S.query) runSearch(S.query);
        if (libraryDirty) loadLibbyLoans();
      },
      body: `
        <div class="settings">
          <section>
            <h3>Yoto</h3>
            <div class="row">
              <label>Client ID</label>
              <input id="setYotoClient" value="${esc(cfg.yoto.clientId || '')}" spellcheck="false">
            </div>
            <div class="row">
              <label>Callback</label>
              <input id="setYotoCallback" value="${esc(cfg.yoto.callbackUrl || '')}" spellcheck="false">
            </div>
            <div class="row">
              <label>Account</label>
              <div class="inline">
                <span class="muted">${esc(cfg.yoto.email || 'not signed in')}</span>
                ${cfg.yoto.connected
                  ? '<span class="tag good">Connected</span><button class="linkbtn" id="setYotoOut">Disconnect</button>'
                  : '<span class="tag">Not connected</span><button class="linkbtn" id="setYotoIn">Connect</button>'}
              </div>
            </div>
          </section>

          <section id="settingsLibrary">
            <h3>Libby libraries</h3>
            <div id="setLibbyList" class="lib-source-list"></div>
            <div class="lib-source-add">
              <div class="row">
                <label>Find your library</label>
                <div class="inline lib-source-search">
                  <input id="setLibSearch" placeholder="Library name, city, or ZIP" autocomplete="off" spellcheck="false">
                  <button class="btn small" id="setLibSearchBtn" type="button">Search</button>
                </div>
              </div>
              <div id="setLibResults" class="lib-source-results"></div>
              <div id="setLibConnectForm" class="lib-source-connect hidden">
                <div class="lib-source-picked">
                  <span><b id="setLibPickedName"></b> <span class="muted" id="setLibPickedSlug"></span></span>
                  <button class="linkbtn" id="setLibPickChange" type="button">Change</button>
                </div>
                <div class="row two">
                  <div><label>Card number</label>
                    <input id="setLibCard" value="" placeholder="card number" spellcheck="false" autocomplete="off"></div>
                  <div><label>PIN</label>
                    <input id="setLibPin" type="password" value="" placeholder="PIN" spellcheck="false" autocomplete="off"></div>
                </div>
                <div class="row hidden" id="setLibIlsRow">
                  <label>Library system</label>
                  <select id="setLibIls"></select>
                </div>
                <div class="inline lib-source-actions">
                  <button class="btn primary small" id="setLibConnect" type="button">Connect &amp; save</button>
                  <span class="muted" id="setLibConnectState"></span>
                </div>
                <div class="job-err lib-source-error hidden" id="setLibConnectError"></div>
                <p class="dim">Only the card number and PIN go to Libby to check
                   sign-in. They are stored on this PC and never shown again.</p>
              </div>
              <details class="lib-source-adv">
                <summary>Advanced: paste a Libby link or library key</summary>
                <div class="row">
                  <label>Library link or key</label>
                  <div class="inline lib-source-search">
                    <input id="setLibAdvancedInput" placeholder="https://libbyapp.com/library/… or a library key" spellcheck="false" autocomplete="off">
                    <button class="btn small" id="setLibAdvancedUse" type="button">Use</button>
                  </div>
                </div>
                <div class="row">
                  <label>ILS / member-system code (optional)</label>
                  <input id="setLibAdvancedIls" value="" placeholder="only if your library lists several systems" spellcheck="false" autocomplete="off">
                </div>
              </details>
            </div>
            <div class="row">
              <label>MP3 folder</label>
              <div class="inline">
                <input id="setLibMp3" value="${esc(cfg.library.mp3Folder || '')}" style="flex:1">
                <button class="btn small" id="setLibMp3Pick">Choose…</button>
              </div>
            </div>
            <p class="dim">Search your library's Libby catalog, borrow and return
               titles, and download audiobooks as MP3. Add each library card you
               use — every library is searched together, and borrows use the card
               for that library.</p>
          </section>

          <section id="settingsHoopla">
            <h3>Hoopla</h3>
            <div class="row">
              <label>Sign-in</label>
              <div class="inline">
                <span class="tag" id="setHooplaTag">checking…</span>
                <button class="btn small" id="setHooplaOpen" type="button">Open Hoopla sign-in</button>
                <button class="linkbtn" id="setHooplaRefresh" type="button">Check again</button>
              </div>
            </div>
            <p class="dim">Hoopla opens in its own sign-in window. Choose your
               library and sign in with your card there — Hoopla remembers it.
               If your library offers Hoopla, signed-in results show what you can
               borrow; otherwise the full catalogue is still searchable.</p>
          </section>

          <section id="settingsSpotify">
            <h3>Spotify</h3>
            <div class="row">
              <label>Sign-in</label>
              <div class="inline">
                <span class="tag" id="setSpotifyTag">checking…</span>
                <button class="btn small" id="setSpotifyOpen" type="button">Open Spotify sign-in</button>
                <button class="linkbtn" id="setSpotifyRefresh" type="button">Check again</button>
              </div>
            </div>
            <div class="row two">
              <div><label>Client ID (optional)</label>
                <input id="setSpotifyId" value="${esc(cfg.spotify.clientId || '')}"
                       placeholder="Spotify app Client ID" spellcheck="false" autocomplete="off"></div>
              <div><label>Client Secret (optional)</label>
                <input id="setSpotifySecret" type="password" value="" spellcheck="false"
                       autocomplete="new-password"
                       placeholder="${cfg.spotify.hasSecret ? '•••• saved' : 'Spotify app Client Secret'}"></div>
            </div>
            <div class="row">
              <label>Market (two-letter country code)</label>
              <input id="setSpotifyMarket" value="${esc(cfg.spotify.market || 'US')}"
                     placeholder="US" maxlength="2" spellcheck="false"
                     style="max-width:120px;text-transform:uppercase">
            </div>
            <p class="dim">Press <b>Open Spotify sign-in</b> and sign in to your
               Spotify account in the window that opens — Spotify remembers it on
               this PC. That sign-in powers both Spotify search and <b>Capture</b>
               (which plays an item muted in the background and records it in real
               time into a Yoto card). Client ID/Secret are optional: setting them
               makes search use Spotify's official Web API instead of the signed-in
               web page. They never replace the sign-in needed for Capture.</p>
          </section>

          <section>
            <h3>Audio</h3>
            <div class="row two">
              <div><label>MP3 bitrate</label>
                <select id="setBitrate">
                  <option value="96k">96 kbps — smallest</option>
                  <option value="128k">128 kbps — recommended</option>
                  <option value="160k">160 kbps</option>
                  <option value="192k">192 kbps — largest</option>
                </select></div>
              <div><label>Loudness target</label>
                <select id="setLoud">
                  <option value="-16">-16 LUFS — Yoto-friendly</option>
                  <option value="-18">-18 LUFS — quieter</option>
                  <option value="-14">-14 LUFS — louder</option>
                </select></div>
            </div>
            <label class="check"><input type="checkbox" id="setNormalise" ${cfg.options.loudnorm ? 'checked' : ''}> Normalise volume while preparing</label>
            <label class="check"><input type="checkbox" id="setKeepRaw" ${cfg.options.keepRaw ? 'checked' : ''}> Keep original downloads (needs more disk)</label>
          </section>

          <section>
            <h3>Downloads</h3>
            <div class="row">
              <label>Job folder</label>
              <div class="inline">
                <input id="setJobsRoot" value="${esc(cfg.jobsRoot || '')}" readonly style="flex:1">
                <button class="btn small" id="setJobsPick">Choose…</button>
              </div>
            </div>
            <label class="check"><input type="checkbox" id="setJobsMove"> Move existing jobs into the new folder</label>
            <p class="dim">Applies after a restart. Audio never goes in the app
               folder or Program Files, so both copies keep one library.</p>
          </section>

          <section>
            <h3>Debrid</h3>
            <div class="row two">
              <div><label>TorBox API key</label>
                <input id="setTorbox" type="password" value="" spellcheck="false"
                       placeholder="${cfg.torbox && cfg.torbox.configured ? '•••• configured' : 'TorBox key'}"></div>
              <div><label>Premiumize API key</label>
                <input id="setPremiumize" type="password" value="" spellcheck="false"
                       placeholder="${cfg.premiumize && cfg.premiumize.configured ? '•••• configured' : 'Premiumize key'}"></div>
            </div>
            <div class="row">
              <label>Try first</label>
              <select id="setDebridOrder">
                <option value="torbox">TorBox, then Premiumize</option>
                <option value="premiumize">Premiumize, then TorBox</option>
              </select>
            </div>
            <div class="row">
              <label>Stremio</label>
              <div class="inline">
                <button class="linkbtn" id="setImportKeys">Import keys from Stremio</button>
                <span class="muted">reads your installed addon URLs, never writes</span>
              </div>
            </div>
            <p class="dim">A book already cached on your account downloads immediately.
               Anything else is queued on the provider and the job waits for it, then continues.</p>
          </section>

          <section>
            <h3>Torrent sites</h3>
            <div class="row two">
              <div><label>AudioBookBay user</label>
                <input id="setAbbUser" value="" spellcheck="false"
                       placeholder="${cfg.abb && cfg.abb.configured ? '•••• saved' : 'optional'}"></div>
              <div><label>Password</label>
                <input id="setAbbPass" type="password" value="" spellcheck="false"
                       placeholder="${cfg.abb && cfg.abb.configured ? '•••• saved' : 'optional'}"></div>
            </div>
            <div class="row">
              <label>ABB domain</label>
              <input id="setAbbDomain" value="${esc((cfg.abb && cfg.abb.domain) || '')}"
                     placeholder="auto — audiobookbay.lu" spellcheck="false">
            </div>
            <div class="row two">
              <div><label>MAM user</label>
                <input id="setMamUser" value="" spellcheck="false"
                       placeholder="${cfg.mam && cfg.mam.configured ? '•••• saved' : 'optional'}"></div>
              <div><label>Password</label>
                <input id="setMamPass" type="password" value="" spellcheck="false"
                       placeholder="${cfg.mam && cfg.mam.configured ? '•••• saved' : 'optional'}"></div>
            </div>
            <div class="row">
              <label>MAM PIN</label>
              <input id="setMamPin" type="password" value="" spellcheck="false"
                     placeholder="only if 2FA is on">
            </div>
            <p class="dim">Both optional: AudioBookBay searches without an account
               (members-only posts need the login); MyAnonamouse is member-only.</p>
          </section>

          <section>
            <h3>Epic! library</h3>
            <div class="row two">
              <div><label>Email</label>
                <input id="setEpicEmail" value="${esc(cfg.epic.email || '')}" spellcheck="false"
                       placeholder="you@example.com"></div>
              <div><label>Password</label>
                <input id="setEpicPass" type="password" value="" spellcheck="false"
                       placeholder="${cfg.epic.hasPassword ? '•••• saved' : 'password'}"></div>
            </div>
            <p class="dim">A kids' subscription library: audiobooks and read-to-me
               picture books. Search and every download use this login; it is
               stored with your other accounts, outside the project folder.</p>
          </section>

          <section>
            <h3>YouTube</h3>
            <div class="row two">
              <div><label>Account</label>
                <input id="setYtEmail" value="${esc(cfg.youtube.email || '')}" spellcheck="false"
                       placeholder="you@gmail.com"></div>
              <div><label>Password</label>
                <input id="setYtPass" type="password" value="" spellcheck="false"
                       placeholder="${cfg.youtube.hasPassword ? '•••• saved' : 'password'}"></div>
            </div>
            <div class="row two">
              <div><label>Backup password</label>
                <input id="setYtPassAlt" type="password" value="" spellcheck="false"
                       placeholder="${cfg.youtube.hasPassword ? '•••• saved' : 'optional'}"></div>
              <div><label>Cookies file</label>
                <div class="inline">
                  <input id="setYtCookies" value="${esc(cfg.youtube.cookiesFile || '')}"
                         placeholder="cookies.txt (optional)" spellcheck="false" style="flex:1">
                  <button class="btn small" id="setYtCookiesPick">Choose…</button>
                </div></div>
            </div>
            <div class="row two">
              <div><label>Read cookies from</label>
                <select id="setYtBrowser">
                  <option value="">Off</option>
                  <option value="chrome">Chrome</option>
                  <option value="edge">Edge</option>
                  <option value="brave">Brave</option>
                  <option value="firefox">Firefox</option>
                </select></div>
              <div><label>Browser profile</label>
                <input id="setYtProfile" value="${esc(cfg.youtube.cookiesProfile || '')}"
                       placeholder="Default" spellcheck="false"></div>
            </div>
            <div class="row">
              <label>Sign-in</label>
              <div class="inline">
                <button class="linkbtn" id="setYtTest">Test sign-in</button>
                <span class="muted" id="setYtState">checking…</span>
              </div>
            </div>
            <p class="dim">Saved outside the project folder (never in the repo or on
               GitHub). YouTube refuses password sign-in from desktop tools, so this
               account identifies you but public videos download signed out. For
               private or age-restricted videos, export a <b>cookies.txt</b> from a
               browser signed in as this account — or point at Chrome while it is
               closed.</p>
          </section>

          <section id="settingsHelp">
            <h3>Help &amp; feedback</h3>
            <label class="check"><input type="checkbox" id="setDiagAuto" ${cfg.diagnostics.enabled ? 'checked' : ''}>
              Send diagnostics automatically when an error happens</label>
            <div class="row two">
              <div><label>Report type</label>
                <select id="diagCategory">
                  <option value="bug">Bug report</option>
                  <option value="feedback">Feedback or feature request</option>
                </select></div>
              <div><label>Report button</label>
                <div class="inline"><span class="tag good" id="diagRelayTag">${cfg.diagnostics.relayConfigured ? 'Relay ready' : 'GitHub issue'}</span></div></div>
            </div>
            <div class="row">
              <label>What happened?</label>
              <textarea id="diagMessage" rows="3" maxlength="4000"
                        placeholder="Describe the bug or feedback. Do not include card numbers, PINs, or passwords."></textarea>
            </div>
            <div class="inline lib-diag-actions">
              <button class="btn primary small" id="diagSend" type="button">Send report</button>
              <button class="btn small" id="diagPreview" type="button">Preview</button>
              <button class="btn small" id="diagCopy" type="button">Copy report</button>
              <button class="linkbtn" id="diagIssues" type="button">Open GitHub issues</button>
            </div>
            <div class="muted lib-diag-state" id="diagState"></div>
            <pre id="diagPreviewBox" class="lib-diag-preview hidden"></pre>
            <details class="lib-source-adv">
              <summary>Advanced: report relay URL</summary>
              <div class="row">
                <label>Relay base URL</label>
                <input id="diagRelayUrl" value="${esc(cfg.diagnostics.relayUrl || '')}"
                       placeholder="uses the built-in relay when blank" spellcheck="false">
              </div>
              <p class="dim">Leave blank to use the built-in relay. A self-hosted
                 Cloudflare Worker lives in the <code>relay/</code> folder of the
                 project; its URL and GitHub token stay out of this app.</p>
            </details>
            <p class="dim"><b>Send report</b> opens a GitHub issue with a short
               summary prefilled and copies the full redacted report to your
               clipboard to paste in — no account setup or token needed. Reports
               are redacted before they leave this PC: no card numbers, PINs,
               tokens, API keys, emails, library names, titles or local paths.
               Automatic reports are off by default.</p>
          </section>

          <section>
            <h3>API keys</h3>
            <div class="row">
              <label>DeepSeek</label>
              <input id="setDeepseek" type="password" value="" spellcheck="false"
                     placeholder="${cfg.deepseek.configured ? '•••• configured' : 'sk-…'}">
            </div>
            <div class="row">
              <label>Contact email</label>
              <input id="setArchiveEmail" value="${esc(cfg.archive.contactEmail || '')}"
                     placeholder="used in the archive.org User-Agent" spellcheck="false">
            </div>
          </section>
        </div>`,
      footer: `<button class="btn primary" id="setSave">Save settings</button>
               <button class="btn" data-close>Cancel</button>`,
    });

    /* ---- Library sources: Libby lookup + connect, Hoopla sign-in ---- */
    const root = modal.root;
    const applyConfig = (next) => {
      if (!next) return;
      S.config = next;
      renderHint();
      document.dispatchEvent(new CustomEvent('ym:config', { detail: next }));
    };
    const libSources = () => {
      const lib = (S.config && S.config.library) || {};
      return Array.isArray(lib.sources) ? lib.sources : [];
    };
    const libStatus = new Map();
    const libState = { selected: null, existing: null, results: [], ils: '' };
    const sourceError = (message) => {
      const box = $('#setLibConnectError', root);
      if (!box) return;
      if (!message) { box.classList.add('hidden'); box.textContent = ''; return; }
      box.textContent = message;
      box.classList.remove('hidden');
    };
    const renderLibbyList = () => {
      const box = $('#setLibbyList', root);
      if (!box) return;
      const sources = libSources();
      if (!sources.length) {
        box.innerHTML = '<p class="dim lib-source-empty">No Libby libraries yet. Search for your local library below.</p>';
        return;
      }
      box.innerHTML = sources.map((source) => {
        const st = libStatus.get(source.slug) || {};
        const err = String(st.error || '');
        const ready = !!(source.hasCard && source.hasPin);
        const tag = err
          ? `<span class="tag warn" title="${esc(err)}">Needs attention</span>`
          : (ready ? '<span class="tag good">Connected</span>' : '<span class="tag">Card needed</span>');
        return `<div class="lib-source-row" data-slug="${esc(source.slug)}">
          <div class="lib-source-info">
            <b>${esc(st.name || source.name || source.slug)}</b>
            <span class="muted">${esc(source.slug)}</span>
            ${err ? `<span class="job-err">${esc(err)}</span>` : ''}
          </div>
          <div class="lib-source-row-actions">
            ${tag}
            ${ready ? `<button class="linkbtn" type="button" data-lib-reconnect="${esc(source.slug)}">Reconnect</button>` : ''}
            <button class="linkbtn" type="button" data-lib-remove="${esc(source.slug)}">Remove</button>
          </div>
        </div>`;
      }).join('');
    };
    const loadLibbyStatus = () => api('/api/libby/status').then((data) => {
      libStatus.clear();
      for (const row of (data && data.libraries) || []) libStatus.set(row.slug, row);
      renderLibbyList();
    }).catch(() => {});
    const hideConnect = () => {
      const form = $('#setLibConnectForm', root);
      if (form) form.classList.add('hidden');
      libState.selected = null;
      libState.existing = null;
      libState.ils = '';
    };
    const renderLibResults = (results) => {
      const box = $('#setLibResults', root);
      if (!box) return;
      libState.results = results || [];
      if (!libState.results.length) {
        box.innerHTML = '<p class="dim lib-source-note">No libraries matched. Try a city or ZIP, or use Advanced to paste a Libby link.</p>';
        return;
      }
      box.innerHTML = libState.results.map((item, index) => {
        const where = (item.locations || []).slice(0, 3).join(' · ');
        return `<button class="lib-source-result" type="button" data-lib-pick="${index}">
          <span class="lib-source-result-main"><b>${esc(item.name || item.slug)}</b>
            ${where ? `<span class="muted">${esc(where)}</span>` : ''}</span>
          <span class="muted lib-source-key">${esc(item.slug)}</span>
        </button>`;
      }).join('');
    };
    const showConnect = (item, opts) => {
      const options = (opts && opts.options) || [];
      const existing = libSources().find((s) => s.slug === item.slug) || null;
      libState.selected = { slug: item.slug, name: item.name || item.slug };
      libState.existing = existing;
      libState.ils = (opts && opts.ils) || '';
      $('#setLibPickedName', root).textContent = item.name || item.slug;
      $('#setLibPickedSlug', root).textContent = '(' + item.slug + ')';
      const card = $('#setLibCard', root);
      const pin = $('#setLibPin', root);
      card.value = '';
      pin.value = '';
      card.placeholder = existing && existing.hasCard ? '•••• saved' : 'card number';
      pin.placeholder = existing && existing.hasPin ? '•••• saved' : 'PIN';
      const row = $('#setLibIlsRow', root);
      const sel = $('#setLibIls', root);
      if (options.length) {
        sel.innerHTML = options.map((o) => `<option value="${esc(o.ils)}">${esc(o.displayName || o.ils)}</option>`).join('');
        if (opts && opts.ils) sel.value = opts.ils;
        row.classList.remove('hidden');
      } else {
        sel.innerHTML = '';
        row.classList.add('hidden');
      }
      sourceError('');
      $('#setLibConnectState', root).textContent = '';
      $('#setLibConnect', root).textContent = existing ? 'Reconnect & save' : 'Connect & save';
      $('#setLibConnectForm', root).classList.remove('hidden');
      $('#setLibResults', root).innerHTML = '';
    };
    const searchLibraries = async () => {
      const input = $('#setLibSearch', root);
      const btn = $('#setLibSearchBtn', root);
      const q = input ? input.value.trim() : '';
      if (!q) { YM.toast('Type a library name, city, or ZIP', 'err', 2200); if (input) input.focus(); return; }
      if (btn) { btn.disabled = true; btn.textContent = 'Searching…'; }
      hideConnect();
      try {
        const data = await api('/api/libby/libraries?q=' + encodeURIComponent(q));
        renderLibResults(data.results || []);
      } catch (err) {
        renderLibResults([]);
        const box = $('#setLibResults', root);
        if (box) box.innerHTML = `<p class="job-err lib-source-note">${esc(err.message)}</p>`;
      } finally {
        if (btn) { btn.disabled = false; btn.textContent = 'Search'; }
      }
    };
    const afterLibraryChange = async (next) => {
      libraryDirty = true;
      applyConfig(next || await api('/api/config'));
      await loadLibbyStatus();
      refreshHooplaStatus();
    };
    const connectSelected = async () => {
      if (!libState.selected) return;
      const btn = $('#setLibConnect', root);
      const stateEl = $('#setLibConnectState', root);
      const card = $('#setLibCard', root).value.trim();
      const pin = $('#setLibPin', root).value.trim();
      const existing = libState.existing;
      if ((!card && !(existing && existing.hasCard))
          || (!pin && !(existing && existing.hasPin))) {
        sourceError('Enter the card number and PIN for this library.');
        return;
      }
      const ilsSel = $('#setLibIls', root);
      const ils = (ilsSel && !$('#setLibIlsRow', root).classList.contains('hidden') && ilsSel.value)
        || libState.ils || '';
      sourceError('');
      if (btn) { btn.disabled = true; btn.textContent = 'Connecting…'; }
      if (stateEl) stateEl.textContent = 'Checking with Libby…';
      try {
        const result = await api('/api/libby/connect', {
          method: 'POST',
          body: JSON.stringify({
            slug: libState.selected.slug,
            name: libState.selected.name || '',
            cardNumber: card,
            pin,
            ils,
          }),
        });
        libState.selected = null;
        libState.existing = null;
        hideConnect();
        const search = $('#setLibSearch', root);
        if (search) search.value = '';
        renderLibResults([]);
        await afterLibraryChange(await api('/api/config'));
        YM.toast((result.source && result.source.name ? result.source.name : 'Library') + ' connected', 'good', 2600);
      } catch (err) {
        const data = (err && err.data) || {};
        if (data.needsIls && data.options && data.options.length && libState.selected) {
          showConnect(libState.selected, { options: data.options, ils });
          sourceError(err.message || 'Choose your library system.');
        } else {
          sourceError(err.message || 'Could not connect that library.');
        }
      } finally {
        if (btn) {
          btn.disabled = false;
          btn.textContent = libState.existing ? 'Reconnect & save' : 'Connect & save';
        }
        if (stateEl) stateEl.textContent = '';
      }
    };
    const reconnectSource = async (slug) => {
      const source = libSources().find((s) => s.slug === slug);
      if (!source) return;
      const st = libStatus.get(slug) || {};
      try {
        await api('/api/libby/connect', {
          method: 'POST',
          body: JSON.stringify({ slug, name: st.name || source.name || '', ils: source.ils || '' }),
        });
        await afterLibraryChange(await api('/api/config'));
        YM.toast((st.name || source.name || slug) + ' reconnected', 'good', 2400);
      } catch (err) {
        const data = (err && err.data) || {};
        if (data.needsIls && data.options && data.options.length) {
          showConnect({ slug, name: st.name || source.name || slug },
            { options: data.options, ils: source.ils || '' });
          sourceError(err.message || 'Choose your library system.');
        } else {
          YM.toast(err.message || 'Could not reconnect that library.', 'err', 4200);
        }
      }
    };
    const removeSource = async (slug) => {
      const source = libSources().find((s) => s.slug === slug) || { slug };
      const st = libStatus.get(slug) || {};
      const label = st.name || source.name || slug;
      const ok = await confirmDialog({
        title: 'Remove this library?',
        body: `<p>Remove <b>${esc(label)}</b> from Michael Yoto Maker?</p>
               <p class="dim">Its saved card number and PIN will be deleted from this PC. Loans and holds already on your Libby account are not affected.</p>`,
        confirm: 'Remove library',
      });
      if (!ok) return;
      try {
        const result = await api('/api/libby/source/remove', {
          method: 'POST', body: JSON.stringify({ slug }),
        });
        await afterLibraryChange(await api('/api/config'));
        YM.toast(label + ' removed', '', 2200);
      } catch (err) {
        YM.toast(err.message || 'Could not remove that library.', 'err', 4200);
      }
    };
    const refreshHooplaStatus = () => {
      const tag = $('#setHooplaTag', root);
      if (!tag) return Promise.resolve();
      return api('/api/hoopla/status').then((st) => {
        const saved = !!(st && st.profileSaved);
        const ready = !!(st && st.configured);
        tag.className = 'tag' + (ready ? ' good' : '');
        tag.textContent = ready ? 'Sign-in profile saved' : (saved ? 'Sign-in not finished' : 'Not set up');
        tag.title = ready
          ? 'Hoopla will use this saved browser profile on this PC.'
          : 'Open the Hoopla window, choose your library, and sign in with your card.';
      }).catch(() => {
        tag.className = 'tag';
        tag.textContent = 'unavailable';
      });
    };
    const refreshSpotifyStatus = () => {
      const tag = $('#setSpotifyTag', root);
      if (!tag) return Promise.resolve();
      return api('/api/spotify/status').then((st) => {
        const signed = !!(st && st.signedIn);
        const saved = !!(st && st.profileSaved);
        tag.className = 'tag' + (signed ? ' good' : '');
        tag.textContent = signed ? 'Signed in' : (saved ? 'Sign-in not finished' : 'Not signed in');
        tag.title = signed
          ? 'Spotify search and Capture will use this saved browser profile on this PC.'
          : 'Open the Spotify window and sign in with your Spotify account.';
      }).catch(() => {
        tag.className = 'tag';
        tag.textContent = 'unavailable';
      });
    };

    const libList = $('#setLibbyList', root);
    if (libList) libList.addEventListener('click', (e) => {
      const reconnect = e.target.closest('[data-lib-reconnect]');
      if (reconnect) { reconnectSource(reconnect.dataset.libReconnect); return; }
      const remove = e.target.closest('[data-lib-remove]');
      if (remove) removeSource(remove.dataset.libRemove);
    });
    const libSearchBtn = $('#setLibSearchBtn', root);
    if (libSearchBtn) libSearchBtn.addEventListener('click', searchLibraries);
    const libSearchInput = $('#setLibSearch', root);
    if (libSearchInput) libSearchInput.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') { e.preventDefault(); searchLibraries(); }
    });
    const libResultsBox = $('#setLibResults', root);
    if (libResultsBox) libResultsBox.addEventListener('click', (e) => {
      const pick = e.target.closest('[data-lib-pick]');
      if (!pick) return;
      const item = libState.results[Number(pick.dataset.libPick)];
      if (item) showConnect(item);
    });
    const libPickChange = $('#setLibPickChange', root);
    if (libPickChange) libPickChange.addEventListener('click', () => {
      hideConnect();
      renderLibResults(libState.results);
    });
    const libConnectBtn = $('#setLibConnect', root);
    if (libConnectBtn) libConnectBtn.addEventListener('click', connectSelected);
    const libAdvancedUse = $('#setLibAdvancedUse', root);
    if (libAdvancedUse) libAdvancedUse.addEventListener('click', async () => {
      const raw = $('#setLibAdvancedInput', root).value.trim();
      if (!raw) { YM.toast('Paste a Libby link or library key first', 'err', 2200); return; }
      const btn = libAdvancedUse;
      btn.disabled = true;
      btn.textContent = 'Looking…';
      hideConnect();
      try {
        const data = await api('/api/libby/libraries?q=' + encodeURIComponent(raw));
        const results = data.results || [];
        libState.results = results;
        if (!results.length) {
          renderLibResults([]);
          const box = $('#setLibResults', root);
          if (box) box.innerHTML = '<p class="job-err lib-source-note">No library found for that link or key.</p>';
          return;
        }
        if (results.length === 1) {
          showConnect(results[0], { ils: $('#setLibAdvancedIls', root).value.trim() });
        } else {
          renderLibResults(results);
        }
      } catch (err) {
        renderLibResults([]);
        const box = $('#setLibResults', root);
        if (box) box.innerHTML = `<p class="job-err lib-source-note">${esc(err.message)}</p>`;
      } finally {
        btn.disabled = false;
        btn.textContent = 'Use';
      }
    });
    const hooplaOpen = $('#setHooplaOpen', root);
    if (hooplaOpen) hooplaOpen.addEventListener('click', async () => {
      await openHooplaWindow('https://www.hoopladigital.com/');
      YM.toast('Sign in inside the Hoopla window, then click Check again', '', 4200);
    });
    const hooplaRefresh = $('#setHooplaRefresh', root);
    if (hooplaRefresh) hooplaRefresh.addEventListener('click', refreshHooplaStatus);
    const spotifyOpen = $('#setSpotifyOpen', root);
    if (spotifyOpen) spotifyOpen.addEventListener('click', async () => {
      await openSpotifyWindow('https://open.spotify.com/');
      YM.toast('Sign in inside the Spotify window, then click Check again', '', 4200);
    });
    const spotifyRefresh = $('#setSpotifyRefresh', root);
    if (spotifyRefresh) spotifyRefresh.addEventListener('click', refreshSpotifyStatus);

    renderLibbyList();
    loadLibbyStatus();
    refreshHooplaStatus();
    refreshSpotifyStatus();

    /* ---- Help & feedback: redacted report, preview/copy, relay send ---- */
    const diagBox = $('#diagPreviewBox', root);
    const diagStateEl = $('#diagState', root);
    const diagSendBtn = $('#diagSend', root);
    const diagSetState = (message) => {
      if (diagStateEl) diagStateEl.textContent = message || '';
    };
    const diagPayload = () => ({
      category: ($('#diagCategory', root) || {}).value || 'bug',
      message: ($('#diagMessage', root) || {}).value || '',
      client: (window.YM.Diagnostics && YM.Diagnostics.snapshot)
        ? YM.Diagnostics.snapshot() : {},
    });
    const diagBuild = async () => {
      const data = await api('/api/diagnostics/report', {
        method: 'POST', body: JSON.stringify(diagPayload()),
      });
      if (diagBox) {
        diagBox.textContent = data.title + '\n\n' + (data.markdown || data.body || '');
        diagBox.classList.remove('hidden');
      }
      return data;
    };
    const copyDiag = async (text) => {
      try {
        if (navigator.clipboard && navigator.clipboard.writeText) {
          await navigator.clipboard.writeText(text);
          return true;
        }
      } catch (err) { /* fall through */ }
      try {
        const ta = document.createElement('textarea');
        ta.value = text;
        ta.style.position = 'fixed';
        ta.style.opacity = '0';
        document.body.appendChild(ta);
        ta.select();
        const ok = document.execCommand('copy');
        ta.remove();
        return ok;
      } catch (err) { return false; }
    };
    const diagPreviewBtn = $('#diagPreview', root);
    if (diagPreviewBtn) diagPreviewBtn.addEventListener('click', async () => {
      diagPreviewBtn.disabled = true;
      diagSetState('Building preview…');
      try {
        await diagBuild();
        diagSetState('Preview only — nothing has been sent.');
      } catch (err) {
        diagSetState(err.message || 'Could not build the report.');
      } finally {
        diagPreviewBtn.disabled = false;
      }
    });
    const diagCopyBtn = $('#diagCopy', root);
    if (diagCopyBtn) diagCopyBtn.addEventListener('click', async () => {
      diagCopyBtn.disabled = true;
      diagSetState('Building report…');
      try {
        const data = await diagBuild();
        const ok = await copyDiag(data.title + '\n\n' + (data.markdown || data.body || ''));
        diagSetState(ok ? 'Report copied — paste it into a GitHub issue.'
          : 'Could not copy automatically — use Preview to select the text.');
      } catch (err) {
        diagSetState(err.message || 'Could not build the report.');
      } finally {
        diagCopyBtn.disabled = false;
      }
    });
    const diagShowIssue = (href, note, tail) => {
      if (!diagStateEl) return;
      diagStateEl.textContent = '';
      if (note) diagStateEl.appendChild(document.createTextNode(note + ' '));
      if (/^https?:\/\//i.test(String(href || ''))) {
        const link = document.createElement('a');
        link.href = href;
        link.target = '_blank';
        link.rel = 'noopener';
        link.className = 'linkbtn';
        link.textContent = 'Open GitHub issue';
        diagStateEl.appendChild(link);
        if (tail) diagStateEl.appendChild(document.createTextNode(' ' + tail));
      } else if (tail) {
        diagStateEl.appendChild(document.createTextNode(tail));
      }
    };
    const openGithubIssue = async (popup) => {
      const data = await api('/api/diagnostics/issue', {
        method: 'POST', body: JSON.stringify(diagPayload()),
      });
      const copied = await copyDiag(data.markdown || '');
      const href = /^https?:\/\//i.test(String(data.issueUrl || '')) ? data.issueUrl : '';
      if (popup && href) {
        try { popup.opener = null; popup.location.href = href; } catch (err) { /* show link below */ }
      } else if (href) {
        const opened = window.open(href, '_blank', 'noopener');
        if (!opened) popup = null;
      }
      diagShowIssue(href,
        'Opened a prefilled GitHub issue.',
        copied
          ? 'Full report copied — paste it into the issue, then press Submit new issue.'
          : 'Paste the report if you have it, then press Submit new issue.');
    };
    if (diagSendBtn) diagSendBtn.addEventListener('click', async () => {
      diagSendBtn.disabled = true;
      const diagNow = (S.config && S.config.diagnostics) || {};
      let popup = null;
      diagSetState('Preparing report…');
      try {
        if (diagNow.relayConfigured) {
          try {
            const result = await api('/api/diagnostics/send', {
              method: 'POST', body: JSON.stringify(diagPayload()),
            });
            diagShowIssue(result.issueUrl, 'Report sent.', '');
            applyConfig(await api('/api/config'));
            return;
          } catch (relayErr) { /* fall back to the free GitHub-issue path */ }
        }
        popup = window.open('about:blank', '_blank');
        await openGithubIssue(popup);
      } catch (err) {
        if (popup) { try { popup.close(); } catch (e) { /* ignore */ } }
        diagSetState(err.message || 'Could not prepare the report.');
      } finally {
        diagSendBtn.disabled = false;
      }
    });
    const diagIssuesBtn = $('#diagIssues', root);
    if (diagIssuesBtn) diagIssuesBtn.addEventListener('click', () => {
      const url = (S.config && S.config.diagnostics && S.config.diagnostics.githubIssuesUrl)
        || 'https://github.com/michaeljdraper22-sketch/michael-yoto-maker/issues/new/choose';
      window.open(url, '_blank', 'noopener');
    });

    const bitrate = $('#setBitrate', modal.root);
    if (bitrate) bitrate.value = cfg.options.mp3Bitrate || '128k';
    const loud = $('#setLoud', modal.root);
    if (loud) loud.value = String(cfg.options.loudnormTarget || -16);
    const orderSel = $('#setDebridOrder', modal.root);
    const orderFirst = ((cfg.debrid && cfg.debrid.providerOrder) || ['torbox'])[0];
    if (orderSel) orderSel.value = orderFirst === 'premiumize' ? 'premiumize' : 'torbox';

    // YouTube account + cookies. The account was saved outside the project
    // folder; this dialog only ever shows placeholders for the passwords.
    const ytBrowser = $('#setYtBrowser', modal.root);
    if (ytBrowser) ytBrowser.value = cfg.youtube.cookiesFromBrowser || '';
    const ytState = $('#setYtState', modal.root);
    api('/api/youtube/status').then((data) => {
      if (!ytState) return;
      const bits = [];
      if (data.ytdlp && data.ytdlp.available) bits.push('yt-dlp ' + data.ytdlp.version);
      else bits.push((data.ytdlp && data.ytdlp.error) || 'yt-dlp missing');
      if (data.auth && data.auth.mode === 'none') {
        bits.push('public videos only');
      } else if (data.auth) {
        bits.push(data.auth.mode === 'browser' ? 'browser cookies' : 'cookies file');
      }
      ytState.textContent = bits.join(' · ');
    }).catch(() => { if (ytState) ytState.textContent = ''; });

    const ytCookiesPick = $('#setYtCookiesPick', modal.root);
    if (ytCookiesPick) ytCookiesPick.addEventListener('click', async () => {
      ytCookiesPick.disabled = true;
      try {
        const picked = await api('/api/youtube/cookies', { method: 'POST', body: '{}' });
        if (!picked.cancelled && picked.path) {
          $('#setYtCookies', modal.root).value = picked.path;
        }
      } catch (err) {
        YM.toast(err.message, 'err', 4200);
      } finally {
        ytCookiesPick.disabled = false;
      }
    });

    const ytTest = $('#setYtTest', modal.root);
    if (ytTest) ytTest.addEventListener('click', async () => {
      ytTest.disabled = true;
      ytTest.textContent = 'Checking…';
      if (ytState) ytState.textContent = '';
      try {
        const result = await api('/api/youtube/auth', { method: 'POST', body: '{}' });
        if (ytState) {
          if (result.error) {
            ytState.innerHTML = `<span class="job-err">${esc(result.error)}</span>`;
          } else if (result.mode === 'none') {
            ytState.textContent = 'No cookies configured — public videos still work.';
          } else {
            ytState.textContent = result.signedIn
              ? 'Signed in as ' + (result.email || 'your account') + '.'
              : 'Cookies loaded, but YouTube reported no session.';
          }
        }
      } catch (err) {
        if (ytState) ytState.innerHTML = `<span class="job-err">${esc(err.message)}</span>`;
      } finally {
        ytTest.disabled = false;
        ytTest.textContent = 'Test sign-in';
      }
    });

    const pickMp3 = $('#setLibMp3Pick', modal.root);
    if (pickMp3) pickMp3.addEventListener('click', async () => {
      pickMp3.disabled = true;
      try {
        const picked = await api('/api/folder/pick', { method: 'POST', body: '{}' });
        if (!picked.cancelled && picked.path) {
          $('#setLibMp3', modal.root).value = picked.path;
        }
      } catch (err) {
        YM.toast(err.message, 'err', 4200);
      } finally {
        pickMp3.disabled = false;
      }
    });

    const pickFolder = $('#setJobsPick', modal.root);
    if (pickFolder) pickFolder.addEventListener('click', async () => {
      pickFolder.disabled = true;
      try {
        const picked = await api('/api/folder/pick', { method: 'POST', body: '{}' });
        if (!picked.cancelled && picked.path) {
          const out = await api('/api/jobs/root', {
            method: 'POST',
            body: JSON.stringify({
              path: picked.path,
              move: !!$('#setJobsMove', modal.root).checked,
            }),
          });
          $('#setJobsRoot', modal.root).value = out.jobsRoot;
          S.config = await api('/api/config');
          YM.toast(out.restart
            ? 'Folder saved — restart Michael Yoto Maker to use it'
            : 'Folder unchanged', 'good', 4000);
        }
      } catch (err) {
        YM.toast(err.message, 'err', 4200);
      } finally {
        pickFolder.disabled = false;
      }
    });

    const importBtn = $('#setImportKeys', modal.root);
    if (importBtn) importBtn.addEventListener('click', async () => {
      importBtn.disabled = true;
      importBtn.textContent = 'Looking…';
      try {
        S.config = await api('/api/keys/import', { method: 'POST', body: '{}' });
        const found = (S.config.discovered || []).join(', ');
        YM.toast(found ? 'Found debrid keys for ' + found : 'No debrid keys found in Stremio',
          found ? 'good' : '', 3600);
        modal.close();
        openSettings();
        if (S.results) runSearch(S.query);
      } catch (err) {
        YM.toast(err.message, 'err', 4200);
        importBtn.disabled = false;
        importBtn.textContent = 'Import keys from Stremio';
      }
    });

    const connectBtn = $('#setYotoIn', modal.root);
    if (connectBtn) connectBtn.addEventListener('click', async () => {
      modal.close();
      await connectYoto();
    });
    const outBtn = $('#setYotoOut', modal.root);
    if (outBtn) outBtn.addEventListener('click', async () => {
      await api('/api/yoto/disconnect', { method: 'POST', body: '{}' });
      modal.close();
      await refreshConfig();
      if (YM.Shell) {
        await YM.Shell.loadConfig();
        YM.Shell.state.yotoCards = null;
        YM.Shell.state.yotoError = null;
      }
      YM.toast('Yoto disconnected', '', 2200);
    });

    $('#setSave', modal.root).addEventListener('click', async () => {
      const patch = {
        yoto: {
          clientId: $('#setYotoClient', modal.root).value.trim(),
          callbackUrl: $('#setYotoCallback', modal.root).value.trim(),
        },
        library: {
          mp3Folder: $('#setLibMp3', modal.root).value.trim(),
        },
        diagnostics: {
          enabled: $('#setDiagAuto', modal.root).checked,
          relayUrl: $('#diagRelayUrl', modal.root).value.trim(),
        },
        archive: { contactEmail: $('#setArchiveEmail', modal.root).value.trim() },
        options: {
          mp3Bitrate: $('#setBitrate', modal.root).value,
          loudnorm: $('#setNormalise', modal.root).checked,
          loudnormTarget: Number($('#setLoud', modal.root).value),
          keepRaw: $('#setKeepRaw', modal.root).checked,
        },
      };
      const key = $('#setDeepseek', modal.root).value.trim();
      if (key) patch.deepseek = { apiKey: key };

      // Debrid: only submit keys that were typed (a blank box means
      // "unchanged", never "erase the saved key").
      const torbox = $('#setTorbox', modal.root).value.trim();
      const premiumize = $('#setPremiumize', modal.root).value.trim();
      if (torbox) patch.torbox = { apiKey: torbox };
      if (premiumize) patch.premiumize = { apiKey: premiumize };
      patch.debrid = {
        providerOrder: $('#setDebridOrder', modal.root).value === 'premiumize'
          ? ['premiumize', 'torbox'] : ['torbox', 'premiumize'],
      };

      // Torrent-site accounts. Same rule: blanks are not changes.
      patch.abb = { domain: $('#setAbbDomain', modal.root).value.trim() };
      const abbUser = $('#setAbbUser', modal.root).value.trim();
      const abbPass = $('#setAbbPass', modal.root).value.trim();
      if (abbUser) patch.abb.username = abbUser;
      if (abbPass) patch.abb.password = abbPass;
      patch.mam = {};
      const mamUser = $('#setMamUser', modal.root).value.trim();
      const mamPass = $('#setMamPass', modal.root).value.trim();
      const mamPin = $('#setMamPin', modal.root).value.trim();
      if (mamUser) patch.mam.username = mamUser;
      if (mamPass) patch.mam.password = mamPass;
      if (mamPin) patch.mam.pin = mamPin;

      // Epic! account: blanks never erase a saved password.
      patch.epic = { email: $('#setEpicEmail', modal.root).value.trim() };
      const epicPass = $('#setEpicPass', modal.root).value.trim();
      if (epicPass) patch.epic.password = epicPass;

      // YouTube: the account is stored local-only; blanks never erase a
      // saved password (the field shows a placeholder instead).
      patch.youtube = {
        email: $('#setYtEmail', modal.root).value.trim(),
        cookiesFile: $('#setYtCookies', modal.root).value.trim(),
        cookiesFromBrowser: $('#setYtBrowser', modal.root).value,
        cookiesProfile: $('#setYtProfile', modal.root).value.trim(),
      };
      const ytPass = $('#setYtPass', modal.root).value.trim();
      const ytPassAlt = $('#setYtPassAlt', modal.root).value.trim();
      if (ytPass) patch.youtube.password = ytPass;
      if (ytPassAlt) patch.youtube.passwordAlt = ytPassAlt;

      // Spotify catalogue search: blanks never erase a saved Client Secret.
      const spotifyId = $('#setSpotifyId', modal.root).value.trim();
      const spotifySecret = $('#setSpotifySecret', modal.root).value.trim();
      const spotifyMarket = ($('#setSpotifyMarket', modal.root).value.trim().toUpperCase() || 'US');
      patch.spotify = { clientId: spotifyId, market: spotifyMarket };
      if (spotifySecret) patch.spotify.clientSecret = spotifySecret;
      if (spotifyId !== String(cfg.spotify.clientId || '')
          || !!spotifySecret
          || spotifyMarket !== String(cfg.spotify.market || 'US').toUpperCase()) {
        spotifyDirty = true;
      }

      try {
        applyConfig(await api('/api/config', { method: 'POST', body: JSON.stringify(patch) }));
        modal.close();
        YM.toast('Settings saved', 'good', 2200);
      } catch (err) {
        YM.toast(err.message, 'err', 4200);
      }
    });

    if (section) {
      const targetSel = section === 'hoopla' ? '#settingsHoopla'
        : (section === 'help' ? '#settingsHelp'
          : (section === 'spotify' ? '#settingsSpotify' : '#settingsLibrary'));
      const target = $(targetSel, root);
      if (target) setTimeout(() => {
        try { target.scrollIntoView({ block: 'start' }); } catch (err) { /* ignore */ }
        if (section === 'library') {
          const search = $('#setLibSearch', root);
          if (search) try { search.focus({ preventScroll: true }); } catch (err) { /* ignore */ }
        }
      }, 0);
    }
  }

  function confirmDialog(opts) {
    return new Promise((resolve) => {
      let settled = false;
      const modal = YM.UI.modal({
        title: opts.title,
        body: opts.body || '',
        footer: `<button class="btn primary" id="cfYes">${esc(opts.confirm || 'Continue')}</button>
                 <button class="btn" data-close>Cancel</button>`,
      });
      const finish = (value) => {
        if (settled) return;
        settled = true;
        resolve(value);
        modal.close();
      };
      $('#cfYes', modal.root).addEventListener('click', () => finish(true));
      YM.$$('[data-close]', modal.root).forEach((b) => b.addEventListener('click', () => finish(false)));
      modal.backdrop.addEventListener('click', (e) => { if (e.target === modal.backdrop) finish(false); });
    });
  }

  /* ------------------------------------------------------------------ */
  /* player                                                             */
  /* ------------------------------------------------------------------ */

  const P = {
    audio: null,
    list: [],
    index: 0,
    book: '',
    graph: null,   // Web Audio tap used by the recorder, created once per element
    rate: 1,
    lastSave: 0,
    resumePending: null,   // a position to seek to, not yet confirmed
    resumeDone: '',        // key+index already restored this load
  };

  // Sleep timer: mode 0 = off, -1 = end of chapter, N = minutes. The deadline
  // is wall-clock so a backgrounded tab still expires on time.
  const SLEEP = { mode: 0, deadline: 0, timer: 0 };

  const RATE_KEY = 'player.rate';
  const SLEEP_KEY = 'player.sleep';
  const RESUME_PREFIX = 'resume.job.';

  function prefsGet(key, fallback) {
    try { return YM.Prefs ? YM.Prefs.get(key, fallback) : fallback; } catch (err) { return fallback; }
  }

  function prefsSet(key, value) {
    try { if (YM.Prefs) YM.Prefs.set(key, value); } catch (err) { /* storage may be off */ }
  }

  // Recording state. The recorder watches the player's own output, so a clip
  // is whatever actually played — seeks, track changes and pauses included.
  const R = {
    recorder: null,
    chunks: [],
    timer: 0,
    startedAt: 0,
    item: null,
  };

  function ensureAudio() {
    if (P.audio) return P.audio;
    const a = new Audio();
    a.preload = 'metadata';
    // In the document (silently) so Chrome will expose it to Web Audio when
    // the recorder taps it.
    a.style.display = 'none';
    document.body.appendChild(a);
    a.addEventListener('loadedmetadata', () => {
      restoreResume(a, 'metadata');
      updateTransport();
    });
    // canplay is the reliable moment to seek: a seek issued during
    // loadedmetadata can be aborted by the browser, which used to leave the
    // point at 0:00 and then save that 0 over the good one.
    a.addEventListener('canplay', () => {
      restoreResume(a, 'canplay');
      updateTransport();
    });
    a.addEventListener('seeked', () => {
      const want = P.resumePending;
      if (want == null) return;
      if (Math.abs((a.currentTime || 0) - want) < 1.5) {
        P.resumePending = null;
        const item = P.list[P.index];
        P.resumeDone = `${resumeKey(item)}:${P.index}`;
      }
    });
    a.addEventListener('durationchange', updateTransport);
    a.addEventListener('timeupdate', () => {
      updateTransport();
      saveResume(false);
    });
    a.addEventListener('play', () => {
      if (P.graph && P.graph.ctx.state === 'suspended') P.graph.ctx.resume().catch(() => {});
      paintTransport();
    });
    a.addEventListener('pause', () => {
      saveResume(true);
      paintTransport();
    });
    a.addEventListener('ended', () => {
      // "Sleep at end of chapter" stops here instead of advancing.
      if (SLEEP.mode === -1) {
        setSleep(0);
        paintTransport();
        updateTransport();
        if (R.recorder && Date.now() - R.startedAt > 2000) stopRecording();
        return;
      }
      if (P.index < P.list.length - 1) {
        P.index++;
        loadCurrent();
      } else {
        clearResume();
        paintTransport();
        updateTransport();
        // End of the queue: finish the take instead of recording silence.
        // The 2 s guard stops a take that began right at the end of a track
        // from killing itself before it captured anything.
        if (R.recorder && Date.now() - R.startedAt > 2000) stopRecording();
      }
    });
    a.addEventListener('error', () => {
      if (!a.src) return;
      YM.toast('Could not play that audio', 'err', 3200);
      paintTransport();
    });
    P.audio = a;
    return a;
  }

  function mmss(seconds) {
    const total = Math.max(0, Math.floor(Number(seconds) || 0));
    const h = Math.floor(total / 3600);
    const m = Math.floor((total % 3600) / 60);
    const s = total % 60;
    return h
      ? `${h}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`
      : `${m}:${String(s).padStart(2, '0')}`;
  }

  /* ------------------------------------------------------------------ */
  /* recording                                                          */
  /* ------------------------------------------------------------------ */

  function recSupported() {
    return typeof MediaRecorder !== 'undefined'
      && typeof (window.AudioContext || window.webkitAudioContext) === 'function';
  }

  function pickRecMime() {
    const candidates = ['audio/webm;codecs=opus', 'audio/webm', 'audio/ogg;codecs=opus'];
    if (!MediaRecorder.isTypeSupported) return '';
    return candidates.find((type) => MediaRecorder.isTypeSupported(type)) || '';
  }

  /** Tap the player's element once; later takes reuse the same graph. */
  function captureGraph(a) {
    if (P.graph) return P.graph;
    const Ctx = window.AudioContext || window.webkitAudioContext;
    const ctx = new Ctx();
    const source = ctx.createMediaElementSource(a);
    const stream = ctx.createMediaStreamDestination();
    // Two destinations: the speakers (so you still hear it) and the recorder.
    source.connect(ctx.destination);
    source.connect(stream);
    P.graph = { ctx, source, stream };
    return P.graph;
  }

  function recTitle(item) {
    const now = new Date();
    const pad = (n) => String(n).padStart(2, '0');
    const clock = `${pad(now.getHours())}:${pad(now.getMinutes())}`;
    const base = (item && item.title) || P.book || 'clip';
    return `Recording — ${String(base).slice(0, 90)} (${clock})`;
  }

  function startRecording() {
    if (!recSupported()) {
      YM.toast('This browser cannot capture audio', 'err', 3200);
      return;
    }
    const item = P.list[P.index];
    if (!item) {
      YM.toast('Play something first — the recorder captures the player', '', 2800);
      return;
    }
    const a = ensureAudio();
    let graph;
    try {
      graph = captureGraph(a);
    } catch (err) {
      YM.toast('Could not tap the player audio — reload the panel', 'err', 3600);
      return;
    }
    // The click is the gesture that lets the context run.
    if (graph.ctx.state === 'suspended') graph.ctx.resume().catch(() => {});

    const mime = pickRecMime();
    let recorder;
    try {
      recorder = new MediaRecorder(
        graph.stream.stream,
        mime ? { mimeType: mime, audioBitsPerSecond: 128000 } : {}
      );
    } catch (err) {
      YM.toast('The recorder could not start', 'err', 3200);
      return;
    }

    R.recorder = recorder;
    R.chunks = [];
    R.item = item;
    R.startedAt = Date.now();
    recorder.addEventListener('dataavailable', (e) => {
      if (e.data && e.data.size) R.chunks.push(e.data);
    });
    recorder.addEventListener('stop', finishRecording);
    recorder.start(1000);

    // Sitting at the end of a track looks like "paused", but play() would fire
    // `ended` a moment later and our end-of-queue handler would kill the take
    // before it captured anything. Rewind instead.
    const duration = Number(a.duration) || 0;
    if (a.ended || (duration && a.currentTime >= duration - 0.3)) {
      a.currentTime = 0;
    }
    if (a.paused) {
      a.play().catch((err) => {
        // Autoplay policy or a dead source: say so and drop the empty take
        // rather than saving a clip of silence.
        YM.toast('Press play, then record', 'err', 3200);
        stopRecording();
      });
    }
    paintRecording();
    R.timer = setInterval(paintRecording, 250);
  }

  function stopRecording() {
    if (!R.recorder) return;
    try {
      R.recorder.stop();
    } catch (err) {
      /* already stopped */
    }
  }

  async function finishRecording() {
    const recorder = R.recorder;
    const item = R.item;
    const chunks = R.chunks;
    const seconds = Math.max(0, Math.round((Date.now() - R.startedAt) / 1000));
    R.recorder = null;
    R.item = null;
    R.chunks = [];
    if (R.timer) clearInterval(R.timer);
    R.timer = 0;
    paintRecording();

    const type = (recorder && recorder.mimeType) || 'audio/webm';
    const blob = new Blob(chunks, { type });
    if (!blob.size) {
      YM.toast('Nothing was captured', '', 2600);
      return;
    }
    const title = recTitle(item);
    try {
      YM.toast(`Saving ${mmss(seconds)} of audio…`, '', 1600);
      const res = await fetch('/api/record?title=' + encodeURIComponent(title), {
        method: 'POST',
        headers: { 'Content-Type': type },
        body: blob,
      });
      const text = await res.text();
      let data = {};
      try { data = text ? JSON.parse(text) : {}; } catch (e) { data = { error: text.slice(0, 200) }; }
      if (!res.ok) throw new Error(data.error || ('Could not save the recording (' + res.status + ')'));
      YM.toast('“' + (data.title || title) + '” added to the queue', 'good', 3400);
      S.expanded[data.id] = true;
      await refreshJobs();
    } catch (err) {
      YM.toast(err.message, 'err', 5200);
    }
  }

  function paintRecording() {
    const box = $('#libPlayer');
    const on = !!R.recorder;
    if (box) box.classList.toggle('recording', on);
    const btn = $('#plRec');
    if (btn) {
      btn.classList.toggle('on', on);
      btn.setAttribute('aria-label', on ? 'Stop recording' : 'Record what is playing');
      btn.title = on ? 'Stop recording — saves to the queue' : 'Record what is playing';
    }
    const time = $('#plRecTime');
    if (time && on) time.textContent = mmss((Date.now() - R.startedAt) / 1000);
  }

  function showPlayer() {
    const el = $('#libPlayer');
    if (el) el.classList.remove('hidden');
  }

  function paintTransport() {
    const box = $('#libPlayer');
    if (!box) return;
    const a = P.audio;
    const playing = !!(a && !a.paused && !a.ended);
    box.classList.toggle('playing', playing);
    const toggle = $('#plToggle');
    if (toggle) {
      toggle.setAttribute('aria-label', playing ? 'Pause' : 'Play');
      toggle.title = playing ? 'Pause' : 'Play';
    }
    const prev = $('#plPrev');
    const next = $('#plNext');
    if (prev) prev.disabled = P.index <= 0;
    if (next) next.disabled = P.index >= P.list.length - 1;
    const rec = $('#plRec');
    // Nothing loaded means nothing to tap: the recorder is not disabled while
    // a take is running, so the same button can stop it.
    if (rec) rec.disabled = !P.list.length && !R.recorder;
  }

  function updateTransport() {
    const a = P.audio;
    const item = P.list[P.index];
    const title = $('#plTitle');
    const sub = $('#plSub');
    const time = $('#plTime');
    const seek = $('#plSeek');
    if (title) title.textContent = item ? item.title || 'Track' : 'Nothing playing';
    if (sub) {
      const parts = [];
      if (P.book) parts.push(P.book);
      if (P.list.length > 1) parts.push(`track ${P.index + 1} of ${P.list.length}`);
      if (SLEEP.deadline) {
        parts.push('sleep ' + mmss(Math.max(0, Math.round((SLEEP.deadline - Date.now()) / 1000))));
      } else if (SLEEP.mode === -1) {
        parts.push('sleep at end of chapter');
      }
      sub.textContent = parts.join(' · ');
    }
    const duration = a && isFinite(a.duration) ? a.duration : (item && item.duration) || 0;
    const position = a ? a.currentTime || 0 : 0;
    if (time) time.textContent = `${mmss(position)} / ${mmss(duration)}`;
    if (seek) {
      if (document.activeElement !== seek) {
        const value = duration ? String(Math.round((position / duration) * 1000)) : '0';
        seek.value = value;
        // Paint the played portion explicitly; a custom range input has no
        // built-in fill, so the bar would otherwise look inert.
        seek.style.background =
          `linear-gradient(to right, var(--accent) ${Number(value) / 10}%, var(--panel-3) ${Number(value) / 10}%)`;
      }
    }
    // Highlight the row that is currently playing.
    YM.$$('#libJobs .job-tracks li').forEach((li) => {
      const on = item && item.jobId && li.dataset.job === item.jobId &&
        Number(li.dataset.track) === item.trackNumber;
      li.classList.toggle('on', !!on);
    });
    paintTransport();
  }

  function loadCurrent() {
    const item = P.list[P.index];
    if (!item) return;
    const a = ensureAudio();
    P.lastSave = 0;
    P.resumePending = null;
    P.resumeDone = '';
    a.src = item.url;
    applyRate();
    showPlayer();
    updateTransport();
    a.play().catch((err) => {
      // Autoplay can be refused; the transport is still there to press.
      if (err && err.name === 'NotAllowedError') {
        YM.toast('Press play to start', '', 1800);
      }
    });
  }

  function playList(tracks, index, book) {
    P.list = tracks || [];
    P.index = Math.max(0, Math.min(index || 0, P.list.length - 1));
    P.book = book || '';
    if (!P.list.length) return;
    loadCurrent();
  }

  function togglePlay() {
    const a = ensureAudio();
    if (!a.src) return;
    if (a.paused) a.play().catch(() => {});
    else a.pause();
  }

  function step(delta) {
    const nextIndex = P.index + delta;
    if (nextIndex < 0 || nextIndex >= P.list.length) return;
    P.index = nextIndex;
    loadCurrent();
  }

  function stopPlayback() {
    // A take in flight is saved, not thrown away with the player.
    if (R.recorder) stopRecording();
    saveResume(true);
    closeMenu();
    const a = P.audio;
    if (a) {
      a.pause();
      a.removeAttribute('src');
      a.load();
    }
    P.list = [];
    P.index = 0;
    P.book = '';
    const box = $('#libPlayer');
    if (box) box.classList.add('hidden');
  }

  /** Play a saved (streamed) book — no download, links minted per chapter. */
  function playLibraryBook(book, trackNumber) {
    const chapters = book.chapters || [];
    if (!chapters.length) {
      YM.toast('That saved book has no chapters', '', 2400);
      return;
    }
    const key = `resume.lib.${book.key}`;
    const tracks = chapters.map((chapter) => ({
      url: `/api/library/${encodeURIComponent(book.key)}/track/${chapter.index}`,
      title: chapter.title,
      duration: chapter.duration || 0,
      resumeKey: key,
      trackNumber: chapter.index,
    }));
    let index = trackNumber === undefined
      ? 0
      : Math.max(0, tracks.findIndex((t) => t.trackNumber === trackNumber));
    if (trackNumber === undefined) {
      const saved = prefsGet(key, null);
      if (saved && typeof saved === 'object'
          && (!saved.count || saved.count === tracks.length)
          && Number.isInteger(saved.index)
          && saved.index >= 0 && saved.index < tracks.length) {
        index = saved.index;
      }
    }
    playList(tracks, index, book.title);
  }

  /** Play a job's prepared tracks. */
  function playJob(job, trackNumber) {
    const tracks = (job.tracks || []).map((t) => ({
      url: `/api/job/${encodeURIComponent(job.id)}/track/${t.number}`,
      title: t.title,
      duration: t.duration,
      jobId: job.id,
      trackNumber: t.number,
    }));
    if (!tracks.length) {
      YM.toast('Nothing prepared to play yet', '', 2200);
      return;
    }
    // The job card's ▶ means "keep listening" (resume point); a chapter row
    // passes an explicit track number and means "jump there".
    let index = trackNumber === undefined
      ? 0
      : Math.max(0, tracks.findIndex((t) => t.trackNumber === trackNumber));
    if (trackNumber === undefined) {
      const saved = prefsGet(RESUME_PREFIX + job.id, null);
      if (saved && typeof saved === 'object'
          && (!saved.count || saved.count === tracks.length)
          && Number.isInteger(saved.index)
          && saved.index >= 0 && saved.index < tracks.length) {
        index = saved.index;
      }
    }
    playList(tracks, index, job.title);
  }

  /** Audition a search result straight from the source. */
  async function previewResult(source, id, btn) {
    if (btn) { btn.disabled = true; btn.classList.add('busy'); }
    try {
      const data = await api(`/api/preview?source=${encodeURIComponent(source)}&id=${encodeURIComponent(id)}`);
      playList(
        [{ url: data.url, title: data.title, duration: data.duration }],
        0,
        data.book
      );
    } catch (err) {
      YM.toast(err.message, 'err', 4200);
    } finally {
      if (btn) { btn.disabled = false; btn.classList.remove('busy'); }
    }
  }

  /* ------------------------------------------------------------------ */
  /* speed, sleep timer, chapters, resume                               */
  /* ------------------------------------------------------------------ */
  /* Ported from the audiobook player's surface: the same speed range,
   * the same sleep choices, a chapter list for multi-file books, and a
   * resume point per job. */

  function clampRate(value) {
    const rate = Number(value);
    return SPEEDS.includes(rate) ? rate : 1;
  }

  function applyRate() {
    const a = P.audio;
    if (a) {
      a.playbackRate = P.rate;
      // Keep voices natural at speed (Chrome defaults to on; be explicit).
      a.preservesPitch = true;
      a.webkitPreservesPitch = true;
      a.mozPreservesPitch = true;
    }
    const btn = $('#plSpeed');
    if (btn) {
      btn.textContent = `${P.rate}×`;
      btn.title = `Playback speed (${P.rate}×)`;
      btn.classList.toggle('on', P.rate !== 1);
    }
  }

  function resumeKey(item) {
    if (!item) return '';
    // Saved books carry their own key; prepared jobs use the job id.
    if (item.resumeKey) return item.resumeKey;
    return item.jobId ? RESUME_PREFIX + item.jobId : '';
  }

  function saveResume(force) {
    const item = P.list[P.index];
    const a = P.audio;
    const key = resumeKey(item);
    if (!key || !a || !a.duration || !isFinite(a.duration)) return;
    // A restore is in flight: its seek has not landed yet, so writing now
    // would store 0:00 over the very point being restored.
    if (P.resumePending != null) return;
    const now = Date.now();
    if (!force && now - P.lastSave < 2000) return;  // timeupdate fires ~4×/s
    P.lastSave = now;
    prefsSet(key, {
      index: P.index,
      position: a.currentTime || 0,
      count: P.list.length,
      at: now,
    });
  }

  function restoreResume(a, stage) {
    const item = P.list[P.index];
    const key = resumeKey(item);
    if (!key || !a || !a.duration || !isFinite(a.duration)) return;
    if (P.resumeDone === `${key}:${P.index}`) return;
    const saved = prefsGet(key, null);
    if (!saved || typeof saved !== 'object') return;
    if (saved.count && saved.count !== P.list.length) return;  // chapters changed
    if (saved.index !== P.index) return;                       // another track
    const position = Number(saved.position) || 0;
    // Too close to either edge is not a meaningful resume point.
    if (position < 5 || position > a.duration - 10) return;
    if (stage !== 'canplay' && a.readyState < 3) {
      // Not seekable yet; canplay retries with the media ready.
      P.resumePending = position;
      return;
    }
    P.resumePending = position;
    try { a.currentTime = position; } catch (err) { P.resumePending = null; }
  }

  function clearResume() {
    const item = P.list[P.index];
    const key = resumeKey(item);
    if (key) prefsSet(key, null);
    P.resumePending = null;
  }

  function paintSleep() {
    const btn = $('#plSleep');
    if (!btn) return;
    const choice = SLEEP_CHOICES.find((c) => c.value === SLEEP.mode) || SLEEP_CHOICES[0];
    btn.title = choice.label;
    btn.classList.toggle('on', SLEEP.mode !== 0);
  }

  function setSleep(value) {
    SLEEP.mode = Number(value) || 0;
    SLEEP.deadline = 0;
    if (SLEEP.timer) { clearInterval(SLEEP.timer); SLEEP.timer = 0; }
    if (SLEEP.mode > 0) {
      SLEEP.deadline = Date.now() + SLEEP.mode * 60000;
      SLEEP.timer = setInterval(checkSleep, 1000);
    }
    paintSleep();
    updateTransport();
  }

  function checkSleep() {
    if (!SLEEP.deadline) return;
    if (Date.now() < SLEEP.deadline) { updateTransport(); return; }
    SLEEP.deadline = 0;
    if (SLEEP.timer) { clearInterval(SLEEP.timer); SLEEP.timer = 0; }
    SLEEP.mode = 0;
    const a = P.audio;
    if (a && !a.paused) a.pause();
    paintSleep();
    paintTransport();
    YM.toast('Sleep timer — paused', '', 2400);
  }

  let openMenuKind = '';
  let openMenuEl = null;
  let openMenuAnchor = null;

  function closeMenu() {
    if (openMenuEl) {
      openMenuEl.classList.add('hidden');
      openMenuEl.innerHTML = '';
      openMenuEl.onclick = null;
    }
    openMenuKind = '';
    openMenuEl = null;
    openMenuAnchor = null;
  }

  /** One popup primitive for the player and for list menus (#libMenu). */
  function openMenu(kind, anchor, items, menuEl) {
    const menu = menuEl || $('#plMenu');
    if (!menu || !anchor || !items.length) return;
    if (openMenuKind === kind && openMenuEl === menu) { closeMenu(); return; }
    closeMenu();
    openMenuKind = kind;
    openMenuEl = menu;
    openMenuAnchor = anchor;
    menu.innerHTML = items.map((item, index) =>
      `<button type="button" role="menuitem" class="pl-menu-item${item.active ? ' on' : ''}${item.danger ? ' danger' : ''}" data-menu-index="${index}">${esc(item.label)}</button>`
    ).join('');
    menu.classList.remove('hidden');
    // Measured after unhiding; anchored above the button, flipped below when
    // there is no room above.
    const rect = anchor.getBoundingClientRect();
    const width = menu.offsetWidth;
    const height = menu.offsetHeight;
    let left = rect.left;
    if (left + width > window.innerWidth - 8) left = window.innerWidth - width - 8;
    let top = rect.top - height - 8;
    if (top < 8) top = rect.bottom + 8;
    menu.style.left = `${Math.max(8, left)}px`;
    menu.style.top = `${top}px`;
    menu.onclick = (event) => {
      const button = event.target.closest('[data-menu-index]');
      if (!button) return;
      const item = items[Number(button.dataset.menuIndex)];
      closeMenu();
      if (item && item.action) item.action();
    };
  }

  /** The ··· menu on a queue card. */
  function openJobMenu(job, anchor) {
    const expanded = !!S.expanded[job.id];
    openMenu(`job:${job.id}`, anchor, [
      {
        label: expanded ? 'Hide details' : 'Show details',
        action: () => { S.expanded[job.id] = !expanded; renderJobs(); },
      },
      {
        label: 'Remove from queue…',
        danger: true,
        action: () => openDeleteConfirm(job),
      },
    ], $('#libMenu'));
  }

  function openSpeedMenu() {
    openMenu('speed', $('#plSpeed'), SPEEDS.map((rate) => ({
      label: rate === 1 ? 'Normal — 1×' : `${rate}×`,
      active: rate === P.rate,
      action: () => { P.rate = rate; prefsSet(RATE_KEY, rate); applyRate(); },
    })));
  }

  function openSleepMenu() {
    openMenu('sleep', $('#plSleep'), SLEEP_CHOICES.map((choice) => ({
      label: choice.label,
      active: choice.value === SLEEP.mode,
      action: () => setSleep(choice.value),
    })));
  }

  function openChaptersMenu() {
    if (!P.list.length) { YM.toast('Nothing loaded yet', '', 2000); return; }
    openMenu('chapters', $('#plChapters'), P.list.map((item, index) => ({
      label: `${index + 1}. ${item.title || 'Track'}${item.duration ? ' — ' + mmss(item.duration) : ''}`,
      active: index === P.index,
      action: () => { P.index = index; loadCurrent(); },
    })));
  }

  function bindPlayer() {
    const toggle = $('#plToggle');
    if (toggle) toggle.addEventListener('click', togglePlay);
    const prev = $('#plPrev');
    if (prev) prev.addEventListener('click', () => step(-1));
    const next = $('#plNext');
    if (next) next.addEventListener('click', () => step(1));
    const rec = $('#plRec');
    if (rec) {
      if (!recSupported()) {
        rec.hidden = true;
      } else {
        rec.addEventListener('click', () => {
          if (R.recorder) stopRecording();
          else startRecording();
        });
      }
    }
    const closeBtn = $('#plClose');
    if (closeBtn) closeBtn.addEventListener('click', stopPlayback);
    const seek = $('#plSeek');
    if (seek) {
      seek.addEventListener('input', () => {
        const a = ensureAudio();
        if (!a.duration || !isFinite(a.duration)) return;
        // A manual seek wins over an in-flight restore.
        P.resumePending = null;
        a.currentTime = (Number(seek.value) / 1000) * a.duration;
        updateTransport();
      });
    }
    const chaptersBtn = $('#plChapters');
    if (chaptersBtn) chaptersBtn.addEventListener('click', openChaptersMenu);
    const speedBtn = $('#plSpeed');
    if (speedBtn) speedBtn.addEventListener('click', openSpeedMenu);
    const sleepBtn = $('#plSleep');
    if (sleepBtn) sleepBtn.addEventListener('click', openSleepMenu);
    // Any click outside an open menu closes it.
    document.addEventListener('click', (event) => {
      if (!openMenuKind) return;
      if (openMenuEl && openMenuEl.contains(event.target)) return;
      if (openMenuAnchor && openMenuAnchor.contains(event.target)) return;
      closeMenu();
    });

    // Keep the listening speed across sessions; the sleep timer is
    // deliberately per-session, so a relaunch never pauses unexpectedly.
    P.rate = clampRate(prefsGet(RATE_KEY, 1));
    applyRate();
    paintSleep();
    // Nothing is loaded yet: start with the record button correctly disabled.
    paintTransport();
  }

  /* ------------------------------------------------------------------ */
  /* wire up                                                            */
  /* ------------------------------------------------------------------ */

  function init() {
    build();
    // Settings/Publish use this module's config copy. Keep it in step when a
    // sign-in started from Home or the rail finishes in another tab.
    document.addEventListener('ym:config', (e) => {
      const cfg = (e && e.detail) || (window.YM.Shell && YM.Shell.state.config);
      if (!cfg) return;
      S.config = cfg;
      renderHint();
      // Fill the Borrowed rail badge as soon as the app knows a card is set.
      const hasCard = !!(cfg.library && Array.isArray(cfg.library.sources)
        && cfg.library.sources.some((s) => s.hasCard && s.hasPin));
      if (hasCard && !S.libbyLoans && !S.libbyFailed && !S.borrowedLoading) {
        loadLibbyLoans();
      }
    });
    const results = $('#libResults');
    if (results) results.addEventListener('click', onResultsClick);
    const borrowedBox = $('#viewBorrowed');
    if (borrowedBox) {
      borrowedBox.addEventListener('click', (e) => {
        const action = e.target.closest('[data-borrowed]');
        if (action) { onBorrowedClick(action); return; }
        if (e.target.closest('[data-libdl]')) { onLibbyDownloadsClick(e); return; }
        onResultsClick(e);
      });
    }
    const jobsBox = $('#libJobs');
    if (jobsBox) jobsBox.addEventListener('click', onJobsClick);
    const dlBox = $('#libLibbyDownloads');
    if (dlBox) dlBox.addEventListener('click', onLibbyDownloadsClick);
    const hintBtn = $('#libHint');
    if (hintBtn) hintBtn.addEventListener('click', () => openSettings('library'));
    const btn = $('#btnFind');
    if (btn) {
      btn.addEventListener('click', toggle);
      // The audiobook pipeline needs the local Python service (server.py).
      // On a static host such as GitHub Pages there is no /api, so offer the
      // designer on its own rather than a button that cannot work.
      api('/api/config').catch(() => {
        btn.style.display = 'none';
        const gap = btn.nextElementSibling;
        if (gap && gap.classList.contains('divider')) gap.style.display = 'none';
      });
    }
    // C opens the chapter list, like the audiobook player (typing wins).
    document.addEventListener('keydown', (event) => {
      const panel = $('#libPanel');
      if (!S.open || !panel || panel.classList.contains('hidden') ||
          (event.key !== 'c' && event.key !== 'C')) return;
      const tag = (document.activeElement && document.activeElement.tagName) || '';
      if (/^(INPUT|TEXTAREA|SELECT)$/.test(tag)) return;
      const player = $('#libPlayer');
      if (!player || player.classList.contains('hidden')) return;
      event.preventDefault();
      openChaptersMenu();
    });
  }

  YM.Library = {
    init, open, close, toggle, refreshJobs, suspend, showBorrowed,
    refreshConfig, openSettings, openDeleteConfirm,
    addToSheet, addCloudToSheet, placeDesign, publishJob, playJob, openJobMenu,
  };

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})(window.YM);
