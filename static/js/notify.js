/* CineWatch — notification channels (Discord webhook, Telegram bot, ntfy.sh) */
(() => {
  'use strict';
  const CW = window.CW;
  const { $, $$, esc, state, fieldHtml, toggleHtml } = CW;

  function channelCard(ch, c, h) {
    const meta = CW.CHANNEL_META[ch];
    const p = meta.prefix;
    const events = c.events || [];
    const evBoxes = CW.EVENT_KEYS.map((k) => `<label class="chip-check"><input type="checkbox" data-events="${ch}" data-event="${k}"${events.includes(k) ? ' checked' : ''}><span>${CW.EVENT_META[k].icon} ${CW.EVENT_META[k].label}</span></label>`).join('');

    let fields = '';
    if (ch === 'discord') {
      fields = fieldHtml('d_webhook_url', 'Webhook URL',
        `<input class="input mono" id="d_webhook_url" value="${esc(c.webhook_url || '')}" placeholder="https://discord.com/api/webhooks/123…/abc…" spellcheck="false">`,
        'Discord → Server Settings → Integrations → Webhooks → New Webhook → Copy Webhook URL.', 'span-2')
        + fieldHtml('d_username', 'Sender name',
          `<input class="input" id="d_username" value="${esc(c.username || 'CineWatch')}" maxlength="80">`,
          'Shown as the bot name in Discord.');
    } else if (ch === 'telegram') {
      fields = fieldHtml('t_bot_token', 'Bot token',
        `<input class="input mono" id="t_bot_token" value="${esc(c.bot_token || '')}" placeholder="123456789:ABC-DEF…" spellcheck="false">`,
        'Create a bot with @BotFather in Telegram and paste the token here.')
        + fieldHtml('t_chat_id', 'Chat ID',
          `<input class="input mono" id="t_chat_id" value="${esc(c.chat_id || '')}" placeholder="-1001234567890 or 123456789" spellcheck="false">`,
          'Send a message to your bot, then read the chat id from getUpdates (or use @userinfobot).')
        + fieldHtml('t_api_base', 'API base',
          `<input class="input mono" id="t_api_base" value="${esc(c.api_base || 'https://api.telegram.org')}" spellcheck="false">`,
          'Only change this for a local Bot API server.');
    } else {
      const names = ['min', 'low', 'default', 'high', 'urgent'];
      const opts = [1, 2, 3, 4, 5].map((v) => `<option value="${v}"${Number(c.priority || 4) === v ? ' selected' : ''}>${v} — ${names[v - 1]}</option>`).join('');
      fields = fieldHtml('n_server', 'Server',
        `<input class="input mono" id="n_server" value="${esc(c.server || 'https://ntfy.sh')}" spellcheck="false">`,
        'Use https://ntfy.sh or your self-hosted ntfy server.')
        + fieldHtml('n_topic', 'Topic',
          `<input class="input mono" id="n_topic" value="${esc(c.topic || '')}" placeholder="cinewatch-doomsday-7f3k9q" spellcheck="false">`,
          'Pick a hard-to-guess topic — anyone who knows it can read it unless you add a token.')
        + fieldHtml('n_token', 'Access token (optional)',
          `<input class="input mono" id="n_token" value="${esc(c.token || '')}" placeholder="tk_…" spellcheck="false">`,
          'Sent as Authorization: Bearer … for protected topics.')
        + fieldHtml('n_priority', 'Priority',
          `<select class="select" id="n_priority">${opts}</select>`,
          'Urgent (5) bypasses some phone quiet modes.')
        + fieldHtml('n_tags', 'Tags (emoji shortcodes)',
          `<input class="input" id="n_tags" value="${esc(c.tags || '')}" placeholder="rotating_light,movie">`,
          'Comma-separated ntfy tags shown as emoji.')
        + fieldHtml('', 'Click action',
          toggleHtml('n_click_url', c.click_url !== false, 'Open seat map on tap', 'Sets the notification Click header to the booking URL.'));
    }

    const health = h && h.last_at_ms
      ? `<span class="badge ${h.ok ? 'green' : 'red'}" title="${esc(h.last_detail || '')}">${h.ok ? 'last delivery ok' : 'last delivery failed'} · ${esc(CW.fmtAgo(h.last_at_ms))}</span>`
      : '<span class="badge">no deliveries yet</span>';

    return `<div class="card channel">
      <div class="channel-head">
        <div class="channel-icon ${ch}">${meta.glyph}</div>
        <div class="channel-title"><h3>${esc(meta.name)} ${health}</h3><p>${esc(meta.desc)}</p></div>
        <label class="switch" title="Enable / disable ${esc(meta.name)}"><input type="checkbox" id="${p}_enabled"${c.enabled ? ' checked' : ''}><span class="knob"></span></label>
      </div>
      <div class="channel-body">
        <div class="form-grid">${fields}</div>
        <div class="channel-events">
          <span class="lbl">Notify me for</span>
          <div class="chip-row">${evBoxes}</div>
        </div>
        <div class="channel-foot">
          <button type="button" class="btn" data-action="notify-test" data-channel="${ch}">✈ Send test</button>
          <div class="test-result" id="testResult-${ch}"></div>
        </div>
      </div>
    </div>`;
  }

  function renderNotify() {
    const el = $('#view-notify');
    if (!el || !state.config) return;
    const n = state.config.notifications || {};
    const d = state.dash || {};
    const health = d.channel_health || {};
    const cards = ['discord', 'telegram', 'ntfy'].map((ch) => channelCard(ch, n[ch] || {}, health[ch] || {})).join('');
    el.innerHTML = `<form id="notifyForm" novalidate autocomplete="off">
      <div id="ntError" class="form-error hidden"></div>
      <div class="notice" style="margin-bottom:12px">Pick where alerts go. Every channel can subscribe to specific event types, and <b>Send test</b> fires a real message immediately using the current (even unsaved) settings.</div>
      ${cards}
      <div class="save-bar">
        <div class="save-status" id="ntStatus">All changes saved</div>
        <div class="save-actions">
          <button type="button" class="btn ghost" data-action="notify-reset">Reset</button>
          <button type="submit" class="btn primary">💾 Save notifications</button>
        </div>
      </div>
    </form>`;
    for (const ch of ['discord', 'telegram', 'ntfy']) CW.renderTestResult(ch);
    CW.updateDirtyIndicators();
  }

  function collectNotifyForm() {
    const eventsOf = (ch) => $$(`input[data-events="${ch}"]:checked`).map((i) => i.dataset.event);
    return {
      discord: {
        enabled: $('#d_enabled').checked,
        events: eventsOf('discord'),
        username: $('#d_username').value.trim() || 'CineWatch',
        webhook_url: $('#d_webhook_url').value.trim(),
      },
      telegram: {
        enabled: $('#t_enabled').checked,
        events: eventsOf('telegram'),
        bot_token: $('#t_bot_token').value.trim(),
        chat_id: $('#t_chat_id').value.trim(),
        api_base: $('#t_api_base').value.trim() || 'https://api.telegram.org',
      },
      ntfy: {
        enabled: $('#n_enabled').checked,
        events: eventsOf('ntfy'),
        server: $('#n_server').value.trim() || 'https://ntfy.sh',
        topic: $('#n_topic').value.trim(),
        token: $('#n_token').value.trim(),
        priority: Number($('#n_priority').value) || 4,
        tags: $('#n_tags').value.trim(),
        click_url: $('#n_click_url').checked,
      },
    };
  }

  async function saveNotify() {
    const cfg = { watch: state.config.watch, notifications: collectNotifyForm() };
    CW.setFormError('ntError', null);
    try {
      const res = await CW.api('/api/config', { method: 'PUT', body: JSON.stringify(cfg) });
      state.config = CW.clone(res.config);
      state.notifyDirty = false;
      CW.toastText('Notification settings saved.', 'ok', 3500, '💾');
      renderNotify();
      if (typeof CW.refresh === 'function') CW.refresh();
    } catch (e) {
      CW.setFormError('ntError', 'Could not save: ' + e.message);
      CW.toastText('Save failed: ' + e.message, 'err', 6000, '⚠️');
    }
  }

  function resetNotify() {
    if (!state.dash) return;
    state.config.notifications = CW.clone(state.dash.config.notifications);
    state.notifyDirty = false;
    CW.setFormError('ntError', null);
    renderNotify();
    CW.toastText('Reverted to saved settings.', 'info', 2500, '↩️');
  }

  async function testChannel(ch, btn) {
    const name = (CW.CHANNEL_META[ch] && CW.CHANNEL_META[ch].name) || ch;
    let cfg;
    try { cfg = collectNotifyForm()[ch]; } catch (e) { CW.toastText('Open the Notifications tab first.', 'warn', 2500, '⚠️'); return; }
    const original = btn ? btn.textContent : '';
    if (btn) { btn.disabled = true; btn.textContent = 'Sending…'; }
    try {
      const res = await CW.api('/api/notifications/test', {
        method: 'POST',
        body: JSON.stringify({ channel: ch, config: { notifications: { [ch]: cfg } } }),
      });
      state.testResults[ch] = res.log || { ok: false, detail: 'no response from server' };
      if (res.ok) CW.toastText(`${name} test sent.`, 'ok', 3500, '✅');
      else CW.toastText(`${name} test failed: ${(res.log && res.log.detail) || 'unknown error'}`, 'err', 6500, '⚠️');
    } catch (e) {
      state.testResults[ch] = { ok: false, detail: e.message, channel: ch };
      CW.toastText('Test failed: ' + e.message, 'err', 6500, '⚠️');
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = original || '✈ Send test'; }
      CW.renderTestResult(ch);
      if (typeof CW.refresh === 'function') CW.refresh();
    }
  }

  Object.assign(CW, { renderNotify, collectNotifyForm, saveNotify, resetNotify, testChannel });
})();
