"""CineWatch — FastAPI backend + dashboard server.

Run:  py -3.14 main.py     (or: uvicorn main:app --port 26050)
Open: http://127.0.0.1:26050   — listens on 0.0.0.0 by default, password protected.
"""
from __future__ import annotations

import asyncio
import json
import os
import socket
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.parse import quote

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ValidationError

from core.auth import AuthManager, COOKIE_NAME, now_ms as auth_now_ms
from core.config import AppConfig, ConfigStore
from core.monitor import Monitor
from core.notifier import CHANNELS, Notifier

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
STATIC_DIR = BASE_DIR / "static"

CATALOG_TTL_SECONDS = 60.0


@asynccontextmanager
async def lifespan(app: FastAPI):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    store = ConfigStore(DATA_DIR / "config.json")
    notifier = Notifier()
    monitor = Monitor(store, notifier, DATA_DIR)
    app.state.store = store
    app.state.notifier = notifier
    app.state.monitor = monitor
    app.state.auth = AuthManager(DATA_DIR)
    app.state.catalog_cache = {"movies": {"ts": 0.0, "data": []}, "venues": {"ts": 0.0, "data": []}}
    monitor.start()
    try:
        yield
    finally:
        await monitor.shutdown()


app = FastAPI(title="CineWatch", version="1.0.0", lifespan=lifespan, docs_url="/api/docs", redoc_url=None)


def mon(request: Request) -> Monitor:
    return request.app.state.monitor


# --------------------------------------------------------------------------- auth / access gate
# Everything except the login page and the auth endpoints requires a valid signed session cookie.
PUBLIC_PATHS = {"/login", "/favicon.ico", "/api/auth/login", "/api/auth/logout", "/api/auth/session"}
_REMEMBER_RENEW_AFTER_MS = 24 * 3600 * 1000


def _safe_next(raw: Optional[str]) -> str:
    """Only allow same-site relative paths as a post-login redirect target."""
    if not raw or not isinstance(raw, str):
        return "/"
    raw = raw.strip()
    if not raw.startswith("/") or raw.startswith("//") or "\\" in raw or "\r" in raw or "\n" in raw:
        return "/"
    if raw.startswith("/login") or raw.startswith("/api/"):
        return "/"
    return raw


def _set_session_cookie(resp: Response, request: Request, token: str, max_age: Optional[int]) -> None:
    resp.set_cookie(
        key=COOKIE_NAME,
        value=token,
        max_age=max_age,                       # None => browser-session cookie
        path="/",
        httponly=True,
        samesite="lax",
        secure=(request.url.scheme == "https"),
    )


def _client_ip(request: Request) -> str:
    return (request.client.host if request.client else None) or "unknown"


@app.middleware("http")
async def auth_gate(request: Request, call_next):
    path = request.url.path
    auth: AuthManager = request.app.state.auth
    payload = auth.verify_token(request.cookies.get(COOKIE_NAME))
    request.state.auth_payload = payload

    if path in PUBLIC_PATHS:
        if path == "/login" and payload is not None:
            return RedirectResponse(_safe_next(request.query_params.get("next")), status_code=302)
        return await call_next(request)

    if payload is None:
        if path.startswith("/api/"):
            return JSONResponse(status_code=401, content={"detail": "Authentication required. Please sign in."})
        original = path + (("?" + request.url.query) if request.url.query else "")
        nxt = _safe_next(original)
        target = "/login" if nxt == "/" else "/login?next=" + quote(nxt, safe="/")
        return RedirectResponse(target, status_code=302)

    resp = await call_next(request)
    # Sliding "remember me": an active remembered device silently gets a fresh 30-day cookie
    # once per day, so it never has to sign in again.
    if payload.get("rm") and (auth_now_ms() - int(payload.get("iat") or 0)) > _REMEMBER_RENEW_AFTER_MS:
        token, max_age = auth.issue_token(True)
        _set_session_cookie(resp, request, token, max_age)
    return resp


class LoginBody(BaseModel):
    password: str
    remember: bool = True


class PasswordBody(BaseModel):
    current_password: str
    new_password: str


def _too_many(wait: int) -> JSONResponse:
    return JSONResponse(
        status_code=429,
        content={"detail": f"Too many wrong attempts. Try again in {wait} second{'s' if wait != 1 else ''}."},
        headers={"Retry-After": str(wait)},
    )


