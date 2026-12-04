import pytest

from server import alerts as al


def test_price_cross_above_below():
    a = {"kind": "price", "op": "cross", "price": 100}
    assert not al.price_hit(a, None, 101, 0)
    assert al.price_hit(a, 99, 100, 0)
    assert al.price_hit(a, 101, 99, 0)
    assert not al.price_hit(a, 101, 102, 0)
    assert al.price_hit({"kind": "price", "op": "above", "price": 100}, None, 100, 0)
    assert al.price_hit({"kind": "price", "op": "below", "price": 100}, None, 99, 0)


def test_range_exit():
    a = {"kind": "range", "op": "exit", "price": 110, "price2": 90}
    assert not al.price_hit(a, 100, 105, 0)
    assert al.price_hit(a, 100, 111, 0)
    assert al.price_hit(a, 100, 89, 0)


def test_trend_level_segment_and_ray():
    line = {"t1": 0, "p1": 100, "t2": 100, "p2": 200, "extend": False}
    assert al.trend_level(line, 50) == 150
    assert al.trend_level(line, 150) is None
    assert al.trend_level({**line, "extend": True}, 150) == 250
    assert al.trend_level({**line, "extend": True}, -10) is None


def test_trend_cross_uses_level_at_each_tick_time():
    a = {"kind": "trend", "line": {"t1": 0, "p1": 100, "t2": 100, "p2": 200, "extend": True}}
    # line at t=10 -> 110, t=20 -> 120. Price 105 (below) -> 125 (above) crosses it.
    assert al.price_hit(a, 105, 125, 20, prev_t=10)
    # price rises but stays above the line: no cross
    assert not al.price_hit(a, 125, 130, 20, prev_t=10)


def test_ema_cross_direction():
    down = [10.0] * 60 + [9.0] * 5
    assert al.ema_cross_dir(down[:61], 5, 20) == "down"
    up = [10.0] * 60 + [11.0]
    assert al.ema_cross_dir(up, 5, 20) == "up"
    assert al.ema_cross_dir([10.0] * 70, 5, 20) is None
    assert al.ema_cross_dir([10.0] * 5, 5, 20) is None


@pytest.fixture
def engine(tmp_path, monkeypatch):
    events = []
    e = al.AlertEngine(str(tmp_path / "alerts.json"), lambda: None, events.append)
    monkeypatch.setattr(e, "_spawn", lambda *a, **k: type("W", (), {"stop": lambda self: None, "status": "connected"})())
    monkeypatch.setattr(al, "send_external", lambda text: None)
    e.events = events
    return e


def test_engine_fires_once_and_deactivates(engine):
    a = engine.create("BINANCE:BTCUSDT", "price", op="cross", price=100)
    engine._on_quote({"symbol": "BINANCE:BTCUSDT", "lp": 99, "changed": ["lp"]})
    engine._on_quote({"symbol": "BINANCE:BTCUSDT", "lp": 101, "changed": ["lp"]})
    engine._on_quote({"symbol": "BINANCE:BTCUSDT", "lp": 99, "changed": ["lp"]})
    fired = [e for e in engine.events if e["type"] == "alert_fired"]
    assert len(fired) == 1 and "crosses 100" in fired[0]["text"]
    assert engine.list()[0]["active"] is False
    assert engine.list()[0]["id"] == a["id"]


def test_engine_ema_cross_on_bar_close(engine):
    engine.create("CME_MINI:ES1!", "ema_cross", interval="5", fast=5, slow=20, direction="up")
    mk = lambda closes: [{"close": c, "datetime": i * 300} for i, c in enumerate(closes)]  # noqa: E731
    base = [10.0] * 60
    engine._on_bars("CME_MINI:ES1!", "5", mk(base + [10.0]))          # baseline (forming bar last)
    engine._on_bars("CME_MINI:ES1!", "5", mk(base + [11.0, 11.0]))    # bar 11 closed -> cross up
    assert any(e["type"] == "alert_fired" for e in engine.events)


def test_engine_validation(engine):
    with pytest.raises(ValueError):
        engine.create("X:Y", "nope")
    with pytest.raises(ValueError):
        engine.create("X:Y", "price", op="sideways", price=1)
