"""Strategy lab (server/lab.py): indicators, no look-ahead, verdict rules, synthetic markets."""

import math

import pytest
import random

from server import lab

IV = 3600


def mk(closes, spread=0.5):
    out, prev = [], closes[0]
    for i, c in enumerate(closes):
        o = prev
        out.append({"datetime": i * IV, "open": o, "high": max(o, c) + spread, "low": min(o, c) - spread, "close": c})
        prev = c
    return out


def test_indicators():
    assert lab.ema([1, 2, 3, 4], 2)[1:] == [1.5, 2.5, 3.5]
    assert lab.ema([1, 2, 3], 3)[:2] == [None, None]
    r = lab.rsi([1, 2, 3, 4, 3], 2)
    assert r[:2] == [None, None] and r[2] == 100.0 and 0 < r[4] < 100
    er = lab.efficiency_ratio([1, 2, 3, 4, 5, 4], 2)
    assert er[2] == 1.0 and er[5] == 0.0
    a = lab.atr(mk([10, 11, 12, 13]), 2)
    assert a[0] is None and a[1] is not None
    assert lab.tick_of(mk([100, 100.25, 100.5, 101])) == 0.25


def test_signals_use_only_closed_bars():
    rnd = random.Random(1)
    c = [100.0]
    for _ in range(400):
        c.append(c[-1] + rnd.gauss(0, 1))
    bars = mk(c)
    for fam, (fn, _, grid) in lab.FAMILIES.items():
        full = fn(bars, IV, grid[0])
        cut = fn(bars[:300], IV, grid[0])
        early = [s for s in full if s["price_time"] <= 300 * IV]
        assert [(s["action"], s["price"]) for s in early] == [(s["action"], s["price"]) for s in cut], fam
        for s in full:
            i = s["price_time"] // IV - 1
            assert s["price"] == bars[i]["close"]


def test_bootstrap_and_verdict():
    assert lab.bootstrap_ci([1.0]) == (None, None)
    lo, hi = lab.bootstrap_ci([1, -1, 2, -1, 1] * 10)
    assert lo < 0.4 < hi and lab.bootstrap_ci([1, -1, 2, -1, 1] * 10) == (lo, hi)   # deterministic
    s = lambda n, avg, lo: {"n": n, "avg_r": avg, "ci": [lo, 1]}
    assert lab.verdict(s(50, 0.2, 0), s(10, 1, 0.5)) == "insufficient"
    assert lab.verdict(s(50, 0.2, 0), s(30, -0.1, -0.5)) == "reject"
    assert lab.verdict(s(50, 0.2, 0), s(30, 0.1, -0.05)) == "unproven"
    assert lab.verdict(s(50, 0.2, 0), s(30, 0.3, 0.05)) == "candidate"
    assert lab.verdict(s(50, -0.1, 0), s(30, 0.3, 0.05)) == "unproven"


def test_trending_market_favours_trend_following():
    rnd = random.Random(3)
    c, drift = [1000.0], 1
    for i in range(5000):                      # noisy trends that turn every 60 bars
        if i % 60 == 0:
            drift = -drift
        c.append(c[-1] + 0.4 * drift + rnd.gauss(0, 2))
    res = lab.evaluate(mk(c), "60", cost=0.5)
    fam = {f["family"]: f for f in res["families"]}
    assert res["configs"] == sum(len(g) for _, _, g in lab.FAMILIES.values())
    assert fam["ema_trend"]["oos"]["avg_r"] > 0.2 and fam["donchian"]["oos"]["avg_r"] > 0.2
    assert fam["donchian"]["verdict"] == "candidate"
    assert fam["rsi2_revert"]["verdict"] == "reject"          # buying pullbacks loses when trends persist


def test_random_walk_finds_no_edge():
    rnd = random.Random(11)
    c = [1000.0]
    for _ in range(3000):
        c.append(c[-1] + rnd.gauss(0, 2))
    res = lab.evaluate(mk(c), "60", cost=1.0)
    assert all(f["verdict"] != "candidate" for f in res["families"]), [(f["family"], f["oos"]) for f in res["families"]]


def test_forward_counts_only_new_trades():
    rnd = random.Random(3)
    c, drift = [1000.0], 1
    for i in range(1500):
        if i % 300 == 0:
            drift = -drift
        c.append(c[-1] + 0.8 * drift + rnd.gauss(0, 1.5))
    bars = mk(c)
    p = {"fast": 9, "slow": 21, "k": 3, "tp_r": None}
    all_s, _ = lab.forward(bars, "60", "ema_trend", p, 0, 0.5)
    late, open_n = lab.forward(bars, "60", "ema_trend", p, 1000 * IV, 0.5)
    assert 0 < late["n"] < all_s["n"] and open_n in (0, 1)
    assert not math.isnan(late["avg_r"])


