"""Per-user app config: OS data directory + secrets in the OS credential store.

Data dir (alerts, drawings, IV history, logs, launch info):
    macOS    ~/Library/Application Support/TradingViewWS
    Windows  %APPDATA%\\TradingViewWS
    Linux    ~/.local/share/TradingViewWS
    override TVWS_DATA_DIR=/some/path

Secrets (TradingView sessionid/sessionid_sign, Telegram, Discord, Pro sign-in) are stored as ONE
JSON blob in the macOS Keychain / Windows Credential Manager / Secret Service via
`keyring`. Only when no OS backend exists (headless Linux, CI) does it fall back to
<data dir>/secrets.json with 0600 permissions; GET /api/settings reports which one is used.

Values from .env / environment are imported once into the store on first start
(after that the store wins), so existing setups keep working.
"""

import json
import logging
import os
import shutil
import stat
import threading

from platformdirs import user_data_dir

log = logging.getLogger("config")

APP_NAME = "TradingViewWS"
KEYRING_SERVICE = "tradingview_ws"
KEYRING_USER = "secrets"

SECRET_KEYS = ("tv_sessionid", "tv_sessionid_sign", "telegram_bot_token", "telegram_chat_id", "discord_webhook_url",
               "pro_refresh_token", "pro_license", "signal_webhook_url", "signal_secret")
ENV_NAMES = {"tv_sessionid": "TV_SESSIONID", "tv_sessionid_sign": "TV_SESSIONID_SIGN",
             "telegram_bot_token": "TELEGRAM_BOT_TOKEN", "telegram_chat_id": "TELEGRAM_CHAT_ID",
             "discord_webhook_url": "DISCORD_WEBHOOK_URL"}


def data_dir():
    d = os.getenv("TVWS_DATA_DIR") or user_data_dir(APP_NAME, appauthor=False, roaming=True)
    os.makedirs(d, exist_ok=True)
    return d


def migrate_legacy_data(legacy_dir, new_dir):
    """Copy server state from the old <repo>/data folder once (originals are kept)."""
    if not os.path.isdir(legacy_dir) or os.path.realpath(legacy_dir) == os.path.realpath(new_dir):
        return
    for name in ("alerts.json", "drawings.json", "iv"):
        src, dst = os.path.join(legacy_dir, name), os.path.join(new_dir, name)
        if not os.path.exists(src) or os.path.exists(dst):
            continue
        if os.path.isdir(src):
            shutil.copytree(src, dst)
        else:
            shutil.copy2(src, dst)
        log.info("migrated %s -> %s", src, dst)


# ------------------------------------------------------------------ secret backends
class KeyringStore:
    name = "keychain"

    def __init__(self):
        import keyring
        from keyring.backends import fail
        self.kr = keyring
        backend = keyring.get_keyring()
        if isinstance(backend, fail.Keyring) or backend.priority < 1:
            raise RuntimeError(f"no usable OS keyring ({backend.__class__.__name__})")
        mod = backend.__class__.__module__
        self.name = ("keychain" if "macOS" in mod else "credential_manager" if "Windows" in mod
                     else "secret_service")

    def load(self):
        raw = self.kr.get_password(KEYRING_SERVICE, KEYRING_USER)
        return json.loads(raw) if raw else {}

    def save(self, data):
        if data:
            self.kr.set_password(KEYRING_SERVICE, KEYRING_USER, json.dumps(data, separators=(",", ":")))
        else:
            try:
                self.kr.delete_password(KEYRING_SERVICE, KEYRING_USER)
            except self.kr.errors.PasswordDeleteError:
                pass


class FileStore:
    """Fallback: 0600 JSON file. Not encrypted - only used when no OS keyring exists."""
    name = "file"

    def __init__(self, path):
        self.path = path

    def load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                return json.load(f)
        except (FileNotFoundError, ValueError):
            return {}

    def save(self, data):
        tmp = self.path + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, stat.S_IRUSR | stat.S_IWUSR)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(tmp, self.path)


class Secrets:
    """Cached view over a backend. All access goes through get()/update()."""

    def __init__(self, store):
        self.store = store
        self.lock = threading.Lock()
        self._data = None

    def _all(self):
        if self._data is None:
            try:
                self._data = {k: v for k, v in self.store.load().items() if k in SECRET_KEYS and v}
            except Exception as e:
                log.error("cannot read secrets from %s: %s", self.store.name, e)
                self._data = {}
        return self._data

    def get(self, key):
        with self.lock:
            return self._all().get(key) or None

    def update(self, **values):
        """Set keys; None or "" removes a key."""
        with self.lock:
            data = dict(self._all())
            for k, v in values.items():
                if k not in SECRET_KEYS:
                    raise KeyError(k)
                v = (v or "").strip()
                if v:
                    data[k] = v
                else:
                    data.pop(k, None)
            self.store.save(data)
            self._data = data

    def import_env(self):
        """First start: move .env/environment values into the store (store wins afterwards)."""
        found = {k: os.getenv(env) for k, env in ENV_NAMES.items() if os.getenv(env)}
        with self.lock:
            missing = {k: v for k, v in found.items() if k not in self._all()}
        if missing:
            self.update(**missing)
            log.warning("imported %s from .env into %s - you can delete them from .env now",
                        ", ".join(ENV_NAMES[k] for k in missing), self.store.name)


def open_secrets(dirpath):
    if os.getenv("TVWS_SECRETS") != "file":
        try:
            return Secrets(KeyringStore())
        except Exception as e:
            log.warning("OS keyring unavailable (%s) - storing secrets in %s/secrets.json (0600)", e, dirpath)
    return Secrets(FileStore(os.path.join(dirpath, "secrets.json")))
