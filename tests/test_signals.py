"""Signal out: pure helpers, delivery/retry, alert engine wiring, settings API."""

import hashlib
import hmac
import json

import pytest

from server import signals as sg
from tests.test_api import client  # noqa: F401  (fixture)

AUTH = {"Authorization": "Bearer s3cret"}


# ------------------------------------------------------------------ pure helpers
def test_data_mode_and_block_reason():
    assert sg.data_mode("streaming") == "realtime"
    assert sg.data_mode("delayed_streaming_600") == "delayed"
    assert sg.data_mode(None) == "unknown" and sg.data_mode("endofday") == "unknown"
    assert sg.block_reason("realtime", True) is None
    assert sg.block_reason("delayed", True) == "delayed_data"
    assert sg.block_reason("unknown", True) == "unknown_data"
    assert sg.block_reason("realtime", False) == "disabled"


@pytest.mark.parametrize("sym,root", [("CME_MINI:ES1!", "ES"), ("CME_MINI:MNQ2!", "MNQ"), ("CME:MESZ2026", "MES"),
                                      ("COMEX:GCZ26", "GC"), ("OANDA:XAUUSD", "XAUUSD"), ("BINANCE:BTCUSDT", "BTCUSDT"),
                                      ("NASDAQ:AAPL", "AAPL"), ("OANDA:SPX500USD", "SPX500USD"),
                                      ("FOREXCOM:SPX500", "SPX500"), ("FOREXCOM:NSXUSD", "NSXUSD"), ("PEPPERSTONE:NDX100", "NDX100"),
                                      ("CME_MINI:ESZ26", "ES"), ("SPREADEX:SPX", "SPX"), ("TVC:US500", "US500")])
def test_root_of(sym, root):
    assert sg.root_of(sym) == root


def test_webhook_url_rules():
    assert sg.check_webhook_url("https://example.com/hook?x=1")
    assert sg.check_webhook_url("http://127.0.0.1:8123/signal")
    assert sg.check_webhook_url("http://localhost:9000/")
    for bad in ("http://example.com/x", "ftp://example.com", "https://user:pw@example.com/", "not a url",
                "http://192.168.1.5/x"):
        with pytest.raises(ValueError):
            sg.check_webhook_url(bad)


def test_build_signal_and_sign():
    a = {"id": "a1", "symbol": "CME_MINI:ES1!", "kind": "study", "action": "buy", "interval": "5",
         "name": "My", "note": "n", "expires_s": 90}
    s = sg.build_signal(a, 5321.25, {"bar_time": 1700000000, "plots": {"3": 1.0}}, "realtime", 1000.0, "desc")
    assert s["v"] == 1 and s["root"] == "ES" and s["action"] == "buy" and s["bar_time"] == 1700000000
    assert s["expires_at"] == 1090.0 and s["plots"] == {"3": 1.0} and len(s["id"]) == 32
    body = sg.encode(s)
    assert sg.sign("k", body) == "sha256=" + hmac.new(b"k", body, hashlib.sha256).hexdigest()
    assert sg.clamp_expires(1) == sg.EXPIRES_MIN and sg.clamp_expires(10**6) == sg.EXPIRES_MAX
    assert sg.clamp_expires(None) == sg.EXPIRES_DEFAULT


def test_plots_of_drops_time_and_na():
    assert sg.plots_of([1700000000, 1.5, 1e100, None, 0]) == {"1": 1.5, "4": 0.0}


# ------------------------------------------------------------------ bus
class FakeSecrets:
    def __init__(self, **kv):
        self.kv = kv

    def get(self, k):
        return self.kv.get(k)


class FakeSettings:
    def __init__(self, enabled=True, file_dir=None):
        self.data = {"enabled": enabled, "file_dir": file_dir}


class Resp:
    def __init__(self, code, text=""):
        self.status_code, self.text = code, text


def make_bus(tmp_path, codes, enabled=True, url="https://x.test/h", clock_step=0.0, file_dir=None):
    calls, events = [], []
    t = {"now": 1000.0}

    def post(u, data=None, headers=None, timeout=None):
        calls.append((u, data, headers))
        c = codes.pop(0)
        if isinstance(c, Exception):
            raise c
        return Resp(c)

    def sleep(s):
        t["now"] += s

    def clock():
        t["now"] += clock_step
        return t["now"]

    bus = sg.SignalBus(str(tmp_path / "s.db"), FakeSettings(enabled, file_dir), FakeSecrets(signal_webhook_url=url, signal_secret="sec"),
                       events.append, post=post, sleep=sleep, clock=clock)
    bus._enqueue = lambda s, results=None: bus.deliver(s, results)  # synchronous in tests
    return bus, calls, events


