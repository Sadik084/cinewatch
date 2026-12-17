/* CineWatch — shared helpers, state, toasts, sounds (vanilla JS, no build step) */
(() => {
  'use strict';

  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
  const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const clone = (o) => JSON.parse(JSON.stringify(o));

  const EVENT_META = {
    hit: { icon: '🎯', label: 'Seat hit' },
    near_miss: { icon: '👀', label: 'Almost there' },
    new_show: { icon: '🆕', label: 'New show' },
    queue: { icon: '🚦', label: 'Waiting room' },
    system: { icon: '⚙️', label: 'System' },
  };
  const EVENT_KEYS = ['hit', 'near_miss', 'new_show', 'queue', 'system'];
  const CHANNEL_META = {
    discord: { name: 'Discord', prefix: 'd', glyph: '🎮', desc: 'Rich embed with the seat list, score and a booking link.' },
    telegram: { name: 'Telegram', prefix: 't', glyph: '✈️', desc: 'Bot message with an inline "Open seat map" button.' },
    ntfy: { name: 'ntfy', prefix: 'n', glyph: '📡', desc: 'Push notification to the ntfy app — ntfy.sh or self-hosted.' },
  };
  const STATUS_NAME = { 0: 'Available', 1: 'Locked (held)', 2: 'Booked', 3: 'Blocked' };
  const CATALOG_KEY = 'cinewatch.catalog.v1';

  const state = {
    dash: null,
    config: null,
    view: 'overview',
    catalog: { movies: [], venues: [], loaded: false, error: null },
    catalogFetchedAt: 0,
    expanded: new Set(),
    showFilter: 'all',
    eventFilter: 'all',
    seenEvents: null,
    offset: 0,
    sse: null,
    sseOpen: false,
    everConnected: false,
    refreshTimer: null,
    cfgDirty: false,
    notifyDirty: false,
    testResults: {},
    audioCtx: null,
  };

  // ------------------------------------------------------------------ formatting
  // Every clock time in the dashboard is Bangladesh Standard Time (Asia/Dhaka, GMT+6) on a
  // 12-hour clock, no matter where the browser or server happens to be.
  const TZ = 'Asia/Dhaka';
  const cleanSpaces = (s) => String(s ?? '').replace(/[\u00a0\u202f]/g, ' ');

  function fmtTime(ms) {
    if (!ms) return '—';
    const d = new Date(Number(ms));
    if (isNaN(d.getTime())) return '—';
    return cleanSpaces(new Intl.DateTimeFormat('en-US', {
      timeZone: TZ, hour: 'numeric', minute: '2-digit', second: '2-digit', hour12: true,
    }).format(d));
  }
  function fmtTimeShort(ms) {
    if (!ms) return '—';
    const d = new Date(Number(ms));
    if (isNaN(d.getTime())) return '—';
    return cleanSpaces(new Intl.DateTimeFormat('en-US', {
      timeZone: TZ, hour: 'numeric', minute: '2-digit', hour12: true,
    }).format(d));
  }
  // 24-hour "HH:MM" showtime -> "4:50 PM" (showtimes are Dhaka wall-clock times).
  function fmtShowTime(hhmm) {
    const m = /^(\d{1,2}):(\d{2})/.exec(String(hhmm ?? '').trim());
    if (!m) return String(hhmm ?? '');
    const h = Number(m[1]), min = Number(m[2]);
    if (h > 23 || min > 59) return String(hhmm);
    return `${h % 12 || 12}:${m[2]} ${h < 12 ? 'AM' : 'PM'}`;
  }
  function fmtDateShort(ms) {
    if (!ms) return '—';
    const d = new Date(Number(ms));
    if (isNaN(d.getTime())) return '—';
    return cleanSpaces(new Intl.DateTimeFormat('en-US', {
      timeZone: TZ, month: 'short', day: 'numeric',
    }).format(d));
  }
  function fmtDate(dateStr) {
    if (!dateStr) return '';
    const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(dateStr));
    if (!m) return String(dateStr);
    // Calendar dates are formatted in UTC so the day never shifts with the viewer's timezone.
    const d = new Date(Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3]), 12));
    if (isNaN(d.getTime())) return String(dateStr);
    return cleanSpaces(new Intl.DateTimeFormat('en-US', {
      timeZone: 'UTC', weekday: 'short', month: 'short', day: 'numeric',
    }).format(d));
  }
  function fmtDateLong(dateStr) {
    if (!dateStr) return '';
    const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(dateStr));
    if (!m) return String(dateStr);
    const d = new Date(Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3]), 12));
    if (isNaN(d.getTime())) return String(dateStr);
    return cleanSpaces(new Intl.DateTimeFormat('en-US', {
      timeZone: 'UTC', weekday: 'short', day: 'numeric', month: 'short', year: 'numeric',
    }).format(d));
  }
  // 12-hour <-> 24-hour helpers for the time-window selects in Watch Config.
  function splitTime12(hhmm) {
    const m = /^(\d{1,2}):(\d{2})/.exec(String(hhmm ?? '').trim());
    if (!m) return { h: '', m: '00', ap: 'AM' };
    const h24 = Number(m[1]);
    if (h24 > 23) return { h: '', m: '00', ap: 'AM' };
    return { h: String(h24 % 12 || 12), m: m[2], ap: h24 < 12 ? 'AM' : 'PM' };
  }
  function joinTime12(h12, minute, ap) {
    if (h12 === '' || h12 == null) return '';
    let h = Number(h12) % 12;
    if (String(ap).toUpperCase() === 'PM') h += 12;
    return String(h).padStart(2, '0') + ':' + String(minute || '00').padStart(2, '0');
  }
  function fmtAgo(ms) {
    if (!ms) return '—';
    const s = Math.max(0, Math.round((Date.now() + state.offset - ms) / 1000));
    if (s < 5) return 'just now';
    if (s < 60) return s + 's ago';
    const m = Math.round(s / 60);
    if (m < 60) return m + 'm ago';
    const h = Math.round(m / 60);
    if (h < 48) return h + 'h ago';
    return Math.round(h / 24) + 'd ago';
  }
  function shorten(str, n) {
    const s = String(str ?? '');
    return s.length > n ? s.slice(0, n - 1).trimEnd() + '…' : s;
  }

  // ------------------------------------------------------------------ API
  function extractError(body) {
    if (!body) return '';
    if (typeof body.detail === 'string') return body.detail;
    if (Array.isArray(body.detail)) {
      return body.detail.map((d) => `${(d.loc || []).slice(-1)[0] || ''}: ${d.msg || ''}`.trim()).join('; ');
    }
    return body.message || body.error || '';
  }
  async function api(path, opts = {}) {
    const res = await fetch(path, {
      ...opts,
      headers: { 'Content-Type': 'application/json', ...(opts.headers || {}) },
    });
    let body = null;
    try { body = await res.json(); } catch { /* non-JSON */ }
    if (!res.ok) {
      if (res.status === 401 && !path.startsWith('/api/auth/')) {
        // Session expired or was revoked elsewhere — go back to the login screen.
        const nxt = location.pathname + location.search;
        location.replace('/login?next=' + encodeURIComponent(nxt));
      }
      const msg = extractError(body) || `HTTP ${res.status}`;
      const err = new Error(msg);
      err.status = res.status;
      err.body = body;
      throw err;
    }
    return body;
  }

  // ------------------------------------------------------------------ toasts
  function toast(html, kind = 'info', ms = 5000, icon = 'ℹ️') {
    const box = document.getElementById('toasts');
    if (!box) return;
    const el = document.createElement('div');
    el.className = 'toast ' + kind;
    el.innerHTML = `<span class="t-ico">${icon}</span><div class="t-body">${html}</div>`;
    el.addEventListener('click', () => el.remove());
    box.appendChild(el);
    while (box.children.length > 3) box.firstElementChild.remove();
    if (ms > 0) setTimeout(() => el.remove(), ms);
  }
  function toastText(text, kind = 'info', ms = 5000, icon = 'ℹ️') {
    toast(esc(text), kind, ms, icon);
  }

  // ------------------------------------------------------------------ sound
  function ensureAudio() {
    try {
      const AC = window.AudioContext || window.webkitAudioContext;
      if (!AC) return;
      if (!state.audioCtx) state.audioCtx = new AC();
      if (state.audioCtx.state === 'suspended') state.audioCtx.resume();
    } catch { /* audio unavailable */ }
  }
  function beep(pattern = [880, 1175, 1568]) {
    try {
      ensureAudio();
      const ctx = state.audioCtx;
      if (!ctx) return;
      const now = ctx.currentTime;
      pattern.forEach((freq, i) => {
        const osc = ctx.createOscillator();
        const gain = ctx.createGain();
        osc.type = 'sine';
        osc.frequency.value = freq;
        const t0 = now + i * 0.22;
        gain.gain.setValueAtTime(0.0001, t0);
        gain.gain.exponentialRampToValueAtTime(0.22, t0 + 0.02);
        gain.gain.exponentialRampToValueAtTime(0.0001, t0 + 0.2);
        osc.connect(gain).connect(ctx.destination);
        osc.start(t0);
        osc.stop(t0 + 0.22);
      });
    } catch { /* ignore */ }
  }

  // ------------------------------------------------------------------ desktop notifications
  function notifyDesktop(title, body) {
    try {
      if ('Notification' in window && Notification.permission === 'granted') {
        const n = new Notification(title, { body, tag: 'cinewatch-' + Date.now() });
        n.onclick = () => { try { window.focus(); n.close(); } catch { /* ignore */ } };
      }
    } catch { /* ignore */ }
  }
  async function enableDesktop() {
    if (!('Notification' in window)) { toastText('Desktop notifications are not supported in this browser.', 'warn', 4000, '⚠️'); return; }
    if (Notification.permission === 'granted') { notifyDesktop('CineWatch', 'Desktop alerts are already enabled.'); toastText('Desktop alerts are already on.', 'ok', 3000, '🔔'); return; }
    try {
      const perm = await Notification.requestPermission();
      if (perm === 'granted') {
        toastText('Desktop alerts enabled — you will be notified when seats open.', 'ok', 4000, '🔔');
        notifyDesktop('CineWatch', 'Desktop alerts are on. You will be notified here when seats open.');
      } else {
        toastText('Desktop alerts were not allowed by the browser.', 'warn', 4000, '⚠️');
      }
    } catch (e) { toastText('Could not enable desktop alerts: ' + e.message, 'err', 4000, '⚠️'); }
  }

  // ------------------------------------------------------------------ analysis helpers
  function longestRun(analysis) {
    const grid = analysis && analysis.grid;
    if (!grid || !Array.isArray(grid.rows)) return 0;
    let best = 0;
    for (const row of grid.rows) {
      const seats = (row.seats || []).slice().sort((a, b) => a.c - b.c);
      let run = 0;
      let prev = null;
      for (const seat of seats) {
        if (seat.s !== 0) { run = 0; prev = null; continue; }
        if (prev !== null && seat.c === prev + 1) run += 1; else run = 1;
        prev = seat.c;
        if (run > best) best = run;
      }
    }
    return best;
  }

  function venueName(id) {
    const v = (state.catalog.venues || []).find((x) => x.id === id);
    if (v && v.name) return v.name;
    const s = String(id || '');
    return s.length > 12 ? s.slice(0, 8) + '…' : s;
  }

  // ------------------------------------------------------------------ form helpers
  function fieldHtml(id, label, control, hint = '', cls = '') {
    const lab = id ? `<label class="field-label" for="${id}">${label}</label>` : `<span class="field-label">${label}</span>`;
    return `<div class="field ${cls}">${lab}${control}${hint ? `<span class="field-hint">${hint}</span>` : ''}</div>`;
  }
  function toggleHtml(id, checked, title, hint = '') {
    return `<label class="toggle-row" for="${id}"><span><span class="toggle-title">${title}</span>${hint ? `<span class="toggle-hint">${hint}</span>` : ''}</span><span class="switch"><input type="checkbox" id="${id}" ${checked ? 'checked' : ''}><span class="knob"></span></span></label>`;
  }
  function val(id) {
    const el = document.getElementById(id);
    return el ? String(el.value ?? '').trim() : '';
  }
  function numOrNull(id) {
    const v = val(id);
    if (v === '') return null;
    const n = Number(v);
    return Number.isFinite(n) ? n : v;
  }
  function listVal(id) {
    return val(id).split(',').map((s) => s.trim()).filter(Boolean);
  }
  function markDirty(kind) {
    if (kind === 'cfg') state.cfgDirty = true; else state.notifyDirty = true;
    updateDirtyIndicators();
  }
  function updateDirtyIndicators() {
    const cfg = document.getElementById('cfgStatus');
    if (cfg) {
      cfg.textContent = state.cfgDirty ? '● Unsaved changes' : 'All changes saved';
      cfg.classList.toggle('dirty', state.cfgDirty);
    }
    const nt = document.getElementById('ntStatus');
    if (nt) {
      nt.textContent = state.notifyDirty ? '● Unsaved changes' : 'All changes saved';
      nt.classList.toggle('dirty', state.notifyDirty);
    }
  }
  function setFormError(id, msg) {
    const el = document.getElementById(id);
    if (!el) return;
    if (msg) { el.textContent = msg; el.classList.remove('hidden'); }
    else { el.textContent = ''; el.classList.add('hidden'); }
  }
  function renderTestResult(ch) {
    const el = document.getElementById('testResult-' + ch);
    if (!el) return;
    const r = state.testResults[ch];
    if (!r) {
      el.className = 'test-result';
      el.textContent = 'Sends a real message using these settings — no need to save first.';
      return;
    }
    if (r.ok) {
      el.className = 'test-result ok';
      el.textContent = `✓ Delivered${r.status ? ' · HTTP ' + r.status : ''} · ${r.latency_ms ?? 0} ms${r.detail ? ' · ' + r.detail : ''}`;
    } else {
      el.className = 'test-result bad';
      el.textContent = `✗ Failed${r.status ? ' · HTTP ' + r.status : ''}${r.detail ? ' · ' + r.detail : ''}`;
    }
  }

  // ------------------------------------------------------------------ catalog
  function loadCatalogCache() {
    try {
      const raw = JSON.parse(localStorage.getItem(CATALOG_KEY) || 'null');
      if (raw && Array.isArray(raw.movies) && Array.isArray(raw.venues)) {
        state.catalog = { movies: raw.movies, venues: raw.venues, loaded: false, error: null };
      }
    } catch { /* ignore corrupt cache */ }
  }
  async function ensureCatalog(force = false) {
    const fresh = state.catalog.loaded && (Date.now() - state.catalogFetchedAt < 10 * 60 * 1000);
    if (!force && fresh) return state.catalog;
    try {
      const [m, v] = await Promise.all([api('/api/catalog/movies'), api('/api/catalog/venues')]);
      state.catalog = { movies: m.movies || [], venues: v.venues || [], loaded: true, error: null };
      state.catalogFetchedAt = Date.now();
      try {
        localStorage.setItem(CATALOG_KEY, JSON.stringify({ movies: state.catalog.movies, venues: state.catalog.venues }));
      } catch { /* storage full / private mode */ }
    } catch (e) {
      state.catalog.error = e.message;
    }
    if (typeof CW.updateChrome === 'function') CW.updateChrome();
    if (state.view === 'config' && !state.cfgDirty && typeof CW.renderConfig === 'function') CW.renderConfig(true);
    return state.catalog;
  }

  const CW = window.CW = {
    $, $$, esc, clone, EVENT_META, EVENT_KEYS, CHANNEL_META, STATUS_NAME, state, TZ,
    fmtTime, fmtTimeShort, fmtShowTime, fmtDateShort, fmtDate, fmtDateLong, fmtAgo, shorten,
    splitTime12, joinTime12,
    extractError, api, toast, toastText,
    ensureAudio, beep, notifyDesktop, enableDesktop,
    longestRun, venueName,
    fieldHtml, toggleHtml, val, numOrNull, listVal,
    markDirty, updateDirtyIndicators, setFormError, renderTestResult,
    loadCatalogCache, ensureCatalog,
  };
})();
