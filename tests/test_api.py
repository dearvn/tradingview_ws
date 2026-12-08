import importlib

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_TOKEN", "s3cret")
    import server.config as config
    import server.core as core
    import server.security as security
    monkeypatch.setattr(core, "DATA", str(tmp_path))
    monkeypatch.setattr(core.SECRETS, "store", config.FileStore(str(tmp_path / "secrets.json")))
    monkeypatch.setattr(core.SECRETS, "_data", None)
    monkeypatch.setattr(core, "_user", {"value": None, "at": 0.0, "error": None})
    importlib.reload(security)
    import server.app as app_mod
    app_mod = importlib.reload(app_mod)
    monkeypatch.setattr(app_mod.alert_engine, "start", lambda: None)
    monkeypatch.setattr(app_mod.iv_history, "start", lambda: None)
    monkeypatch.setattr(app_mod.monitor, "start", lambda: None)
    with TestClient(app_mod.app, base_url="http://127.0.0.1:8000") as c:
        yield c


def test_token_required(client):
    assert client.get("/api/alerts").status_code == 401
    assert client.get("/api/auth").json() == {"required": True, "ok": False}
    assert client.post("/api/login", json={"token": "bad"}).status_code == 401
    assert client.post("/api/login", json={"token": "s3cret"}).status_code == 200
    assert client.get("/api/auth").json()["ok"] is True
    assert client.get("/api/alerts").status_code == 200


def test_drawings_roundtrip(client):
    client.post("/api/login", json={"token": "s3cret"})
    d = [{"id": "a", "kind": "hline", "price": 1, "color": "#fff"}]
    assert client.put("/api/drawings", params={"symbol": "cme_mini:es1!"}, json={"drawings": d}).status_code == 200
    assert client.get("/api/drawings", params={"symbol": "CME_MINI:ES1!"}).json()["drawings"] == d


def test_ws_rejects_without_token(client):
    from starlette.websockets import WebSocketDisconnect
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws") as ws:
            ws.receive_json()


def test_pine_lint_pasted_source(client):
    client.post("/api/login", json={"token": "s3cret"})
    src = '//@version=5\nindicator("x")\nl = request.security(syminfo.tickerid, "60", low, lookahead = barmerge.lookahead_on)\n'
    r = client.post("/api/pine/lint", json={"source": src})
    assert r.status_code == 200 and r.json()["findings"][0]["code"] == "future_leak" and r.json()["pit_blind"]
    assert client.post("/api/pine/lint", json={}).status_code == 400