ALERT = {"id": "a1", "symbol": "CME_MINI:ES1!", "kind": "study", "action": "sell", "interval": "5", "expires_s": 120}


def test_emit_blocked_when_data_not_realtime(tmp_path):
    bus, calls, _ = make_bus(tmp_path, [])
    assert bus.emit(ALERT, 1, {}) == ("blocked", "unknown_data")
    bus.set_mode("CME_MINI:ES1!", "delayed_streaming_600")
    assert bus.emit(ALERT, 1, {}) == ("blocked", "delayed_data")
    assert not calls
    rows = bus.log.list()
    assert [r["status"] for r in rows] == ["blocked", "blocked"]


def test_emit_disabled_and_no_webhook(tmp_path):
    bus, calls, _ = make_bus(tmp_path, [], enabled=False)
    bus.set_mode("CME_MINI:ES1!", "streaming")
    assert bus.emit(ALERT, 1, {}) == ("blocked", "disabled")
    (tmp_path / "b").mkdir()
    bus2, _, _ = make_bus(tmp_path / "b", [], url=None)
    bus2.set_mode("CME_MINI:ES1!", "streaming")
    assert bus2.emit(ALERT, 1, {}) == ("blocked", "no_target")
    assert not calls


def test_delivery_retries_then_sent_with_signature(tmp_path):
    bus, calls, events = make_bus(tmp_path, [500, Exception("boom"), 200])
    bus.set_mode("CME_MINI:ES1!", "streaming")
    assert bus.emit(ALERT, 5000, {"bar_time": 1700000000}) == ("queued", None)
    assert len(calls) == 3
    url, body, headers = calls[0]
    assert headers["X-TVWS-Signature"] == sg.sign("sec", body)
    sig = json.loads(body)
    assert headers["X-TVWS-Signal-Id"] == sig["id"] and sig["action"] == "sell" and sig["bar_time"] == 1700000000
    row = bus.log.list()[0]
    assert row["status"] == "sent" and [d["ok"] for d in row["deliveries"]] == [False, False, True]
    assert events and events[-1]["type"] == "signal" and events[-1]["item"]["status"] == "sent"


def test_delivery_stops_at_expiry(tmp_path):
    bus, calls, _ = make_bus(tmp_path, [500, 500, 500, 500])
    bus.set_mode("CME_MINI:ES1!", "streaming")
    bus.emit({**ALERT, "expires_s": 10}, 1, {})  # 2s + 10s backoff passes the 10s expiry
    assert len(calls) == 2
    assert bus.log.list()[0]["status"] == "expired"


def test_delivery_4xx_is_final(tmp_path):
    bus, calls, _ = make_bus(tmp_path, [401])
    bus.set_mode("CME_MINI:ES1!", "streaming")
    bus.emit(ALERT, 1, {})
    assert len(calls) == 1
    r = bus.log.list()[0]
    assert r["status"] == "failed" and r["reason"] == "http 401"


def test_file_target_only(tmp_path):
    out = tmp_path / "Common" / "Files"
    out.mkdir(parents=True)
    bus, calls, _ = make_bus(tmp_path, [], url=None, file_dir=str(out))
    bus.set_mode("CME_MINI:ES1!", "streaming")
    assert bus.emit(ALERT, 1, {"bar_time": 7}) == ("queued", None)
    files = list((out / "tvws" / "inbox").iterdir())
    assert len(files) == 1 and files[0].suffix == ".json" and not calls
    sig = json.loads(files[0].read_bytes())
    assert files[0].name.endswith(sig["id"] + ".json") and sig["action"] == "sell" and sig["bar_time"] == 7
    files[0].read_bytes().decode("ascii")  # plain ASCII for MQL5
    r = bus.log.list()[0]
    assert r["status"] == "sent" and r["deliveries"][0]["target"] == "file"


