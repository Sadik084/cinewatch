"""Notification channels: Discord webhook, Telegram bot, ntfy.sh (plus self-hosted ntfy)."""
from __future__ import annotations

import asyncio
import html
import re
import time
from typing import Dict, List, Optional

import httpx

from .timefmt import fmt_date_en, fmt_time_12h

EVENT_ICON = {"hit": "🎯", "near_miss": "👀", "new_show": "🆕", "queue": "🚦", "system": "⚙️"}
EVENT_COLOR = {
    "hit": 0x22C55E,
    "near_miss": 0xF59E0B,
    "new_show": 0x3B82F6,
    "queue": 0xA855F7,
    "system": 0x64748B,
}
EVENT_LABEL = {
    "hit": "SEATS AVAILABLE",
    "near_miss": "ALMOST THERE",
    "new_show": "NEW SHOW",
    "queue": "WAITING ROOM",
    "system": "SYSTEM",
}
CHANNELS = ("discord", "telegram", "ntfy")
CHANNEL_LABELS = {"discord": "Discord", "telegram": "Telegram", "ntfy": "ntfy"}
NTFY_DEFAULT_TAGS = {"hit": "rotating_light,movie", "near_miss": "eyes,movie",
                     "new_show": "new,movie", "queue": "vertical_traffic_light", "system": "gear"}
ICON_TAGS = {"hit": "rotating_light", "near_miss": "eyes", "new_show": "new",
             "queue": "vertical_traffic_light", "system": "gear"}


def _ascii(value: str) -> str:
    return value.encode("ascii", "ignore").decode("ascii").strip()


def plain_text(event: dict) -> str:
    icon = ICON_ICON = EVENT_ICON.get(event.get("type", "system"), "⚙️")
    lines = [f"{icon} {event.get('title', 'CineWatch')}", "", event.get("message", "")]
    url = event.get("url")
    if url:
        lines += ["", f"Book / seat map: {url}"]
    return "\n".join(lines).strip()


def _summary_line(event: dict) -> str:
    """Show summary in Dhaka 12-hour clock: 'Sat, 19 Dec 2026 · 4:50 PM · 2D'."""
    show = event.get("show") or {}
    if show.get("date") and show.get("time"):
        parts = [fmt_date_en(show.get("date")), fmt_time_12h(show.get("time"))]
        if show.get("format"):
            parts.append(str(show.get("format")))
        return " · ".join(p for p in parts if p)
    return ""


def build_discord_payload(channel_cfg, event: dict) -> dict:
    etype = event.get("type", "system")
    fields = []
    show = event.get("show") or {}
    if show:
        fields.append({"name": "Show", "value": _summary_line(event), "inline": True})
    data = event.get("data") or {}
    if data.get("seats"):
        fields.append({"name": "Seats", "value": str(data["seats"])[:1000], "inline": True})
    if data.get("row"):
        fields.append({"name": "Row", "value": str(data["row"]), "inline": True})
    if data.get("score") is not None:
        fields.append({"name": "Score", "value": f"{data['score']}/100", "inline": True})
    if data.get("available") is not None:
        fields.append({"name": "Available", "value": str(data["available"]), "inline": True})
    embed = {
        "title": f"{EVENT_ICON.get(etype, '⚙️')} {event.get('title', 'CineWatch')}",
        "description": str(event.get("message", ""))[:3500],
        "color": EVENT_COLOR.get(etype, EVENT_COLOR["system"]),
        "fields": fields[:12],
        "footer": {"text": f"CineWatch · {EVENT_LABEL.get(etype, etype)} · Dhaka time (GMT+6)"},
        "timestamp": _iso_from_ms(event.get("ts_ms")),
    }
    if event.get("url"):
        embed["url"] = event["url"]
    return {
        "username": (getattr(channel_cfg, "username", "") or "CineWatch")[:80],
        "content": None,
        "embeds": [embed],
        "allowed_mentions": {"parse": []},
    }


def _iso_from_ms(ms: Optional[int]) -> str:
    if not ms:
        ms = int(time.time() * 1000)
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(ms / 1000.0)) + "Z"


