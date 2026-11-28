"""Settings API, secret storage and local-server hardening."""

import os
import stat

import pytest

from tests.test_api import client  # noqa: F401  (fixture)

AUTH = {"Authorization": "Bearer s3cret"}
SID = "abcdefghij0123456789abcdefghij01"
USER = {"auth_token": "jwt", "username": "alice", "is_pro": True, "pro_plan": "pro_premium"}


@pytest.fixture
def fake_tv(monkeypatch):
    import server.core as core
    calls = []

    def fake(sid, sign=None, timeout=15):
        calls.append((sid, sign))
        if sid != SID:
            from tradingview_ws.auth import TradingViewAuthError
            raise TradingViewAuthError("auth_token not found - sessionid is invalid/expired")
        return dict(USER)
    monkeypatch.setattr(core, "get_user_from_session", fake)
    return calls


# ------------------------------------------------------------------ hardening
def test_dns_rebinding_host_rejected(client):
    r = client.get("/api/health", headers={**AUTH, "Host": "evil.example:8000"})
    assert r.status_code == 421


def test_foreign_origin_rejected_even_with_token(client):
    r = client.post("/api/alerts", headers={**AUTH, "Origin": "https://evil.example"}, json={"symbol": "X", "price": 1})
    assert r.status_code == 403
    # another localhost port is still our host name -> allowed by Origin check, token still needed
    assert client.get("/api/alerts", headers={"Origin": "http://localhost:5173"}).status_code == 401
    assert client.get("/api/alerts", headers={**AUTH, "Origin": "http://127.0.0.1:8000"}).status_code == 200
    assert client.get("/api/alerts", headers={**AUTH, "Origin": "tauri://localhost"}).status_code == 200


def test_ws_foreign_origin_rejected(client):
    from starlette.websockets import WebSocketDisconnect
    client.post("/api/login", json={"token": "s3cret"})
    with pytest.raises(WebSocketDisconnect) as e:
        with client.websocket_connect("/ws", headers={"Origin": "https://evil.example"}) as ws:
            ws.receive_json()
    assert e.value.code == 4403


def test_query_token_not_accepted(client):
    assert client.get("/api/alerts?token=s3cret").status_code == 401


def test_static_and_login_public_but_host_checked(client):
    assert client.get("/api/auth").json() == {"required": True, "ok": False}
    assert client.get("/api/auth", headers={"Host": "evil.example"}).status_code == 421


def test_login_cookie_is_strict_httponly_session(client):
    r = client.post("/api/login", json={"token": "s3cret"})
    c = r.headers["set-cookie"].lower()
    assert "httponly" in c and "samesite=strict" in c and "max-age" not in c


# ------------------------------------------------------------------ settings
def test_settings_session_validate_store_and_mask(client, fake_tv):
    s = client.get("/api/settings", headers=AUTH).json()
    assert s["tradingview"]["configured"] is False and s["storage"] == "file"

    r = client.put("/api/settings/session", headers=AUTH, json={"sessionid": "x" * 32})
    assert r.status_code == 400 and "invalid" in r.json()["detail"]
    assert client.get("/api/settings", headers=AUTH).json()["tradingview"]["configured"] is False

    assert client.put("/api/settings/session", headers=AUTH, json={"sessionid": "not a sid!"}).status_code == 400

    r = client.put("/api/settings/session", headers=AUTH, json={"sessionid": f" {SID} ", "sessionid_sign": "v3:sig"})
    assert r.status_code == 200, r.text
    tv = r.json()["tradingview"]
    assert tv["logged_in"] and tv["username"] == "alice" and tv["pro_plan"] == "pro_premium" and tv["has_sign"]
    assert SID not in r.text and "v3:sig" not in r.text and "jwt" not in r.text
    assert fake_tv[-1] == (SID, "v3:sig")
    assert client.get("/api/session", headers=AUTH).json()["username"] == "alice"

    s = client.delete("/api/settings/session", headers=AUTH).json()
    assert s["tradingview"]["configured"] is False
    assert client.get("/api/session", headers=AUTH).json()["logged_in"] is False