def test_file_and_webhook_partial(tmp_path):
    out = tmp_path / "f"
    out.mkdir()
    bus, calls, _ = make_bus(tmp_path, [401], file_dir=str(out))
    bus.set_mode("CME_MINI:ES1!", "streaming")
    bus.emit(ALERT, 1, {})
    r = bus.log.list()[0]
    assert r["status"] == "partial" and "http 401" in r["reason"]
    assert {d["target"] for d in r["deliveries"]} == {"file", "webhook"}


def test_file_dir_rules(tmp_path):
    assert sg.check_file_dir(str(tmp_path)) == str(tmp_path)
    for bad in ("relative/dir", str(tmp_path / "missing")):
        with pytest.raises(ValueError):
            sg.check_file_dir(bad)
    assert sg.overall_status({"file": True, "webhook": False}) == "partial"
    assert sg.overall_status({"file": False}) == "failed"


# ------------------------------------------------------------------ alert engine wiring
class SpyBus:
    def __init__(self):
        self.emitted, self.modes = [], {}

    def emit(self, a, price, ctx=None, desc=""):
        self.emitted.append((a, price, ctx))
        return "queued", None

    def set_mode(self, s, m):
        self.modes[s] = m


def test_engine_emits_for_actions_only(tmp_path, monkeypatch):
    from server import alerts as al
    monkeypatch.setattr(al, "send_external", lambda text: None)
    bus = SpyBus()
    eng = al.AlertEngine(str(tmp_path / "a.json"), lambda: None, lambda m: None, signals=bus)
    monkeypatch.setattr(eng, "_sync_watchers", lambda: None)
    with pytest.raises(ValueError):
        eng.create("X:Y", "price", price=1, action="yolo")
    a = eng.create("X:Y", "price", price=1, action="buy", expires_s=5)
    b = eng.create("X:Y", "price", price=1)
    assert a["action"] == "buy" and a["expires_s"] == sg.EXPIRES_MIN and b["action"] == "none"
    eng._fire(a, 1.0, ctx={"bar_time": 5})
    eng._fire(b, 1.0)
    assert len(bus.emitted) == 1 and bus.emitted[0][2] == {"bar_time": 5}
    eng._on_quote({"symbol": "X:Y", "lp": 1.0, "changed": ["lp"], "update_mode": "streaming"})
    assert bus.modes == {"X:Y": "streaming"}
    assert eng.update(b["id"], action="close_all")["action"] == "close_all"


def test_engine_watches_quotes_for_signal_symbols(tmp_path, monkeypatch):
    from server import alerts as al
    eng = al.AlertEngine(str(tmp_path / "a.json"), lambda: None, lambda m: None, signals=SpyBus())
    spawned = []
    monkeypatch.setattr(eng, "_spawn", lambda sym, target, *a: spawned.append((sym, target)) or type("W", (), {"stop": lambda s: None})())
    monkeypatch.setattr(al.studywatch, "acquire", lambda *a: object())
    eng.alerts.append({"id": "1", "symbol": "A:B", "kind": "study", "active": True, "interval": "5",
                       "study": {"id": "USER;x"}, "action": "buy"})
    eng.alerts.append({"id": "2", "symbol": "C:D", "kind": "study", "active": True, "interval": "5",
                       "study": {"id": "USER;y"}, "action": "none"})
    eng._sync_watchers()
    assert ("A:B", "realtime_quote") in spawned and not any(s == "C:D" for s, _ in spawned)


# ------------------------------------------------------------------ API
def test_signal_settings_api(client, monkeypatch):
    r = client.put("/api/settings/signals", headers=AUTH, json={"webhook_url": "http://example.com/x"})
    assert r.status_code == 400
    r = client.put("/api/settings/signals", headers=AUTH, json={"enabled": True})
    assert r.status_code == 400 and "disclaimer" in r.json()["detail"]
    r = client.put("/api/settings/signals", headers=AUTH,
                   json={"enabled": True, "accept_disclaimer": True, "webhook_url": "https://example.com/hook/abcdefghijklmnop"})
    j = r.json()
    assert r.status_code == 200 and j["enabled"] and len(j["secret"]) > 30 and j["has_secret"]
    assert "abcdefghijklmnop" not in j["webhook"]
    g = client.get("/api/settings/signals", headers=AUTH).json()
    assert "secret" not in g and g["secret_hint"] == "…" + j["secret"][-4:]
    # disabling and enabling again does not ask for the disclaimer twice nor rotate the secret
    client.put("/api/settings/signals", headers=AUTH, json={"enabled": False})
    j2 = client.put("/api/settings/signals", headers=AUTH, json={"enabled": True}).json()
    assert j2["enabled"] and "secret" not in j2
    j3 = client.put("/api/settings/signals", headers=AUTH, json={"regenerate_secret": True}).json()
    assert j3["secret"] != j["secret"]


