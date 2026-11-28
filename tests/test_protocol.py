from tradingview_ws.tdws import TradingViewWs, construct_message, prepend_header, split_frames


def test_split_frames_multiple_and_heartbeat():
    a = prepend_header(construct_message("qsd", ["qs_x", {"n": "A"}]))
    raw = a + "~m~4~m~~h~1" + prepend_header('{"m":"du","p":[]}')
    frames = split_frames(raw)
    assert frames[0].startswith('{"m":"qsd"')
    assert frames[1] == "~h~1"
    assert frames[2] == '{"m":"du","p":[]}'


def test_split_frames_unicode_length():
    payload = '{"m":"x","p":["Đóng cửa"]}'
    assert split_frames(prepend_header(payload)) == [payload]


def _bar(t, c):
    return {"v": [t, c, c, c, c, 1]}


def test_merge_bars_update_append_and_backfill():
    tv = TradingViewWs.__new__(TradingViewWs)
    tv.datas = []
    tv._merge_bars([_bar(100, 1), _bar(200, 2)])
    tv._merge_bars([_bar(200, 3)])           # update forming bar
    tv._merge_bars([_bar(300, 4)])           # new bar
    tv._merge_bars([_bar(0, 9), _bar(50, 8)])  # older history (request_more_data)
    assert [b["datetime"] for b in tv.datas] == [0, 50, 100, 200, 300]
    assert tv.datas[3]["close"] == 3


def test_merge_bars_without_volume():
    tv = TradingViewWs.__new__(TradingViewWs)
    tv.datas = []
    tv._merge_bars([{"v": [100, 1, 2, 0.5, 1.5]}])
    assert tv.datas[0]["volume"] == 0.0


def test_status_reconnecting_then_stop(monkeypatch):
    import threading
    tv = TradingViewWs("BINANCE:BTCUSDT", "", user={"auth_token": "x", "is_pro": False})
    states = []
    tv.on_status = lambda s, d: states.append(s)
    monkeypatch.setattr(tv, "_connect", lambda: (_ for _ in ()).throw(OSError("network down")))
    monkeypatch.setattr(tv, "refresh_token", lambda: "x")
    threading.Timer(0.3, tv.stop).start()
    tv._run(lambda ws: None, lambda m, cb: None, None)  # returns once stopped (no 60s sleep)
    assert states[0] == "connecting" and "reconnecting" in states and states[-1] == "stopped"


def test_status_auth_error_when_refresh_fails(monkeypatch):
    import threading
    tv = TradingViewWs("BINANCE:BTCUSDT", "", user={"auth_token": "x", "is_pro": False})
    states = []
    tv.on_status = lambda s, d: states.append(s)
    monkeypatch.setattr(tv, "_connect", lambda: (_ for _ in ()).throw(OSError("closed")))

    def bad_refresh():
        raise RuntimeError("sessionid expired")
    monkeypatch.setattr(tv, "refresh_token", bad_refresh)
    threading.Timer(1.5, tv.stop).start()
    tv._run(lambda ws: None, lambda m, cb: None, None)
    assert "auth_error" in states
