"""Pine backtest (server/pinebt.py): rules, fills, cost, verdicts, live reconciliation."""

import random

import pytest

from server import pinebt

IV = 3600
NA = 1e100


def mk(closes, spread=0.5, gap=0.0):
    out, prev = [], closes[0]
    for i, c in enumerate(closes):
        o = prev + gap
        out.append({"datetime": i * IV, "open": o, "high": max(o, c) + spread, "low": min(o, c) - spread, "close": c})
        prev = c
    return out


def rows_for(bars, sig_at, col_values=None):
    """Study rows: col 1 = buy shape (1 at bars in sig_at, else na), col 2 = a line (close - 5)."""
    rows = {}
    for i, b in enumerate(bars):
        rows[int(b["datetime"])] = [b["datetime"], 1.0 if i in sig_at else NA, b["close"] - 5]
    return rows


LONG = {"long": {"col": 1, "op": "signal"}}


def test_clean_rule():
    r = pinebt.clean_rule({"long": {"col": 1}, "exit_long": {"col": 2, "op": "cross_down", "ref": "close"}})
    assert r["long"]["op"] == "signal" and r["short"] is None and r["exit_long"]["ref"] == "close"
    with pytest.raises(ValueError):
        pinebt.clean_rule({"exit_long": {"col": 1}})
    with pytest.raises(ValueError):
        pinebt.clean_rule({"long": {"col": 0}})
    with pytest.raises(ValueError):
        pinebt.clean_rule({"long": {"col": 1, "op": "cross", "ref": "value", "value": "x"}})


def test_fill_models_and_no_signal_on_last_bar():
    bars = pinebt.closed_bars(mk([100 + i for i in range(30)]))
    rows = rows_for(bars, {5, len(bars) - 1})
    rule = pinebt.clean_rule(LONG)
    c, ev, _ = pinebt.build_signals(bars, rows, IV, rule, fill="close")
    n, _, _ = pinebt.build_signals(bars, rows, IV, rule, fill="next_open")
    assert [s["price"] for s in c] == [bars[5]["close"], bars[-1]["close"]]
    assert [s["price"] for s in n] == [bars[6]["open"]]            # the last bar has no next open
    assert n[0]["price_time"] == bars[6]["datetime"] and len(ev) == 2


def test_stop_from_plot_and_blocked():
    bars = pinebt.closed_bars(mk([100 + i for i in range(30)]))
    rows = rows_for(bars, {5})
    rule = pinebt.clean_rule(LONG)
    sigs, _, bl = pinebt.build_signals(bars, rows, IV, rule, risk={"sl_mode": "plot", "sl": 2, "tp_mode": "r", "tp": 2},
                                       fill="close")
    s = sigs[0]
    assert s["sl"] == bars[5]["close"] - 5 and s["tp"] == s["price"] + 10 and bl == 0
    # a stop above a buy is on the wrong side -> blocked, never traded without it
    rows[int(bars[5]["datetime"])][2] = bars[5]["close"] + 5
    sigs, _, bl = pinebt.build_signals(bars, rows, IV, rule, risk={"sl_mode": "plot", "sl": 2, "tp_mode": "none"},
                                       fill="close")
    assert sigs == [] and bl == 1


def test_cost_and_r_without_stop_uses_atr():
    bars = pinebt.closed_bars(mk([100 + i for i in range(60)]))
    rows = rows_for(bars, {20})
    rule = pinebt.clean_rule({**LONG, "exit_long": {"col": 1, "op": "signal"}})
    rows[int(bars[30]["datetime"])][1] = NA
    sigs, _, _ = pinebt.build_signals(bars, rows, IV, pinebt.clean_rule({"long": {"col": 1}}), fill="close")
    tr = pinebt.trades_net(sigs, bars, IV, cost=1.0)
    assert len(tr) == 1 and tr[0]["reason"] == "open"
    t = tr[0]
    assert t["pts"] == pytest.approx(t["pts_gross"] - 1.0)
    assert t["r"] == pytest.approx(t["pts"] / sigs[0]["atr"], abs=1e-3)
    assert rule["exit_long"]


