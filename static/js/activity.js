/* CineWatch — activity view: channel health, event feed, delivery log */
(() => {
  'use strict';
  const CW = window.CW;
  const { $, esc, state } = CW;

  function eventItemHtml(ev) {
    const meta = CW.EVENT_META[ev.type] || CW.EVENT_META.system;
    const delivered = ev.delivered || {};
    const chips = Object.entries(delivered).map(([ch, r]) => {
      const name = (CW.CHANNEL_META[ch] && CW.CHANNEL_META[ch].name) || ch;
      return `<span class="badge ${r.ok ? 'green' : 'red'}">${esc(name)} ${r.ok ? '✓' : '✗'}</span>`;
    }).join('');
    return `<div class="event-item ${esc(ev.type || 'system')}">
      <div class="event-icon">${meta.icon}</div>
      <div class="event-main">
        <div class="event-top">
          <span class="event-title">${esc(ev.title || meta.label)}</span>
          ${ev.priority === 'high' ? '<span class="badge amber">HIGH</span>' : ''}
          <span class="event-time">${esc(CW.fmtDateShort(ev.ts_ms))} ${esc(CW.fmtTime(ev.ts_ms))}</span>
        </div>
        <div class="event-msg">${esc(ev.message || '')}</div>
        ${ev.url ? `<div class="event-links"><a class="btn sm ghost" href="${esc(ev.url)}" target="_blank" rel="noopener">Open seat map ↗</a></div>` : ''}
        ${chips ? `<div class="deliv-chips">${chips}</div>` : ''}
      </div>
    </div>`;
  }

  function renderActivity() {
    const el = $('#view-activity');
    const d = state.dash;
    if (!el || !d) return;

    const health = d.channel_health || {};
    const tiles = ['discord', 'telegram', 'ntfy'].map((ch) => {
      const h = health[ch] || {};
      const meta = CW.CHANNEL_META[ch];
      const dot = h.last_at_ms ? (h.ok ? 'ok' : 'bad') : '';
      const label = h.last_at_ms ? (h.ok ? 'Operational' : 'Last attempt failed') : 'No deliveries yet';
      return `<div class="health-tile">
        <div class="h-top"><span class="status-dot ${dot}"></span>${esc(meta.name)}</div>
        <div class="h-sub">${label}${h.last_at_ms ? ' · ' + esc(CW.fmtAgo(h.last_at_ms)) : ''}</div>
        ${h.last_detail ? `<div class="h-sub mono">${esc(CW.shorten(h.last_detail, 160))}</div>` : ''}
      </div>`;
    }).join('');

    const events = d.events || [];
    const counts = {};
    for (const e of events) counts[e.type] = (counts[e.type] || 0) + 1;
    const filterButtons = [{ key: 'all', label: 'All', n: events.length }]
      .concat(CW.EVENT_KEYS.map((k) => ({ key: k, label: `${CW.EVENT_META[k].icon} ${CW.EVENT_META[k].label}`, n: counts[k] || 0 })))
      .map((b) => `<button type="button" class="${state.eventFilter === b.key ? 'active' : ''}" data-action="event-filter" data-filter="${b.key}">${esc(b.label)} <i>${b.n}</i></button>`)
      .join('');

    const filtered = events.filter((e) => state.eventFilter === 'all' || e.type === state.eventFilter);
    const feed = filtered.length
      ? `<div class="timeline">${filtered.map(eventItemHtml).join('')}</div>`
      : '<div class="empty"><div class="big">📭</div><h3>No events yet</h3><p>Alerts, new-show announcements, waiting-room changes and API problems will show up here as they happen.</p></div>';

    const deliveries = d.deliveries || [];
    const rows = deliveries.slice(0, 80).map((x) => {
      const name = (CW.CHANNEL_META[x.channel] && CW.CHANNEL_META[x.channel].name) || x.channel || '—';
      return `<tr>
        <td class="nowrap">${esc(CW.fmtDateShort(x.ts_ms))} ${esc(CW.fmtTime(x.ts_ms))}</td>
        <td class="nowrap">${esc(name)}</td>
        <td class="nowrap"><span class="ok-dot ${x.ok ? '' : 'bad'}"></span>${x.ok ? 'ok' : 'failed'}${x.status ? ' · ' + esc(x.status) : ''}</td>
        <td>${esc(x.event_title || x.event_type || '—')}</td>
        <td class="nowrap">${x.latency_ms != null ? esc(x.latency_ms) + ' ms' : '—'}</td>
        <td class="detail">${esc(x.detail || '')}</td>
      </tr>`;
    }).join('');
    const table = rows
      ? `<div class="table-wrap"><table class="deliv"><thead><tr><th>Time (Dhaka)</th><th>Channel</th><th>Result</th><th>Event</th><th>Latency</th><th>Detail</th></tr></thead><tbody>${rows}</tbody></table></div>`
      : '<div class="empty"><div class="big">📨</div><h3>No deliveries yet</h3><p>Once a channel is enabled and an alert fires (or you send a test), every delivery attempt is logged here.</p></div>';

    el.innerHTML = `
      <div class="health-grid">${tiles}</div>
      <div class="card">
        <div class="card-head">
          <div><h3>Event feed</h3><p>Newest first · ${events.length} stored (last 300 kept) · times in Dhaka (GMT+6, 12-hour)</p></div>
          <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
            <div class="seg">${filterButtons}</div>
            <button type="button" class="btn sm danger" data-action="clear-events">🗑 Clear</button>
          </div>
        </div>
        ${feed}
      </div>
      <div class="card">
        <div class="card-head"><div><h3>Delivery log</h3><p>Last ${deliveries.length} notification attempts</p></div></div>
        ${table}
      </div>`;
  }

  CW.renderActivity = renderActivity;
})();