def test_alert_action_validation_and_signal_list(client, monkeypatch):
    import server.app as app_mod
    monkeypatch.setattr(app_mod.alert_engine, "_sync_watchers", lambda: None)
    r = client.post("/api/alerts", headers=AUTH, json={"symbol": "X:Y", "price": 1, "action": "moon"})
    assert r.status_code == 400
    r = client.post("/api/alerts", headers=AUTH, json={"symbol": "X:Y", "price": 1, "action": "buy", "expires_s": 60})
    assert r.status_code == 200 and r.json()["action"] == "buy" and r.json()["expires_s"] == 60
    aid = r.json()["id"]
    assert client.patch(f"/api/alerts/{aid}", headers=AUTH, json={"action": "x"}).status_code == 400
    assert client.patch(f"/api/alerts/{aid}", headers=AUTH, json={"action": "sell"}).json()["action"] == "sell"
    assert client.get("/api/signals", headers=AUTH).json() == []
    assert client.post("/api/signals/test", headers=AUTH).status_code == 400  # no target yet


def test_signal_file_dir_api(client, tmp_path):
    assert client.put("/api/settings/signals", headers=AUTH, json={"file_dir": "rel/x"}).status_code == 400
    j = client.put("/api/settings/signals", headers=AUTH, json={"file_dir": str(tmp_path)}).json()
    assert j["file_dir"] == str(tmp_path) and isinstance(j["suggested_file_dirs"], list)
    sig = client.post("/api/signals/test", headers=AUTH).json()
    assert sig["test"] and list((tmp_path / "tvws" / "inbox").glob(f"*_{sig['id']}.json"))
    assert client.get("/api/signals", headers=AUTH).json()[0]["status"] == "sent"
    assert client.put("/api/settings/signals", headers=AUTH, json={"file_dir": ""}).json()["file_dir"] is None


# ------------------------------------------------------------------ execution reports (EA -> app)
SID = "0123456789abcdef0123456789abcdef"


def test_parse_report_validates():
    ok = sg.parse_report(json.dumps({"id": SID, "status": "filled", "bid": 1.1, "ask": 0, "volume": True,
                                     "reason": "x" * 500}).encode())
    assert ok["id"] == SID and ok["bid"] == 1.1
    assert ok["ask"] is None            # 0 = unknown in MQL5
    assert ok["volume"] is None         # bool is not a number
    assert len(ok["reason"]) == 200
    assert sg.parse_report(b"\xef\xbb\xbf" + json.dumps({"id": SID, "status": "test"}).encode())  # BOM
    for bad in (b"not json", b"[]", json.dumps({"id": "../x", "status": "filled"}).encode(),
                json.dumps({"id": SID, "status": "hacked"}).encode(), b"{" + b" " * sg.REPORT_MAX_BYTES + b"}"):
        assert sg.parse_report(bad) is None


def test_execution_metrics_buy_and_sell():
    sig = {"action": "buy", "price": 5321.25, "created_at": 1000.0}
    rep = {"status": "filled", "bid": 5302.6, "ask": 5303.1, "fill_price": 5303.6, "point": 0.1,
           "tick_size": 0.1, "tick_value": 0.1, "volume": 1.0, "received_at": 1001.0, "fill_ms": 1001_250}
    m = sg.execution_metrics(sig, rep)
    assert m["basis"] == pytest.approx(5302.85 - 5321.25)
    assert m["spread_pts"] == 5.0
    assert m["slippage"] == pytest.approx(0.5) and m["slippage_pts"] == 5.0
    assert m["slippage_money"] == pytest.approx(0.5)      # 5 ticks * 0.1 * 1 lot
    assert m["receive_s"] == 1.0 and m["fill_s"] == 1.25
    sell = sg.execution_metrics({**sig, "action": "sell"}, {**rep, "fill_price": 5302.4})
    assert sell["slippage"] == pytest.approx(0.2)         # bid 5302.6 - fill 5302.4: worse for a seller
    better = sg.execution_metrics(sig, {**rep, "fill_price": 5302.9})
    assert better["slippage"] < 0                         # price improvement
    dry = sg.execution_metrics(sig, {**rep, "status": "dry_run"})
    assert dry["slippage"] is None and dry["basis"] is not None