def test_session_change_reauths_listeners(client, fake_tv):
    import server.core as core
    seen = []
    core.session_listeners.append(lambda sid, sign, user: seen.append((sid, user and user["username"])))
    try:
        client.put("/api/settings/session", headers=AUTH, json={"sessionid": SID})
        client.delete("/api/settings/session", headers=AUTH)
    finally:
        core.session_listeners.pop()
    assert seen == [(SID, "alice"), (None, None)]


def test_settings_notify(client):
    bad = client.put("/api/settings/notify", headers=AUTH, json={"discord_webhook_url": "http://127.0.0.1/x"})
    assert bad.status_code == 400
    bad = client.put("/api/settings/notify", headers=AUTH, json={"telegram_bot_token": "nope"})
    assert bad.status_code == 400

    tok = "123456789:" + "A" * 35
    hook = "https://discord.com/api/webhooks/123/abcDEF_secret"
    r = client.put("/api/settings/notify", headers=AUTH,
                   json={"telegram_bot_token": tok, "telegram_chat_id": "-100123", "discord_webhook_url": hook})
    assert r.status_code == 200, r.text
    n = r.json()["notify"]
    assert n["telegram"]["configured"] and n["discord"]["configured"] and n["telegram"]["chat_id"] == "-100123"
    assert n["telegram"]["bot_token"].startswith("1234…") and n["discord"]["webhook"].endswith("…cret")
    assert tok not in r.text and hook not in r.text
    assert client.get("/api/notify", headers=AUTH).json() == {"telegram": True, "discord": True}

    # None keeps, "" clears
    r = client.put("/api/settings/notify", headers=AUTH, json={"discord_webhook_url": ""})
    assert not r.json()["notify"]["discord"]["configured"] and r.json()["notify"]["telegram"]["configured"]


# ------------------------------------------------------------------ storage
def test_file_store_is_private(tmp_path):
    from server.config import FileStore, Secrets
    s = Secrets(FileStore(str(tmp_path / "s.json")))
    s.update(tv_sessionid="abc")
    if os.name == "posix":
        assert stat.S_IMODE(os.stat(tmp_path / "s.json").st_mode) == 0o600
    assert Secrets(FileStore(str(tmp_path / "s.json"))).get("tv_sessionid") == "abc"
    with pytest.raises(KeyError):
        s.update(evil="x")


def test_import_env_once(tmp_path, monkeypatch):
    from server.config import FileStore, Secrets
    s = Secrets(FileStore(str(tmp_path / "s.json")))
    s.update(tv_sessionid="from_ui")
    monkeypatch.setenv("TV_SESSIONID", "from_env")
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "https://discord.com/api/webhooks/1/x")
    s.import_env()
    assert s.get("tv_sessionid") == "from_ui"  # store wins
    assert s.get("discord_webhook_url").endswith("/1/x")


def test_migrate_legacy_data(tmp_path):
    from server.config import migrate_legacy_data
    old, new = tmp_path / "old", tmp_path / "new"
    (old / "iv").mkdir(parents=True)
    new.mkdir()
    (old / "alerts.json").write_text("[1]")
    (old / "iv" / "a.json").write_text("{}")
    (new / "drawings.json").write_text("{}")
    (old / "drawings.json").write_text('{"old": 1}')
    migrate_legacy_data(str(old), str(new))
    assert (new / "alerts.json").read_text() == "[1]" and (new / "iv" / "a.json").exists()
    assert (new / "drawings.json").read_text() == "{}"  # never overwrites


def test_upstream_network_error_is_502(client, monkeypatch):
    import requests
    import server.app as app_mod

    def boom(*a, **k):
        raise requests.ConnectionError("Connection reset by peer")
    monkeypatch.setattr(app_mod.requests, "get", boom)
    r = client.get("/api/search?q=es", headers=AUTH)
    assert r.status_code == 502 and "TradingView" in r.json()["detail"]
