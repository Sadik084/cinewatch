/* CineWatch — app shell: chrome, dashboard refresh, SSE, event wiring */
(() => {
  'use strict';
  const CW = window.CW;
  const { $, $$, esc, state } = CW;

  // ------------------------------------------------------------------ chrome
  function updateChrome() {
    const d = state.dash;
    if (!d) return;
    const st = d.status || {};
    const w = (d.config && d.config.watch) || {};

    const toggleBtn = $('#btnToggle');
    if (toggleBtn) {
      toggleBtn.textContent = st.enabled ? '⏸ Pause' : '▶ Resume';
      toggleBtn.classList.toggle('ghost', !!st.enabled);
      toggleBtn.classList.toggle('primary', !st.enabled);
    }
    const scanBtn = $('#btnScan');
    if (scanBtn) {
      scanBtn.disabled = !!st.polling;
      scanBtn.textContent = st.polling ? '⏳ Scanning…' : '↻ Scan now';
    }
    const navBadge = $('#navEventCount');
    if (navBadge) navBadge.textContent = String((d.stats && d.stats.events_stored) || 0);

    const title = (w.movie && (w.movie.title || w.movie.slug)) || (w.movie && w.movie.id) || 'movie';
    const chips = [];
    chips.push(`<span class="chip hot">🎬 ${esc(title)}</span>`);
    for (const dt of (w.dates || [])) chips.push(`<span class="chip">${esc(CW.fmtDate(dt))}</span>`);
    chips.push(`<span class="chip">🎟 ${esc(w.seats_needed)} seat${Number(w.seats_needed) === 1 ? '' : 's'}${w.require_adjacent ? ' adjacent' : ''}</span>`);
    for (const vid of (w.venues || [])) chips.push(`<span class="chip">📍 ${esc(CW.venueName(vid))}</span>`);
    const tc = $('#targetChips');
    if (tc) tc.innerHTML = chips.join('');

    const side = $('#sideStatus');
    if (side) {
      const apiOk = st.api_ok === true ? '<b class="ok">Online</b>' : st.api_ok === false ? '<b class="bad">Error</b>' : '<b>—</b>';
      const engineDot = !st.engine_running ? 'bad' : st.polling ? 'warn' : (st.enabled ? 'ok' : 'warn');
      const engineTxt = !st.engine_running ? 'Engine stopped' : st.polling ? 'Scanning…' : (st.enabled ? 'Watching' : 'Paused');
      side.innerHTML = `
        <div class="side-card-title"><span class="status-dot ${engineDot}"></span>${esc(engineTxt)}</div>
        <div class="side-row"><span>API</span>${apiOk}</div>
        <div class="side-row"><span>Last scan</span><b>${st.last_poll_at_ms ? esc(CW.fmtAgo(st.last_poll_at_ms)) : '—'}</b></div>
        <div class="side-row"><span>Next scan</span><b data-countdown="next-poll">—</b></div>
        <div class="side-row"><span>Shows tracked</span><b>${(d.shows || []).length}</b></div>
        <div class="side-row"><span>Polls</span><b>${st.poll_count || 0}</b></div>
        <div class="side-row"><span>Hits found</span><b>${st.hits_total || 0}</b></div>
        <div class="side-row"><span>Alerts sent</span><b>${st.alerts_sent_total || 0}</b></div>`;
    }

    const hits = (d.shows || []).filter((s) => s.eligible && s.analysis && s.analysis.qualifying).length;
    document.title = hits ? `🎯 (${hits}) seats ready — CineWatch` : 'CineWatch — Ticket Radar';
  }

  // ------------------------------------------------------------------ dashboard
  function applyDashboard(d) {
    state.offset = (d.server_time_ms || Date.now()) - Date.now();
    state.dash = d;
    if (!state.config || (!state.cfgDirty && !state.notifyDirty)) state.config = CW.clone(d.config);
    detectNewEvents(d);
    updateChrome();
    if (state.view === 'overview') CW.renderOverview();
    else if (state.view === 'activity') CW.renderActivity();
  }

  async function refresh() {
    try {
      const d = await CW.api('/api/dashboard');
      applyDashboard(d);
    } catch (e) {
      console.warn('CineWatch dashboard refresh failed:', e.message);
    }
  }

  function scheduleRefresh() {
    clearTimeout(state.refreshTimer);
    state.refreshTimer = setTimeout(refresh, 350);
  }

  // ------------------------------------------------------------------ new-event alerts
  function firstLine(text) {
    return String(text || '').split('\n').map((s) => s.trim()).filter(Boolean)[0] || '';
  }

  function announceHitSummary(hits) {
    const lines = hits.slice(0, 5).map((ev) => `• ${ev.title || 'Seats open'} — ${firstLine(ev.message)}`);
    if (hits.length > 5) lines.push(`…and ${hits.length - 5} more`);
    CW.toast(`<b>🎯 ${hits.length} shows have seats ready</b>\n${esc(lines.join('\n'))}`, 'hit', 14000, '🎯');
    CW.beep([880, 1175, 1568, 1175]);
    CW.notifyDesktop(`🎯 ${hits.length} shows have seats ready — CineWatch`, hits.slice(0, 4).map((ev) => `${ev.title}: ${firstLine(ev.message)}`).join('\n'));
  }

  function announce(ev) {
    const meta = CW.EVENT_META[ev.type] || CW.EVENT_META.system;
    const kind = ev.type === 'hit' ? 'hit' : (ev.type === 'system' || ev.type === 'near_miss') ? 'warn' : 'info';
    const msg = ev.type === 'hit' ? firstLine(ev.message) : CW.shorten(String(ev.message || '').replace(/\s*\n\s*/g, ' · '), 220);
    CW.toast(`<b>${esc(ev.title || meta.label)}</b>${msg ? `\n${esc(msg)}` : ''}`, kind, ev.type === 'hit' ? 12000 : 7000, meta.icon);
    if (ev.type === 'hit') {
      CW.beep([880, 1175, 1568, 1175]);
      CW.notifyDesktop('🎯 Seats available — CineWatch', `${ev.title || 'Seats open'}\n${firstLine(ev.message)}`);
    } else if (ev.type === 'near_miss') {
      CW.beep([660, 880]);
    } else if (ev.type === 'queue') {
      CW.beep([520, 700]);
    }
  }

  function detectNewEvents(d) {
    const list = d.events || [];
    const ids = new Set(list.map((e) => e.id));
    if (state.seenEvents === null) {
      state.seenEvents = ids;
      return;
    }
    const fresh = list.filter((e) => !state.seenEvents.has(e.id)).reverse();
    if (!fresh.length) return;
    for (const ev of fresh) state.seenEvents.add(ev.id);
    // Several shows often flip to "ready" on the same scan — collapse those into one toast.
    const hits = fresh.filter((e) => e.type === 'hit');
    const rest = fresh.filter((e) => e.type !== 'hit');
    if (hits.length > 2) announceHitSummary(hits);
    else for (const ev of hits) announce(ev);
    for (const ev of rest.slice(0, 2)) announce(ev);
    if (rest.length > 2) {
      CW.toast(`<b>${rest.length - 2} more event${rest.length - 2 > 1 ? 's' : ''}</b>\nSee the Activity tab for details.`, 'info', 6000, '📋');
    }
    if (state.seenEvents.size > 1200) state.seenEvents = ids;
  }

  // ------------------------------------------------------------------ SSE + live pill
  function setLive(open) {
    state.sseOpen = open;
    if (open) state.everConnected = true;
    const pill = $('#livePill');
    if (!pill) return;
    pill.classList.toggle('live', open);
    pill.classList.toggle('off', !open && state.everConnected);
    pill.textContent = open ? 'Live' : (state.everConnected ? 'Reconnecting…' : 'connecting…');
  }

  function connectSSE() {
    try {
      if (state.sse) { try { state.sse.close(); } catch { /* ignore */ } }
      const es = new EventSource('/api/events/stream');
      state.sse = es;
      es.onopen = () => setLive(true);
      es.onmessage = (ev) => {
        try {
          const msg = JSON.parse(ev.data);
          if (msg.type === 'hello') { setLive(true); refresh(); }
          else if (msg.type === 'update') scheduleRefresh();
        } catch { /* ignore malformed frames */ }
      };
      es.onerror = () => setLive(false);
    } catch {
      setLive(false);
    }
  }

  // ------------------------------------------------------------------ countdown ticker
  function tickCountdowns() {
    const d = state.dash;
    if (!d) return;
    const st = d.status || {};
    const cds = $$('[data-countdown="next-poll"]');
    const bars = $$('[data-progress="next-poll"]');
    const now = Date.now() + state.offset;
    let text = '—';
    let pct = 0;
    if (!st.enabled) { text = 'paused'; }
    else if (st.polling) { text = 'scanning…'; pct = 100; }
    else if (st.next_poll_at_ms) {
      const total = Math.max(1, (Number(st.poll_seconds) || 30) * 1000);
      const leftMs = Math.max(0, st.next_poll_at_ms - now);
      text = Math.ceil(leftMs / 1000) + 's';
      pct = Math.max(0, Math.min(100, 100 * (1 - leftMs / total)));
    }
    for (const e of cds) if (e.textContent !== text) e.textContent = text;
    for (const e of bars) e.style.width = pct.toFixed(1) + '%';
  }

  // ------------------------------------------------------------------ views
  function switchView(view) {
    state.view = view;
    $$('.nav-item').forEach((b) => b.classList.toggle('active', b.dataset.view === view));
    $$('.view').forEach((s) => s.classList.toggle('hidden', s.id !== 'view-' + view));
    const titles = { overview: 'Overview', config: 'Watch Config', notify: 'Notifications', activity: 'Activity' };
    const vt = $('#viewTitle');
    if (vt) vt.textContent = titles[view] || 'CineWatch';
    if (view === 'overview') CW.renderOverview();
    else if (view === 'config') { CW.renderConfig(); CW.ensureCatalog().catch(() => {}); }
    else if (view === 'notify') CW.renderNotify();
    else if (view === 'activity') CW.renderActivity();
  }

  // ------------------------------------------------------------------ actions
  async function doScan(btn) {
    if (btn.dataset.busy === '1') return;
    btn.dataset.busy = '1';
    try {
      await CW.api('/api/watch/run-now', { method: 'POST' });
      CW.toastText('Scan requested — results appear in a few seconds.', 'info', 3000, '📡');
      setTimeout(refresh, 600);
    } catch (e) {
      CW.toastText('Scan failed: ' + e.message, 'err', 5000, '⚠️');
    } finally {
      delete btn.dataset.busy;
    }
  }

  async function doToggleWatch() {
    const enabled = !!(state.dash && state.dash.status && state.dash.status.enabled);
    try {
      await CW.api(enabled ? '/api/watch/stop' : '/api/watch/start', { method: 'POST' });
      if (state.config) state.config.watch.enabled = !enabled;
      CW.toastText(enabled ? 'Watcher paused.' : 'Watcher resumed — scanning now.', 'info', 3000, enabled ? '⏸' : '▶');
      await refresh();
    } catch (e) {
      CW.toastText('Could not change watcher state: ' + e.message, 'err', 5000, '⚠️');
    }
  }

  async function doLogout() {
    try { if (state.sse) state.sse.close(); } catch { /* ignore */ }
    try { await CW.api('/api/auth/logout', { method: 'POST' }); } catch { /* ignore */ }
    location.replace('/login');
  }

  async function doClearEvents() {
    if (!window.confirm('Clear the event feed? The delivery log is kept.')) return;
    try {
      await CW.api('/api/events/clear', { method: 'POST' });
      state.seenEvents = new Set();
      state.eventFilter = 'all';
      await refresh();
      CW.toastText('Event feed cleared.', 'info', 2500, '🗑');
    } catch (e) {
      CW.toastText('Could not clear events: ' + e.message, 'err', 5000, '⚠️');
    }
  }

  function onActionClick(e) {
    const nav = e.target.closest('.nav-item[data-view]');
    if (nav) { switchView(nav.dataset.view); return; }
    const t = e.target.closest('[data-action]');
    if (!t) return;
    switch (t.dataset.action) {
      case 'scan': doScan(t); break;
      case 'toggle-watch': doToggleWatch(); break;
      case 'show-filter': state.showFilter = t.dataset.filter || 'all'; CW.renderOverview(); break;
      case 'toggle-details': {
        const id = t.dataset.id;
        if (state.expanded.has(id)) state.expanded.delete(id); else state.expanded.add(id);
        CW.renderOverview();
        break;
      }
      case 'event-filter': state.eventFilter = t.dataset.filter || 'all'; CW.renderActivity(); break;
      case 'clear-events': doClearEvents(); break;
      case 'enable-desktop': CW.enableDesktop(); break;
      case 'date-add': CW.addDate(); break;
      case 'date-remove': CW.removeDate(t.dataset.date); break;
      case 'config-reset': CW.resetConfig(); break;
      case 'notify-reset': CW.resetNotify(); break;
      case 'notify-test': CW.testChannel(t.dataset.channel, t); break;
      case 'change-password': CW.changePassword(t); break;
      case 'logout': doLogout(); break;
      default: break;
    }
  }

  function syncMovieFromSelect(sel) {
    const opt = sel.selectedOptions[0];
    if (!opt) return;
    const idEl = $('#w_movieId'); if (idEl) idEl.value = opt.value;
    const tEl = $('#w_movieTitle'); if (tEl) tEl.value = opt.dataset.title || '';
    const sEl = $('#w_movieSlug'); if (sEl) sEl.value = opt.dataset.slug || '';
  }

  function syncMovieFromId(input) {
    const m = (state.catalog.movies || []).find((x) => x.id === input.value.trim());
    if (!m) return;
    const tEl = $('#w_movieTitle'); if (tEl) tEl.value = m.title || '';
    const sEl = $('#w_movieSlug'); if (sEl) sEl.value = m.slug || '';
    const sel = $('#w_movieSelect');
    if (sel && Array.from(sel.options).some((o) => o.value === m.id)) sel.value = m.id;
  }

  function onInput(e) {
    const t = e.target;
    if (!t || !t.closest) return;
    if (t.closest('#configForm')) {
      if (t.id === 'w_movieSelect') syncMovieFromSelect(t);
      if (t.id === 'w_movieId') syncMovieFromId(t);
      const tm = /^(w_time_(?:from|to))_(?:h|m|ap)$/.exec(t.id || '');
      if (tm) CW.syncTime12(tm[1]);
      if (!t.dataset.nodirty) CW.markDirty('cfg');
    } else if (t.closest('#notifyForm')) {
      CW.markDirty('notify');
    }
  }

  function onSubmit(e) {
    if (e.target.id === 'configForm') { e.preventDefault(); CW.saveConfig(); }
    else if (e.target.id === 'notifyForm') { e.preventDefault(); CW.saveNotify(); }
  }

  // ------------------------------------------------------------------ boot
  async function boot() {
    CW.loadCatalogCache();
    document.addEventListener('click', onActionClick);
    document.addEventListener('input', onInput);
    document.addEventListener('change', onInput);
    document.addEventListener('submit', onSubmit);
    document.addEventListener('pointerdown', () => CW.ensureAudio(), { passive: true });
    document.addEventListener('visibilitychange', () => {
      if (!document.hidden) { refresh(); if (!state.sseOpen) connectSSE(); }
    });
    window.addEventListener('beforeunload', () => { if (state.sse) { try { state.sse.close(); } catch { /* ignore */ } } });

    await refresh();
    connectSSE();
    setInterval(() => { if (!state.sseOpen) refresh(); }, 12000);
    setInterval(tickCountdowns, 250);
    CW.ensureCatalog().catch(() => {});
    updateChrome();
    tickCountdowns();
  }

  Object.assign(CW, { updateChrome, refresh, switchView });
  boot();
})();