def build_telegram_payload(channel_cfg, event: dict) -> dict:
    etype = event.get("type", "system")
    lines = [f"<b>{html.escape(EVENT_ICON.get(etype, '⚙️') + ' ' + str(event.get('title', 'CineWatch')))}</b>"]
    summary = _summary_line(event)
    if summary:
        lines.append(f"<i>{html.escape(summary)}</i>")
    lines.append("")
    lines.append(html.escape(str(event.get("message", "")))[:3500])
    if event.get("url"):
        lines.append("")
        lines.append(f'🔗 <a href="{html.escape(event["url"], quote=True)}">Open seat map</a>')
    payload = {
        "chat_id": str(channel_cfg.chat_id).strip(),
        "text": "\n".join(lines),
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    if event.get("url"):
        payload["reply_markup"] = {
            "inline_keyboard": [[
                {"text": "🎟️ Open seat map", "url": event["url"]}
            ]]
        }
    return payload


def build_ntfy_request(channel_cfg, event: dict) -> tuple:
    etype = event.get("type", "system")
    base = str(channel_cfg.server or "https://ntfy.sh").rstrip("/")
    topic = str(channel_cfg.topic).strip().strip("/")
    url = f"{base}/{topic}"
    title = _ascii(f"{EVENT_ICON.get(etype, '')} {event.get('title', 'CineWatch')}") or "CineWatch"
    title = re.sub(r"\s+", " ", title)[:120]
    headers = {
        "Title": title,
        "Priority": str(int(getattr(channel_cfg, "priority", 4) or 4)),
        "Tags": (str(getattr(channel_cfg, "tags", "") or "").strip()
                 or NTFY_DEFAULT_TAGS.get(etype, ICON_TAGS.get(etype, "movie"))),
    }
    if bool(getattr(channel_cfg, "click_url", True)) and event.get("url"):
        headers["Click"] = event["url"]
    token = str(getattr(channel_cfg, "token", "") or "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    body = plain_text(event)
    return url, headers, body


async def _post(client: httpx.AsyncClient, url: str, **kwargs) -> httpx.Response:
    return await client.post(url, timeout=httpx.Timeout(15.0, connect=8.0), **kwargs)


def _log(channel: str, ok: bool, status, detail: str, latency_ms: int) -> dict:
    return {"channel": channel, "ok": ok, "status": status,
            "detail": (detail or "")[:400], "latency_ms": latency_ms}


async def _send_discord(client: httpx.AsyncClient, cfg, event: dict) -> dict:
    url = str(cfg.webhook_url or "").strip()
    if not url:
        return _log("discord", False, None, "Webhook URL is not configured", 0)
    if not (url.startswith("http://") or url.startswith("https://")):
        return _log("discord", False, None, "Webhook URL must start with https://", 0)
    return await _send_with_retry(client, "discord", url,
                                  json=build_discord_payload(cfg, event))


async def _send_telegram(client: httpx.AsyncClient, cfg, event: dict) -> dict:
    token = str(cfg.bot_token or "").strip()
    chat_id = str(cfg.chat_id or "").strip()
    if not token or not chat_id:
        return _log("telegram", False, None, "Bot token and chat ID are required", 0)
    base = str(getattr(cfg, "api_base", "") or "https://api.telegram.org").rstrip("/")
    url = f"{base}/bot{token}/sendMessage"
    t0 = time.perf_counter()
    try:
        resp = await _post(client, url, json=build_telegram_payload(cfg, event))
    except httpx.HTTPError as exc:
        return _log("telegram", False, None, f"{type(exc).__name__}: {exc}", _ms(t0))
    latency = _ms(t0)
    ok = False
    detail = ""
    try:
        body = resp.json()
        ok = bool(body.get("ok"))
        if ok:
            msg = body.get("result") or {}
            detail = f"message_id {msg.get('message_id')}"
        else:
            detail = f"{body.get('error_code')}: {body.get('description')}"
    except ValueError:
        detail = (resp.text or "").strip()[:200]
    return _log("telegram", ok and resp.status_code == 200, resp.status_code, detail, latency)


async def _send_ntfy(client: httpx.AsyncClient, cfg, event: dict) -> dict:
    topic = str(cfg.topic or "").strip().strip("/")
    if not topic:
        return _log("ntfy", False, None, "Topic is not configured", 0)
    url, headers, body = build_ntfy_request(cfg, event)
    t0 = time.perf_counter()
    try:
        resp = await _post(client, url, content=body.encode("utf-8"), headers=headers)
    except httpx.HTTPError as exc:
        return _log("ntfy", False, None, f"{type(exc).__name__}: {exc}", _ms(t0))
    latency = _ms(t0)
    ok = resp.status_code == 200
    detail = ""
    try:
        j = resp.json()
        if ok:
            detail = f"id {j.get('id', '')}"
        else:
            detail = f"{j.get('code') or j.get('error') or ''} {j.get('error') or ''}".strip()
    except ValueError:
        detail = (resp.text or "").strip()[:200]
    if not ok and not detail:
        detail = f"HTTP {resp.status_code}"
    return _log("ntfy", ok, resp.status_code, detail, latency)


async def _send_with_retry(client: httpx.AsyncClient, channel: str, url: str, **kwargs) -> dict:
    t0 = time.perf_counter()
    resp = None
    try:
        resp = await _post(client, url, **kwargs)
        if resp.status_code == 429:
            retry_after = 1.0
            try:
                retry_after = min(5.0, float(resp.json().get("retry_after", 1)))
            except Exception:
                pass
            await asyncio.sleep(max(0.2, retry_after))
            resp = await _post(client, url, **kwargs)
    except httpx.HTTPError as exc:
        return _log(channel, False, None, f"{type(exc).__name__}: {exc}", _ms(t0))
    latency = _ms(t0)
    ok = resp.status_code in (200, 204)
    detail = ""
    if not ok:
        try:
            j = resp.json()
            detail = str(j.get("message") or j.get("error") or j)[:300]
        except ValueError:
            detail = (resp.text or "").strip()[:200]
        if not detail:
            detail = f"HTTP {resp.status_code}"
    else:
        detail = ""
    return _log(channel, ok, resp.status_code, detail, latency)


def _ms(t0: float) -> int:
    return int((time.perf_counter() - t0) * 1000)


SENDERS = {"discord": _send_discord, "telegram": _send_telegram, "ntfy": _send_ntfy}
GETTERS = {"discord": "discord", "telegram": "telegram", "ntfy": "ntfy"}


class Notifier:
    async def dispatch(self, notifications_cfg, event: dict) -> List[dict]:
        """Send an event to every enabled channel subscribed to this event type."""
        etype = event.get("type", "system")
        jobs = []
        for name in CHANNELS:
            ch = getattr(notifications_cfg, GETTERS[name], None)
            if ch is None or not getattr(ch, "enabled", False):
                continue
            events = getattr(ch, "events", None) or []
            if etype not in events and "all" not in events:
                continue
            jobs.append((name, ch))
        if not jobs:
            return []

        async with httpx.AsyncClient() as client:
            results = await asyncio.gather(
                *[SENDERS[name](client, ch, event) for name, ch in jobs],
                return_exceptions=True,
            )
        out = []
        for (name, _), res in zip(jobs, results):
            if isinstance(res, Exception):
                out.append(_log(name, False, None, f"{type(res).__name__}: {res}", 0))
            else:
                out.append(res)
        return out

    async def test(self, notifications_cfg, channel: str) -> dict:
        channel = (channel or "").lower().strip()
        if channel not in SENDERS:
            return _log(channel or "unknown", False, None, "Unknown channel", 0)
        ch = getattr(notifications_cfg, GETTERS[channel])
        event = {
            "id": "test",
            "ts_ms": int(time.time() * 1000),
            "type": "system",
            "title": "Test notification",
            "message": ("CineWatch test — if you can read this, notifications are wired up correctly. "
                        "You'll get alerts here when matching seats open up."),
            "url": "https://kichole.com",
            "show": None,
            "data": {},
        }
        async with httpx.AsyncClient() as client:
            try:
                return await SENDERS[channel](client, ch, event)
            except Exception as exc:  # pragma: no cover - defensive
                return _log(channel, False, None, f"{type(exc).__name__}: {exc}", 0)
