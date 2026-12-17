"""Configuration models, defaults and atomic persistence for CineWatch."""
from __future__ import annotations

import json
import os
import re
import shutil
import threading
import time
from pathlib import Path
from typing import List, Optional

from pydantic import BaseModel, Field, field_validator, model_validator

EVENT_TYPES = ["hit", "near_miss", "new_show", "queue", "system"]
ALL_EVENTS = list(EVENT_TYPES)

DOOMSDAY_MOVIE = {
    "id": "644a3bb9-0dca-4b45-87b4-f86c90936dc5",
    "slug": "avengers-doomsday",
    "title": "Avengers: Doomsday",
}
BASHUNDHARA_VENUE = "8be12859-1385-45b6-89da-46ab8154ea3d"

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def _clean_list(values, upper: bool = False, dedupe: bool = True):
    out = []
    for v in values or []:
        s = str(v).strip()
        if not s:
            continue
        if upper:
            s = s.upper()
        if dedupe and s in out:
            continue
        out.append(s)
    return out


class MovieCfg(BaseModel):
    id: str
    slug: str = ""
    title: str = ""

    @field_validator("id")
    @classmethod
    def _id_ok(cls, v: str) -> str:
        v = (v or "").strip()
        if not v:
            raise ValueError("movie id is required")
        return v


class WatchCfg(BaseModel):
    enabled: bool = True
    movie: MovieCfg = Field(default_factory=lambda: MovieCfg(**DOOMSDAY_MOVIE))
    venues: List[str] = Field(default_factory=lambda: [BASHUNDHARA_VENUE])
    dates: List[str] = Field(default_factory=lambda: ["2026-12-18", "2026-12-19"])
    seats_needed: int = Field(3, ge=1, le=10)
    require_adjacent: bool = True
    max_gap: int = Field(0, ge=0, le=3)
    formats: List[str] = Field(default_factory=list)  # empty = any
    time_from: Optional[str] = None
    time_to: Optional[str] = None
    preferred_rows: List[str] = Field(default_factory=list)
    avoid_rows: List[str] = Field(default_factory=list)
    preferred_categories: List[str] = Field(default_factory=list)
    poll_seconds: int = Field(30, ge=5, le=600)
    confirm_polls: int = Field(1, ge=1, le=10)
    alert_cooldown_minutes: int = Field(10, ge=0, le=1440)
    expiry_lookahead_seconds: int = Field(60, ge=0, le=600)
    near_miss_enabled: bool = True
    monitor_queue: bool = True
    track_new_shows: bool = True
    api_base: str = "https://api.kichole.com"
    web_base: str = "https://kichole.com"
    request_timeout_seconds: int = Field(25, ge=5, le=120)
    concurrency: int = Field(8, ge=1, le=16)

    @field_validator("dates")
    @classmethod
    def _dates_ok(cls, v):
        v = _clean_list(v)
        if not v:
            raise ValueError("at least one target date is required")
        for d in v:
            if not DATE_RE.match(d):
                raise ValueError(f"invalid date '{d}' (expected YYYY-MM-DD)")
        return sorted(v)

    @field_validator("venues")
    @classmethod
    def _venues_ok(cls, v):
        v = _clean_list(v)
        if not v:
            raise ValueError("at least one venue is required")
        return v

    @field_validator("formats")
    @classmethod
    def _formats_ok(cls, v):
        return _clean_list(v, upper=True)

    @field_validator("preferred_rows", "avoid_rows")
    @classmethod
    def _rows_ok(cls, v):
        return _clean_list(v, upper=True)

    @field_validator("preferred_categories")
    @classmethod
    def _cats_ok(cls, v):
        return _clean_list([x.lower() for x in (v or [])])

    @field_validator("time_from", "time_to")
    @classmethod
    def _time_ok(cls, v):
        if v is None or str(v).strip() == "":
            return None
        v = str(v).strip()[:5]
        if not TIME_RE.match(v):
            raise ValueError("time must be HH:MM")
        return v

    @field_validator("api_base", "web_base")
    @classmethod
    def _url_ok(cls, v):
        v = (v or "").strip().rstrip("/")
        if not (v.startswith("http://") or v.startswith("https://")):
            raise ValueError("must start with http:// or https://")
        return v

    @model_validator(mode="after")
    def _time_window(self):
        if self.time_from and self.time_to and self.time_from > self.time_to:
            raise ValueError("time_from must be before or equal to time_to")
        return self


class ChannelCfg(BaseModel):
    enabled: bool = False
    events: List[str] = Field(default_factory=lambda: list(ALL_EVENTS))

    @field_validator("events")
    @classmethod
    def _events_ok(cls, v):
        out = []
        for e in v or []:
            e = str(e).strip().lower()
            if e == "all":
                return list(ALL_EVENTS)
            if e in EVENT_TYPES and e not in out:
                out.append(e)
        return out


class DiscordCfg(ChannelCfg):
    webhook_url: str = ""
    username: str = "CineWatch"


class TelegramCfg(ChannelCfg):
    bot_token: str = ""
    chat_id: str = ""
    api_base: str = "https://api.telegram.org"


class NtfyCfg(ChannelCfg):
    server: str = "https://ntfy.sh"
    topic: str = ""
    token: str = ""
    priority: int = Field(4, ge=1, le=5)
    tags: str = "movie,ticket"
    click_url: bool = True

    @field_validator("server")
    @classmethod
    def _server_ok(cls, v):
        v = (v or "https://ntfy.sh").strip().rstrip("/")
        if not (v.startswith("http://") or v.startswith("https://")):
            raise ValueError("ntfy server must start with http:// or https://")
        return v


class NotificationsCfg(BaseModel):
    discord: DiscordCfg = Field(default_factory=DiscordCfg)
    telegram: TelegramCfg = Field(default_factory=TelegramCfg)
    ntfy: NtfyCfg = Field(default_factory=NtfyCfg)


class AppConfig(BaseModel):
    watch: WatchCfg = Field(default_factory=WatchCfg)
    notifications: NotificationsCfg = Field(default_factory=NotificationsCfg)


class ConfigStore:
    """Loads/saves AppConfig as JSON with atomic writes."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.Lock()

    def load(self) -> AppConfig:
        with self._lock:
            if not self.path.exists():
                cfg = AppConfig()
                self._write(cfg)
                return cfg
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                return AppConfig.model_validate(raw)
            except Exception:
                # Never lose the user's file: keep a backup and start from defaults.
                stamp = time.strftime("%Y%m%d-%H%M%S")
                try:
                    shutil.copy2(self.path, self.path.with_suffix(f".broken-{stamp}.json"))
                except OSError:
                    pass
                cfg = AppConfig()
                self._write(cfg)
                return cfg

    def save(self, cfg: AppConfig) -> None:
        with self._lock:
            self._write(cfg)

    def _write(self, cfg: AppConfig) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = cfg.model_dump()
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.path)
