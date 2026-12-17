/* CineWatch — overview view: hero, stats, show cards with seat maps */
(() => {
  'use strict';
  const CW = window.CW;
  const { $, esc, state, STATUS_NAME } = CW;

  function policyText(p) {
    if (!p || typeof p !== 'object') return '—';
    const parts = [];
    if (p.holdDurationMinutes != null) parts.push(`${p.holdDurationMinutes} min hold`);
    if (p.maxSeatsPerOrder != null) parts.push(`max ${p.maxSeatsPerOrder}/order`);
    parts.push(p.requireSignIn ? 'sign-in required' : 'sign-in optional');
    if (p.turnstileUnavailable) parts.push('Turnstile unavailable');
    else if (p.turnstileRequired) parts.push(`Turnstile required (${p.turnstileAction || 'seat-hold'})`);
    else parts.push('Turnstile off');
    if (p.highDemand) parts.push('high demand');
    return parts.join(' · ');
  }

  // Kichole reports prices in paisa (1 BDT = 100 paisa).
  function taka(paisa) {
    const n = Number(paisa);
    if (!isFinite(n)) return String(paisa ?? '');
    return '৳' + (n / 100).toLocaleString('en-US', { maximumFractionDigits: 2 });
  }

  function priceText(s) {
    const parts = [];
    const pr = s.priceRange;
    if (pr && typeof pr === 'object' && (pr.minPaisa != null || pr.maxPaisa != null)) {
      const min = pr.minPaisa;
      const max = pr.maxPaisa;
      parts.push(min === max ? taka(min) : `${taka(min ?? max)} – ${taka(max ?? min)}`);
    }
    const pricing = Array.isArray(s.pricing) ? s.pricing.filter((p) => p && typeof p === 'object') : [];
    const cats = [...new Set(pricing.map((p) => p.category).filter(Boolean))];
    if (cats.length) parts.push(cats.join(', '));
    else if (pricing.length) parts.push(pricing.map((p) => `${p.category || ''} ${p.price != null ? taka(p.price) : ''}`.trim()).filter(Boolean).join(' · '));
    return parts.join(' · ') || '—';
  }

  function seatMapHtml(s) {
    const a = s.analysis;
    const g = a && a.grid;
    if (!g || !Array.isArray(g.rows) || !g.rows.length) return '<div class="notice">Seat map not available.</div>';
    const minCol = g.minCol;
    const maxCol = g.maxCol;
    const cols = Math.max(1, g.cols || (maxCol - minCol + 1));
    const bestIds = new Set((a.best && a.best.seatIds) || []);

    // Rows arrive in screen-to-back order (row A nearest the screen). Column order follows the
    // venue's orientation flag. Band headers keep special rows (e.g. Semi Recliner) in place.
    const colOrder = [];
    for (let c = minCol; c <= maxCol; c++) colOrder.push(c);
    if (g.reverseColumnOrder) colOrder.reverse();
    const rowList = g.rows || [];

    let ruler = '<span class="rlabel"></span>';
    for (const c of colOrder) ruler += `<span class="ruler">${c}</span>`;

    let rowsHtml = '';
    let lastBand = null;
    for (const row of rowList) {
      if (row.band && row.band !== lastBand) {
        rowsHtml += `<div class="band-row"><span class="band-name">${esc(row.band)}</span></div>`;
        lastBand = row.band;
      }
      const byCol = new Map((row.seats || []).map((st) => [st.c, st]));
      let cells = `<span class="rlabel">${esc(row.label)}</span>`;
      for (const c of colOrder) {
        const st = byCol.get(c);
        if (!st) { cells += '<span class="seat-empty"></span>'; continue; }
        const cls = ['seat', 's' + st.s];
        if (bestIds.has(st.id)) cls.push('best');
        if (st.soon) cls.push('soon');
        const quality = (st.q != null ? ` · quality ${st.q}/100` : '') + (st.note ? ` · ${st.note}` : '');
        const tip = `${st.id}${st.cat ? ' · ' + st.cat : ''} · ${STATUS_NAME[st.s] || 'Seat'}${quality}${st.soon ? ' · lock expiring soon' : ''}`;
        cells += `<span class="${cls.join(' ')}" title="${esc(tip)}"></span>`;
      }
      rowsHtml += `<div class="seat-row" style="--cols:${cols}">${cells}</div>`;
    }

    return `<div class="seatmap-scroll"><div class="seatmap">
      <div class="screen" title="Screen"></div>
      <div class="seat-row" style="--cols:${cols}">${ruler}</div>
      ${rowsHtml}
    </div></div>`;
  }

  function showCard(s) {
    const a = s.analysis || null;
    const counts = (a && a.counts) || { available: 0, locked: 0, booked: 0, blocked: 0 };
    const avail = counts.available || 0;
    const best = a && a.best;
    const near = (a && a.nearMisses) || [];
    const isHit = !!(s.eligible && a && a.qualifying);
    const isNear = !!s.eligible && !isHit && near.length > 0;
    const expanded = state.expanded.has(s.id);
    const queueOn = !!(s.queue && s.queue.isActive);
    const sid = String(s.id || '');

    const badges = [];
    if (isHit) badges.push(`<span class="badge green">🎯 READY · row ${esc(best.row)}</span>`);
    if (isNear) badges.push(`<span class="badge amber">👀 almost · lock frees in ~${Number(near[0].secondsLeft) || 0}s</span>`);
    if (!s.eligible) badges.push(`<span class="badge">⛔ filtered: ${esc(s.filterReason || 'excluded by watch rules')}</span>`);
    if (queueOn) badges.push('<span class="badge violet">🚦 waiting room active</span>');
    if (a && a.scatteredNote) badges.push(`<span class="badge blue">${avail} seats scattered — no ${a.seatsNeeded} in a row</span>`);
    if (s.error) badges.push(`<span class="badge red">⚠ ${esc(CW.shorten(s.error, 60))}</span>`);
    if (!badges.length) badges.push('<span class="badge">no matching block</span>');

    const whyHtml = (b) => {
      if (!b) return '';
      const good = (b.reasons || []).length ? ' · ' + esc(b.reasons.join(', ')) : '';
      const warn = (b.warnings || []).length ? ` <span class="warn-why">⚠ ${esc(b.warnings.join(' · '))}</span>` : '';
      return `score ${b.score}/100${good}${warn}`;
    };

    let body = '';
    if (isHit && best) {
      body += `<div class="best-line"><span class="tag">Best block</span><span>Row <b>${esc(best.row)}</b></span>${
        (best.seatIds || []).map((id) => `<span class="seat-chip">${esc(id)}</span>`).join('')
      }<span class="why">${whyHtml(best)}</span></div>`;
    } else if (isNear) {
      const nm = near[0];
      body += `<div class="best-line warn"><span class="tag">Almost</span><span>Row <b>${esc(nm.row)}</b> · frees in ~${Number(nm.secondsLeft) || 0}s</span>${
        (nm.seatIds || []).map((id) => `<span class="seat-chip">${esc(id)}</span>`).join('')
      }<span class="seat-chip locked" title="Locked — frees in ~${Number(nm.secondsLeft) || 0}s">${esc(nm.lockedSeat)} 🔒</span><span class="why">${whyHtml(nm)}</span></div>`;
    }
    if (a && Array.isArray(a.available) && a.available.length) {
      const list = a.available.slice(0, 28);
      const more = a.available.length - list.length;
      body += `<div class="avail-strip"><span class="field-label">Open seats</span>${
        list.map((x) => {
          const tip = `${x.cat || 'seat'}${x.q != null ? ' · quality ' + x.q + '/100' : ''}${x.note ? ' · ' + x.note : ''}`;
          return `<span class="seat-chip plain" title="${esc(tip)}">${esc(x.id)}</span>`;
        }).join('')
      }${more > 0 ? `<span class="more">+${more} more</span>` : ''}</div>`;
    }

    let detail = '';
    if (expanded) {
      detail = `<div class="show-detail">
        <div class="count-row">
          <span class="count-pill"><i class="sw s0"></i>Available <b>${counts.available}</b></span>
          <span class="count-pill"><i class="sw s1"></i>Locked <b>${counts.locked}</b></span>
          <span class="count-pill"><i class="sw s2"></i>Booked <b>${counts.booked}</b></span>
          <span class="count-pill"><i class="sw s3"></i>Blocked <b>${counts.blocked}</b></span>
          <span class="count-pill"><i class="sw best"></i>Best block</span>
          <span class="count-pill">Total <b>${a ? a.totalSeats : (s.totalSeats ?? '—')}</b></span>
        </div>
        ${seatMapHtml(s)}
        <div class="seatmap-note">Row A is nearest the screen · hover any seat for its quality score and notes · ${esc(CW.fmtTimeShort(s.lastCheckedMs))} Dhaka</div>
        <div class="detail-grid">
          <div><span>Sweet-spot rows</span><b>${esc(((a && a.hall && a.hall.sweetRows) || []).join(', ') || '—')}</b></div>
          <div><span>Top open seat</span><b>${a && a.available && a.available.length ? esc(`${a.available[0].id} · ${a.available[0].q}/100${a.available[0].note ? ' · ' + a.available[0].note : ''}`) : '—'}</b></div>
          <div><span>Hold policy</span><b>${esc(policyText(s.holdPolicy))}</b></div>
          <div><span>Waiting room</span><b>${queueOn ? 'Active — queue required' : (s.queue ? 'Inactive' : 'Not checked')}</b></div>
          <div><span>Prices</span><b>${esc(priceText(s))}</b></div>
          <div><span>Last checked</span><b>${esc(CW.fmtAgo(s.lastCheckedMs))}${s.error ? ' · ⚠ ' + esc(CW.shorten(s.error, 70)) : ''}</b></div>
        </div>
      </div>`;
    }

    return `<article class="show-card${isHit ? ' is-hit' : ''}${isNear ? ' is-near' : ''}${!s.eligible ? ' is-dim' : ''}">
      <div class="show-head">
        <div class="show-time" title="${esc(CW.fmtDateLong(s.date))} · ${esc(CW.fmtShowTime(s.time))} Bangladesh time"><span class="t">${esc(CW.fmtShowTime(s.time))}</span><span class="fmt">${esc(s.format || '—')} · Dhaka</span></div>
        <div class="show-info">
          <div class="show-date">${esc(CW.fmtDate(s.date))}<span class="lang">${esc(s.language || '')}</span><span class="sid">#${esc(sid.slice(0, 8))}</span></div>
          <div class="show-badges">${badges.join('')}</div>
        </div>
        <div class="show-avail"><span class="num ${avail > 0 ? 'some' : 'zero'}">${avail}</span><span class="lbl">available</span></div>
      </div>
      ${body ? `<div class="show-body">${body}</div>` : ''}
      <div class="show-foot">
        <div class="meta">
          <span>${esc(s.totalSeats ?? '—')} seats</span>
          <span>longest run ${CW.longestRun(a)}</span>
          <span>checked ${esc(CW.fmtAgo(s.lastCheckedMs))}</span>
        </div>
        <div class="actions">
          <button type="button" class="btn ghost sm" data-action="toggle-details" data-id="${esc(sid)}">${expanded ? 'Hide seat map' : '🪑 Seat map'}</button>
          <a class="btn green sm" href="${esc(s.url)}" target="_blank" rel="noopener">Open seat map ↗</a>
        </div>
      </div>
      ${detail}
    </article>`;
  }

  function renderOverview() {
    const el = $('#view-overview');
    const d = state.dash;
    if (!el) return;
    if (!d) {
      el.innerHTML = '<div class="card empty"><div class="big">📡</div><h3>Connecting to CineWatch…</h3><p>Loading dashboard state.</p></div>';
      return;
    }

    const st = d.status || {};
    const w = (d.config && d.config.watch) || {};
    const shows = d.shows || [];
    const eligible = shows.filter((s) => s.eligible);
    const ineligible = shows.filter((s) => !s.eligible);
    const withSeats = eligible.filter((s) => (s.analysis && s.analysis.counts && s.analysis.counts.available) > 0);
    const hits = eligible.filter((s) => s.analysis && s.analysis.qualifying);
    const almost = eligible.filter((s) => s.analysis && (s.analysis.nearMisses || []).length > 0);
    const availSum = eligible.reduce((acc, s) => acc + ((s.analysis && s.analysis.counts && s.analysis.counts.available) || 0), 0);
    const bestRun = eligible.reduce((m, s) => Math.max(m, CW.longestRun(s.analysis)), 0);
    const missing = d.dates_missing || [];
    const need = Number(w.seats_needed) || 3;
    const adj = w.require_adjacent !== false;

    // ---- hero
    let heroTitle;
    let heroClass = '';
    if (!shows.length) heroTitle = 'Waiting for shows to be published';
    else if (hits.length) { heroTitle = `🎯 ${hits.length} show${hits.length > 1 ? 's' : ''} ready to book right now`; heroClass = ' hit'; }
    else if (withSeats.length) heroTitle = `${withSeats.length} show${withSeats.length > 1 ? 's' : ''} with open seats — no complete block yet`;
    else heroTitle = 'No matching seats available yet';
    const heroSub = `Last scan ${st.last_poll_at_ms ? `${CW.fmtAgo(st.last_poll_at_ms)} (${CW.fmtTimeShort(st.last_poll_at_ms)} Dhaka)` : '—'}${st.last_poll_ms != null ? ` · ${st.last_poll_ms} ms` : ''} · ${eligible.length} of ${shows.length} shows pass filters · ${availSum} seat${availSum === 1 ? '' : 's'} open`;

    const hero = `<div class="card hero">
      <div class="hero-main">
        <div class="hero-kicker">LIVE WATCH · ${esc((w.movie && (w.movie.title || w.movie.slug)) || 'movie')}</div>
        <div class="hero-title${heroClass}">${heroTitle}</div>
        <div class="hero-sub">${esc(heroSub)}</div>
        <div class="hero-actions">
          <button type="button" class="btn sm ghost" data-action="enable-desktop">🔔 Desktop alerts</button>
          <button type="button" class="btn sm ghost" data-action="scan">↻ Scan now</button>
        </div>
      </div>
      <div class="hero-side">
        <div class="scan-box">
          <div class="scan-top"><span>Next scan</span><b data-countdown="next-poll">—</b></div>
          <div class="progress"><i data-progress="next-poll"></i></div>
          <div class="scan-sub">${st.enabled ? `every ${esc(st.poll_seconds ?? w.poll_seconds ?? '—')}s · ${esc(st.poll_count || 0)} polls done` : 'Watcher is paused'}</div>
        </div>
      </div>
    </div>`;

    // ---- banners
    let banners = '';
    if (!st.enabled) banners += '<div class="banner info">⏸ <div>Watcher is <b>paused</b>. Press <b>▶ Resume</b> in the top bar (or the toggle in Watch Config) to resume polling.</div></div>';
    if (missing.length) {
      banners += `<div class="banner">⏳ <div>No shows published yet for <b>${esc(missing.map(CW.fmtDate).join(', '))}</b>. Kichole's public schedule only shows 2 days ahead, but CineWatch reads the movie's full schedule so it will catch new shows the moment they are created — and alert you automatically.</div></div>`;
    }
    if (st.api_ok === false) {
      banners += `<div class="banner err">⚠ <div><b>API problem:</b> ${esc(st.last_error || 'request failed')} — retrying every ${esc(st.poll_seconds)}s (${esc(st.consecutive_errors || 0)} consecutive error${st.consecutive_errors === 1 ? '' : 's'}).</div></div>`;
    }

    // ---- stats
    const stats = [
      { label: 'Shows tracked', value: shows.length, sub: `${eligible.length} eligible · ${ineligible.length} filtered out`, cls: '' },
      { label: 'Seats available', value: availSum, sub: 'across eligible shows', cls: availSum ? 'green' : '' },
      { label: 'Ready blocks', value: hits.length, sub: `needs ${need} ${adj ? 'adjacent seats' : 'seats'}`, cls: hits.length ? 'green' : '' },
      { label: adj ? 'Longest run' : 'Seats needed', value: adj ? bestRun : need, sub: adj ? `need ${need} in one row` : 'scattered seats allowed', cls: adj && bestRun >= need ? 'green' : '' },
      { label: 'Last scan', value: st.last_poll_ms != null ? st.last_poll_ms + ' ms' : '—', sub: st.api_ok === false ? '⚠ API error — retrying' : `polls: ${st.poll_count || 0}`, cls: st.api_ok === false ? 'rose' : '' },
      { label: 'Hits / alerts', value: `${st.hits_total || 0} / ${st.alerts_sent_total || 0}`, sub: st.polling ? 'scanning now…' : 'since start', cls: (st.hits_total || 0) ? 'green' : '' },
    ];
    const statsHtml = `<div class="stat-grid">${stats.map((x) => `<div class="stat ${x.cls}"><div class="stat-label">${esc(x.label)}</div><div class="stat-value">${esc(x.value)}</div><div class="stat-sub">${esc(x.sub)}</div></div>`).join('')}</div>`;

    // ---- filter toolbar
    const filters = [
      { key: 'all', label: 'All', n: shows.length },
      { key: 'seats', label: 'With seats', n: withSeats.length },
      { key: 'hits', label: 'Ready', n: hits.length },
      { key: 'almost', label: 'Almost', n: almost.length },
      { key: 'ineligible', label: 'Filtered out', n: ineligible.length },
    ];
    let visible;
    switch (state.showFilter) {
      case 'seats': visible = withSeats; break;
      case 'hits': visible = hits; break;
      case 'almost': visible = almost; break;
      case 'ineligible': visible = ineligible; break;
      default: visible = shows;
    }
    const sorted = visible.slice().sort((a, b) => {
      const qa = a.eligible && a.analysis && a.analysis.qualifying ? 0 : 1;
      const qb = b.eligible && b.analysis && b.analysis.qualifying ? 0 : 1;
      if (qa !== qb) return qa - qb;
      return (String(a.date) + String(a.time)).localeCompare(String(b.date) + String(b.time));
    });

    const seg = `<div class="seg" role="tablist">${filters.map((f) => `<button type="button" class="${state.showFilter === f.key ? 'active' : ''}" data-action="show-filter" data-filter="${f.key}">${esc(f.label)} <i>${f.n}</i></button>`).join('')}</div>`;

    let listHtml;
    if (!shows.length) {
      listHtml = `<div class="card empty">
        <div class="big">🍿</div>
        <h3>No shows on sale yet for your dates</h3>
        <p>CineWatch checks the schedule every ${esc(w.poll_seconds ?? 30)}s. New shows — including later dates outside the public 2-day visibility window — will appear here the moment kichole creates them.</p>
        <button type="button" class="btn primary sm" data-action="scan">↻ Scan now</button>
      </div>`;
    } else if (!sorted.length) {
      listHtml = '<div class="card empty"><div class="big">🔍</div><h3>Nothing in this filter</h3><p>Switch to "All" to see every tracked show.</p></div>';
    } else {
      listHtml = `<div class="show-list">${sorted.map(showCard).join('')}</div>`;
    }

    el.innerHTML = `${hero}
      ${banners}
      ${statsHtml}
      <div class="list-toolbar"><h3>Shows on ${esc((w.dates || []).map(CW.fmtDate).join(' & ') || '—')}</h3>${seg}</div>
      ${listHtml}
      <div class="notice">CineWatch only reads public data — it never locks or books seats. When a hit fires, open the seat map and grab the seats quickly (sign-in + Turnstile required, hold lasts ~2 minutes). All showtimes, logs and timestamps are shown in Bangladesh time (Asia/Dhaka, GMT+6) on a 12-hour clock.</div>`;
  }

  CW.showCard = showCard;
  CW.renderOverview = renderOverview;
})();
