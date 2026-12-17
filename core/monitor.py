"""CineWatch monitoring engine: polling loop, change detection, smart alerts, SSE fan-out."""
from __future__ import annotations

import asyncio
import json
import os
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from .analyzer import analyze_availability, now_ms
from .api_client import KicholeClient
from .config import AppConfig, ConfigStore, ALL_EVENTS
from .notifier import CHANNELS, Notifier
from .timefmt import fmt_date_en, fmt_time_12h, time_to_minutes

MAX_EVENTS = 300
MAX_DELIVERIES = 200
COOLDOWN_RETENTION_MS = 48 * 3600 * 1000


class Monitor:
    def __init__(self, store: ConfigStore, notifier: Notifier, data_dir: Path):
        self.store = store
        self.notifier = notifier
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.runtime_path = self.data_dir / "runtime.json"

        self.cfg: AppConfig = store.load()
        self.client = KicholeClient(self.cfg.watch.api_base, self.cfg.watch.request_timeout_seconds)

        self._task: Optional[asyncio.Task] = None
        self._wake = asyncio.Event()
        self._force_poll = False
        self._stopping = False
        self._polling = False
        self._poll_lock = asyncio.Lock()
        self._subscribers: set = set()

        # Runtime state (persisted)
        self.events: List[dict] = []
        self.deliveries: List[dict] = []
        self.known: Dict[str, dict] = {}
        self.tracked: Dict[str, dict] = {}
        self.alert_state: Dict[str, dict] = {}
        self.cooldown: Dict[str, int] = {}
        self.near_state: Dict[str, dict] = {}
        self.near_cooldown: Dict[str, int] = {}
        self.pending: Dict[str, dict] = {}
        self.queue_state: Dict[str, bool] = {}
        self.policy_cache: Dict[str, dict] = {}
        self.policy_warned: List[str] = []
        self.seeded: bool = False
        self.stats: Dict[str, Any] = {
            "poll_count": 0,
            "hits_total": 0,
            "alerts_sent_total": 0,
            "last_poll_at_ms": None,
            "last_poll_ms": None,
            "next_poll_at_ms": None,
            "api_ok": None,
            "last_error": None,
            "consecutive_errors": 0,
        }
        self._snapshot: Dict[str, Any] = {
            "shows": [],
            "dates_missing": list(self.cfg.watch.dates),
            "updated_at_ms": None,
        }
        self._load_runtime()

    # ------------------------------------------------------------------ lifecycle
    def start(self) -> None:
        if self._task is None or self._task.done():
            self._stopping = False
            self._task = asyncio.create_task(self._loop(), name="cinewatch-monitor")

    async def shutdown(self) -> None:
        self._stopping = True
        self._wake.set()
        if self._task is not None and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
        self._save_runtime()
        await self.client.aclose()

    def status(self) -> dict:
        w = self.cfg.watch
        return {
            "enabled": bool(w.enabled),
            "engine_running": bool(self._task is not None and not self._task.done()),
            "polling": self._polling,
            "poll_seconds": w.poll_seconds,
            "poll_count": int(self.stats.get("poll_count") or 0),
            "last_poll_at_ms": self.stats.get("last_poll_at_ms"),
            "last_poll_ms": self.stats.get("last_poll_ms"),
            "next_poll_at_ms": self.stats.get("next_poll_at_ms"),
            "api_ok": self.stats.get("api_ok"),
            "last_error": self.stats.get("last_error"),
            "consecutive_errors": int(self.stats.get("consecutive_errors") or 0),
            "hits_total": int(self.stats.get("hits_total") or 0),
            "alerts_sent_total": int(self.stats.get("alerts_sent_total") or 0),
            "sse_clients": len(self._subscribers),
            "server_time_ms": now_ms(),
            "version": "1.0.0",
        }

    # ------------------------------------------------------------------ config
    async def apply_config(self, cfg: AppConfig) -> None:
        old = self.cfg
        self.cfg = cfg
        if (old.watch.api_base != cfg.watch.api_base
                or old.watch.request_timeout_seconds != cfg.watch.request_timeout_seconds):
            await self.client.aclose()
            self.client = KicholeClient(cfg.watch.api_base, cfg.watch.request_timeout_seconds)
        if old.watch.enabled and not cfg.watch.enabled:
            self.stats["next_poll_at_ms"] = None
        # If filters changed, forget which shows were tracked so new/removed detection reflects the new filter.
        if (old.watch.movie.id != cfg.watch.movie.id
                or set(old.watch.venues) != set(cfg.watch.venues)
                or set(old.watch.dates) != set(cfg.watch.dates)):
            self.tracked = {}
        self._wake.set()
        self._broadcast()

    def request_poll(self) -> None:
        self._force_poll = True
        self._wake.set()
        self._broadcast()

    # ------------------------------------------------------------------ SSE fan-out
    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=32)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self._subscribers.discard(q)

    def _broadcast(self) -> None:
        if not self._subscribers:
            return
        msg = {"type": "update", "ts_ms": now_ms()}
        for q in list(self._subscribers):
            try:
                q.put_nowait(msg)
            except asyncio.QueueFull:
                pass

    # ------------------------------------------------------------------ persistence
    def _load_runtime(self) -> None:
        if not self.runtime_path.exists():
            return
        try:
            raw = json.loads(self.runtime_path.read_text(encoding="utf-8"))
        except Exception:
            return
        if not isinstance(raw, dict):
            return
        self.events = [e for e in raw.get("events", []) if isinstance(e, dict)][-MAX_EVENTS:]
        self.deliveries = [d for d in raw.get("deliveries", []) if isinstance(d, dict)][-MAX_DELIVERIES:]
        self.known = raw.get("known") if isinstance(raw.get("known"), dict) else {}
        self.tracked = raw.get("tracked") if isinstance(raw.get("tracked"), dict) else {}
        self.alert_state = raw.get("alert_state") if isinstance(raw.get("alert_state"), dict) else {}
        self.cooldown = raw.get("cooldown") if isinstance(raw.get("cooldown"), dict) else {}
        self.near_state = raw.get("near_state") if isinstance(raw.get("near_state"), dict) else {}
        self.near_cooldown = raw.get("near_cooldown") if isinstance(raw.get("near_cooldown"), dict) else {}
        self.queue_state = raw.get("queue_state") if isinstance(raw.get("queue_state"), dict) else {}
        if isinstance(raw.get("policy_warned"), list):
            self.policy_warned = raw["policy_warned"]
        self.seeded = bool(raw.get("seeded", False))
        if isinstance(raw.get("stats"), dict):
            self.stats.update(raw["stats"])
        self.stats["next_poll_at_ms"] = None
        self._snapshot = {
            "shows": raw.get("last_shows") if isinstance(raw.get("last_shows"), list) else [],
            "dates_missing": raw.get("dates_missing") if isinstance(raw.get("dates_missing"), list) else list(self.cfg.watch.dates),
            "updated_at_ms": raw.get("updated_at_ms"),
        }

    def _save_runtime(self) -> None:
        cutoff = now_ms() - COOLDOWN_RETENTION_MS
        self.cooldown = {k: v for k, v in self.cooldown.items() if isinstance(v, int) and v >= cutoff}
        self.near_cooldown = {k: v for k, v in self.near_cooldown.items() if isinstance(v, int) and v >= cutoff}
        data = {
            "saved_at_ms": now_ms(),
            "seeded": self.seeded,
            "events": self.events[-MAX_EVENTS:],
            "deliveries": self.deliveries[-MAX_DELIVERIES:],
            "known": self.known,
            "tracked": self.tracked,
            "alert_state": self.alert_state,
            "cooldown": self.cooldown,
            "near_state": self.near_state,
            "near_cooldown": self.near_cooldown,
            "queue_state": self.queue_state,
            "policy_warned": self.policy_warned[-200:],
            "stats": self.stats,
            "last_shows": self._snapshot.get("shows", []),
            "dates_missing": self._snapshot.get("dates_missing", []),
            "updated_at_ms": self._snapshot.get("updated_at_ms"),
        }
        try:
            tmp = self.runtime_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self.runtime_path)
        except OSError:
            pass

    # ------------------------------------------------------------------ dashboard snapshot
    def snapshot(self) -> dict:
        w = self.cfg.watch
        return {
            "status": self.status(),
            "config": self.cfg.model_dump(),
            "shows": self._snapshot.get("shows", []),
            "dates_missing": self._snapshot.get("dates_missing", []),
            "events": list(reversed(self.events[-150:])),
            "deliveries": list(reversed(self.deliveries[-80:])),
            "channel_health": self._channel_health(),
            "stats": {
                "polls": int(self.stats.get("poll_count") or 0),
                "hits": int(self.stats.get("hits_total") or 0),
                "alerts_sent": int(self.stats.get("alerts_sent_total") or 0),
                "events_stored": len(self.events),
                "targets": {
                    "movie_id": w.movie.id,
                    "movie_title": w.movie.title or w.movie.slug or w.movie.id,
                    "venues": list(w.venues),
                    "dates": list(w.dates),
                    "seats_needed": w.seats_needed,
                },
            },
            "server_time_ms": now_ms(),
        }

    def _channel_health(self) -> dict:
        health = {c: {"ok": None, "last_detail": "", "last_at_ms": None} for c in CHANNELS}
        for d in reversed(self.deliveries):
            ch = d.get("channel")
            if ch in health and health[ch]["ok"] is None:
                health[ch] = {
                    "ok": bool(d.get("ok")),
                    "last_detail": str(d.get("detail") or "")[:200],
                    "last_at_ms": d.get("ts_ms"),
                }
        return health

    # ------------------------------------------------------------------ events + delivery
    def emit(self, etype: str, title: str, message: str, *, priority: str = "normal",
             show: Optional[dict] = None, url: Optional[str] = None,
             data: Optional[dict] = None) -> dict:
        event = {
            "id": uuid.uuid4().hex[:10],
            "ts_ms": now_ms(),
            "type": etype,
            "title": title,
            "message": message,
            "priority": priority,
            "show": show,
            "url": url,
            "data": data or {},
            "delivered": {},
        }
        self.events.append(event)
        if len(self.events) > MAX_EVENTS:
            del self.events[:-MAX_EVENTS]
        try:
            asyncio.create_task(self._deliver(event))
        except RuntimeError:
            pass
        return event

    async def _deliver(self, event: dict) -> None:
        try:
            logs = await self.notifier.dispatch(self.cfg.notifications, event)
        except Exception as exc:  # never let delivery kill anything
            logs = [{"channel": "system", "ok": False, "status": None,
                     "detail": f"dispatcher error: {exc}", "latency_ms": 0}]
        for log in logs:
            entry = dict(log)
            entry.update({
                "event_id": event.get("id"),
                "event_type": event.get("type"),
                "event_title": event.get("title"),
                "ts_ms": now_ms(),
                "counts_as_alert": event.get("type") in ("hit", "near_miss", "new_show", "queue"),
            })
            self.deliveries.append(entry)
            event.setdefault("delivered", {})[entry["channel"]] = {
                "ok": bool(entry.get("ok")), "detail": str(entry.get("detail") or "")[:160]
            }
            if entry.get("ok") and entry.get("counts_as_alert"):
                self.stats["alerts_sent_total"] = int(self.stats.get("alerts_sent_total") or 0) + 1
        if len(self.deliveries) > MAX_DELIVERIES:
            del self.deliveries[:-MAX_DELIVERIES]
        self._save_runtime()
        self._broadcast()

    def record_test_delivery(self, log: dict) -> None:
        entry = dict(log)
        entry.update({
            "event_id": "test",
            "event_type": "system",
            "event_title": "Test notification",
            "ts_ms": now_ms(),
            "counts_as_alert": False,
        })
        self.deliveries.append(entry)
        if len(self.deliveries) > MAX_DELIVERIES:
            del self.deliveries[:-MAX_DELIVERIES]
        self._save_runtime()
        self._broadcast()

    def clear_events(self) -> None:
        self.events.clear()
        self._save_runtime()
        self._broadcast()

    # ------------------------------------------------------------------ main loop
    async def _loop(self) -> None:
        while not self._stopping:
            self._wake.clear()
            w = self.cfg.watch
            if w.enabled or self._force_poll:
                self._force_poll = False
                await self.poll_once()
                if self._stopping:
                    break
                w = self.cfg.watch
                if w.enabled:
                    self.stats["next_poll_at_ms"] = now_ms() + w.poll_seconds * 1000
                    timeout: Optional[float] = float(w.poll_seconds)
                else:
                    self.stats["next_poll_at_ms"] = None
                    timeout = None
                self._broadcast()
            else:
                if self.stats.get("next_poll_at_ms") is not None:
                    self.stats["next_poll_at_ms"] = None
                    self._broadcast()
                timeout = None
            try:
                if timeout is None:
                    await self._wake.wait()
                else:
                    await asyncio.wait_for(self._wake.wait(), timeout=timeout)
            except asyncio.TimeoutError:
                pass
            self._wake.clear()

    # ------------------------------------------------------------------ filtering
    def _filter_shows(self, raw: List[dict], w) -> List[dict]:
        out: List[dict] = []
        dates = set(w.dates)
        venues = set(w.venues)
        formats = {f.upper() for f in w.formats}
        for s in raw:
            if not isinstance(s, dict):
                continue
            if s.get("movieId") != w.movie.id:
                continue
            if s.get("venueId") not in venues:
                continue
            if s.get("date") not in dates:
                continue
            if s.get("status") != "Selling":
                continue
            eligible = True
            reasons: List[str] = []
            fmt = str(s.get("format") or "").upper()
            if formats and fmt not in formats:
                eligible = False
                reasons.append(f"format {fmt or '?'} not selected")
            # Showtime windows are Bangladesh wall-clock times, compared numerically so both
            # "09:30" and "9:30" work. Messages always read on a 12-hour clock.
            t_min = time_to_minutes(s.get("time"))
            from_min = time_to_minutes(w.time_from) if w.time_from else None
            to_min = time_to_minutes(w.time_to) if w.time_to else None
            if t_min is not None and from_min is not None and t_min < from_min:
                eligible = False
                reasons.append(f"before {fmt_time_12h(w.time_from)}")
            if t_min is not None and to_min is not None and t_min > to_min:
                eligible = False
                reasons.append(f"after {fmt_time_12h(w.time_to)}")
            item = dict(s)
            item["_eligible"] = eligible
            item["_reason"] = "; ".join(reasons)
            out.append(item)
        out.sort(key=lambda x: (str(x.get("date", "")), str(x.get("time", "")), str(x.get("format", ""))))
        return out

    @staticmethod
    def _show_ref(show: dict) -> dict:
        return {
            "id": show.get("id"),
            "date": show.get("date"),
            "time": show.get("time"),
            "format": show.get("format"),
            "language": show.get("language"),
        }

    @staticmethod
    def _fmt_show(show: dict) -> str:
        """Show summary in Dhaka 12-hour clock, e.g. 'Sat, 19 Dec 2026 · 4:50 PM · 2D'."""
        return (f"{fmt_date_en(show.get('date'))} · {fmt_time_12h(show.get('time'))} · "
                f"{show.get('format')}").strip()

    # ------------------------------------------------------------------ polling
    async def poll_once(self) -> None:
        if self._poll_lock.locked():
            return
        async with self._poll_lock:
            self._polling = True
            self._broadcast()
            t0 = time.monotonic()
            now = now_ms()
            w = self.cfg.watch
            try:
                raw = await self.client.shows(w.movie.id)
            except Exception as exc:
                self._handle_poll_error(f"shows list: {exc}", now, time.monotonic() - t0)
                self._polling = False
                return
            try:
                filtered = self._filter_shows(raw, w)
                sem = asyncio.Semaphore(max(1, int(w.concurrency)))

                async def fetch_one(show: dict) -> dict:
                    async with sem:
                        res: Dict[str, Any] = {"show": show, "av": None, "av_error": None,
                                               "queue": None, "policy": None, "policy_fresh": False}
                        try:
                            res["av"] = await self.client.availability(show["id"])
                        except Exception as exc:
                            res["av_error"] = str(exc)
                        if w.monitor_queue:
                            try:
                                res["queue"] = await self.client.queue_active(show["id"])
                            except Exception as exc:
                                res["queue_error"] = str(exc)
                        cached = self.policy_cache.get(show["id"])
                        if not cached or now_ms() - cached.get("fetched_ms", 0) > 120_000:
                            try:
                                res["policy"] = await self.client.hold_policy(show["id"])
                                res["policy_fresh"] = True
                            except Exception as exc:
                                res["policy_error"] = str(exc)
                        else:
                            res["policy"] = cached.get("policy")
                        return res

                results = await asyncio.gather(*[fetch_one(s) for s in filtered])
                await self._process(results, w, now, time.monotonic() - t0)
            except Exception as exc:  # pragma: no cover - defensive
                self._handle_poll_error(f"poll processing: {type(exc).__name__}: {exc}",
                                        now, time.monotonic() - t0)
            finally:
                self._polling = False
                self._broadcast()

    def _handle_poll_error(self, message: str, now: int, elapsed: float) -> None:
        self.stats["consecutive_errors"] = int(self.stats.get("consecutive_errors") or 0) + 1
        self.stats["api_ok"] = False
        self.stats["last_error"] = message[:400]
        self.stats["last_poll_at_ms"] = now
        self.stats["last_poll_ms"] = int(elapsed * 1000)
        self.stats["poll_count"] = int(self.stats.get("poll_count") or 0) + 1
        self.stats["next_poll_at_ms"] = now_ms() + self.cfg.watch.poll_seconds * 1000
        errs = self.stats["consecutive_errors"]
        if errs == 1:
            self.emit("system", "API poll failed",
                      f"Could not refresh shows from the kichole API: {message[:300]}\n"
                      f"CineWatch will keep retrying every {self.cfg.watch.poll_seconds}s.",
                      priority="high")
        self._save_runtime()

    async def _process(self, results: List[dict], w, now: int, elapsed: float) -> None:
        prev_shows = {s.get("id"): s for s in self._snapshot.get("shows", []) if isinstance(s, dict)}
        base_url = f"{w.web_base}/shows"
        shows_payload: List[dict] = []
        current_ids: List[str] = []
        new_shows: List[dict] = []

        # ---- detection of new / removed shows (before rebuilding tracked) ----
        eligible_results = [r for r in results if r["show"].get("_eligible")]
        for r in eligible_results:
            s = r["show"]
            if s["id"] not in self.tracked and self.seeded and w.track_new_shows:
                new_shows.append(s)

        removed = [(sid, info) for sid, info in self.tracked.items()
                   if sid not in {r["show"]["id"] for r in results}]

        for r in results:
            s = r["show"]
            sid = s["id"]
            current_ids.append(sid)
            prev = prev_shows.get(sid)
            url = f"{base_url}/{sid}/seats"
            ref = self._show_ref(s)
            payload: Dict[str, Any] = {
                "id": sid,
                "movieId": s.get("movieId"),
                "venueId": s.get("venueId"),
                "date": s.get("date"),
                "time": s.get("time"),
                "format": s.get("format"),
                "language": s.get("language"),
                "status": s.get("status"),
                "totalSeats": s.get("totalSeats"),
                "listAvailableSeats": s.get("availableSeats"),
                "priceRange": s.get("priceRange"),
                "pricing": s.get("pricing"),
                "runtimeMinutes": s.get("runtimeMinutes"),
                "url": url,
                "eligible": bool(s.get("_eligible")),
                "filterReason": s.get("_reason") or "",
                "analysis": None,
                "queue": None,
                "holdPolicy": None,
                "lastCheckedMs": now,
                "error": None,
            }

            # ---- availability analysis --------------------------------------
            av = r.get("av")
            if r.get("av_error") or not isinstance(av, dict):
                payload["error"] = str(r.get("av_error") or "availability unavailable")
                if prev:
                    payload["analysis"] = prev.get("analysis")
                    payload["queue"] = prev.get("queue")
                    payload["holdPolicy"] = prev.get("holdPolicy")
                shows_payload.append(payload)
                continue
            analysis = analyze_availability(av, w, now)
            payload["analysis"] = analysis
            payload["availableSeats"] = analysis["counts"]["available"]
            payload["listAvailableSeats"] = s.get("availableSeats")

            # ---- queue state -----------------------------------------------
            q = r.get("queue")
            if isinstance(q, dict):
                payload["queue"] = {
                    "isActive": bool(q.get("isActive")),
                    "protected": bool(q.get("protected")),
                    "waitingPollSeconds": q.get("waitingPollSeconds"),
                    "holdingPollSeconds": q.get("holdingPollSeconds"),
                }
                active = bool(q.get("isActive"))
                prev_active = self.queue_state.get(sid)
                self.queue_state[sid] = active
                if s.get("_eligible"):
                    if prev_active is None:
                        if active:
                            self._emit_queue(s, True, url, w)
                    elif prev_active != active:
                        self._emit_queue(s, active, url, w)
            elif prev:
                payload["queue"] = prev.get("queue")

            # ---- hold policy -----------------------------------------------
            policy = r.get("policy")
            if r.get("policy_fresh") and isinstance(policy, dict):
                self.policy_cache[sid] = {"policy": policy, "fetched_ms": now_ms()}
            if isinstance(policy, dict):
                payload["holdPolicy"] = policy
                warn_key = ""
                if policy.get("turnstileUnavailable"):
                    warn_key = f"{sid}:turnstileUnavailable"
                elif policy.get("turnstileSetupMissing"):
                    warn_key = f"{sid}:turnstileSetupMissing"
                if warn_key and warn_key not in self.policy_warned:
                    self.policy_warned.append(warn_key)
                    self.emit("system", "Hold policy warning",
                              f"{self._fmt_show(s)}: hold policy reports {warn_key.split(':')[1]} — "
                              "seat locking may be degraded.", show=ref, url=url, priority="high")
            elif prev:
                payload["holdPolicy"] = prev.get("holdPolicy")

            shows_payload.append(payload)

            # ---- alerts only for shows that pass format/time filters ---------
            if not s.get("_eligible"):
                continue

            # ----- seat block hits with confirmation + cooldown -------------
            best = analysis.get("best")
            current_alert = self.alert_state.get(sid) or {}
            if best:
                sig = best["signature"]
                pend = self.pending.get(sid)
                if pend and pend.get("sig") == sig:
                    pend["count"] = int(pend.get("count", 0)) + 1
                else:
                    pend = {"sig": sig, "count": 1}
                    self.pending[sid] = pend
                if pend["count"] >= int(w.confirm_polls):
                    last_sig = current_alert.get("sig")
                    if last_sig != sig:
                        # Cooldown is per show (not per seat signature): availability flickers between
                        # polls as other people hold/release seats, and we must not spam a channel
                        # every 30s with slightly different blocks for the same show.
                        last_ts = int(self.cooldown.get(sid, 0))
                        cooldown_ms = int(w.alert_cooldown_minutes) * 60_000
                        if now - last_ts >= cooldown_ms:
                            self._emit_hit(analysis, s, url, w)
                            self.alert_state[sid] = {"sig": sig, "ts_ms": now}
                            self.cooldown[sid] = now
                            self.stats["hits_total"] = int(self.stats.get("hits_total") or 0) + 1
            else:
                self.pending.pop(sid, None)
                if current_alert:
                    self.alert_state.pop(sid, None)

            # ----- near-miss predictions (lock about to expire next to a run) -
            near_list = analysis.get("nearMisses") or []
            if near_list and w.near_miss_enabled:
                nm = near_list[0]
                nsig = nm["signature"]
                last_near = (self.near_state.get(sid) or {}).get("sig")
                if last_near != nsig:
                    last_ts = int(self.near_cooldown.get(sid, 0))
                    cooldown_ms = int(w.alert_cooldown_minutes) * 60_000
                    if now - last_ts >= cooldown_ms:
                        self._emit_near_miss(analysis, nm, s, url, w)
                        self.near_state[sid] = {"sig": nsig, "ts_ms": now}
                        self.near_cooldown[sid] = now
            else:
                if self.near_state.get(sid):
                    self.near_state.pop(sid, None)

        # ---- new show announcements (aggregated) ------------------------------
        if new_shows and self.seeded and w.track_new_shows:
            if len(new_shows) == 1:
                s = new_shows[0]
                url = f"{base_url}/{s['id']}/seats"
                self.emit("new_show", f"New show listed: {fmt_date_en(s.get('date'))} · {fmt_time_12h(s.get('time'))} · {s.get('format')}",
                          f"A new show for {w.movie.title or w.movie.id} just appeared on the schedule "
                          f"({self._fmt_show(s)}, {s.get('totalSeats')} seats).\nOpen the seat map: {url}",
                          show=self._show_ref(s), url=url,
                          data={"available": None})
            else:
                lines = [f"{fmt_date_en(x.get('date'))} · {fmt_time_12h(x.get('time'))} · {x.get('format')}" for x in new_shows[:20]]
                more = f"\n…and {len(new_shows) - 20} more" if len(new_shows) > 20 else ""
                dates = sorted({fmt_date_en(x.get("date")) for x in new_shows})
                self.emit("new_show", f"{len(new_shows)} new shows listed ({', '.join(dates)})",
                          "Fresh shows just appeared on the schedule:\n" + "\n".join(lines) + more,
                          priority="normal")

        # ---- removed shows ------------------------------------------------------
        if removed and self.seeded:
            lines = [f"{fmt_date_en(info.get('date'))} · {fmt_time_12h(info.get('time'))} · {info.get('format')}"
                     for _, info in removed[:15]]
            self.emit("system", f"{len(removed)} show(s) no longer on sale",
                      "These tracked shows disappeared or are no longer Selling:\n" + "\n".join(lines))

        # ---- bookkeeping -------------------------------------------------------
        self.tracked = {
            r["show"]["id"]: {"date": r["show"].get("date"), "time": r["show"].get("time"),
                              "format": r["show"].get("format"),
                              "eligible": bool(r["show"].get("_eligible"))}
            for r in results
        }
        self.seeded = True
        self.known.update(self.tracked)

        shows_payload.sort(key=lambda x: (str(x.get("date")), str(x.get("time")), str(x.get("format"))))
        present_dates = {str(s.get("date")) for s in shows_payload}
        dates_missing = [d for d in w.dates if d not in present_dates]
        self._snapshot = {"shows": shows_payload, "dates_missing": dates_missing, "updated_at_ms": now}

        # ---- stats -------------------------------------------------------------
        was_failing = int(self.stats.get("consecutive_errors") or 0) > 0
        self.stats.update({
            "api_ok": True,
            "last_error": None,
            "consecutive_errors": 0,
            "last_poll_at_ms": now,
            "last_poll_ms": int(elapsed * 1000),
            "poll_count": int(self.stats.get("poll_count") or 0) + 1,
            "next_poll_at_ms": now_ms() + w.poll_seconds * 1000,
        })
        if was_failing:
            self.emit("system", "API polling recovered",
                      f"Connected to the kichole API again after {self.stats.get('poll_count')} polls.")
        self._save_runtime()

    # ------------------------------------------------------------------ event builders
    def _emit_hit(self, analysis: dict, s: dict, url: str, w) -> None:
        k = analysis["seatsNeeded"]
        best = analysis["best"]
        avail = analysis["counts"]["available"]
        total = analysis.get("totalSeats") or s.get("totalSeats")
        best_ids = ", ".join(best["seatIds"])
        lines = [f"Row {best['row']}: {best_ids}  (score {best['score']}/100)",
                 f"Show: {self._fmt_show(s)} · {avail} available / {total} seats"]
        if best.get("reasons"):
            lines.append("Why: " + ", ".join(best["reasons"]))
        if best.get("warnings"):
            lines.append("Watch out: " + "; ".join(best["warnings"]))
        alts = [b for b in analysis.get("blocks", [])[1:4]]
        if alts:
            lines.append("Alternatives: " + " · ".join(
                f"Row {b['row']}: {', '.join(b['seatIds'])} ({b['score']}/100)" for b in alts))
        lines.append("")
        lines.append(f"Book now: {url}")
        msg = "\n".join(lines)
        title = f"{k} seats open — {fmt_time_12h(s.get('time'))} {s.get('format')}"
        self.emit("hit", title, msg, priority="high", show=self._show_ref(s),
                  url=url, data={"seats": best_ids, "row": best["row"],
                                 "score": best["score"], "available": avail,
                                 "reasons": list(best.get("reasons") or []),
                                 "warnings": list(best.get("warnings") or [])})

    def _emit_near_miss(self, analysis: dict, nm: dict, s: dict, url: str, w) -> None:
        k = analysis["seatsNeeded"]
        seats_txt = ", ".join(nm["seatIds"])
        secs = int(nm["secondsLeft"])
        extra = ""
        if nm.get("reasons"):
            extra += "\nWhy: " + ", ".join(nm["reasons"])
        if nm.get("warnings"):
            extra += "\nWatch out: " + "; ".join(nm["warnings"])
        msg = (f"Row {nm['row']}: {seats_txt} {'is' if k - 1 == 1 else 'are'} available, and "
               f"{nm['lockedSeat']} next to {'it' if k - 1 == 1 else 'them'} is locked — "
               f"it frees in ~{secs}s. (score {nm.get('score', '—')}/100){extra}\n\n"
               f"Show: {self._fmt_show(s)}\n"
               f"Get ready to book: {url}")
        title = f"Almost: {k - 1} of {k} seats — {fmt_time_12h(s.get('time'))} {s.get('format')}"
        self.emit("near_miss", title, msg, priority="normal", show=self._show_ref(s),
                  url=url, data={"seats": seats_txt, "row": nm["row"], "lockedSeat": nm["lockedSeat"],
                                 "secondsLeft": secs, "score": nm.get("score"),
                                 "reasons": list(nm.get("reasons") or []),
                                 "warnings": list(nm.get("warnings") or [])})

    def _emit_queue(self, s: dict, active: bool, url: str, w) -> None:
        if active:
            self.emit("queue", f"Waiting room OPEN — {fmt_time_12h(s.get('time'))} {s.get('format')}",
                      f"The virtual waiting room is now active for {self._fmt_show(s)}.\n"
                      f"Join the queue now: {url}", priority="high",
                      show=self._show_ref(s), url=url)
        else:
            self.emit("queue", f"Waiting room closed — {fmt_time_12h(s.get('time'))} {s.get('format')}",
                      f"The virtual waiting room for {self._fmt_show(s)} is no longer active; "
                      f"booking is direct again.", priority="normal",
                      show=self._show_ref(s), url=url)