def test_reconcile_finds_repaints():
    events = [(100, "buy"), (200, "buy"), (300, "sell"), (50, "buy")]
    live = [(100, "buy"), (250, "buy")]
    r = pinebt.reconcile(events, live, 100, 400)
    assert r["matched"] == 1 and r["live_only"] == [(250, "buy")] and r["history_only"] == [(200, "buy")]
    assert r["n_history_only"] == 1      # sell is not compared: no live alert sends sells; 50 is before live began


def _random_market(n=1500, seed=3):
    rnd = random.Random(seed)
    c = [1000.0]
    for _ in range(n):
        c.append(c[-1] + rnd.gauss(0, 2))
    return mk(c, spread=1.0)


def test_run_report_on_noise_is_not_promising():
    bars = _random_market()
    rnd = random.Random(5)
    rows = rows_for(bars, {i for i in range(len(bars)) if rnd.random() < 0.05})
    rows = {t: [r[0], r[1], r[2], NA if rnd.random() < 0.9 else 1.0] for t, r in rows.items()}
    rule = pinebt.clean_rule({"long": {"col": 1}, "exit_long": {"col": 3}})
    out = pinebt.run(bars, rows, "60", rule, risk={"sl_mode": "points", "sl": 6, "tp_mode": "r", "tp": 2}, cost=0.5)
    assert out["verdict"] in ("no_edge", "unproven")
    assert set(out["fills"]) == {"close", "next_open"} and len(out["halves"]) == 2
    assert {w["code"] for w in out["warnings"]} >= {"repaint_unchecked"}
    assert out["equity"] and out["trades"]


def test_run_repaint_verdicts():
    bars = _random_market(600)
    rows = rows_for(bars, set(range(10, 590, 7)))
    rule = pinebt.clean_rule(LONG)
    risk = {"sl_mode": "points", "sl": 5, "tp_mode": "r", "tp": 1}
    out = pinebt.run(bars, rows, "60", rule, risk, cost=0, repaint="repaints")
    assert out["verdict"] == "repaints"
    live = [(int(bars[17]["datetime"]), "buy"), (int(bars[18]["datetime"]), "buy")]   # 18 is not in history now
    out = pinebt.run(bars, rows, "60", rule, risk, cost=0, repaint="clean", live=live)
    rc = out["reconcile"]
    assert rc["matched"] == 1 and rc["n_live_only"] == 1 and out["verdict"] == "repaints"
    assert any(w["code"] == "live_mismatch" for w in out["warnings"])


def test_fill_gap_warning():
    # every bar gaps up 3 points at the open: filling at the close looks much better than at the next open
    c = [100 + 0.0 * i for i in range(400)]
    bars = mk(c, spread=0.5, gap=0.0)
    for i in range(1, len(bars)):
        bars[i]["open"] = bars[i - 1]["close"] + 3
        bars[i]["high"] = max(bars[i]["high"], bars[i]["open"] + 0.5)
    rows = rows_for(bars, set(range(5, 395, 4)))
    rule = pinebt.clean_rule({"long": {"col": 1}, "exit_long": {"col": 1}})
    out = pinebt.run(bars, rows, "60", rule, {"sl_mode": "points", "sl": 10, "tp_mode": "points", "tp": 2}, cost=0)
    assert out["fills"]["close"]["avg_r"] > out["fills"]["next_open"]["avg_r"]
    assert any(w["code"] == "fill" for w in out["warnings"])


def test_run_needs_indicator_history():
    bars = _random_market(300)
    with pytest.raises(ValueError):
        pinebt.run(bars, {}, "60", pinebt.clean_rule(LONG))


# ------------------------------------------------------------------ point in time (server/pit.py)
def _pit_from(bars, rows, times):
    """Point-in-time records as an honest script would give them (same values as history)."""
    from server import pit
    return {t: pit.record(rows, [b for b in bars if b["datetime"] <= t], t) for t in times}


def test_pit_record():
    from server import pit
    bars = mk([100 + i for i in range(10)])
    rows = rows_for(bars, {5})
    t = int(bars[5]["datetime"])
    rec = pit.record(rows, bars[:6], t)
    assert rec["row"][1] == 1.0 and rec["close"] == bars[5]["close"] and rec["prev_close"] == bars[4]["close"]
    assert pit.record(rows, bars[:5], t) is None          # the series does not end at t