def _report_file(out, rep):
    d = out / "tvws" / "outbox"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{rep['id']}.json").write_text(json.dumps(rep))
    return d


def test_ingest_reports_joins_signal_and_summarizes(tmp_path):
    out = tmp_path / "Files"
    out.mkdir()
    bus, _, events = make_bus(tmp_path, [], url=None, file_dir=str(out))
    bus.set_mode(ALERT["symbol"], "streaming")
    bus.emit({**ALERT, "action": "buy"}, 5321.25)
    sid = bus.log.list()[0]["signal"]["id"]
    d = _report_file(out, {"id": sid, "status": "filled", "symbol": "US500", "bid": 5302.6, "ask": 5303.1,
                           "fill_price": 5303.6, "point": 0.1, "tick_size": 0.1, "tick_value": 0.1, "volume": 1,
                           "received_at": 1001, "fill_ms": 1001250, "profit": -0.3})
    (d / "junk.json").write_text("{}")
    _report_file(out, {"id": "f" * 32, "status": "filled"})          # unknown signal
    assert bus.ingest_reports() == 1
    assert list(d.iterdir()) == []                                     # everything consumed
    row = bus.log.get(sid)
    assert row["execution"]["status"] == "filled"
    assert row["execution"]["metrics"]["slippage_pts"] == 5.0
    assert events[-1]["item"]["execution"]["symbol"] == "US500"
    s = sg.summarize(bus.log.list(), now=2000)
    assert s["signals"] == 1 and s["filled"] == 1 and s["avg_slippage_pts"] == 5.0
    assert s["realized_profit"] == -0.3 and s["slippage_money"] == 0.5
    assert s["basis"]["ES→US500"]["n"] == 1


def test_parse_exit_validates():
    ok = {"v": 1, "event": "exit", "ref": "ab12cd34", "deal": 77, "position": 5, "symbol": "US500", "side": "long",
          "price": 5310.5, "time_ms": 1733130900000, "volume": 0.1, "profit": 7.2, "reason": "tp"}
    e = sg.parse_exit(json.dumps(ok).encode())
    assert e["deal"] == 77 and e["reason"] == "tp" and e["side"] == "long" and e["profit"] == 7.2
    assert sg.parse_exit(json.dumps({**ok, "reason": "weird"}).encode())["reason"] == "other"
    for bad in ({**ok, "event": None}, {**ok, "ref": "XYZ"}, {**ok, "deal": 0}, {**ok, "deal": True}, {**ok, "price": 0},
                {**ok, "time_ms": None}):
        assert sg.parse_exit(json.dumps(bad).encode()) is None
    assert sg.parse_exit(b"not json") is None
    assert sg.parse_report(json.dumps(ok).encode()) is None      # not mistaken for a signal report


def test_exit_metrics():
    ex = {"fill_price": 5303.5, "sl": 5293.5, "metrics": {"basis": -18.5}}
    m = sg.exit_metrics({"side": "long", "price": 5323.5}, ex)
    assert m == {"pts": 20.0, "r": 2.0, "tv_price": 5342.0}
    m = sg.exit_metrics({"side": "short", "price": 5313.5}, ex)
    assert m["pts"] == -10.0 and m["r"] == -1.0
    assert sg.exit_metrics({"side": "long", "price": 1}, None) == {"pts": None, "r": None, "tv_price": None}