# ------------------------------------------------------------------ live strategy alerts
def _walk(seed=5, n=900):
    rnd, c = random.Random(seed), [1000.0]
    for _ in range(n):
        c.append(c[-1] + rnd.gauss(0, 3))
    return mk(c)


def test_live_actions_match_the_backtest_bar_by_bar():
    bars, start = _walk(), 250 * IV
    for fam, p in (("rsi2_revert", {"lo": 10, "k": 2}), ("ema_trend", {"fast": 9, "slow": 21, "k": 1.5, "tp_r": 2}),
                   ("donchian", {"n": 20, "k": 2, "tp_r": None})):
        live = set()
        for n in range(250, len(bars) + 1):
            live |= {(s["action"], s["price_time"]) for s in lab.live_actions(bars[:n], "60", fam, p)}
        tr, _ = lab.sigstats.simulate(lab.FAMILIES[fam][0](bars, IV, p), bars, IV)
        bt = set()
        for t in tr:
            if t["t0"] > start:
                bt.add(("buy" if t["side"] == "long" else "sell", t["t0"]))
            if t["reason"] == "close" and t["t1"] > start:
                bt.add(("close_long" if t["side"] == "long" else "close_short", t["t1"]))
        assert {x for x in live if x[1] > start} == bt, fam


def test_clean_params():
    assert lab.clean_params("rsi2_revert", {"lo": 10, "k": 2, "junk": 1}) == {"k": 2, "lo": 10}
    assert lab.clean_params("rsi2_revert", {"lo": 10, "k": 2.5})["k"] == 2.5
    assert lab.clean_params("ema_trend", {"fast": 9, "slow": 21, "k": 1.5})["tp_r"] is None
    for fam, p in (("nope", {}), ("rsi2_revert", {"lo": 60, "k": 2}), ("ema_trend", {"fast": 30, "slow": 20, "k": 1}),
                   ("donchian", {"n": -1, "k": 2}), ("donchian", {"n": True, "k": 2}), ("donchian", {"n": 20.5, "k": 2})):
        with pytest.raises(ValueError):
            lab.clean_params(fam, p)


def test_strategy_alert_fires_on_changes_with_levels(tmp_path, monkeypatch):
    from server import alerts as al
    monkeypatch.setattr(al, "send_external", lambda text: None)
    emitted = []

    class Bus:
        def emit(self, a, price, ctx=None, desc=""):
            emitted.append((a["action"], price, ctx))
            return "queued", None

        def set_mode(self, *a):
            pass

    eng = al.AlertEngine(str(tmp_path / "a.json"), lambda: None, lambda m: None, signals=Bus())
    monkeypatch.setattr(eng, "_sync_watchers", lambda: None)
    a = eng.create("X:Y", "strategy", interval="60", family="rsi2_revert", params={"lo": 10, "k": 2}, action="auto")
    assert a["action"] == "auto" and a["name"].startswith("RSI(2) pullback")
    assert eng.update(a["id"], action="buy")["action"] == "auto"
    bars = _walk()
    expect = []
    for n in range(250, len(bars) + 1):
        forming = bars[:n] + [{**bars[n - 1], "datetime": bars[n - 1]["datetime"] + IV}]
        eng._on_bars("X:Y", "60", forming)
        if n > 250:            # the 1st call only learns the last closed bar (and primes the alert with it)
            expect += [s["action"] for s in lab.live_actions(bars[:n], "60", "rsi2_revert", a["params"])]
    assert [e[0] for e in emitted] == expect
    entries = [e for e in emitted if e[0] in ("buy", "sell")]
    assert entries and all(e[2]["levels"][0] is not None for e in entries)
    closes = [e for e in emitted if e[0].startswith("close")]
    assert closes and all(e[2]["levels"] == (None, None) for e in closes)
    st = eng.list()[0]
    assert st["active"] and st["trigger_count"] == len(emitted) and st["position"] in ("long", "short", "flat")
    with pytest.raises(ValueError):
        eng.create("X:Y", "strategy", interval="zz", family="rsi2_revert", params={"lo": 10, "k": 2})