def test_verify_honest_script_and_window_backtest():
    bars = pinebt.closed_bars(_random_market(600))
    rows = rows_for(bars, set(range(10, 590, 9)))
    rule = pinebt.clean_rule(LONG)
    win, older = pinebt.pit_times(bars, rows, rule, 100, 20)
    assert len(win) == 100 and len(older) == 20 and max(older) < min(win)
    pit_recs = _pit_from(bars, rows, win + older)
    out = pinebt.run(bars + [bars[-1]], rows, "60", rule, {"sl_mode": "points", "sl": 5, "tp_mode": "r", "tp": 1},
                     cost=0, pit=pit_recs, window=win)
    v = out["verified"]
    assert v["only_history"] == v["only_pit"] == 0 and v["confirmed"] > 0 and v["checked"] == 120
    assert v["window"]["at_close"] == v["window"]["history"]
    assert out["verdict"] != "repaints" and "repaint_unchecked" not in {w["code"] for w in out["warnings"]}


def test_verify_catches_made_up_and_erased_signals():
    bars = pinebt.closed_bars(_random_market(600))
    rows = rows_for(bars, set(range(10, 590, 9)))
    rule = pinebt.clean_rule(LONG)
    win, older = pinebt.pit_times(bars, rows, rule, 100, 20)
    pit_recs = _pit_from(bars, rows, win + older)
    # at the close of an older signal bar the signal was NOT there (history made it up later) ...
    t1 = older[3]
    pit_recs[t1] = {**pit_recs[t1], "row": [pit_recs[t1]["row"][0], NA, pit_recs[t1]["row"][2]]}
    # ... and a window bar showed a signal at its close that history has since erased
    t2 = next(t for t in win if rows[t][1] == NA)
    pit_recs[t2] = {**pit_recs[t2], "row": [pit_recs[t2]["row"][0], 1.0, pit_recs[t2]["row"][2]]}
    out = pinebt.run(bars + [bars[-1]], rows, "60", rule, None, cost=0, pit=pit_recs, window=win)
    v = out["verified"]
    assert v["only_history"] == 1 and v["only_pit"] == 1 and out["verdict"] == "repaints"
    assert {(e["t"], e["history"]) for e in v["examples"]} == {(t1, True), (t2, False)}
    assert any(w["code"] == "pit_repaint" for w in out["warnings"])


def test_point_in_time_uses_cache(tmp_path, monkeypatch):
    from server import pit
    bars = mk([100 + i for i in range(40)])
    rows = rows_for(bars, {20})
    calls = []

    def fake_fetch(symbol, interval, study, candles, timeout, settle, to, meta):
        calls.append(to)
        return rows, [b for b in bars if b["datetime"] < to], {}

    monkeypatch.setattr(pit, "session_cookies", lambda: ("s", None))
    monkeypatch.setattr(pit.pine, "script_meta", lambda *a: {"defaults": {"inputs": {"text": "IL"}}})
    store = pit.PitStore(str(tmp_path / "pit.db"))
    times = [int(b["datetime"]) for b in bars[30:35]]
    got, info = pit.point_in_time(store, "X", "60", {"id": "USER;x"}, times, fetch=fake_fetch, workers=2)
    assert info["fetched"] == 5 and sorted(got) == times and got[times[0]]["close"] == bars[30]["close"]
    assert sorted(calls) == [t + 1 for t in times]
    got2, info2 = pit.point_in_time(store, "X", "60", {"id": "USER;x"}, times, fetch=fake_fetch)
    assert info2["fetched"] == 0 and info2["cached"] == 5 and len(calls) == 5 and got2 == got
    # other inputs = other code = no cache hit
    _, info3 = pit.point_in_time(store, "X", "60", {"id": "USER;x", "inputs": {"in_0": 3}}, times[:1], fetch=fake_fetch)
    assert info3["fetched"] == 1


