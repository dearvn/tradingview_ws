"""Local-server hardening.

Any website the user visits can make the browser talk to http://127.0.0.1:<port>. Defences:

* per-launch random APP_TOKEN (unless set explicitly), required for every /api and /ws call
  (HttpOnly SameSite=Strict cookie set by POST /api/login, or Authorization: Bearer);
* Host header must be a loopback name (or listed in ALLOWED_HOSTS) -> blocks DNS rebinding;
* Origin header, when present, must be one of our own origins -> blocks cross-site requests
  and websocket hijacking from other pages, including other localhost ports' pages.
"""

import hmac
import os
import secrets
from typing import Optional
from urllib.parse import urlsplit

LOOPBACK = {"127.0.0.1", "localhost", "::1"}
# Origins used by the future Tauri shell (macOS/Linux and Windows webviews)
TAURI_ORIGINS = {"tauri://localhost", "http://tauri.localhost", "https://tauri.localhost"}
COOKIE = "tvws_token"
PUBLIC_API = ("/api/login", "/api/auth")

APP_TOKEN = os.getenv("APP_TOKEN") or secrets.token_urlsafe(32)
TOKEN_GENERATED = not os.getenv("APP_TOKEN")


def _csv(name):
    return {x.strip().lower() for x in os.getenv(name, "").split(",") if x.strip()}


def allowed_hosts():
    return LOOPBACK | _csv("ALLOWED_HOSTS")


def hostname(host_header: Optional[str]) -> Optional[str]:
    """'localhost:8000' -> 'localhost', '[::1]:8000' -> '::1'."""
    if not host_header:
        return None
    try:
        return urlsplit("//" + host_header).hostname
    except ValueError:
        return None


def host_ok(host_header: Optional[str]) -> bool:
    return hostname(host_header) in allowed_hosts()


def origin_ok(origin: Optional[str]) -> bool:
    """No Origin (curl, same-origin GET in some browsers) is fine; a foreign one is not."""
    if origin is None:
        return True
    origin = origin.lower().rstrip("/")
    if origin in TAURI_ORIGINS or origin in _csv("ALLOWED_ORIGINS"):
        return True
    try:
        u = urlsplit(origin)
    except ValueError:
        return False
    return u.scheme in ("http", "https") and u.hostname in allowed_hosts()


def token_ok(token: Optional[str]) -> bool:
    return token is not None and hmac.compare_digest(token.encode(), APP_TOKEN.encode())


def token_from(headers, cookies) -> Optional[str]:
    auth = headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:]
    return cookies.get(COOKIE)


def check(path, headers, cookies) -> Optional[tuple[int, str]]:
    """None if allowed, else (status, reason)."""
    if not host_ok(headers.get("host")):
        return 421, "invalid host"
    if not origin_ok(headers.get("origin")):
        return 403, "cross-origin request blocked"
    needs_token = path == "/ws" or (path.startswith("/api/") and path not in PUBLIC_API)
    if needs_token and not token_ok(token_from(headers, cookies)):
        return 401, "unauthorized"
    return None
