"""Pro membership: sign-in to the cloud account, signed license, optional private Pro module.

The core app is free and fully usable without any of this. Pro is sold through the cloud
service (Stripe subscription, Discord login); this file only *checks* membership:

* Sign-in is an OAuth-style device flow: POST {cloud}/v1/device/start -> the user approves
  the code in the browser -> we poll /v1/device/poll and receive a refresh token + license.
* The license is `b64url(payload).b64url(ed25519 signature)` signed by the cloud. It is
  verified offline against PUBLIC_KEYS, so Pro keeps working if the cloud is down until
  `exp` (default 7 days). It is refreshed every REFRESH_EVERY seconds in the background.
* Refresh token + license live in the OS secret store (see config.py), never in files.
* Pro features ship as a separate, private Python package `tvws_pro` (repo tvws-pro). Members
  get it from {cloud}/v1/pro/module: a manifest signed with the same key (prefix
  b"tvws-module:") + a zip whose sha256 it pins; it is installed to <data>/pro/tvws_pro and
  loaded with `tvws_pro.register(ctx)` into its own sub-app at /api/pro/x - no restart.
  Its routes must use `ctx.require`; entitlement is re-checked on every request.

Like any client-side check this can be patched out of an open-source build; it is meant
to keep honest users honest. Server-side Pro data (e.g. GEX levels) is gated in the cloud.
"""

import base64
import hashlib
import importlib
import io
import json
import logging
import os
import shutil
import sys
import tempfile
import threading
import time
import webbrowser
import zipfile
from typing import Optional

import requests
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from fastapi import HTTPException

log = logging.getLogger("pro")

# raw Ed25519 public keys (base64url) of the cloud license signer; add the new key here
# before rotating so older app versions keep accepting licenses during the switch
PUBLIC_KEYS = ["Z7JOKa-TD_DBGyrA8Eq17Bm8EMqI4lvJqKadXPdK-_w"]
DEFAULT_CLOUD_URL = ""  # set once the cloud service is deployed; TVWS_CLOUD_URL overrides
ISSUER = "tvws-cloud"
REFRESH_EVERY = 6 * 3600
CLOCK_SKEW = 300
TIMEOUT = 15


def cloud_url():
    return (os.getenv("TVWS_CLOUD_URL") or DEFAULT_CLOUD_URL).rstrip("/")