# ------------------------------------------------------------------ scan
def test_scan_ranks_signals_and_corrects_for_many_tests():
    rnd = random.Random(11)
    c = [1000.0]
    for _ in range(2000):
        c.append(c[-1] + rnd.gauss(0, 2))
    bars = mk(c, spread=1.0)
    # col 1: "Buy" that knows the future (closes rise over the next bars) -> clear edge
    # col 3: random "Sell"; col 4: "Buy" that never fires
    rows = {}
    for i, b in enumerate(bars):
        fut = c[min(len(c) - 1, i + 6)] - c[min(len(c) - 1, i + 1)]
        rows[int(b["datetime"])] = [b["datetime"], 1.0 if fut > 6 and i % 3 == 0 else NA, b["close"],
                                    1.0 if rnd.random() < 0.05 else NA, NA]
    plots = [{"col": 1, "kind": "shape", "title": "Buy"}, {"col": 2, "kind": "line", "title": "x"},
             {"col": 3, "kind": "shape", "title": "Sell"}, {"col": 4, "kind": "shape", "title": "Long Entry"}]
    out = pinebt.scan(bars, rows, "60", plots, cost=0.25)
    by = {s["col"]: s for s in out["signals"]}
    assert set(by) == {1, 3, 4} and out["tested"] == 2 and out["alpha"] == 0.025
    assert by[1]["verdict"] == "promising" and by[1]["side"] == "buy"
    assert by[3]["verdict"] in ("no_edge", "unproven", "insufficient")
    assert by[4]["verdict"] == "silent" and out["signals"][0]["col"] == 1
    lo, hi = by[1]["stats"]["ci_adj"]
    assert lo < by[1]["stats"]["ci"][0] and hi > by[1]["stats"]["ci"][1]   # wider than the plain 95% interval


def test_scan_trades_do_not_overlap_and_exit_by_time():
    bars = pinebt.closed_bars(mk([100.0] * 200, spread=0.1))
    rows = {int(b["datetime"]): [b["datetime"], 1.0] for b in bars}      # fires on every bar
    tr, _ = pinebt.signal_trades(bars, rows, IV, 1, "buy", 0.0, hold=10)
    assert len(tr) > 10
    for a, b in zip(tr, tr[1:]):
        assert b["t0"] >= a["t1"]
    assert all(t["reason"] in ("close", "open") for t in tr)          # flat market: neither stop nor target


def test_repaint_for_rule_values_only_matter_when_the_rule_uses_them():
    check = {"verdict": "values", "changed_cols": [5, 6]}
    rule = {"buy": {"col": 2, "op": "signal"}, "sell": None}
    assert pinebt.repaint_for_rule(check, rule, None) == "values"
    assert pinebt.repaint_for_rule(check, {"buy": {"col": 5, "op": "cross_up"}}, None) == "repaints"
    assert pinebt.repaint_for_rule(check, rule, {"sl_mode": "plot", "sl": 6}) == "repaints"
    assert pinebt.repaint_for_rule({"verdict": "repaints"}, rule, None) == "repaints"
    assert pinebt.repaint_for_rule(None, rule, None) is None


def _trend_market(n=1500, drift=0.6, seed=3):
    rnd = random.Random(seed)
    c = [1000.0]
    for _ in range(n):
        c.append(c[-1] + drift + rnd.gauss(0, 2))
    return mk(c, spread=1.0), c


def test_placebo_rejects_a_random_signal_in_an_uptrend():
    """Any long wins in a steady uptrend: positive R, interval above 0, both halves agree - but random entries
    with the same exits do as well, so the signal itself has no edge."""
    bars, _ = _trend_market()
    rnd = random.Random(8)
    rows = rows_for(bars, {i for i in range(len(bars)) if rnd.random() < 0.08})
    risk = {"sl_mode": "points", "sl": 6, "tp_mode": "r", "tp": 2}
    out = pinebt.run(bars, rows, "60", pinebt.clean_rule(LONG), risk, cost=0.25, repaint="clean")
    s, plc = out["fills"]["next_open"], out["placebo"]
    assert s["avg_r"] > 0 and s["ci"][0] > 0
    assert plc["avg_r"] > 0 and plc["p"] > pinebt.PLACEBO_P
    assert out["verdict"] == "unproven"
    assert any(w["code"] == "placebo" for w in out["warnings"])


def test_placebo_passes_a_signal_that_knows_the_future():
    bars, c = _trend_market(drift=0.0, seed=4)
    sig = {i for i in range(len(c) - 8) if c[i + 6] - c[i + 1] > 6 and i % 3 == 0}
    risk = {"sl_mode": "points", "sl": 6, "tp_mode": "r", "tp": 1}
    out = pinebt.run(bars, rows_for(bars, sig), "60", pinebt.clean_rule(LONG), risk, cost=0.25, repaint="clean")
    plc = out["placebo"]
    assert plc["p"] < 0.001 and plc["real"] > plc["p95"]
    assert out["verdict"] == "promising" and not any(w["code"] == "placebo" for w in out["warnings"])


