/* CineWatch — watch configuration form */
(() => {
  'use strict';
  const CW = window.CW;
  const { $, $$, esc, state, fieldHtml, toggleHtml, val, numOrNull, listVal } = CW;

  function renderDateChips() {
    const box = $('#dateChips');
    if (!box) return;
    const dates = (state.config && state.config.watch && state.config.watch.dates) || [];
    box.innerHTML = dates.map((d) => `<span class="date-chip">${esc(CW.fmtDate(d))} <span class="muted" style="font-weight:500">${esc(d)}</span><button type="button" title="Remove date" data-action="date-remove" data-date="${esc(d)}">×</button></span>`).join('')
      || '<span class="notice">No dates yet — add at least one.</span>';
  }

  // 12-hour time picker (Bangladesh time). The hidden input keeps the API's 24-hour "HH:MM".
  function hourOptions(sel) {
    let out = `<option value=""${!sel ? ' selected' : ''}>—</option>`;
    for (let h = 1; h <= 12; h++) out += `<option value="${h}"${String(h) === String(sel) ? ' selected' : ''}>${h}</option>`;
    return out;
  }
  function minuteOptions(sel) {
    const cur = String(sel ?? '00').padStart(2, '0');
    let out = '';
    for (let m = 0; m < 60; m++) {
      const v = String(m).padStart(2, '0');
      out += `<option value="${v}"${v === cur ? ' selected' : ''}>${v}</option>`;
    }
    return out;
  }
  function time12Html(id, value, title) {
    const t = CW.splitTime12(value);
    return `<div class="time12" data-time12="${esc(id)}">
      <input type="hidden" id="${esc(id)}" value="${esc(value || '')}">
      <select class="select time-h" id="${esc(id)}_h" aria-label="${esc(title)} hour">${hourOptions(t.h)}</select>
      <span class="time-colon">:</span>
      <select class="select time-m" id="${esc(id)}_m" aria-label="${esc(title)} minute">${minuteOptions(t.m)}</select>
      <select class="select time-ap" id="${esc(id)}_ap" aria-label="${esc(title)} AM/PM"><option value="AM"${t.ap === 'AM' ? ' selected' : ''}>AM</option><option value="PM"${t.ap === 'PM' ? ' selected' : ''}>PM</option></select>
      <span class="time-preview" id="${esc(id)}_preview"></span>
    </div>`;
  }
  function refreshTime12Preview(id) {
    const hidden = document.getElementById(id);
    const prev = document.getElementById(id + '_preview');
    if (!hidden) return;
    if (prev) prev.textContent = hidden.value ? `= ${CW.fmtShowTime(hidden.value)} Dhaka` : 'any time';
  }
  function syncTime12(id) {
    const h = document.getElementById(id + '_h');
    const m = document.getElementById(id + '_m');
    const ap = document.getElementById(id + '_ap');
    const hidden = document.getElementById(id);
    if (!h || !m || !ap || !hidden) return;
    hidden.value = h.value === '' ? '' : CW.joinTime12(h.value, m.value, ap.value);
    refreshTime12Preview(id);
  }

  function addDate() {
    const input = $('#w_newDate');
    if (!input) return;
    const v = input.value;
    if (!/^\d{4}-\d{2}-\d{2}$/.test(v)) { CW.toastText('Pick a valid date first.', 'warn', 2500, '⚠️'); return; }
    const dates = state.config.watch.dates;
    if (dates.includes(v)) { CW.toastText('That date is already in the watch list.', 'info', 2500, 'ℹ️'); return; }
    dates.push(v);
    dates.sort();
    input.value = '';
    CW.markDirty('cfg');
    renderDateChips();
  }

  function removeDate(d) {
    const dates = state.config.watch.dates;
    if (dates.length <= 1) { CW.toastText('At least one date is required.', 'warn', 2500, '⚠️'); return; }
    state.config.watch.dates = dates.filter((x) => x !== d);
    CW.markDirty('cfg');
    renderDateChips();
  }

  function renderConfig(force = false) {
    const el = $('#view-config');
    if (!el || !state.config) return;
    if (state.cfgDirty && !force) { CW.updateDirtyIndicators(); return; }

    const w = state.config.watch || {};
    const cat = state.catalog || { movies: [], venues: [] };
    const movies = cat.movies || [];
    const venues = cat.venues || [];

    const knownVenueIds = new Set(venues.map((v) => v.id));
    const movieOptions = [];
    if (!movies.some((m) => m.id === w.movie.id)) {
      movieOptions.push(`<option value="${esc(w.movie.id)}" data-slug="${esc(w.movie.slug || '')}" data-title="${esc(w.movie.title || '')}" selected>${esc(w.movie.title || w.movie.slug || w.movie.id)} (current)</option>`);
    }
    for (const m of movies) {
      movieOptions.push(`<option value="${esc(m.id)}" data-slug="${esc(m.slug || '')}" data-title="${esc(m.title || '')}"${m.id === w.movie.id ? ' selected' : ''}>${esc(m.title || m.slug || m.id)}${m.localReleaseDate ? ' · ' + esc(m.localReleaseDate) : ''}</option>`);
    }
    const venueChips = venues.map((v) => `<label class="chip-check"><input type="checkbox" data-venue-id="${esc(v.id)}"${(w.venues || []).includes(v.id) ? ' checked' : ''}><span>${esc(v.name)}${v.cityName ? ` <em>${esc(v.cityName)}</em>` : ''}</span></label>`).join('');
    const extraVenues = (w.venues || []).filter((id) => !knownVenueIds.has(id));

    const s1 = `<div class="sec">
      <div class="sec-head"><h3>🎬 Movie &amp; venues</h3><p>What to watch. The movie ID drives the schedule lookup; venues are matched client-side because the API ignores venueId when movieId is supplied.</p></div>
      <div class="form-grid">
        ${fieldHtml('w_movieSelect', 'Movie (live kichole catalog)', `<select class="select" id="w_movieSelect">${movieOptions.join('')}</select>`, `Catalog ${cat.error ? 'unavailable: ' + esc(cat.error) : 'loaded from kichole.com/catalog'}. New dates appear automatically as soon as kichole creates shows.`, 'span-2')}
        ${fieldHtml('w_movieId', 'Movie ID', `<input class="input mono" id="w_movieId" value="${esc(w.movie.id)}" spellcheck="false">`, 'UUID from the catalog. Edit it to watch any other movie.')}
        ${fieldHtml('w_movieTitle', 'Title (used in alerts)', `<input class="input" id="w_movieTitle" value="${esc(w.movie.title || '')}" placeholder="Avengers: Doomsday">`)}
        ${fieldHtml('w_movieSlug', 'Slug', `<input class="input" id="w_movieSlug" value="${esc(w.movie.slug || '')}" placeholder="avengers-doomsday">`)}
      </div>
      <div class="field">
        <span class="field-label">Venues</span>
        <div class="venue-list" id="venueChips">${venueChips || '<span class="notice">No venue catalog available — enter venue IDs below.</span>'}</div>
        <span class="field-hint">Checked venues are watched in parallel. Default: Bashundhara City.</span>
      </div>
      ${fieldHtml('w_venuesExtra', 'Extra venue IDs (comma separated)', `<input class="input mono" id="w_venuesExtra" value="${esc(extraVenues.join(', '))}" placeholder="8be12859-1385-45b6-89da-46ab8154ea3d" spellcheck="false">`, 'Add venues that are not listed in the catalog above. Leave empty if all your venues are checked.')}
    </div>`;

    const s2 = `<div class="sec">
      <div class="sec-head"><h3>📅 Dates &amp; seats</h3><p>Which showtimes count as a match. The engine scans every Selling show on those dates and finds runs of adjacent available seats in the same row.</p></div>
      <div class="field">
        <span class="field-label">Target dates</span>
        <div class="date-chips" id="dateChips"></div>
        <div class="date-add">
          <input type="date" class="input" id="w_newDate" data-nodirty="1" aria-label="New date">
          <button type="button" class="btn sm" data-action="date-add">+ Add date</button>
          <span class="field-hint">Shows past kichole's 2-day public horizon are still detected — the watcher reads the full movie schedule.</span>
        </div>
      </div>
      <div class="form-grid">
        ${fieldHtml('w_seats', 'Seats needed', `<input class="input" type="number" id="w_seats" min="1" max="10" step="1" value="${esc(w.seats_needed)}">`, '1–10 (kichole allows max 10 seats per order).')}
        ${fieldHtml('w_maxgap', 'Max gap inside a block', `<input class="input" type="number" id="w_maxgap" min="0" max="3" step="1" value="${esc(w.max_gap)}">`, '0 = strictly consecutive seats. 1+ tolerates one or more taken seats between your seats (adjacent mode only).')}
        ${fieldHtml('w_formats', 'Formats (comma separated, empty = any)', `<input class="input" id="w_formats" value="${esc((w.formats || []).join(', '))}" placeholder="2D, 3D">`, 'For example "2D" or "2D, 3D". Matches the show format field.')}
        ${fieldHtml('w_time_from_h', 'Earliest showtime (12-hour, Dhaka)', time12Html('w_time_from', w.time_from, 'Earliest showtime'), 'Optional, Bangladesh time (Asia/Dhaka, GMT+6). Leave the hour as “—” for no limit.')}
        ${fieldHtml('w_time_to_h', 'Latest showtime (12-hour, Dhaka)', time12Html('w_time_to', w.time_to, 'Latest showtime'), 'Optional, Bangladesh time (Asia/Dhaka, GMT+6). Leave the hour as “—” for no limit.')}
        ${fieldHtml('w_pref_cats', 'Preferred seat categories', `<input class="input" id="w_pref_cats" value="${esc((w.preferred_categories || []).join(', '))}" placeholder="semi-recliner, vip">`, 'Optional. Matching categories add a small bonus (+8) on top of the automatic hall-aware seat score.')}
        ${fieldHtml('w_pref_rows', 'Preferred rows', `<input class="input" id="w_pref_rows" value="${esc((w.preferred_rows || []).join(', '))}" placeholder="H, J, K">`, 'Optional. Comma-separated row labels. A preferred row overrides the generic depth penalty and adds a bonus (+10).')}
        ${fieldHtml('w_avoid_rows', 'Rows to avoid', `<input class="input" id="w_avoid_rows" value="${esc((w.avoid_rows || []).join(', '))}" placeholder="A, P">`, 'Optional. Seats in these rows are ignored entirely.')}
      </div>
      <div class="toggle-grid">
        ${toggleHtml('w_adjacent', w.require_adjacent !== false, 'Require adjacent seats', 'Seats must sit next to each other in the same row. Turn off to accept any N available seats.')}
        ${toggleHtml('w_nearmiss', w.near_miss_enabled !== false, '“Almost there” predictions', 'When a held seat next to your seats is about to be released within the look-ahead window, send a heads-up.')}
      </div>
    </div>`;

    const s3 = `<div class="sec">
      <div class="sec-head"><h3>⏱ Polling &amp; performance</h3><p>How often the engine checks the API and how it handles noisy, fast-changing availability.</p></div>
      <div class="toggle-grid">
        ${toggleHtml('w_enabled', w.enabled !== false, 'Watcher enabled', 'Master switch. Pausing stops all API polling and alerts.')}
        ${toggleHtml('w_queue', w.monitor_queue !== false, 'Monitor waiting room', 'Alerts when kichole activates the virtual waiting room for a watched show.')}
        ${toggleHtml('w_newshows', w.track_new_shows !== false, 'Alert on new shows', 'Announces new showtimes the moment they are listed — for example 19 Dec shows.')}
      </div>
      <div class="form-grid">
        ${fieldHtml('w_poll', 'Poll interval (seconds)', `<input class="input" type="number" id="w_poll" min="5" max="600" step="1" value="${esc(w.poll_seconds)}">`, '5–600. 20–30s is a good balance; do not hammer the API.')}
        ${fieldHtml('w_confirm', 'Confirm scans before alerting', `<input class="input" type="number" id="w_confirm" min="1" max="10" step="1" value="${esc(w.confirm_polls)}">`, 'A block must be seen on this many consecutive scans before the first alert fires (1 = alert immediately).')}
        ${fieldHtml('w_cooldown', 'Alert cooldown (minutes)', `<input class="input" type="number" id="w_cooldown" min="0" max="1440" step="1" value="${esc(w.alert_cooldown_minutes)}">`, 'Minimum gap before re-alerting for the same seat block on a show.')}
        ${fieldHtml('w_lookahead', 'Lock-expiry look-ahead (seconds)', `<input class="input" type="number" id="w_lookahead" min="0" max="600" step="1" value="${esc(w.expiry_lookahead_seconds)}">`, 'Near-miss alerts fire when a locked neighbour frees within this window (holds last about 120s).')}
        ${fieldHtml('w_concurrency', 'Parallel requests', `<input class="input" type="number" id="w_concurrency" min="1" max="16" step="1" value="${esc(w.concurrency)}">`, 'How many shows are fetched at once (1–16).')}
      </div>
    </div>`;

    const s4 = `<div class="sec">
      <div class="sec-head"><h3>🔧 Advanced</h3><p>Endpoint overrides. Only change these if kichole moves its API.</p></div>
      <div class="form-grid">
        ${fieldHtml('w_api_base', 'API base URL', `<input class="input mono" id="w_api_base" value="${esc(w.api_base || '')}" spellcheck="false">`)}
        ${fieldHtml('w_web_base', 'Website base URL (booking links)', `<input class="input mono" id="w_web_base" value="${esc(w.web_base || '')}" spellcheck="false">`)}
        ${fieldHtml('w_timeout', 'Request timeout (seconds)', `<input class="input" type="number" id="w_timeout" min="5" max="120" step="1" value="${esc(w.request_timeout_seconds)}">`, 'The kichole API sometimes takes several seconds to finish a response.')}
      </div>
    </div>`;

    const saveBar = `<div class="save-bar">
      <div class="save-status" id="cfgStatus">All changes saved</div>
      <div class="save-actions">
        <button type="button" class="btn ghost" data-action="config-reset">Reset</button>
        <button type="submit" class="btn primary">💾 Save settings</button>
      </div>
    </div>`;

    const securityCard = `<div class="card security-card">
      <div class="sec">
        <div class="sec-head"><h3>🔐 Dashboard password</h3><p>Change the password used to sign in to this dashboard. Updating signs out every other device — this device stays signed in.</p></div>
        <div id="pwError" class="form-error hidden"></div>
        <div id="pwSuccess" class="form-ok hidden"></div>
        <div class="form-grid">
          ${fieldHtml('pw_current', 'Current password', `<input class="input" type="password" id="pw_current" autocomplete="current-password" spellcheck="false">`, '', 'span-2')}
          ${fieldHtml('pw_new', 'New password', `<input class="input" type="password" id="pw_new" autocomplete="new-password" spellcheck="false">`, 'At least 6 characters.')}
          ${fieldHtml('pw_confirm', 'Confirm new password', `<input class="input" type="password" id="pw_confirm" autocomplete="new-password" spellcheck="false">`, 'Type the new password once more.')}
        </div>
        <div class="save-actions" style="margin-top:14px">
          <button type="button" class="btn primary" data-action="change-password">🔐 Update password</button>
        </div>
      </div>
    </div>`;

    el.innerHTML = `<form id="configForm" novalidate autocomplete="off">
      <div id="cfgError" class="form-error hidden"></div>
      <div class="card">${s1}${s2}${s3}${s4}</div>
      ${saveBar}
    </form>
    ${securityCard}`;
    renderDateChips();
    refreshTime12Preview('w_time_from');
    refreshTime12Preview('w_time_to');
    CW.updateDirtyIndicators();
  }

  function collectWatchForm() {
    syncTime12('w_time_from');
    syncTime12('w_time_to');
    const base = state.config.watch;
    const venues = $$('#venueChips input[data-venue-id]:checked').map((i) => i.dataset.venueId);
    const extra = val('w_venuesExtra').split(/[\s,]+/).map((s) => s.trim()).filter(Boolean);
    const enabledEl = $('#w_enabled');
    return {
      enabled: enabledEl ? enabledEl.checked : base.enabled,
      movie: { id: val('w_movieId'), slug: val('w_movieSlug'), title: val('w_movieTitle') },
      venues: Array.from(new Set([...venues, ...extra])),
      dates: [...(base.dates || [])],
      seats_needed: numOrNull('w_seats'),
      require_adjacent: $('#w_adjacent').checked,
      max_gap: numOrNull('w_maxgap'),
      formats: listVal('w_formats').map((x) => x.toUpperCase()),
      time_from: val('w_time_from') || null,
      time_to: val('w_time_to') || null,
      preferred_rows: listVal('w_pref_rows').map((x) => x.toUpperCase()),
      avoid_rows: listVal('w_avoid_rows').map((x) => x.toUpperCase()),
      preferred_categories: listVal('w_pref_cats').map((x) => x.toLowerCase()),
      poll_seconds: numOrNull('w_poll'),
      confirm_polls: numOrNull('w_confirm'),
      alert_cooldown_minutes: numOrNull('w_cooldown'),
      expiry_lookahead_seconds: numOrNull('w_lookahead'),
      near_miss_enabled: $('#w_nearmiss').checked,
      monitor_queue: $('#w_queue').checked,
      track_new_shows: $('#w_newshows').checked,
      api_base: val('w_api_base'),
      web_base: val('w_web_base'),
      request_timeout_seconds: numOrNull('w_timeout'),
      concurrency: numOrNull('w_concurrency'),
    };
  }

  async function saveConfig() {
    const cfg = { watch: collectWatchForm(), notifications: state.config.notifications };
    CW.setFormError('cfgError', null);
    try {
      const res = await CW.api('/api/config', { method: 'PUT', body: JSON.stringify(cfg) });
      state.config = CW.clone(res.config);
      state.cfgDirty = false;
      CW.toastText('Watch settings saved.', 'ok', 3500, '💾');
      renderConfig(true);
      if (typeof CW.refresh === 'function') CW.refresh();
    } catch (e) {
      CW.setFormError('cfgError', 'Could not save: ' + e.message);
      CW.toastText('Save failed: ' + e.message, 'err', 6000, '⚠️');
    }
  }

  function resetConfig() {
    if (!state.dash) return;
    state.config = CW.clone(state.dash.config);
    state.cfgDirty = false;
    CW.setFormError('cfgError', null);
    renderConfig(true);
    CW.toastText('Reverted to saved settings.', 'info', 2500, '↩️');
  }

  async function changePassword(btn) {
    const raw = (id) => { const el = document.getElementById(id); return el ? el.value : ''; };
    const okEl = document.getElementById('pwSuccess');
    const fail = (msg) => { if (okEl) okEl.classList.add('hidden'); CW.setFormError('pwError', msg); };
    const cur = raw('pw_current'), nw = raw('pw_new'), cf = raw('pw_confirm');
    CW.setFormError('pwError', null);
    if (okEl) okEl.classList.add('hidden');
    if (!cur) return fail('Enter your current password.');
    if (nw.length < 6) return fail('New password must be at least 6 characters.');
    if (nw !== cf) return fail('The new passwords do not match.');
    if (nw === cur) return fail('New password must be different from the current one.');
    const original = btn ? btn.textContent : '';
    if (btn) { btn.disabled = true; btn.textContent = 'Updating…'; }
    try {
      const res = await CW.api('/api/auth/change-password', {
        method: 'POST',
        body: JSON.stringify({ current_password: cur, new_password: nw }),
      });
      for (const id of ['pw_current', 'pw_new', 'pw_confirm']) { const el = document.getElementById(id); if (el) el.value = ''; }
      if (okEl) { okEl.textContent = '✓ ' + (res.detail || 'Password updated.'); okEl.classList.remove('hidden'); }
      CW.toastText('Dashboard password updated.', 'ok', 3500, '🔐');
    } catch (e) {
      fail(e.message);
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = original || '🔐 Update password'; }
    }
  }

  Object.assign(CW, { renderConfig, renderDateChips, addDate, removeDate, collectWatchForm, saveConfig, resetConfig, changePassword, syncTime12, refreshTime12Preview });
})();
