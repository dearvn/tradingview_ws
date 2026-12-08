"""Static repaint / realism check of Pine sources (server/pinelint.py)."""

from server import pinelint


def codes(src):
    return [f["code"] for f in pinelint.lint(src)["findings"]]


V5 = "//@version=5\nindicator(\"x\")\n"
V6S = "//@version=6\nstrategy(\"x\", initial_capital = 25000)\n"


def test_htf_lookahead_on_without_offset_is_a_future_leak():
    r = pinelint.lint(V5 + 'l = request.security(syminfo.tickerid, "60", low, lookahead = barmerge.lookahead_on)\n')
    assert [f["code"] for f in r["findings"]] == ["future_leak"]
    assert r["findings"][0]["severity"] == "error" and r["findings"][0]["line"] == 3
    assert r["pit_blind"] and pinelint.leaks(r)


def test_offset_or_open_with_lookahead_on_is_safe():
    src = V5 + ('a = request.security(syminfo.tickerid, "60", low[1], lookahead = barmerge.lookahead_on)\n'
                'b = request.security(symbol = syminfo.tickerid, timeframe = "10", expression = open, lookahead = barmerge.lookahead_on)\n'
                'c = request.security(syminfo.tickerid, "D", ta.ema(close, 50)[1], lookahead = barmerge.lookahead_on)\n'
                '[d, e] = request.security(syminfo.tickerid, "D", [high[1], low[1]], lookahead = barmerge.lookahead_on)\n')
    assert codes(src) == []


def test_tuple_with_one_unshifted_value_leaks():
    assert codes(V5 + '[d, e] = request.security(syminfo.tickerid, "D", [high[1], low], lookahead = barmerge.lookahead_on)\n') == ["future_leak"]


def test_lookahead_off_on_htf_is_a_history_live_mismatch():
    src = V5 + ("o = request.security(syminfo.tickerid, '10', open, lookahead = barmerge.lookahead_off)\n"
                "y = request.security(syminfo.tickerid, 'D', low[1])\n")
    r = pinelint.lint(src)
    assert codes(src) == ["htf_mismatch", "htf_mismatch"] and r["pit_blind"] and not pinelint.leaks(r)


def test_same_timeframe_security_is_ignored():
    assert codes(V5 + "x = request.security(syminfo.tickerid, timeframe.period, close, lookahead = barmerge.lookahead_on)\n") == []


def test_multiline_security_call():
    src = V5 + 'x = request.security(syminfo.tickerid, "60",\n     close,\n     lookahead = barmerge.lookahead_on)\n'
    r = pinelint.lint(src)
    assert [f["code"] for f in r["findings"]] == ["future_leak"] and r["findings"][0]["line"] == 3


def test_comments_and_strings_are_not_code():
    src = V5 + ('// x = request.security(syminfo.tickerid, "60", low, lookahead = barmerge.lookahead_on)\n'
                'label.new(bar_index, high, "timenow // not code")\n')
    assert codes(src) == []


def test_timenow_and_fixed_utc():
    src = V5 + 'if dayofmonth(timenow) == dayofmonth(time)\n    x = 1\nh = hour(time, "UTC-8")\n'
    assert codes(src) == ["timenow", "fixed_utc"]
    assert pinelint.lint(src)["pit_blind"]


def test_drawn_back_negative_offset_and_deletes():
    src = V5 + ("plot(close, offset = -5)\n"
                "l = label.new(bar_index - 3, high, \"x\")\n"
                "label.delete(l[1])\n")
    assert codes(src) == ["negative_offset", "drawn_back", "deletes_drawings"]


def test_intrabar_alerts_only_without_bar_close_gate():
    assert codes(V5 + "alertcondition(close > open, 'up')\n") == ["unconfirmed_alerts"]
    assert codes(V5 + "alertcondition(close > open and barstate.isconfirmed, 'up')\n") == []
    # strategies run at the bar close unless calc_on_every_tick
    assert codes("//@version=5\nstrategy(\"x\")\nalert('x')\n") == []
    assert codes("//@version=5\nstrategy(\"x\", calc_on_every_tick = true)\n") == ["every_tick"]


def test_v6_margin_and_short_circuit():
    src = V6S + "b = close > open and ta.crossover(close, ta.ema(close, 9))\n"
    assert codes(src) == ["v6_margin", "v6_short_circuit"]
    ok = "//@version=6\nstrategy(\"x\", initial_capital = 100000, margin_long = 10, margin_short = 10)\nx = ta.crossover(close, open)\nb = close > open and x\n"
    assert codes(ok) == []
    # default capital (1,000,000) covers one contract; v5 short-circuit is not a thing
    assert codes("//@version=6\nstrategy(\"x\")\n") == []
    assert codes("//@version=5\nindicator(\"x\")\nb = close > open and ta.crossover(close, open)\n") == []


def test_kind_and_version():
    r = pinelint.lint("//@version=6\nindicator(\"x\", overlay = true)\nplot(close)\n")
    assert r["kind"] == "indicator" and r["version"] == 6 and r["counts"] == {"error": 0, "warn": 0, "info": 0}
    assert pinelint.lint("")["findings"] == []
