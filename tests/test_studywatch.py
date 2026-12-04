import datetime as dt

import pytest

from server import alerts as al
from server import members
from server import studywatch as sw

NA = 1e100
SPEC = {"plots": [
    {"id": "plot_0", "col": 1, "title": "Fast", "kind": "line", "hidden": False},
    {"id": "plot_1", "col": 2, "title": "Buy", "kind": "shape", "hidden": False},
    {"id": "plot_2", "col": 3, "title": "Alert", "kind": "alert", "hidden": False},
    {"id": "plot_3", "col": 4, "title": "x", "kind": "other", "hidden": False},
]}


def test_val_and_signal():
    row = [0, 101.5, NA, 1, 7]
    assert sw.val(row, 1) == 101.5
    assert sw.val(row, 2) is None
    assert sw.val(row, 9) is None
    assert sw.study_hit({"col": 3, "op": "signal"}, row, None, 0, 0)
    assert not sw.study_hit({"col": 2, "op": "signal"}, row, None, 0, 0)
    assert not sw.study_hit({"col": 2, "op": "signal"}, [0, 1, 0], None, 0, 0)  # 0 = shape off


def test_cross_price_and_value():
    prev, row = [0, 100.0], [0, 100.0]
    up = {"col": 1, "op": "cross_up", "ref": "close"}
    assert sw.study_hit(up, row, prev, close=101, prev_close=99)
    assert not sw.study_hit(up, row, prev, close=99, prev_close=101)
    assert sw.study_hit({**up, "op": "cross_down"}, row, prev, close=99, prev_close=101)
    assert sw.study_hit({**up, "op": "cross"}, row, prev, close=99, prev_close=101)
    lvl = {"col": 1, "op": "cross_up", "ref": "value", "value": 50}
    assert sw.study_hit(lvl, [0, 51], [0, 49], 0, 0)
    assert not sw.study_hit(lvl, [0, 52], [0, 51], 0, 0)
    assert not sw.study_hit(lvl, [0, 51], None, 0, 0)  # no previous bar


def test_diff_rows_values_and_signals():
    snaps = {100: [100, 10.0, 1, 0], 200: [200, 11.0, NA, 0], 300: [300, 12.0, 1, 1]}
    now = {100: [100, 10.0, 1, 0], 200: [200, 11.5, 1, 0], 300: [300, 12.0, 3, 0], 999: [999, 1, 1, 1]}
    res = {p["title"]: p for p in sw.diff_rows(snaps, now, SPEC)}
    assert "x" not in res  # unsupported plots are skipped
    assert res["Fast"]["checked"] == 3 and res["Fast"]["changed"] == 1
    assert res["Fast"]["examples"] == [[200, 11.0, 11.5]]
    # signals compare on/off only: 1 -> 3 is still "on"
    assert res["Buy"]["changed"] == 1 and res["Buy"]["examples"][0][0] == 200
    assert res["Alert"]["changed"] == 1


class FakeTV:
    status = "connected"


def _watcher(spec):
    w = sw.StudyWatcher.__new__(sw.StudyWatcher)
    w.spec, w.error, w.listeners, w.last_closed, w._seen = spec, None, set(), None, {}
    w.tv = FakeTV()
    got = []
    w.listeners.add(got.append)
    return w, got


def _bars(*times):
    return [{"datetime": t, "close": float(t)} for t in times]


def test_watcher_reports_closed_bars_and_flicker():
    w, got = _watcher(SPEC)
    rows = {1: [1, 5, 0, 0], 2: [2, 6, 0, 0], 3: [3, 7, 0, 0]}
    w._on_study(rows, [3], _bars(1, 2, 3))  # history: nothing reported
    assert got == [] and w.last_closed == 2
    rows[3] = [3, 7, 1, 0]  # Buy shows up on the forming bar...
    w._on_study(rows, [3], _bars(1, 2, 3))
    rows[3] = [3, 7.5, 0, 0]  # ...and is gone at the close
    w._on_study(rows, [3], _bars(1, 2, 3, 4))  # bar 4 opened but the study has no row for it yet
    assert got == []
    rows[4] = [4, 8, 0, 0]
    w._on_study(rows, [4], _bars(1, 2, 3, 4))
    assert len(got) == 1
    ev = got[0]
    assert ev["time"] == 3 and ev["row"][1] == 7.5 and ev["prev"][0] == 2
    assert ev["close"] == 3.0 and ev["prev_close"] == 2.0
    assert ev["flicker"] == [2]
    w._on_study(rows, [4], _bars(1, 2, 3, 4))  # same bar again: no duplicate
    assert len(got) == 1


