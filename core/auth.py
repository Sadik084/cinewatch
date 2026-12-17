"""CineWatch — dashboard authentication: hashed password, signed session cookies, login throttling.

Everything is stdlib-only:
  * passwords are stored as PBKDF2-HMAC-SHA256 hashes with a random salt (never plaintext)
  * sessions are stateless HMAC-SHA256 signed tokens in an HttpOnly cookie
  * "remember me" issues a long-lived cookie (default 30 days, sliding-renewed once per day)
  * secrets live in data/auth.json so logins survive server restarts
  * failed logins are throttled per client IP with exponential back-off
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

COOKIE_NAME = "cw_session"
PBKDF2_ITERATIONS = 260_000
REMEMBER_TTL_DAYS = 30
SESSION_TTL_MS = 12 * 3600 * 1000          # token lifetime when "remember me" is off
MIN_PASSWORD_LENGTH = 6
DEFAULT_PASSWORD = "changeme"  # dummy first-run password; change it in Watch Config or set CINEWATCH_PASSWORD

THROTTLE_FREE_ATTEMPTS = 5
THROTTLE_BASE_SECONDS = 30
THROTTLE_MAX_SECONDS = 900
STREAK_RESET_MS = 30 * 60 * 1000


def now_ms() -> int:
    return int(time.time() * 1000)


def _b64e(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64d(text: str) -> bytes:
    pad = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + pad)


def _hash_password(password: str, salt: Optional[bytes] = None, iterations: int = PBKDF2_ITERATIONS) -> Dict[str, Any]:
    salt = salt if salt is not None else secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return {"algo": "pbkdf2_sha256", "iterations": iterations, "salt": _b64e(salt), "hash": _b64e(dk)}


class AuthManager:
    def __init__(self, data_dir: Path, default_password: Optional[str] = None) -> None:
        self.path = Path(data_dir) / "auth.json"
        self._lock = threading.RLock()
        self._fails: Dict[str, Dict[str, int]] = {}
        self.data = self._load(default_password)

    # ------------------------------------------------------------ persistence
    def _load(self, default_password: Optional[str]) -> Dict[str, Any]:
        if self.path.exists():
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                pw = raw.get("password") or {}
                if isinstance(raw.get("secret"), str) and isinstance(pw.get("hash"), str) and isinstance(pw.get("salt"), str):
                    return {
                        "version": 1,
                        "password": pw,
                        "secret": raw["secret"],
                        "session_version": int(raw.get("session_version") or 1),
                        "remember_days": int(raw.get("remember_days") or REMEMBER_TTL_DAYS),
                        "updated_at_ms": int(raw.get("updated_at_ms") or now_ms()),
                    }
            except Exception:
                pass
        # First run (or unreadable file): bootstrap from default / CINEWATCH_PASSWORD env.
        password = default_password or os.environ.get("CINEWATCH_PASSWORD") or DEFAULT_PASSWORD
        data = {
            "version": 1,
            "password": _hash_password(password),
            "secret": _b64e(secrets.token_bytes(32)),
            "session_version": 1,
            "remember_days": REMEMBER_TTL_DAYS,
            "updated_at_ms": now_ms(),
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._write(data)
        return data

    def _write(self, data: Dict[str, Any]) -> None:
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)

    @property
    def remember_days(self) -> int:
        return int(self.data.get("remember_days") or REMEMBER_TTL_DAYS)

    # ------------------------------------------------------------ password
    def verify_password(self, password: str) -> bool:
        try:
            pw = self.data["password"]
            salt = _b64d(pw["salt"])
            expected = _b64d(pw["hash"])
            iterations = int(pw.get("iterations") or PBKDF2_ITERATIONS)
            actual = hashlib.pbkdf2_hmac("sha256", (password or "").encode("utf-8"), salt, iterations)
            return hmac.compare_digest(actual, expected)
        except Exception:
            return False

    def change_password(self, current: str, new: str) -> Optional[str]:
        """Change the dashboard password. Returns an error message or None on success."""
        with self._lock:
            if not self.verify_password(current):
                return "Current password is incorrect."
            new = new or ""
            if len(new) < MIN_PASSWORD_LENGTH:
                return f"New password must be at least {MIN_PASSWORD_LENGTH} characters."
            if len(new) > 200:
                return "New password is too long (max 200 characters)."
            if new == current:
                return "New password must be different from the current one."
            self.data["password"] = _hash_password(new)
            self.data["session_version"] = int(self.data.get("session_version") or 1) + 1
            self.data["updated_at_ms"] = now_ms()
            self._write(self.data)
            self._fails.clear()
            return None

    # ------------------------------------------------------------ sessions
    def _sign(self, payload_b64: str) -> str:
        secret = _b64d(self.data["secret"])
        return _b64e(hmac.new(secret, payload_b64.encode("ascii"), hashlib.sha256).digest())

    def issue_token(self, remember: bool) -> Tuple[str, Optional[int]]:
        """Returns (token, cookie_max_age_seconds). max_age is None for a browser-session cookie."""
        with self._lock:
            now = now_ms()
            ttl = self.remember_days * 86400 * 1000 if remember else SESSION_TTL_MS
            payload = {
                "sub": "owner",
                "ver": int(self.data.get("session_version") or 1),
                "iat": now,
                "exp": now + ttl,
                "rm": bool(remember),
                "jti": secrets.token_hex(8),
            }
            p64 = _b64e(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
            token = f"v1.{p64}.{self._sign(p64)}"
            return token, (int(ttl // 1000) if remember else None)

    def verify_token(self, token: Optional[str]) -> Optional[Dict[str, Any]]:
        if not token or not isinstance(token, str):
            return None
        try:
            parts = token.split(".")
            if len(parts) != 3 or parts[0] != "v1":
                return None
            p64, sig = parts[1], parts[2]
            if not hmac.compare_digest(sig, self._sign(p64)):
                return None
            payload = json.loads(_b64d(p64).decode("utf-8"))
            if payload.get("sub") != "owner":
                return None
            if int(payload.get("ver") or 0) != int(self.data.get("session_version") or 1):
                return None
            if int(payload.get("exp") or 0) <= now_ms():
                return None
            return payload
        except Exception:
            return None

    # ------------------------------------------------------------ login throttling
    def throttle_wait(self, ip: str) -> int:
        """Seconds the caller must wait before trying again (0 = allowed)."""
        with self._lock:
            rec = self._fails.get(ip)
            if not rec:
                return 0
            now = now_ms()
            if rec.get("locked_until", 0) > now:
                return max(1, int((rec["locked_until"] - now + 999) // 1000))
            return 0

    def record_failure(self, ip: str) -> int:
        """Registers a wrong password. Returns the lock duration in seconds (0 = not locked yet)."""
        with self._lock:
            now = now_ms()
            if len(self._fails) > 512:
                self._fails = {
                    k: v for k, v in self._fails.items()
                    if now - v.get("last_ms", 0) < 3600_000 or v.get("locked_until", 0) > now
                }
            rec = self._fails.setdefault(ip, {"count": 0, "locked_until": 0, "last_ms": now})
            if now - rec.get("last_ms", 0) > STREAK_RESET_MS:
                rec["count"] = 0
                rec["locked_until"] = 0
            rec["count"] = int(rec.get("count", 0)) + 1
            rec["last_ms"] = now
            if rec["count"] >= THROTTLE_FREE_ATTEMPTS:
                extra = rec["count"] - THROTTLE_FREE_ATTEMPTS
                lock_s = min(THROTTLE_MAX_SECONDS, THROTTLE_BASE_SECONDS * (2 ** min(extra, 5)))
                rec["locked_until"] = now + lock_s * 1000
                return lock_s
            return 0

    def record_success(self, ip: str) -> None:
        with self._lock:
            self._fails.pop(ip, None)