def _b64d(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _signed(token: Optional[str], prefix: bytes = b"") -> Optional[dict]:
    """`b64url(json).b64url(sig)` -> the JSON object if one of PUBLIC_KEYS signed prefix + first part."""
    if not isinstance(token, str) or token.count(".") != 1:
        return None
    body, sig = token.split(".")
    try:
        raw_sig, msg = _b64d(sig), prefix + body.encode("ascii")
    except ValueError:  # bad base64 or non-ascii (UnicodeEncodeError is a ValueError)
        return None
    for key in PUBLIC_KEYS:
        try:
            Ed25519PublicKey.from_public_bytes(_b64d(key)).verify(raw_sig, msg)
            break
        except (InvalidSignature, ValueError):
            continue
    else:
        return None
    try:
        p = json.loads(_b64d(body))
    except ValueError:
        return None
    return p if isinstance(p, dict) else None


def verify_license(token: Optional[str], now: Optional[float] = None) -> Optional[dict]:
    """Payload dict if the signature is ours and it has not expired, else None."""
    p = _signed(token)
    if p is None:
        return None
    now = time.time() if now is None else now
    if p.get("v") != 1 or p.get("iss") != ISSUER:
        return None
    if not isinstance(p.get("exp"), (int, float)) or p["exp"] + CLOCK_SKEW < now:
        return None
    if not isinstance(p.get("features"), list):
        return None
    return p


class CloudError(Exception):
    def __init__(self, code, detail=""):
        super().__init__(detail or code)
        self.code = code


class Pro:
    """Membership state. Thread-safe; `on_change(status)` is called after every change."""

    def __init__(self, secrets, on_change=lambda status: None, http=None, open_browser=webbrowser.open):
        self.secrets = secrets
        self.on_change = on_change
        self.http = http or requests.Session()
        self.open_browser = open_browser
        self.lock = threading.Lock()
        self.pending = None  # {"device_code","user_code","uri","interval","expires"}
        self.error = None
        self.last_refresh = 0.0
        self._stop = threading.Event()
        self._poller = None
        self.modules = None  # ModuleManager, attached by the app

    # ---------------------------------------------------------------- state
    def license(self) -> Optional[dict]:
        return verify_license(self.secrets.get("pro_license"))

    def has(self, feature="pro") -> bool:
        lic = self.license()
        return bool(lic and feature in lic["features"])

    def status(self) -> dict:
        lic = self.license()
        signed_in = bool(self.secrets.get("pro_refresh_token"))
        base = cloud_url()
        with self.lock:
            pending = self.pending and {"user_code": self.pending["user_code"], "uri": self.pending["uri"],
                                        "expires_in": max(0, int(self.pending["expires"] - time.time()))}
            error = self.error
        return {
            "available": bool(base),
            "signed_in": signed_in,
            "active": bool(lic and "pro" in lic["features"]),
            "name": lic and lic.get("name"),
            "plan": lic and lic.get("plan"),
            "status": lic and lic.get("status"),
            "features": lic["features"] if lic else [],
            "license_expires": lic and lic["exp"],
            "period_end": lic and lic.get("period_end"),
            "pending": pending,
            "error": error,
            "account_url": base and base + "/account",
            "module": self.modules.state() if self.modules else None,
        }

    def _changed(self):
        try:
            self.on_change(self.status())
        except Exception:
            log.exception("pro on_change failed")

    # ---------------------------------------------------------------- cloud calls
    def _post(self, path, body=None):
        base = cloud_url()
        if not base:
            raise CloudError("unavailable", "Pro sign-in is not available in this build")
        try:
            r = self.http.post(base + path, json=body or {}, timeout=TIMEOUT)
        except requests.RequestException as e:
            raise CloudError("network", f"cannot reach the Pro service: {e.__class__.__name__}")
        try:
            data = r.json()
        except ValueError:
            data = {}
        if r.status_code >= 400:
            raise CloudError(data.get("error") or f"http_{r.status_code}", data.get("detail") or "")
        return data

    def start_login(self) -> dict:
        d = self._post("/v1/device/start")
        with self.lock:
            self.pending = {"device_code": d["device_code"], "user_code": d["user_code"],
                            "uri": d.get("verification_uri_complete") or d["verification_uri"],
                            "interval": max(2, int(d.get("interval", 5))),
                            "expires": time.time() + int(d.get("expires_in", 600))}
            self.error = None
            uri = self.pending["uri"]
        try:
            self.open_browser(uri)
        except Exception:
            log.info("could not open a browser; the UI shows the link instead")
        if not self._poller or not self._poller.is_alive():
            self._poller = threading.Thread(target=self._poll_loop, name="pro-login", daemon=True)
            self._poller.start()
        self._changed()
        return self.status()

    def open_page(self, which):
        """Open the cloud account page or the pending activation page in the system browser
        (the desktop webview cannot open external links itself). Only these two URLs, never one from the caller."""
        with self.lock:
            uri = self.pending["uri"] if which == "activate" and self.pending else None
        if which == "account" and cloud_url():
            uri = cloud_url() + "/account"
        if not uri:
            raise CloudError("unavailable", "nothing to open")
        self.open_browser(uri)
        return uri

    def cancel_login(self):
        with self.lock:
            self.pending = None
        self._changed()

    def poll_once(self) -> bool:
        """One device poll. True when finished (approved, denied or expired)."""
        with self.lock:
            p = self.pending
        if not p:
            return True
        if time.time() > p["expires"]:
            self._finish(error="The sign-in code expired - try again")
            return True
        try:
            d = self._post("/v1/device/poll", {"device_code": p["device_code"]})
        except CloudError as e:
            if e.code == "authorization_pending":
                return False
            if e.code == "slow_down":
                with self.lock:
                    if self.pending:
                        self.pending["interval"] += 5
                return False
            if e.code == "network":
                return False  # keep trying until the code expires
            self._finish(error={"access_denied": "Sign-in was denied",
                                "expired_token": "The sign-in code expired - try again"}.get(e.code, str(e)))
            return True
        lic = verify_license(d.get("license"))
        if not lic or not d.get("refresh_token"):
            self._finish(error="The Pro service sent an invalid license")
            return True
        self.secrets.update(pro_refresh_token=d["refresh_token"], pro_license=d["license"])
        self.last_refresh = time.time()
        self._finish()
        log.info("signed in to Pro as %s (plan=%s)", lic.get("name"), lic.get("plan"))
        self._sync_module()
        return True

    def _finish(self, error=None):
        with self.lock:
            self.pending = None
            self.error = error
        self._changed()

    def _poll_loop(self):
        while not self._stop.is_set():
            with self.lock:
                interval = self.pending["interval"] if self.pending else 0
            if not interval or self._stop.wait(interval) or self.poll_once():
                return

    def refresh(self) -> dict:
        """Fetch a fresh license. Network errors keep the current (still valid) license."""
        rt = self.secrets.get("pro_refresh_token")
        if not rt:
            return self.status()
        try:
            d = self._post("/v1/license/refresh", {"refresh_token": rt})
        except CloudError as e:
            if e.code == "invalid_grant":
                self.secrets.update(pro_refresh_token=None, pro_license=None)
                self.error = "Signed out: this device was removed from your Pro account"
            elif e.code != "unavailable":
                self.error = None if self.license() else str(e)
                log.warning("license refresh failed: %s", e)
            self._changed()
            return self.status()
        if verify_license(d.get("license")):
            self.secrets.update(pro_license=d["license"])
            self.error = None
        else:
            self.error = "The Pro service sent an invalid license"
        self.last_refresh = time.time()
        self._changed()
        self._sync_module()
        return self.status()

    def _sync_module(self):
        if self.modules and self.has("pro"):
            try:
                self.modules.sync()
            except Exception:
                log.exception("Pro module update failed")
            self._changed()

    def logout(self) -> dict:
        rt = self.secrets.get("pro_refresh_token")
        if rt:
            try:
                self._post("/v1/logout", {"refresh_token": rt})
            except CloudError as e:
                log.info("cloud logout failed (%s) - forgetting the device locally anyway", e)
        self.secrets.update(pro_refresh_token=None, pro_license=None)
        with self.lock:
            self.pending = None
            self.error = None
        self._changed()
        return self.status()

    # ---------------------------------------------------------------- background refresh
    def start(self):
        threading.Thread(target=self._refresh_loop, name="pro-refresh", daemon=True).start()

    def stop(self):
        self._stop.set()

    def _due(self):
        if not self.secrets.get("pro_refresh_token"):
            return False
        lic = self.license()
        return (not lic or time.time() - self.last_refresh > REFRESH_EVERY
                or lic["exp"] - time.time() < 2 * 86400)

    def _refresh_loop(self):
        while not self._stop.is_set():
            if self._due():
                self.refresh()
            self._stop.wait(600)

    # ---------------------------------------------------------------- FastAPI guard
    def require(self, feature="pro"):
        """FastAPI dependency: `Depends(pro.require("gex"))` -> 402 unless entitled."""
        def dep():
            if not self.has(feature):
                raise HTTPException(402, "This is a Pro feature - sign in with an active Pro membership in Settings")
        return dep

    def cloud_headers(self) -> dict:
        """Bearer header for Pro cloud APIs (e.g. GEX levels); the cloud re-verifies the license."""
        lic = self.secrets.get("pro_license")
        return {"Authorization": "Bearer " + lic} if lic else {}


# ------------------------------------------------------------------ private module
MODULE = "tvws_pro"
MODULE_SIG_PREFIX = b"tvws-module:"  # domain separation: a license can never pass as a module manifest
MAX_MODULE_BYTES = 50 * 1024 * 1024


def verify_manifest(token) -> Optional[dict]:
    """Signed release manifest {"name","version","api","sha256","size"} or None."""
    m = _signed(token, MODULE_SIG_PREFIX)
    if not m or m.get("name") != MODULE or not isinstance(m.get("version"), str):
        return None
    if not isinstance(m.get("sha256"), str) or len(m["sha256"]) != 64 or not isinstance(m.get("api"), int):
        return None
    return m


class Context:
    """What the private module gets. Keep this small and stable - it is the plugin API.

    `app` is the module's own FastAPI sub-app, mounted at /api/pro/x (so `@ctx.app.get("/gex")` is
    served at /api/pro/x/gex). The local-server guard (token, Host, Origin) applies to it as usual.
    """
    API_VERSION = 1
    PREFIX = "/api/pro/x"

    def __init__(self, pro, data_dir, get_user, broadcast, services=None):
        self.app = None
        self.pro = pro
        self.require = pro.require
        self.data_dir = data_dir
        self.get_user = get_user
        self.broadcast = broadcast
        self.cloud_url = cloud_url
        self.cloud_headers = pro.cloud_headers
        self.services = services or {}  # e.g. {"iv_history": IVHistory, "options": tradingview_ws.options}


class ModuleManager:
    """Installs, updates and (re)loads the private module under <data>/pro/tvws_pro.

    Mounted once as an ASGI app at Context.PREFIX; it forwards to the currently loaded module's
    sub-app, so installing or updating the module needs no restart.
    """

    def __init__(self, pro, ctx: Context, module=MODULE):
        self.pro, self.ctx, self.module = pro, ctx, module
        self.root = os.path.join(ctx.data_dir, "pro")
        self.sub = None
        self.lock = threading.Lock()
        self._state = {"name": None, "version": None, "error": None, "ui": None}
        pro.modules = self

    def state(self):
        return dict(self._state)

    # ---------------------------------------------------------------- ASGI forwarder
    async def __call__(self, scope, receive, send):
        sub = self.sub
        if sub is None:
            if scope["type"] == "http":
                from starlette.responses import JSONResponse
                await JSONResponse({"detail": "Pro module not installed"}, status_code=404)(scope, receive, send)
            return
        await sub(scope, receive, send)

    # ---------------------------------------------------------------- loading
    def load(self):
        """(Re)import the module from <data>/pro (or site-packages) and swap in its sub-app."""
        from fastapi import FastAPI
        if os.path.isdir(self.root) and self.root not in sys.path:
            sys.path.insert(0, self.root)
        with self.lock:
            for name in [n for n in sys.modules if n == self.module or n.startswith(self.module + ".")]:
                del sys.modules[name]
            importlib.invalidate_caches()
            try:
                mod = importlib.import_module(self.module)
            except ModuleNotFoundError as e:
                if e.name != self.module:
                    self._state.update(name=self.module, error=f"Pro module needs {e.name}")
                    log.warning("Pro module present but cannot import: %s", e)
                return None
            except Exception as e:
                self._state.update(name=self.module, error=f"Pro module failed to import: {e}")
                log.exception("Pro module failed to import")
                return None
            try:
                need = getattr(mod, "API_VERSION", 1)
                if need > Context.API_VERSION:
                    raise RuntimeError(f"needs plugin API v{need}, this app has v{Context.API_VERSION} - update the app")
                sub = FastAPI(title=self.module, docs_url=None, redoc_url=None, openapi_url=None)
                self.ctx.app = sub
                info = mod.register(self.ctx) or {}
                ui = info.get("ui")
                self.sub = sub
                self._state.update(name=self.module, version=getattr(mod, "__version__", None), error=None,
                                   ui=ui and Context.PREFIX + "/" + ui.lstrip("/"))
                log.info("loaded Pro module %s %s", self.module, self._state["version"] or "")
            except Exception as e:
                self._state.update(name=self.module, error=str(e))
                log.exception("Pro module failed to load")
            return mod

    # ---------------------------------------------------------------- install / update
    def installed(self):
        try:
            with open(os.path.join(self.root, "installed.json"), encoding="utf-8") as f:
                return json.load(f)
        except (FileNotFoundError, ValueError):
            return {}

    def sync(self) -> bool:
        """Install the latest signed release if it differs from ours. True if something was installed."""
        base = cloud_url()
        if not base or not self.pro.has("pro"):
            return False
        r = self.pro.http.get(base + "/v1/pro/module", headers=self.pro.cloud_headers(), timeout=TIMEOUT)
        if r.status_code == 404:
            return False  # no release published yet
        if r.status_code != 200:
            raise CloudError(f"http_{r.status_code}", "cannot check for Pro module updates")
        d = r.json()
        m = verify_manifest(d.get("manifest"))
        if not m:
            raise CloudError("bad_manifest", "Pro module release is not signed by us - refusing to install")
        if m["api"] > Context.API_VERSION:
            self._state.update(error=f"Pro module {m['version']} needs a newer app - please update TradingViewWS")
            return False
        if self.installed().get("sha256") == m["sha256"]:
            return False
        url = d.get("download") or ""
        if not url.startswith("/v1/pro/module/"):
            raise CloudError("bad_manifest", "unexpected download location")
        z = self.pro.http.get(base + url, headers=self.pro.cloud_headers(), timeout=120)
        if z.status_code != 200:
            raise CloudError(f"http_{z.status_code}", "Pro module download failed")
        blob = z.content
        if len(blob) > MAX_MODULE_BYTES or hashlib.sha256(blob).hexdigest() != m["sha256"]:
            raise CloudError("bad_download", "Pro module download is corrupted - refusing to install")
        self.install(blob, m)
        self.load()
        return True

    def install(self, blob: bytes, manifest: dict):
        """Extract to a staging dir, then swap it in. Only `tvws_pro/...` entries, no traversal/links."""
        os.makedirs(self.root, exist_ok=True)
        staging = tempfile.mkdtemp(prefix=".staging-", dir=self.root)
        try:
            with zipfile.ZipFile(io.BytesIO(blob)) as zf:
                for info in zf.infolist():
                    name = info.filename
                    parts = name.replace("\\", "/").split("/")
                    if (name.startswith("/") or ".." in parts or parts[0] != self.module
                            or (info.external_attr >> 16) & 0o170000 == 0o120000):
                        raise CloudError("bad_download", f"unexpected file in Pro module: {name}")
                zf.extractall(staging)
            if not os.path.isfile(os.path.join(staging, self.module, "__init__.py")):
                raise CloudError("bad_download", "Pro module archive has no package")
            dst, old = os.path.join(self.root, self.module), os.path.join(self.root, ".old-" + self.module)
            shutil.rmtree(old, ignore_errors=True)
            if os.path.exists(dst):
                os.replace(dst, old)
            os.replace(os.path.join(staging, self.module), dst)
            shutil.rmtree(old, ignore_errors=True)
            tmp = os.path.join(self.root, "installed.json.tmp")
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"version": manifest["version"], "sha256": manifest["sha256"], "at": int(time.time())}, f)
            os.replace(tmp, os.path.join(self.root, "installed.json"))
            log.info("installed Pro module %s", manifest["version"])
        finally:
            shutil.rmtree(staging, ignore_errors=True)
