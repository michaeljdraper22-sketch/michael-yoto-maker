/* Michael Yoto Maker — Downloads.
 *
 * The pipeline, task-first: what is downloading or encoding right now, what
 * needs attention, and what finished recently. The same jobs appear as cards
 * in My Cards; this screen is about progress and disk, not design.
 */
(function (YM) {
  'use strict';

  const $ = YM.$;
  const esc = YM.esc;
  const Shell = () => YM.Shell;

  const S = { showAttention: false, libby: [], libbySig: '', libbyTimer: null };

  function jobs() {
    return Shell().state.jobs || [];
  }

  function active() {
    return jobs().filter((j) => Shell().isActive(j));
  }

  function attention() {
    return jobs().filter((j) => j.status === 'error' || j.status === 'paused');
  }

  function finished() {
    return jobs()
      .filter((j) => !Shell().isActive(j) && j.status !== 'error' && j.status !== 'paused')
      .slice()
      .sort((a, b) => String(b.updated || b.created || '').localeCompare(String(a.updated || a.created || '')))
      .slice(0, 12);
  }

  function diskUsed() {
    return jobs().reduce((n, j) => n + (Number(j.size) || 0), 0);
  }

  function task(job) {
    const pct = Math.round((Number(job.progress) || 0) * 100);
    const st = Shell().statusOf(job);
    return `<div class="dtask" data-job="${esc(job.id)}">
      ${Shell().jobCover(job, 'cover-thumb')}
      <div class="dtask-main" role="button" tabindex="0" data-open="${esc(job.id)}">
        <div class="dtask-title">${esc(job.title || 'Untitled card')}</div>
        <div class="dtask-stage">${esc(job.stage || st.label)}${job.message ? ' · ' + esc(job.message) : ''}</div>
        <div class="dtask-progress"><i style="width:${pct}%"></i></div>
      </div>
      <div class="dtask-side">
        <span class="pct">${pct}%</span>
        <div class="dtask-actions">
          <button class="btn" data-act="pause" data-job="${esc(job.id)}">Pause</button>
          <button class="btn ghost" data-act="open" data-job="${esc(job.id)}">Open</button>
        </div>
      </div>
    </div>`;
  }

  function libbyActive() {
    return (S.libby || []).filter((d) => d.status === 'running');
  }

  function libbyTask(d) {
    const pct = Math.max(0, Math.min(100, Math.round((Number(d.progress) || 0) * 100)));
    const title = d.title || 'Libby audiobook';
    const sub = [d.stage || 'Downloading',
      d.libraryName || d.librarySlug || '',
      pct > 0 && pct < 100 ? pct + '%' : ''].filter(Boolean).map(esc).join(' · ');
    return `<div class="dtask" data-libby-dl="${esc(d.id)}">
      <div class="cover-thumb blank">${esc(title.slice(0, 1))}</div>
      <div class="dtask-main">
        <div class="dtask-title">${esc(title)}</div>
        <div class="dtask-stage">${sub}</div>
        <div class="dtask-progress"><i style="width:${pct}%"></i></div>
      </div>
      <div class="dtask-side">
        <span class="pct">${pct}%</span>
        <div class="dtask-actions">
          <button class="btn ghost" data-act="borrowed">Open Borrowed</button>
        </div>
      </div>
    </div>`;
  }

  function LibbyActives(list) {
    if (!list.length) return '';
    return `<div class="panel" style="margin-bottom:18px">
      <div class="panel-head"><h2>Library downloads (Libby)</h2>
        <span class="muted" style="font-size:10.5px">${list.length} task${list.length === 1 ? '' : 's'}</span></div>
      <div class="panel-body flush">${list.map(libbyTask).join('')}</div>
    </div>`;
  }

  async function loadLibby() {
    try {
      const data = await Shell().api('/api/libby/downloads');
      S.libby = data.downloads || [];
    } catch (err) { /* older service or transient error */ }
    const sig = (S.libby || []).map((d) => [
      d.id, d.status, d.stage || '', Math.round((Number(d.progress) || 0) * 1000),
      d.jobId || '', d.cardError || '', d.title || '',
    ].join(':')).join('|');
    if (sig === S.libbySig) return;
    S.libbySig = sig;
    if (document.body.dataset.view !== 'downloads') return;
    const box = viewBox();
    const top = box ? box.scrollTop : 0;
    render();
    if (box) box.scrollTop = top;
  }

  function attentionRow(job) {
    const st = Shell().statusOf(job);
    return `<div class="dtask" data-job="${esc(job.id)}">
      ${Shell().jobCover(job, 'cover-thumb')}
      <div class="dtask-main" role="button" tabindex="0" data-open="${esc(job.id)}">
        <div class="dtask-title">${esc(job.title || 'Untitled card')}</div>
        <div class="dtask-stage job-err" style="color:#ff9d96">${esc(job.error || job.stage || st.label)}</div>
      </div>
      <div class="dtask-side">
        <span class="badge ${st.kind}">${esc(st.label)}</span>
        <div class="dtask-actions">
          <button class="btn" data-act="resume" data-job="${esc(job.id)}">Resume</button>
          <button class="btn ghost" data-act="delete" data-job="${esc(job.id)}">Remove</button>
        </div>
      </div>
    </div>`;
  }

  function historyRow(job) {
    const st = Shell().statusOf(job);
    return `<div class="hist-row" data-open="${esc(job.id)}">
      ${Shell().jobCover(job, 'cover-thumb')}
      <div style="min-width:0">
        <div class="hist-title">${esc(job.title || 'Untitled card')}</div>
        <div class="hist-sub">${(job.tracks || []).length} tracks${job.author ? ' · ' + esc(job.author) : ''}</div>
      </div>
      <span class="hist-cell"><span class="badge ${st.kind}">${esc(st.label)}</span></span>
      <span class="hist-cell">${esc(Shell().relDate(job.updated || job.created) || '—')}</span>
      <div class="hist-actions">
        ${job.status === 'ready' ? `<button class="btn tiny primary" data-act="publish" data-job="${esc(job.id)}">Publish</button>` : ''}
        ${job.status === 'published' && ((job.cards || [])[0] || {}).cardId
          ? `<a class="btn tiny" href="#/yoto/${encodeURIComponent(((job.cards || [])[0] || {}).cardId)}">Yoto</a>` : ''}
        <button class="btn tiny ghost" data-act="open" data-job="${esc(job.id)}">Open</button>
      </div>
    </div>`;
  }

  function render() {
    const box = $('#viewDownloads');
    if (!box) return;
    const all = jobs();
    const act = active();
    const libby = libbyActive();
    const activeTotal = act.length + libby.length;
    const att = attention();
    const fin = finished();
    const used = diskUsed();
    const ready = all.filter((j) => j.status === 'ready').length;
    const published = all.filter((j) => j.status === 'published').length;
    const root = (Shell().state.config && Shell().state.config.jobsRoot) || '';

    box.innerHTML = `<div class="page">
      <div class="page-head">
        <div>
          <div class="eyebrow"><span class="pip"></span>Pipeline</div>
          <h1>Downloads${activeTotal ? `<span class="count">${activeTotal} active</span>` : ''}</h1>
          <p class="lede">Downloads, loudness matching, chapter splitting and uploading — one queue. A paused job resumes exactly where it stopped.</p>
        </div>
        <div class="head-actions">
          <button class="btn" data-act="refresh">Refresh</button>
          <button class="btn primary" data-act="cards">My Cards</button>
        </div>
      </div>

      <div class="stat-row">
        <div class="stat ${activeTotal ? 'warn' : ''}"><span class="k">Active</span><span class="v">${activeTotal}</span><span class="n">Downloading or publishing</span></div>
        <div class="stat"><span class="k">Ready</span><span class="v">${ready}</span><span class="n">Prepared, not published</span></div>
        <div class="stat good"><span class="k">In Yoto</span><span class="v">${published}</span><span class="n">Already in the library</span></div>
        <div class="stat"><span class="k">Prepared audio</span><span class="v">${Shell().fmtBytes(used)}</span><span class="n">On this PC, all cards</span></div>
      </div>

      ${LibbyActives(libby)}

      ${Actives(act)}

      ${fin.length ? `<div class="panel" style="margin-bottom:18px">
        <div class="panel-head"><h2>Latest cards</h2>
          <button class="linkbtn" data-act="cards">All ${all.length} cards</button></div>
        <div class="panel-body flush">${fin.map(historyRow).join('')}</div>
      </div>` : (all.length || act.length ? '' : `<div class="empty">
        <div class="ic"><svg viewBox="0 0 24 24"><path d="M12 4v10m0 0 4-4m-4 4-4-4M5 17.5v1A1.5 1.5 0 0 0 6.5 20h11a1.5 1.5 0 0 0 1.5-1.5v-1" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg></div>
        <h3>The queue is empty</h3>
        <p>When you start an audiobook or add your own files, every stage shows up here with a live percentage.</p>
        <button class="btn primary" data-act="discover">Find audio</button>
      </div>`)}

      ${att.length ? `<div class="panel" style="margin-bottom:18px">
        <div class="panel-head">
          <h2>Needs attention</h2>
          <span style="display:flex;align-items:center;gap:9px">
            <span class="badge bad">${att.length}</span>
            <button class="linkbtn" data-act="toggle-attention">${S.showAttention ? 'Hide' : 'Review'}</button>
          </span>
        </div>
        ${S.showAttention
          ? `<div class="panel-body flush">${att.map(attentionRow).join('')}</div>`
          : `<div class="panel-body" style="padding:12px 16px">
              <p class="muted" style="margin:0;font-size:11.5px;line-height:1.55">
                ${att.length} older job${att.length === 1 ? '' : 's'} stopped before finishing — mostly dead torrents.
                Resume one, or remove it to reclaim space. Nothing here blocks new cards.</p>
            </div>`}
      </div>` : ''}

      ${root ? `<p class="muted" style="margin:22px 2px 0;font-size:10.5px">
        Jobs live in <code style="background:var(--panel-2);padding:2px 6px;border-radius:5px">${esc(root)}</code>
        — outside the app folder, so the source copy and the installed copy share one library.</p>` : ''}
    </div>`;
  }

  function Actives(act) {
    if (!act.length) return '';
    return `<div class="panel" style="margin-bottom:18px">
      <div class="panel-head"><h2>Downloading now</h2>
        <span class="muted" style="font-size:10.5px">${act.length} task${act.length === 1 ? '' : 's'}</span></div>
      <div class="panel-body flush">${act.map(task).join('')}</div>
    </div>`;
  }

  async function pauseResume(job, kind) {
    try {
      await Shell().api('/api/job/' + encodeURIComponent(job.id) + (kind === 'pause' ? '/cancel' : '/resume'),
        { method: 'POST', body: '{}' });
      await Shell().loadJobs();
    } catch (err) {
      YM.toast(err.message || 'Could not change that job.', 'err', 4600);
    }
  }

  function onClick(event) {
    const act = event.target.closest('[data-act]');
    if (act) {
      const name = act.dataset.act;
      const id = act.dataset.job;
      const job = id ? jobs().find((j) => j.id === id) : null;
      if (name === 'refresh') { Shell().loadJobs(); loadLibby(); return; }
      if (name === 'cards') { Shell().go('cards'); return; }
      if (name === 'discover') { Shell().go('discover'); return; }
      if (name === 'borrowed') { Shell().go('borrowed'); return; }
      if (name === 'toggle-attention') { S.showAttention = !S.showAttention; render(); return; }
      if (!job) return;
      if (name === 'pause') { pauseResume(job, 'pause'); return; }
      if (name === 'resume') { pauseResume(job, 'resume'); return; }
      if (name === 'open') { Shell().go('cards', job.id); return; }
      if (name === 'delete') { YM.Library.openDeleteConfirm(job); return; }
      if (name === 'publish') { YM.Library.publishJob(job); return; }
      return;
    }
    const open = event.target.closest('[data-open]');
    if (open) Shell().go('cards', open.dataset.open);
  }

  function onKey(event) {
    const open = event.target.closest('[data-open]');
    if (open && (event.key === 'Enter' || event.key === ' ')) {
      event.preventDefault();
      Shell().go('cards', open.dataset.open);
    }
  }

  function bind() {
    const box = $('#viewDownloads');
    if (!box) return;
    box.addEventListener('click', onClick);
    box.addEventListener('keydown', onKey);
  }

  document.addEventListener('ym:jobs', () => {
    if (document.body.dataset.view !== 'downloads') return;
    const box = viewBox();
    const top = box ? box.scrollTop : 0;
    render();
    if (box) box.scrollTop = top;
  });

  function viewBox() { return $('#viewDownloads'); }

  function show() {
    render();
    if (!Shell().state.jobs.length) Shell().loadJobs();
    loadLibby();
    if (S.libbyTimer) clearInterval(S.libbyTimer);
    S.libbyTimer = setInterval(() => {
      if (document.body.dataset.view !== 'downloads') {
        clearInterval(S.libbyTimer);
        S.libbyTimer = null;
        return;
      }
      loadLibby();
    }, 1200);
  }

  YM.Downloads = { show, bind };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', bind);
  else bind();
})(window.YM);