@app.get("/api/auth/session")
async def auth_session(request: Request) -> dict:
    payload = getattr(request.state, "auth_payload", None)
    auth: AuthManager = request.app.state.auth
    return {
        "authenticated": payload is not None,
        "remember": bool(payload and payload.get("rm")),
        "expires_at_ms": int(payload["exp"]) if payload else None,
        "remember_days": auth.remember_days,
    }


@app.post("/api/auth/login")
async def auth_login(body: LoginBody, request: Request):
    auth: AuthManager = request.app.state.auth
    ip = _client_ip(request)
    wait = auth.throttle_wait(ip)
    if wait > 0:
        return _too_many(wait)
    if not auth.verify_password(body.password):
        auth.record_failure(ip)
        return JSONResponse(status_code=401, content={"detail": "Incorrect password. Try again."})
    auth.record_success(ip)
    remember = bool(body.remember)
    token, max_age = auth.issue_token(remember)
    resp = JSONResponse({
        "ok": True,
        "remember": remember,
        "expires_in_seconds": max_age,
        "remember_days": auth.remember_days,
    })
    _set_session_cookie(resp, request, token, max_age)
    return resp


@app.post("/api/auth/logout")
async def auth_logout() -> JSONResponse:
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(COOKIE_NAME, path="/")
    return resp


@app.post("/api/auth/change-password")
async def auth_change_password(body: PasswordBody, request: Request):
    auth: AuthManager = request.app.state.auth
    ip = _client_ip(request)
    wait = auth.throttle_wait(ip)
    if wait > 0:
        return _too_many(wait)
    if not auth.verify_password(body.current_password):
        auth.record_failure(ip)
        return JSONResponse(status_code=400, content={"detail": "Current password is incorrect."})
    error = auth.change_password(body.current_password, body.new_password)
    if error:
        return JSONResponse(status_code=400, content={"detail": error})
    auth.record_success(ip)
    payload = getattr(request.state, "auth_payload", None) or {}
    token, max_age = auth.issue_token(bool(payload.get("rm")))
    resp = JSONResponse({"ok": True, "detail": "Password updated. Other devices have been signed out."})
    _set_session_cookie(resp, request, token, max_age)
    return resp


# --------------------------------------------------------------------------- pages
@app.get("/login", include_in_schema=False)
async def login_page() -> FileResponse:
    return FileResponse(STATIC_DIR / "login.html", headers={"Cache-Control": "no-store"})


@app.get("/", include_in_schema=False)
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-store"})


@app.get("/favicon.ico", include_in_schema=False)
async def favicon() -> Response:
    return Response(status_code=204)


app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


# --------------------------------------------------------------------------- status / dashboard
@app.get("/api/health")
async def health(request: Request) -> dict:
    return {"ok": True, "service": "cinewatch", "time_ms": int(time.time() * 1000)}


@app.get("/api/status")
async def status(request: Request) -> dict:
    return mon(request).status()


@app.get("/api/dashboard")
async def dashboard(request: Request) -> dict:
    return mon(request).snapshot()


# --------------------------------------------------------------------------- config
@app.get("/api/config")
async def get_config(request: Request) -> dict:
    return {"config": mon(request).cfg.model_dump()}


@app.put("/api/config")
async def put_config(cfg: AppConfig, request: Request) -> dict:
    m = mon(request)
    request.app.state.store.save(cfg)
    await m.apply_config(cfg)
    return {"ok": True, "config": cfg.model_dump()}


# --------------------------------------------------------------------------- watch control
@app.post("/api/watch/start")
async def watch_start(request: Request) -> dict:
    m = mon(request)
    cfg = m.cfg.model_copy(deep=True)
    cfg.watch.enabled = True
    request.app.state.store.save(cfg)
    await m.apply_config(cfg)
    return {"ok": True, "status": m.status()}


@app.post("/api/watch/stop")
async def watch_stop(request: Request) -> dict:
    m = mon(request)
    cfg = m.cfg.model_copy(deep=True)
    cfg.watch.enabled = False
    request.app.state.store.save(cfg)
    await m.apply_config(cfg)
    return {"ok": True, "status": m.status()}


@app.post("/api/watch/run-now")
async def watch_run_now(request: Request) -> dict:
    m = mon(request)
    m.request_poll()
    return {"ok": True, "status": m.status()}


# --------------------------------------------------------------------------- notifications
class TestRequest(BaseModel):
    channel: str
    config: Optional[Dict[str, Any]] = None


