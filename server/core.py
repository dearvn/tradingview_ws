"""Shared server state: paths, secrets, TradingView login cache, browser broadcast, JSON store."""

import json
import logging
import os
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from tradingview_ws import get_user_from_session, load_env  # noqa: E402

from . import config  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
load_env(os.path.join(ROOT, ".env"))  # dev convenience; values are imported into the secret store
DATA = config.data_dir()
config.migrate_legacy_data(os.path.join(ROOT, "data"), DATA)
SECRETS = config.open_secrets(DATA)
SECRETS.import_env()

_user_lock = threading.Lock()
_user = {"value": None, "at": 0.0, "error": None}
session_listeners = []  # fn(session_id, session_sign, user) called after the session changes


def session_cookies():
    return SECRETS.get("tv_sessionid"), SECRETS.get("tv_sessionid_sign")


def get_user(force=False):
    """Shared TradingView login (sessionid -> auth_token), refreshed every 30 min."""
    sid, sign = session_cookies()
    if not sid:
        return None
    with _user_lock:
        if force or not _user["value"] or time.time() - _user["at"] > 1800:
            try:
                _user["value"] = get_user_from_session(sid, sign)
                _user["error"] = None
            except Exception as e:
                _user["error"] = str(e)
                if not _user["value"]:
                    raise
            _user["at"] = time.time()
        return _user["value"]


def session_error():
    return _user["error"]


def set_session(session_id, session_sign=None):
    """Validate first, store only if TradingView accepts it. Raises TradingViewAuthError/requests errors."""
    session_id, session_sign = (session_id or "").strip(), (session_sign or "").strip() or None
    user = get_user_from_session(session_id, session_sign)
    SECRETS.update(tv_sessionid=session_id, tv_sessionid_sign=session_sign)
    with _user_lock:
        _user.update(value=user, at=time.time(), error=None)
    _notify_session(session_id, session_sign, user)
    return user


def clear_session():
    SECRETS.update(tv_sessionid=None, tv_sessionid_sign=None)
    with _user_lock:
        _user.update(value=None, at=0.0, error=None)
    _notify_session(None, None, None)


def _notify_session(sid, sign, user):
    for fn in list(session_listeners):
        try:
            fn(sid, sign, user)
        except Exception:
            logging.getLogger("core").exception("session listener failed")


# ------------------------------------------------------------------ broadcast
clients = set()  # asyncio.Queue per browser socket
LOOP = {"loop": None}


def broadcast(msg):
    """Thread-safe push to every connected browser."""
    loop = LOOP["loop"]
    if loop is None:
        return

    def _do():
        for q in list(clients):
            q.put_nowait(msg)
    loop.call_soon_threadsafe(_do)


# ------------------------------------------------------------------ JSON store
class JsonStore:
    """Small thread-safe JSON file (atomic writes)."""

    def __init__(self, path, default):
        self.path = path
        self.lock = threading.RLock()
        try:
            with open(path, encoding="utf-8") as f:
                self.data = json.load(f)
        except (FileNotFoundError, ValueError):
            self.data = default

    def save(self):
        with self.lock:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.data, f, indent=1)
            os.replace(tmp, self.path)
