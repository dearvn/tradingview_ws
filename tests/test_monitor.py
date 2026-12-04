"""Daily research monitor (server/monitor.py) with fake bars, canary and notifier."""

import random
import time

import pytest

from server import lab
from server.core import JsonStore
from server.monitor import Monitor, forward_status
from tests.test_lab import mk
from tests.test_api import client  # noqa: F401  (fixture)

AUTH = {"Authorization": "Bearer s3cret"}


def trend_bars(n, seed=3):
    rnd, c, d = random.Random(seed), [1000.0], 1
    for i in range(n):
        if i % 60 == 0:
            d = -d
        c.append(c[-1] + 0.4 * d + rnd.gauss(0, 2))
    return mk(c)


def make(tmp_path, bars, canary_ok=True, items=()):
    sent, clock = [], {"t": 1e9}
    store = JsonStore(str(tmp_path / "lab.json"), {})
    m = Monitor(store, lambda s, iv, n: bars["v"], lambda: [{"check": "auth", "ok": canary_ok}],
                lambda: list(items), sent.append, clock=lambda: clock["t"], localtime=time.gmtime)
    m.configure(watch=[{"symbol": "x:syn", "interval": "60"}])
    return m, sent, clock


def test_forward_status():
    assert forward_status({"n": 5, "avg_r": 1, "ci": [0.5, 2]}) == "testing"
    assert forward_status({"n": 25, "avg_r": -0.1, "ci": [-1, 0.5]}) == "failed"
    assert forward_status({"n": 25, "avg_r": 0.3, "ci": [-0.1, 0.7]}) == "testing"
    assert forward_status({"n": 25, "avg_r": 0.3, "ci": [0.05, 0.7]}) == "passed"


def test_run_promotes_candidate_then_forward_tests_new_bars_only(tmp_path):
    full = trend_bars(5000)
    bars = {"v": full[:4000]}
    m, sent, clock = make(tmp_path, bars)
    digest = m.run()
    st = m.state()
    assert st["watch"] == [{"symbol": "X:SYN", "interval": "60"}]
    fw = st["forward"]["X:SYN|60|donchian"]
    assert fw["status"] == "testing" and fw["since"] > full[3998]["datetime"]
    assert "NEW candidate X:SYN 60" in digest and sent == [digest] and "health OK" in digest
    # new bars arrive: only trades after `since`, with the frozen parameters
    bars["v"] = full
    clock["t"] += 86400
    m.run()
    fw = m.state()["forward"]["X:SYN|60|donchian"]
    assert fw["stats"]["n"] > 0 and fw["params"] == st["forward"]["X:SYN|60|donchian"]["params"]
    assert len(m.state()["log"]) == 2


def test_run_uses_measured_cost(tmp_path):
    rep = lambda: {"signal": {"root": "SYN", "symbol": "X:SYN", "test": False, "created_at": 0, "id": "a" * 32,
                              "action": "buy"}, "status": "sent", "reason": None, "deliveries": [],
                   "execution": {"status": "dry_run", "metrics": {"spread": 0.3, "slippage": None}}}
    m, _, _ = make(tmp_path, {"v": trend_bars(1500)}, items=[rep() for _ in range(5)])
    m.run()
    r = m.state()["results"]["X:SYN|60"]
    assert r["cost"] == 0.3 and r["cost_src"] == "measured on MT5 (5 reports)"


def test_health_problems_and_errors(tmp_path):
    now = 1e9
    items = [{"signal": {"id": "a" * 32, "created_at": now - 600, "test": False, "action": "buy", "symbol": "X:SYN",
                         "root": "SYN"}, "status": "blocked", "reason": "delayed_data", "deliveries": [], "execution": None}]
    bars = {"v": []}
    m, sent, _ = make(tmp_path, bars, canary_ok=False, items=items)
    digest = m.run()
    assert "error X:SYN|60" in digest
    assert "protocol check failed: auth" in digest and "blocked: quotes not realtime" in digest
    assert m.state()["health"]["signals_24h"]["blocked"] == 1


def test_due_once_a_day_after_the_hour(tmp_path):
    m, _, clock = make(tmp_path, {"v": []})
    m.configure(hour=7)
    day = 86400 * 11000
    clock["t"] = day + 6 * 3600
    assert not m.due()
    clock["t"] = day + 8 * 3600
    assert m.due()
    m.store.data["last_run"] = day + 7 * 3600
    assert not m.due()
    clock["t"] = day + 86400 + 7 * 3600
    assert m.due()
    m.configure(enabled=False)
    assert not m.due()
    with pytest.raises(ValueError):
        m.configure(hour=24)
    with pytest.raises(ValueError):
        m.configure(watch=[{"symbol": "ES", "interval": "zz"}])


def test_lab_api(client, monkeypatch):  # noqa: F811
    import server.app as app_mod
    assert client.get("/api/lab", headers=AUTH).json()["running"] is False
    r = client.put("/api/lab", headers=AUTH, json={"hour": 9, "watch": [{"symbol": "cme_mini:es1!", "interval": "1D"}]})
    assert r.status_code == 200 and r.json()["hour"] == 9 and r.json()["watch"][0]["symbol"] == "CME_MINI:ES1!"
    assert client.put("/api/lab", headers=AUTH, json={"hour": 30}).status_code == 400
    assert client.post("/api/lab/run", headers=AUTH).status_code == 400          # no TradingView session
    monkeypatch.setattr(app_mod, "session_cookies", lambda: ("sid", "sign"))
    monkeypatch.setattr(app_mod.monitor, "run_async", lambda: True)
    assert client.post("/api/lab/run", headers=AUTH).json() == {"started": True}
