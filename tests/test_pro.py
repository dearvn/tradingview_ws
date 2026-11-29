"""Pro membership: license verification, device sign-in, refresh, route guard, plugin loading."""

import base64
import json
import sys
import time

import pytest
from cryptography.hazmat.primitives import serialization as ser
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

import server.pro as pro_mod
from server.config import FileStore, Secrets
from tests.test_api import client  # noqa: F401  (fixture)

KEY = Ed25519PrivateKey.generate()
PUB = base64.urlsafe_b64encode(KEY.public_key().public_bytes(ser.Encoding.Raw, ser.PublicFormat.Raw)).decode().rstrip("=")


def b64(b):
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def make_license(key=KEY, **over):
    p = {"v": 1, "iss": "tvws-cloud", "sub": "123", "name": "alice", "plan": "pro", "status": "active",
         "features": ["pro"], "iat": int(time.time()), "exp": int(time.time()) + 7 * 86400, "period_end": None}
    p.update(over)
    body = b64(json.dumps(p).encode())
    return body + "." + b64(key.sign(body.encode("ascii")))


@pytest.fixture(autouse=True)
def keys(monkeypatch):
    monkeypatch.setattr(pro_mod, "PUBLIC_KEYS", [PUB])
    monkeypatch.setenv("TVWS_CLOUD_URL", "https://cloud.test")


class Resp:
    def __init__(self, status, data):
        self.status_code, self._data = status, data
        self.content = data if isinstance(data, bytes) else b""

    def json(self):
        return self._data


class FakeCloud:
    """Scripted responses per path; records calls."""

    def __init__(self):
        self.routes, self.calls = {}, []

    def post(self, url, json=None, timeout=None):
        return self._do(url, json)

    def get(self, url, headers=None, timeout=None):
        self.headers = headers
        return self._do(url, None)

    def _do(self, url, body):
        path = url.split("https://cloud.test", 1)[1]
        self.calls.append((path, body))
        r = self.routes[path]
        r = r.pop(0) if isinstance(r, list) else r
        if isinstance(r, Exception):
            raise r
        return Resp(*r)


@pytest.fixture
def pro(tmp_path):
    cloud = FakeCloud()
    opened = []
    p = pro_mod.Pro(Secrets(FileStore(str(tmp_path / "s.json"))), http=cloud, open_browser=opened.append)
    p.cloud, p.opened = cloud, opened
    yield p
    p.stop()


# ------------------------------------------------------------------ license
def test_valid_license():
    assert pro_mod.verify_license(make_license())["name"] == "alice"


@pytest.mark.parametrize("token", [
    None, "", "garbage", "a.b.c",
    make_license(key=Ed25519PrivateKey.generate()),          # other signer
    make_license(exp=int(time.time()) - 3600),               # expired
    make_license(iss="someone-else"),
    make_license(v=2),
])
def test_rejected_licenses(token):
    assert pro_mod.verify_license(token) is None


def test_tampered_payload_rejected():
    body, sig = make_license(features=[]).split(".")
    p = json.loads(base64.urlsafe_b64decode(body + "=="))
    p["features"] = ["pro"]
    assert pro_mod.verify_license(b64(json.dumps(p).encode()) + "." + sig) is None


def test_embedded_key_matches_cloud_key_file():
    import os
    path = os.path.join(os.path.dirname(__file__), "..", "..", "tvws-cloud", "secrets", "license_ed25519.pem")
    if not os.path.exists(path):
        pytest.skip("cloud key not on this machine")
    with open(path, "rb") as f:
        k = ser.load_pem_private_key(f.read(), None)
    raw = k.public_key().public_bytes(ser.Encoding.Raw, ser.PublicFormat.Raw)
    assert b64(raw) == "Z7JOKa-TD_DBGyrA8Eq17Bm8EMqI4lvJqKadXPdK-_w"  # = pro.PUBLIC_KEYS[0] (patched in tests)


# ------------------------------------------------------------------ device sign-in
def start(pro):
    pro.cloud.routes["/v1/device/start"] = (200, {"device_code": "dc", "user_code": "ABCD-EFGH",
                                                  "verification_uri": "https://cloud.test/activate",
                                                  "verification_uri_complete": "https://cloud.test/activate?code=ABCD-EFGH",
                                                  "interval": 5, "expires_in": 600})
    pro._poller = type("T", (), {"is_alive": lambda self: True})()  # drive polling by hand
    return pro.start_login()


def test_device_login_happy_path(pro):
    st = start(pro)
    assert st["pending"]["user_code"] == "ABCD-EFGH" and pro.opened == ["https://cloud.test/activate?code=ABCD-EFGH"]
    lic = make_license()
    pro.cloud.routes["/v1/device/poll"] = [(400, {"error": "authorization_pending"}), (200, {"refresh_token": "rt", "license": lic})]
    assert pro.poll_once() is False
    assert pro.poll_once() is True
    st = pro.status()
    assert st["signed_in"] and st["active"] and st["name"] == "alice" and st["pending"] is None
    assert pro.has("pro") and not pro.has("gex")
    assert pro.secrets.get("pro_refresh_token") == "rt"