def test_strategy_alert_never_fires_a_bar_twice(tmp_path, monkeypatch):
    """The live series' length goes back and forth (rolling window), and the app restarts: one bar, one signal."""
    from server import alerts as al
    monkeypatch.setattr(al, "send_external", lambda text: None)
    fired = []
    monkeypatch.setattr(lab, "live_actions", lambda bars, *a: [{"action": "buy", "price": bars[-1]["close"],
                                                                 "sl": 1.0, "tp": None}])
    path = str(tmp_path / "a.json")

    def engine():
        e = al.AlertEngine(path, lambda: None, lambda m: None)
        monkeypatch.setattr(e, "_sync_watchers", lambda: None)
        monkeypatch.setattr(e, "_fire", lambda a, price, desc="", ctx=None, what=None: fired.append(ctx["bar_time"]))
        return e

    eng = engine()
    eng.create("X:Y", "strategy", interval="60", family="rsi2_revert", params={"lo": 10, "k": 2}, action="auto")
    bars = _walk(n=400)
    eng._on_bars("X:Y", "60", bars[:300])              # learns the last closed bar, primes the new alert with it
    assert eng.list()[0]["last_bar"] == bars[298]["datetime"]
    eng._on_bars("X:Y", "60", bars[:301])              # the next close fires (no session lost)
    eng._on_bars("X:Y", "60", bars[:302])              # and the one after
    eng._on_bars("X:Y", "60", bars[1:302])             # same bars, window shifted (length unchanged)
    eng._on_bars("X:Y", "60", bars[2:302])             # shorter: still the same last closed bar
    eng._on_bars("X:Y", "60", bars[:302])
    assert fired == [bars[299]["datetime"], bars[300]["datetime"]]
    eng2 = engine()                                    # restart: the stored last_bar survives
    eng2._on_bars("X:Y", "60", bars[:302])
    eng2._on_bars("X:Y", "60", bars[:302])
    eng2._on_bars("X:Y", "60", bars[:303])
    assert fired == [bars[299]["datetime"], bars[300]["datetime"], bars[301]["datetime"]]
    eng3 = engine()                                    # app was off while bars 302-303 closed: they are skipped
    eng3._on_bars("X:Y", "60", bars[:305])
    eng3._on_bars("X:Y", "60", bars[:306])
    assert fired[-1] == bars[304]["datetime"] and bars[302]["datetime"] not in fired


def test_emit_uses_levels_from_ctx(tmp_path):
    from tests.test_signals import make_bus, ALERT
    bus, _, _ = make_bus(tmp_path, [], url=None, file_dir=str(tmp_path))
    bus.set_mode(ALERT["symbol"], "streaming")
    bus.emit({**ALERT, "action": "buy", "risk": None}, 100, ctx={"bar_time": 0, "levels": (95.5, 109)})
    sig = bus.log.list()[0]["signal"]
    assert sig["sl"] == 95.5 and sig["tp"] == 109


def test_walk_forward_structure_and_best():
    rnd, c, d = random.Random(3), [1000.0], 1
    for i in range(3000):
        if i % 60 == 0:
            d = -d
        c.append(c[-1] + 0.4 * d + rnd.gauss(0, 2))
    res = lab.evaluate(mk(c), "60", cost=0.5, folds=4)
    assert res["cost_src"] == "given" and res["folds"] == 4
    for f in res["families"]:
        starts = [x["start"] for x in f["folds"]]
        assert len(starts) == 4 and starts == sorted(starts) and starts[0] == res["split"]
        assert f["oos"]["n"] == sum(x["n"] for x in f["folds"]) and 1 <= f["stability"] <= 4
    assert lab.evaluate(mk(c), "60")["cost_src"] == "2 ticks"
    # _best only looks inside the window and prefers sets with enough trades
    mkt = lambda t0, r: {"t0": t0, "r": r, "reason": "tp" if r > 0 else "sl", "pts": r, "t1": t0, "mfe_r": 0,
                         "mae_r": 0, "ambiguous": False, "bars": 1}
    a, b = {"x": 1}, {"x": 2}
    rows = [(a, [mkt(i, 1.0) for i in range(5)] + [mkt(100 + i, -1.0) for i in range(30)]),
            (b, [mkt(i, -0.5) for i in range(25)] + [mkt(100 + i, 2.0) for i in range(30)])]
    assert lab._best(rows, 0, 50)[0] is b          # a is better but has only 5 trades in the window
    assert lab._best(rows, 100, 200)[0] is b
    assert lab._best(rows, 0, 10)[0] is a          # nobody has 20 trades: best average wins