def test_ingest_exits_attach_to_the_opening_signal(tmp_path):
    out = tmp_path / "Files"
    out.mkdir()
    bus, _, events = make_bus(tmp_path, [], url=None, file_dir=str(out))
    bus.set_mode(ALERT["symbol"], "streaming")
    bus.emit({**ALERT, "action": "buy"}, 5321.25)
    sid = bus.log.list()[0]["signal"]["id"]
    d = _report_file(out, {"id": sid, "status": "filled", "symbol": "US500", "bid": 5302.6, "ask": 5303.1,
                           "fill_price": 5303.5, "sl": 5293.5, "volume": 1, "profit": -0.3})
    ex = {"v": 1, "event": "exit", "ref": sid[:8], "deal": 9001, "side": "long", "symbol": "US500",
          "price": 5323.5, "time_ms": 1733130900000, "profit": 20.0, "reason": "tp"}
    (d / "x_9001.json").write_text(json.dumps(ex))
    (d / "x_9002.json").write_text(json.dumps({**ex, "deal": 9002, "ref": "00000000"}))   # unknown signal
    assert bus.ingest_reports() == 2
    assert list(d.iterdir()) == []
    (d / "x_9001.json").write_text(json.dumps(ex))                     # re-reported after an EA restart
    assert bus.ingest_reports() == 0
    row = bus.log.get(sid)
    e, = row["exits"]
    assert e["reason"] == "tp" and e["metrics"]["pts"] == 20.0 and e["metrics"]["r"] == 2.0
    assert e["metrics"]["tv_price"] is not None
    assert events[-1]["item"]["exits"][0]["deal"] == 9001
    s = sg.summarize(bus.log.list(), now=2000)
    assert s["exits"] == 1 and s["exit_wins"] == 1 and s["avg_exit_r"] == 2.0
    assert s["realized_profit"] == 20.0                                 # exits replace the per-signal P/L


def test_summary_counts_blocked_and_missing_reports(tmp_path):
    out = tmp_path / "Files"
    out.mkdir()
    bus, _, _ = make_bus(tmp_path, [], url=None, file_dir=str(out))
    bus.emit(ALERT, 1)                                   # data mode unknown -> blocked
    bus.set_mode(ALERT["symbol"], "streaming")
    bus.emit(ALERT, 1)                                   # written to the inbox, EA never answered
    bus.test()                                           # test signals are not counted
    s = sg.summarize(bus.log.list(), now=1000 + 3600)
    assert s["signals"] == 2 and s["blocked"] == 1 and s["delivered"] == 1 and s["no_report"] == 1


def test_signals_summary_api(client):  # noqa: F811
    r = client.get("/api/signals/summary", headers=AUTH)
    assert r.status_code == 200 and "avg_slippage_pts" in r.json()


# ------------------------------------------------------------------ stop / target (risk) and basis
def test_clean_risk_rules():
    assert sg.clean_risk(None) is None and sg.clean_risk({}) is None
    assert sg.clean_risk({"sl_mode": "none", "tp_mode": "none"}) is None
    r = sg.clean_risk({"sl_mode": "plot", "sl": 4, "sl_title": "Trail", "tp_mode": "r", "tp": 2})
    assert r == {"sl_mode": "plot", "sl": 4, "sl_title": "Trail", "tp_mode": "r", "tp": 2.0}
    for bad in ({"sl_mode": "atr", "sl": 1}, {"sl_mode": "points", "sl": -1}, {"sl_mode": "points", "sl": "x"},
                {"sl_mode": "pct", "sl": 150}, {"sl_mode": "plot", "sl": 1.5}, {"tp_mode": "r", "tp": 2},
                {"sl_mode": "points", "sl": 5, "tp_mode": "r", "tp": 500}):
        with pytest.raises(ValueError):
            sg.clean_risk(bad)


def test_compute_levels_buy_sell_and_errors():
    pts = {"sl_mode": "points", "sl": 10, "tp_mode": "r", "tp": 2}
    assert sg.compute_levels("buy", 5000, pts) == (4990, 5020)
    assert sg.compute_levels("sell", 5000, pts) == (5010, 4980)
    assert sg.compute_levels("buy", 200, {"sl_mode": "pct", "sl": 1, "tp_mode": "pct", "tp": 2}) == (198, 204)
    plot = {"sl_mode": "plot", "sl": 3, "tp_mode": "points", "tp": 15}
    assert sg.compute_levels("buy", 5000, plot, {"3": 4987.5}) == (4987.5, 5015)
    assert sg.compute_levels("close_all", 5000, pts) == (None, None)
    assert sg.compute_levels("buy", 5000, None) == (None, None)
    with pytest.raises(ValueError, match="no value"):
        sg.compute_levels("buy", 5000, plot, {})
    with pytest.raises(ValueError, match="not below"):
        sg.compute_levels("buy", 5000, plot, {"3": 5003})   # a buy's trailing stop above price
    with pytest.raises(ValueError, match="not above"):
        sg.compute_levels("sell", 5000, plot, {"3": 4990})