def test_device_login_denied_and_slow_down(pro):
    start(pro)
    pro.cloud.routes["/v1/device/poll"] = [(400, {"error": "slow_down"}), (400, {"error": "access_denied"})]
    assert pro.poll_once() is False and pro.pending["interval"] == 10
    assert pro.poll_once() is True
    assert pro.status()["error"] == "Sign-in was denied" and not pro.status()["signed_in"]


def test_device_login_rejects_forged_license(pro):
    start(pro)
    pro.cloud.routes["/v1/device/poll"] = (200, {"refresh_token": "rt", "license": make_license(key=Ed25519PrivateKey.generate())})
    assert pro.poll_once() is True
    assert not pro.status()["signed_in"] and "invalid license" in pro.status()["error"]


def test_network_error_keeps_polling(pro):
    import requests
    start(pro)
    pro.cloud.routes["/v1/device/poll"] = [requests.ConnectionError("down")]
    assert pro.poll_once() is False and pro.pending


# ------------------------------------------------------------------ refresh / logout
def signed_in(pro, **lic):
    pro.secrets.update(pro_refresh_token="rt", pro_license=make_license(**lic))


def test_refresh_replaces_license(pro):
    signed_in(pro)
    pro.cloud.routes["/v1/license/refresh"] = (200, {"license": make_license(plan=None, features=[], status="canceled")})
    st = pro.refresh()
    assert st["signed_in"] and not st["active"] and st["status"] == "canceled"


def test_refresh_offline_keeps_valid_license(pro):
    import requests
    signed_in(pro)
    pro.cloud.routes["/v1/license/refresh"] = requests.ConnectionError("down")
    st = pro.refresh()
    assert st["active"] and st["error"] is None


def test_revoked_device_signs_out(pro):
    signed_in(pro)
    pro.cloud.routes["/v1/license/refresh"] = (401, {"error": "invalid_grant"})
    st = pro.refresh()
    assert not st["signed_in"] and not st["active"] and "removed" in st["error"]


def test_logout_forgets_locally_even_if_cloud_down(pro):
    import requests
    signed_in(pro)
    pro.cloud.routes["/v1/logout"] = requests.ConnectionError("down")
    assert not pro.logout()["signed_in"]
    assert pro.secrets.get("pro_license") is None


def test_unavailable_without_cloud_url(pro, monkeypatch):
    monkeypatch.delenv("TVWS_CLOUD_URL")
    assert pro.status()["available"] is False
    with pytest.raises(pro_mod.CloudError):
        pro.start_login()


# ------------------------------------------------------------------ guard + API
def test_require_guard(pro):
    app = FastAPI()

    @app.get("/x", dependencies=[Depends(pro.require())])
    def x():
        return {"ok": True}
    c = TestClient(app)
    assert c.get("/x").status_code == 402
    signed_in(pro)
    assert c.get("/x").status_code == 200
    signed_in(pro, features=[])
    assert c.get("/x").status_code == 402


def test_api_status_needs_token_and_reports(client):
    assert client.get("/api/pro").status_code == 401
    client.post("/api/login", json={"token": "s3cret"})
    st = client.get("/api/pro").json()
    assert st["available"] and not st["signed_in"] and st["features"] == []


def test_api_login_cloud_down_is_503(client, monkeypatch):
    import requests
    import server.app as app_mod

    def boom(*a, **k):
        raise requests.ConnectionError("down")
    monkeypatch.setattr(app_mod.pro.http, "post", boom)
    client.post("/api/login", json={"token": "s3cret"})
    assert client.post("/api/pro/login").status_code == 503


def test_open_page_only_known_urls(pro):
    with pytest.raises(pro_mod.CloudError):
        pro.open_page("activate")  # nothing pending
    assert pro.open_page("account") == "https://cloud.test/account"
    start(pro)
    assert pro.open_page("activate") == "https://cloud.test/activate?code=ABCD-EFGH"
    assert pro.opened[-1] == "https://cloud.test/activate?code=ABCD-EFGH"


# ------------------------------------------------------------------ private module
import hashlib  # noqa: E402
import io  # noqa: E402
import zipfile  # noqa: E402

MODNAME = "tvws_pro"


def module_zip(version, files=None):
    files = files or {f"{MODNAME}/__init__.py": (
        f"__version__ = {version!r}\n"
        "def register(ctx):\n"
        "    from fastapi import Depends\n"
        "    @ctx.app.get('/hello', dependencies=[Depends(ctx.require())])\n"
        f"    def hello():\n        return {{'v': {version!r}}}\n"
        "    return {'ui': 'ui.js'}\n")}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, text in files.items():
            zf.writestr(name, text)
    return buf.getvalue()


