"""Signal statistics: replaying logged signals on bars (server/sigstats.py)."""

import pytest

from tests.test_api import client  # noqa: F401  (fixture)

from server import sigstats as ss

IV = 300


def bar(t, o, h, l, c):
    return {"datetime": t, "open": o, "high": h, "low": l, "close": c}


def sig(i, action, price, t, sl=None, tp=None, sym="CME_MINI:ES1!", alert="a1"):
    return {"id": f"s{i}", "symbol": sym, "action": action, "price": price, "price_time": t, "created_at": t + 1,
            "interval": "5", "sl": sl, "tp": tp, "source": {"alert_id": alert, "name": "EMA"}}


BARS = [bar(0, 100, 101, 99, 100), bar(300, 100, 102, 99.5, 101), bar(600, 101, 104, 100.5, 103),
        bar(900, 103, 103.5, 97, 98), bar(1200, 98, 99, 96, 97)]


def test_long_hits_target_with_mfe_mae():
    tr, sk = ss.simulate([sig(1, "buy", 100, 300, sl=98, tp=104)], BARS, IV)
    t, = tr
    assert (t["reason"], t["exit"], t["t1"], t["r"], t["bars"]) == ("tp", 104, 900, 2.0, 2)
    assert t["mae"] == 0.5 and t["mfe"] == 4 and t["mae_r"] == 0.25 and sk == 0


def test_short_stop_and_bar_touching_both_counts_as_stop():
    tr, _ = ss.simulate([sig(1, "sell", 103, 900, sl=104, tp=96)], BARS, IV)
    assert tr[0]["reason"] == "tp" and tr[0]["r"] == 7.0   # 900 bar: high 103.5 < sl, low 97; 1200 low 96 = tp
    tr, _ = ss.simulate([sig(1, "buy", 101, 900, sl=97.5, tp=103.4)], BARS, IV)
    t = tr[0]
    assert t["reason"] == "sl" and t["ambiguous"] and t["r"] == -1.0


def test_gap_through_stop_exits_at_open():
    bars = [bar(0, 100, 100, 100, 100), bar(300, 95, 96, 94, 95)]
    t = ss.simulate([sig(1, "buy", 100, 300, sl=98)], bars, IV)[0][0]
    assert t["exit"] == 95 and t["r"] == -2.5


def test_reverse_skip_and_close_like_the_ea():
    sigs = [sig(1, "buy", 100, 300), sig(2, "buy", 101, 600), sig(3, "sell", 103, 900), sig(4, "close_all", 97, 1500)]
    tr, sk = ss.simulate(sigs, BARS, IV)
    assert sk == 1
    a, b = tr
    assert (a["side"], a["reason"], a["pts"], a["r"]) == ("long", "reverse", 3, None)
    assert a["mfe"] == 4 and a["bars"] == 2
    assert (b["side"], b["reason"], b["pts"]) == ("short", "close", 6)


def test_open_trade_and_no_data():
    tr, _ = ss.simulate([sig(1, "buy", 100, 300, sl=95)], BARS, IV)
    assert tr[0]["reason"] == "open" and tr[0]["exit"] == 97 and tr[0]["r"] == -0.6
    tr, _ = ss.simulate([sig(1, "buy", 100, -600)], BARS, IV)
    assert tr[0]["reason"] == "no_data"
    assert ss.simulate([{**sig(1, "buy", 100, 300), "test": True}], BARS, IV) == ([], 0)


def test_aggregate():
    mk = lambda r, t1, reason="tp": {"reason": reason, "pts": r, "r": r, "t1": t1, "mfe_r": 1, "mae_r": 0.5,
                                     "ambiguous": False, "bars": 3}
    st = ss.aggregate([mk(2, 1), mk(-1, 2, "sl"), mk(-1, 3, "sl"), mk(2, 4), mk(0.5, None, "open")])
    assert (st["trades"], st["closed"], st["open"], st["wins"], st["losses"]) == (5, 4, 1, 2, 2)
    assert st["win_rate"] == 0.5 and st["avg_r"] == 0.5 and st["sum_r"] == 2
    assert st["profit_factor"] == 2 and st["max_dd_r"] == 2 and st["tp"] == 2 and st["sl"] == 2
    assert ss.aggregate([])["win_rate"] is None


@pytest.mark.parametrize("ivs,span,want", [(["5"], 86400, "5"), (["1"], 86400, "1"), (["5"], 40 * 86400, "15"),
                                           ([None], 3600, "5"), (["1D"], 86400 * 30, "1D"), (["1"], 400 * 86400, "240"), (["1"], 2000 * 86400, "1D")])
def test_pick_interval(ivs, span, want):
    sigs = [{"interval": iv, "price_time": 1000} for iv in ivs]
    assert ss.pick_interval(sigs, 1000 + span)[0] == want


def test_build_stats_groups_and_errors():
    sigs = [sig(1, "buy", 100, 300, sl=98, tp=104), sig(2, "sell", 50, 300, sym="X:BAD"),
            {**sig(3, "buy", 1, 300), "test": True}, {**sig(4, "none", 1, 300)}]

    def bars_for(sym, iv, n):
        if sym == "X:BAD":
            raise RuntimeError("symbol_error")
        assert iv == "5" and n >= 50
        return BARS

    out = ss.build_stats(sigs, bars_for, 2000)
    assert out["errors"] == {"X:BAD": "symbol_error"}
    assert out["overall"]["closed"] == 1 and out["overall"]["sum_r"] == 2
    assert out["by_alert"][0]["alert_id"] == "a1" and out["by_alert"][0]["sum_pts"] == 4
    assert out["by_symbol"]["CME_MINI:ES1!"]["interval"] == "5"


def test_stats_api(client, monkeypatch):  # noqa: F811
    import server.app as app_mod
    monkeypatch.setattr(app_mod, "session_cookies", lambda: ("sid", "sign"))
    now = app_mod.time.time()
    t0 = (int(now) // IV - 3) * IV
    s = sig(1, "buy", 100, t0, sl=98, tp=104)
    s["created_at"] = t0 + 1
    app_mod.signal_bus.log.add(s, "blocked", "disabled")
    bars = [bar(t0, 100, 101, 99, 100), bar(t0 + IV, 100, 105, 100, 104)]
    monkeypatch.setattr(app_mod.sigstats, "fetch_bars", lambda sym, iv, n: bars)
    r = client.get("/api/signals/stats?days=7", headers={"Authorization": "Bearer s3cret"})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["overall"]["closed"] == 1 and d["overall"]["sum_r"] == 2 and d["trades"][0]["reason"] == "tp"
    monkeypatch.setattr(app_mod, "session_cookies", lambda: (None, None))
    assert client.get("/api/signals/stats", headers={"Authorization": "Bearer s3cret"}).status_code == 400