@pytest.mark.parametrize("iv,secs", [("5", 300), ("60", 3600), ("1H", 3600), ("4H", 14400), ("D", 86400),
                                     ("1D", 86400), ("W", 604800), ("30S", 30), ("M", None), ("", None),
                                     (None, None), ("x", None)])
def test_interval_seconds(iv, secs):
    assert sg.interval_seconds(iv) == secs


def test_price_time_is_bar_close():
    assert sg.price_time({"bar_time": 1000}, "5", 1400.5) == 1300
    assert sg.price_time({"bar_time": 1000}, "5", 1200.0) == 1200.0   # never in the future
    assert sg.price_time({}, "5", 1234.5) == 1234.5


def test_emit_carries_levels_or_blocks(tmp_path):
    out = tmp_path / "Files"
    out.mkdir()
    bus, _, _ = make_bus(tmp_path, [], url=None, file_dir=str(out))
    bus.set_mode("CME_MINI:ES1!", "streaming")
    a = {**ALERT, "action": "buy", "risk": {"sl_mode": "plot", "sl": 2, "tp_mode": "r", "tp": 1.5}}
    assert bus.emit(a, 5000, {"bar_time": 600, "plots": {"2": 4990}}) == ("queued", None)
    sig = bus.log.list()[0]["signal"]
    assert (sig["sl"], sig["tp"], sig["price_time"]) == (4990, 5015, 900)
    st, reason = bus.emit(a, 5000, {"bar_time": 600, "plots": {}})
    assert st == "blocked" and reason.startswith("bad_levels")
    raw = next((out / "tvws" / "inbox").glob("*.json")).read_text()
    assert '"sl":4990' in raw and '"tp":5015' in raw and '"price_time":900' in raw


def test_metrics_use_tick_basis_and_risk():
    sig = {"action": "buy", "price": 5321.25, "created_at": 1000.0}
    rep = {"status": "filled", "bid": 5302.6, "ask": 5303.1, "fill_price": 5303.6, "point": 0.1, "tick_size": 0.1,
           "tick_value": 0.1, "volume": 1.0, "sl": 5293.6, "basis": -18.0, "basis_src": "tick"}
    m = sg.execution_metrics(sig, rep)
    assert m["basis"] == -18.0
    assert m["risk_pts"] == 100.0 and m["risk_money"] == pytest.approx(10.0)
    assert sg.execution_metrics(sig, {**rep, "basis_src": "now"})["basis"] == pytest.approx(5302.85 - 5321.25)


def test_alert_risk_api(client, monkeypatch):  # noqa: F811
    import server.app as app_mod
    monkeypatch.setattr(app_mod.alert_engine, "_sync_watchers", lambda: None)
    r = client.post("/api/alerts", headers=AUTH, json={"symbol": "X:Y", "price": 1, "action": "buy",
                                                       "risk": {"sl_mode": "points", "sl": 5, "tp_mode": "r", "tp": 2}})
    assert r.status_code == 200 and r.json()["risk"]["sl"] == 5
    aid = r.json()["id"]
    bad = client.patch(f"/api/alerts/{aid}", headers=AUTH, json={"risk": {"sl_mode": "plot", "sl": 1}})
    assert bad.status_code == 400   # plot needs an indicator alert
    assert client.patch(f"/api/alerts/{aid}", headers=AUTH, json={"risk": {}}).json()["risk"] is None


def test_cost_by_root():
    def it(root, status, spread, slip=None, test=False):
        return {"signal": {"root": root, "symbol": f"X:{root}", "test": test},
                "execution": {"status": status, "metrics": {"spread": spread, "slippage": slip}}}
    items = [it("ES", "filled", 0.5, 0.25), it("ES", "filled", 0.7, -0.1), it("ES", "dry_run", 0.6),
             it("ES", "dry_run", 0.4), it("ES", "dry_run", 0.8), it("ES", "skipped", 9), it("ES", "filled", 9, 9, test=True),
             it("NQ", "dry_run", 1.0)]
    c = sg.cost_by_root(items)
    assert list(c) == ["ES"]                        # NQ: 1 report < 5
    assert c["ES"]["n"] == 5 and c["ES"]["fills"] == 2
    assert c["ES"]["spread"] == 0.6 and c["ES"]["slippage"] == 0.125 and c["ES"]["cost"] == 0.85