@app.post("/api/notifications/test")
async def test_notification(body: TestRequest, request: Request) -> dict:
    m = mon(request)
    channel = (body.channel or "").lower().strip()
    if channel not in CHANNELS:
        raise HTTPException(status_code=400, detail=f"Unknown channel '{channel}'. Use one of: {', '.join(CHANNELS)}")
    notifications_cfg = m.cfg.notifications
    if body.config:
        try:
            override = AppConfig.model_validate({**m.cfg.model_dump(), **body.config})
            notifications_cfg = override.notifications
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail=exc.errors(include_url=False))
    log = await request.app.state.notifier.test(notifications_cfg, channel)
    m.record_test_delivery(log)
    return {"ok": bool(log.get("ok")), "log": log}


# --------------------------------------------------------------------------- events
@app.post("/api/events/clear")
async def clear_events(request: Request) -> dict:
    mon(request).clear_events()
    return {"ok": True}


@app.get("/api/events/stream")
async def events_stream(request: Request) -> StreamingResponse:
    m = mon(request)

    async def gen():
        q = m.subscribe()
        try:
            yield ": connected\n\n"
            yield f"data: {json.dumps({'type': 'hello', 'ts_ms': int(time.time() * 1000)})}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    msg = await asyncio.wait_for(q.get(), timeout=15.0)
                    yield f"data: {json.dumps(msg)}\n\n"
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
        except asyncio.CancelledError:
            pass
        finally:
            m.unsubscribe(q)

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


# --------------------------------------------------------------------------- catalog proxy (picker data)
async def _catalog(request: Request, kind: str) -> list:
    m = mon(request)
    cache = request.app.state.catalog_cache[kind]
    now = time.monotonic()
    if cache["data"] and now - cache["ts"] < CATALOG_TTL_SECONDS:
        return cache["data"]
    try:
        if kind == "movies":
            raw = await m.client.movies()
            data = [{
                "id": x.get("id"),
                "slug": x.get("slug"),
                "title": (x.get("title") or {}).get("en") or x.get("slug") or x.get("id"),
                "localReleaseDate": x.get("localReleaseDate"),
                "releaseDate": x.get("releaseDate"),
                "posterUrl": x.get("posterUrl"),
                "bdReleaseMode": x.get("bdReleaseMode"),
                "releaseClassification": x.get("releaseClassification"),
                "formats": x.get("formats") or [],
                "isNowShowing": x.get("isNowShowing"),
            } for x in raw if isinstance(x, dict)]
        else:
            raw = await m.client.venues()
            data = [{
                "id": x.get("id"),
                "slug": x.get("slug"),
                "name": (x.get("name") or {}).get("en") or x.get("slug") or x.get("id"),
                "cityName": x.get("cityName") or "",
                "shortCode": x.get("shortCode") or "",
                "isActive": x.get("isActive"),
            } for x in raw if isinstance(x, dict)]
    except Exception as exc:
        if cache["data"]:
            return cache["data"]
        raise HTTPException(status_code=502, detail=f"Could not fetch catalog from kichole API: {exc}")
    cache["ts"] = now
    cache["data"] = data
    return data


@app.get("/api/catalog/movies")
async def catalog_movies(request: Request) -> dict:
    return {"movies": await _catalog(request, "movies")}


@app.get("/api/catalog/venues")
async def catalog_venues(request: Request) -> dict:
    return {"venues": await _catalog(request, "venues")}


# --------------------------------------------------------------------------- error handlers
@app.exception_handler(404)
async def not_found(request: Request, exc):
    if request.url.path.startswith("/api/"):
        return JSONResponse(status_code=404, content={"detail": "Not found"})
    return JSONResponse(status_code=404, content={"detail": "Not found"})


def _lan_addresses() -> list:
    ips = []
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))   # UDP connect: no packet is sent, just picks the default interface
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127.") and ip != "0.0.0.0":
                ips.append(ip)
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip and not ip.startswith("127.") and ip not in ips:
                ips.append(ip)
    except OSError:
        pass
    return ips


if __name__ == "__main__":
    port = int(os.environ.get("CINEWATCH_PORT", "26050"))
    host = os.environ.get("CINEWATCH_HOST", "0.0.0.0")
    print()
    print("  CineWatch — Avengers: Doomsday ticket radar")
    if host in ("0.0.0.0", "::"):
        print(f"  Local:     http://127.0.0.1:{port}")
        for ip in _lan_addresses():
            print(f"  Network:   http://{ip}:{port}")
    else:
        print(f"  Dashboard: http://{host}:{port}")
    print("  Sign-in:   password protected (first-run password is stored hashed in data/auth.json)")
    print("  Press Ctrl+C to stop")
    print()
    uvicorn.run(app, host=host, port=port, log_level="info")