def test_placebo_is_deterministic_and_needs_trades():
    bars, _ = _trend_market(400)
    rows = rows_for(bars, set(range(10, 390, 9)))
    risk = {"sl_mode": "points", "sl": 6, "tp_mode": "r", "tp": 2}
    a = pinebt.run(bars, rows, "60", pinebt.clean_rule(LONG), risk, cost=0.25)["placebo"]
    b = pinebt.run(bars, rows, "60", pinebt.clean_rule(LONG), risk, cost=0.25)["placebo"]
    assert a == b and a["runs"] == pinebt.PLACEBO_RUNS
    assert pinebt.placebo([], bars, IV, 0.0) is None


def test_many_tries_turn_a_promising_result_into_unproven():
    bars, c = _trend_market(3000, drift=0.0, seed=4)
    rnd = random.Random(9)
    sig = {i for i in range(len(c) - 8) if (c[i + 6] - c[i + 1] > 6 and rnd.random() < 0.2) or rnd.random() < 0.03}
    risk = {"sl_mode": "points", "sl": 6, "tp_mode": "r", "tp": 1}
    args = (bars, rows_for(bars, sig), "60", pinebt.clean_rule(LONG), risk)
    one = pinebt.run(*args, cost=0.25, repaint="clean")
    many = pinebt.run(*args, cost=0.25, repaint="clean", trials=40)
    assert one["verdict"] == "promising" and one["trials"] == {"k": 1, "alpha": 0.05, "ci": None}
    assert many["verdict"] == "unproven" and many["trials"]["k"] == 40
    lo, hi = many["trials"]["ci"]
    assert lo < one["fills"]["next_open"]["ci"][0] and hi > one["fills"]["next_open"]["ci"][1]
    w = [x for x in many["warnings"] if x["code"] == "trials"]
    assert len(w) == 1 and w[0]["k"] == 40


def test_scan_counts_earlier_tries():
    rnd = random.Random(11)
    c = [1000.0]
    for _ in range(2000):
        c.append(c[-1] + rnd.gauss(0, 2))
    bars = mk(c, spread=1.0)
    rows = {int(b["datetime"]): [b["datetime"], 1.0 if rnd.random() < 0.05 else NA] for b in bars}
    plots = [{"col": 1, "kind": "shape", "title": "Buy"}]
    seen = []
    out = pinebt.scan(bars, rows, "60", plots, cost=0.25, trials=lambda traded: seen.append(traded) or 25)
    assert seen == [[(1, "buy")]] and out["trials"] == 25 and out["alpha"] == 0.002


def test_exit_neighbours_grid():
    nb = pinebt.exit_neighbours({"sl_mode": "points", "sl": 10, "tp_mode": "r", "tp": 2})
    assert len(nb) == 8 and {x["risk"]["sl"] for x in nb} == {8, 10, 12} and {x["risk"]["tp"] for x in nb} == {1.6, 2, 2.4}
    only_tp = pinebt.exit_neighbours({"sl_mode": "plot", "sl": 3, "tp_mode": "points", "tp": 5})
    assert len(only_tp) == 2 and all(x["risk"]["sl"] == 3 for x in only_tp)
    assert pinebt.exit_neighbours(None) == []


def test_input_neighbours():
    meta = [{"id": "in_0", "name": "Length", "type": "integer", "value": 14, "min": 1},
            {"id": "in_1", "name": "Mult", "type": "float", "value": 2.0, "step": 0.1},
            {"id": "in_2", "name": "Show", "type": "bool", "value": True},
            {"id": "in_3", "name": "Mode", "type": "integer", "value": 1, "options": [1, 2]},
            {"id": "in_4", "name": "Fast", "type": "integer", "value": 2, "min": 2},
            {"id": "in_5", "name": "Zero", "type": "float", "value": 0.0}]
    nb = pinebt.input_neighbours(meta, {"in_0": 20})
    got = [(x["id"], x["inputs"][x["id"]]) for x in nb]
    assert got == [("in_0", 16), ("in_0", 24), ("in_1", 1.6), ("in_1", 2.4), ("in_4", 3)]
    assert all(x["inputs"]["in_0"] == 20 for x in nb if x["id"] != "in_0")      # the user's value is kept
    assert len(pinebt.input_neighbours(meta, {}, limit=1)) == 2