def test_study_alert_create_and_describe(tmp_path):
    eng = al.AlertEngine(str(tmp_path / "a.json"), lambda: None, lambda m: None)
    eng._sync_watchers = lambda: None
    study = {"id": "USER;abc", "version": "last", "inputs": {}}
    a = eng.create("binance:btcusdt", "study", interval="5", study=study, name="My Ind",
                   cond={"col": 2, "op": "signal", "title": "Buy"}, repeat=True)
    assert a["symbol"] == "BINANCE:BTCUSDT" and a["cond"]["ref"] == "close"
    assert al.describe(a) == "My Ind: Buy signal (5)"
    b = eng.create("X", "study", interval="15", study=study, name="I",
                   cond={"col": 1, "op": "cross_up", "ref": "value", "value": 70, "title": "RSI"})
    assert al.describe(b) == "I: RSI crosses above 70 (15)"
    with pytest.raises(ValueError):
        eng.create("X", "study", interval="5", study=study, cond={"col": 1, "op": "nope"})
    with pytest.raises(ValueError):
        eng.create("X", "study", interval="5", study=study, cond=None)


def test_study_alert_fires_once_per_bar(tmp_path):
    sent = []
    eng = al.AlertEngine(str(tmp_path / "a.json"), lambda: None, sent.append)
    eng._sync_watchers = lambda: None
    eng._fire = lambda a, price, desc="", ctx=None: sent.append(("fire", a["id"]))
    study = {"id": "USER;abc", "version": "last", "inputs": {}}
    a = eng.create("X", "study", interval="5", study=study, cond={"col": 2, "op": "signal"}, repeat=True)
    key = sw.watcher_key("X", "5", study)
    ev = {"time": 3, "row": [3, 1, 1], "prev": [2, 1, 0], "close": 10, "prev_close": 9, "flicker": []}
    eng._on_study(key, ev)
    eng._on_study(key, {**ev, "time": 4})  # next bar, within 60s: still fires (no time cooldown)
    eng._on_study(key, {**ev, "row": [5, 1, 0]})
    assert [x for x in sent if isinstance(x, tuple)] == [("fire", a["id"])] * 2
    eng._on_study("other|key", ev)
    assert len([x for x in sent if isinstance(x, tuple)]) == 2


def test_member_validation():
    with pytest.raises(ValueError):
        members._check("USER;abc")
    with pytest.raises(ValueError):
        members._check("PUB;ace47bbe14eb4b78b7d694a99f8e08c6", "bad name!")
    members._check("PUB;ace47bbe14eb4b78b7d694a99f8e08c6", "some_user.1")
    assert members.expiration_value(None) is None
    assert members.expiration_value("") is None
    future = (dt.date.today() + dt.timedelta(days=30)).isoformat()
    assert members.expiration_value(future) == f"{future}T23:59:59.999Z"
    with pytest.raises(ValueError):
        members.expiration_value("2001-01-01")


def test_member_list_follows_cursor(monkeypatch):
    pages = [
        {"results": [{"username": "a", "created": "2024", "id": 1}], "next": "/pine_perm/list_users/?c=X"},
        {"results": [{"username": "b", "created": "2023", "expiration": "2027-01-01T23:59:59.999Z"}], "next": None},
    ]
    calls = []

    def fake_post(s, path, data, params=None):
        calls.append((path, params, data))
        return pages[len(calls) - 1]

    monkeypatch.setattr(members, "_post", fake_post)
    out = members.list_members("PUB;ace47bbe14eb4b78b7d694a99f8e08c6", "sid")
    assert [m["username"] for m in out] == ["a", "b"]
    assert out[0]["expiration"] is None and out[1]["expiration"].startswith("2027")
    assert calls[1][0] == "/pine_perm/list_users/?c=X" and calls[1][1] is None