def manifest(blob, version, key=KEY, prefix=b"tvws-module:", api=1):
    body = b64(json.dumps({"name": MODNAME, "version": version, "api": api,
                           "sha256": hashlib.sha256(blob).hexdigest(), "size": len(blob)}).encode())
    return body + "." + b64(key.sign(prefix + body.encode("ascii")))


@pytest.fixture
def mods(pro, tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "path", list(sys.path))
    yield pro_mod.ModuleManager(pro, pro_mod.Context(pro, str(tmp_path), lambda: None, lambda m: None))
    for n in [n for n in sys.modules if n.startswith(MODNAME)]:
        del sys.modules[n]


def publish(pro, version, blob=None, sig_key=KEY, prefix=b"tvws-module:", api=1):
    blob = blob if blob is not None else module_zip(version)
    pro.cloud.routes["/v1/pro/module"] = (200, {"manifest": manifest(blob, version, sig_key, prefix, api),
                                                "download": f"/v1/pro/module/tvws_pro-{version}.zip"})
    pro.cloud.routes[f"/v1/pro/module/tvws_pro-{version}.zip"] = (200, blob)


def mounted(mods):
    app = FastAPI()
    app.mount(pro_mod.Context.PREFIX, mods)
    return TestClient(app)


def test_module_install_and_hot_update(pro, mods):
    c = mounted(mods)
    assert c.get("/api/pro/x/hello").status_code == 404  # nothing installed yet
    signed_in(pro)
    publish(pro, "0.1.0")
    assert mods.sync() is True
    assert pro.cloud.headers["Authorization"].startswith("Bearer ")
    assert c.get("/api/pro/x/hello").json() == {"v": "0.1.0"}
    assert mods.state() == {"name": MODNAME, "version": "0.1.0", "error": None, "ui": "/api/pro/x/ui.js"}
    assert mods.sync() is False  # same sha -> no download
    publish(pro, "0.2.0")
    assert mods.sync() is True
    assert c.get("/api/pro/x/hello").json() == {"v": "0.2.0"}  # no restart needed
    signed_in(pro, features=[])
    assert c.get("/api/pro/x/hello").status_code == 402  # lapsed membership


def test_installed_module_loads_on_start(pro, mods, tmp_path):
    signed_in(pro)
    publish(pro, "0.1.0")
    mods.sync()
    for n in [n for n in sys.modules if n.startswith(MODNAME)]:
        del sys.modules[n]
    fresh = pro_mod.ModuleManager(pro, pro_mod.Context(pro, str(tmp_path), None, None))
    fresh.load()
    assert fresh.state()["version"] == "0.1.0"


@pytest.mark.parametrize("case", ["other_key", "license_prefix", "bad_sha", "traversal", "outside_pkg", "api_too_new"])
def test_module_rejected(pro, mods, tmp_path, case):
    signed_in(pro)
    good = module_zip("0.1.0")
    if case == "other_key":
        publish(pro, "0.1.0", sig_key=Ed25519PrivateKey.generate())
    elif case == "license_prefix":
        publish(pro, "0.1.0", prefix=b"")  # signed like a license -> must not verify as a manifest
    elif case == "bad_sha":
        publish(pro, "0.1.0", blob=good)
        pro.cloud.routes["/v1/pro/module/tvws_pro-0.1.0.zip"] = (200, good + b"x")
    elif case == "traversal":
        publish(pro, "0.1.0", blob=module_zip("0.1.0", {f"{MODNAME}/__init__.py": "", "../evil.py": "x"}))
    elif case == "outside_pkg":
        publish(pro, "0.1.0", blob=module_zip("0.1.0", {f"{MODNAME}/__init__.py": "", "sitecustomize.py": "x"}))
    elif case == "api_too_new":
        publish(pro, "0.1.0", api=99)
        assert mods.sync() is False and "newer app" in mods.state()["error"]
        return
    with pytest.raises(pro_mod.CloudError):
        mods.sync()
    assert not (tmp_path / "pro" / MODNAME).exists()
    assert not (tmp_path / "evil.py").exists() and not (tmp_path / "pro" / "sitecustomize.py").exists()


def test_module_not_fetched_without_pro(pro, mods):
    signed_in(pro, features=[])
    assert mods.sync() is False and pro.cloud.calls == []


def test_login_triggers_module_install(pro, mods):
    start(pro)
    publish(pro, "0.1.0")
    pro.cloud.routes["/v1/device/poll"] = (200, {"refresh_token": "rt", "license": make_license()})
    pro.poll_once()
    assert mods.state()["version"] == "0.1.0" and pro.status()["module"]["version"] == "0.1.0"