def test_robustness_summary():
    E = lambda r, n=40: {"kind": "exit", "avg_r": r, "n": n}          # noqa: E731
    I = lambda r, n=40: {"kind": "input", "avg_r": r, "n": n}         # noqa: E731
    r = pinebt.robustness(0.3, [E(0.3), E(0.25), E(-0.1), E(None, 0)])
    assert r["tested"] == 3 and r["share_positive"] == 0.667 and r["median_avg_r"] == 0.25 and not r["fragile"]
    assert pinebt.robustness(0.3, [E(0.05), E(0.1)])["fragile"]                     # lone peak
    assert pinebt.robustness(0.3, [E(-0.1), E(0.4)])["fragile"]                     # half lose
    r = pinebt.robustness(0.3, [E(0.3)] * 8 + [I(-0.1), I(-0.2)])                   # good exits do not hide bad inputs
    assert r["fragile"] and r["worst"] == "input" and r["share_positive"] == 0.0


def test_lone_peak_is_not_promising():
    bars, c = _trend_market(3000, drift=0.0, seed=5)
    sig = {i for i in range(len(c) - 8) if c[i + 6] - c[i + 1] > 6 and i % 3 == 0}
    risk = {"sl_mode": "points", "sl": 6, "tp_mode": "r", "tp": 1}
    rnd = random.Random(1)
    noise = [{"label": f"Length {k}", "id": "in_0", "bars": bars,
              "rows": rows_for(bars, {i for i in range(len(bars)) if rnd.random() < 0.05})} for k in range(4)]
    args = (bars, rows_for(bars, sig), "60", pinebt.clean_rule(LONG), risk)
    plain = pinebt.run(*args, cost=0.25, repaint="clean")
    assert plain["verdict"] == "promising" and plain["robustness"]["tested"] == 8 and not plain["robustness"]["fragile"]
    out = pinebt.run(*args, cost=0.25, repaint="clean", input_runs=noise + [{"label": "x", "id": "in_1", "error": "timeout"}])
    rob = out["robustness"]
    assert rob["tested"] == 12 and rob["fragile"] and out["verdict"] == "unproven"
    assert any(w["code"] == "fragile" for w in out["warnings"])
    assert [x for x in rob["neighbours"] if x.get("error")][0]["avg_r"] is None


def test_source_lint_overrides_a_clean_replay():
    """Point in time cannot see higher-timeframe lookahead or timenow: the source can."""
    from server import pinelint
    bars = pinebt.closed_bars(_random_market(600))
    rows = rows_for(bars, set(range(10, 590, 9)))
    rule = pinebt.clean_rule(LONG)
    win, older = pinebt.pit_times(bars, rows, rule, 100, 20)
    pit_recs = _pit_from(bars, rows, win + older)        # history == point in time on every bar
    head = "//@version=5\nindicator(\"x\")\n"
    leak = pinelint.lint(head + 'l = request.security(syminfo.tickerid, "60", low, lookahead = barmerge.lookahead_on)\n')
    out = pinebt.run(bars + [bars[-1]], rows, "60", rule, None, cost=0, pit=pit_recs, window=win, lint=leak)
    codes = {w["code"] for w in out["warnings"]}
    assert out["verdict"] == "repaints" and "source_leak" in codes and out["lint"] is leak
    # lookahead_off on a higher timeframe: not a leak, but the clean point-in-time result proves nothing
    off = pinelint.lint(head + "o = request.security(syminfo.tickerid, '10', open)\n")
    out = pinebt.run(bars + [bars[-1]], rows, "60", rule, None, cost=0, pit=pit_recs, window=win, lint=off)
    codes = {w["code"] for w in out["warnings"]}
    assert out["verdict"] != "repaints" and {"pit_blind", "repaint_unchecked"} <= codes
    # a clean source keeps the point-in-time result as the repaint check
    clean = pinelint.lint(head + "plot(close)\n")
    out = pinebt.run(bars + [bars[-1]], rows, "60", rule, None, cost=0, pit=pit_recs, window=win, lint=clean)
    assert not {"pit_blind", "repaint_unchecked", "source_leak"} & {w["code"] for w in out["warnings"]}
