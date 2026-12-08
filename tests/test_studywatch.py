import datetime as dt
import json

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
    w.spec, w.error, w.listeners, w.last_closed, w._seen, w._plots_forming = spec, None, set(), None, {}, False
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


def test_watcher_confirmed_bars_only_script():
    """A script that never plots the forming bar: the closed bar's row arriving is the bar close."""
    w, got = _watcher(SPEC)
    rows = {1: [1, 5, 0, 0], 2: [2, 6, 0, 0]}
    w._on_study(rows, [2], _bars(1, 2, 3))  # history: forming bar 3 has no row
    assert got == [] and w.last_closed == 2
    w._on_study(rows, [], _bars(1, 2, 3, 4))  # bar 4 opened, the study has not sent bar 3 yet
    assert got == []
    rows[3] = [3, 7, 1, 0]
    w._on_study(rows, [3], _bars(1, 2, 3, 4))
    assert len(got) == 1 and got[0]["time"] == 3 and got[0]["row"][2] == 1
    w._on_study(rows, [3], _bars(1, 2, 3, 4))  # no duplicate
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


def test_drawings_by_bar():
    snap = {"labels": [{"id": "a", "t": 3, "text": "SELL", "style": "ldn"}, {"id": "b", "t": 3, "text": "BUY", "style": "lup"}],
            "lines": [{"id": "c", "t1": 2, "t2": 9}, {"id": "d", "t1": 9, "t2": 2}], "boxes": [{"id": "e", "t1": 4, "t2": 5}]}
    items = sw.draw_items(snap)
    d = sw.drawings_by_bar(items)
    assert d[3] == {"label": ["BUY|lup", "SELL|ldn"]}
    assert d[2] == {"line": 2} and d[4] == {"box": 1}
    assert sw.drawings_by_bar(items, skip={("label", "a")})[3] == {"label": ["BUY|lup"]}


def test_moved_drawings_are_not_repaints():
    recorded = [{"k": "label", "id": "r1", "t": 5, "key": "R1|to"},   # info label that follows the last bar
                {"k": "label", "id": "buy", "t": 5, "key": "BUY|lup"},  # still there
                {"k": "label", "id": "gone", "t": 5, "key": "SELL|ldn"}]  # deleted: a repaint candidate
    now = [{"k": "label", "id": "r1", "t": 9, "key": "R1|to"}, {"k": "label", "id": "buy", "t": 5, "key": "BUY|lup"}]
    assert sw.moved_drawings(recorded, now) == {("label", "r1")}


def test_recreated_last_bar_label_is_not_a_repaint():
    recorded = [{"k": "label", "id": "a1", "t": 5, "key": "U-R2: 2.5|to"},   # deleted and drawn again each bar
                {"k": "label", "id": "s1", "t": 5, "key": "SELL|ldn"}]       # deleted signal: kept
    now = [{"k": "label", "id": "a9", "t": 9, "key": "U-R2: 3.25|to"}, {"k": "label", "id": "x", "t": 7, "key": "SELL|ldn"}]
    assert sw.moved_drawings(recorded, now) == {("label", "a1")}


def test_line_plots_are_values_not_drawings():
    c = sw.RepaintCheck.__new__(sw.RepaintCheck)
    c.watcher = type("W", (), {"spec": {"plots": []}, "status": "connected"})()
    c.result = {"at": 1, "plots": [{"col": 3, "title": "basis", "kind": "line", "hidden": False,
                                    "checked": 5, "changed": 5, "examples": []}]}
    c.flicker, c.snapshots = {}, {}
    for k in ("id", "symbol", "interval", "name", "study", "state", "error", "started", "target", "comparing",
              "spec", "finished_at"):
        setattr(c, k, None)
    info = c.info()
    assert info["values_changed"] == 5 and info["signals_changed"] == 0
    assert info["verdict"] == "values" and info["changed_cols"] == [3] and info["plots"][0]["signal"] is False


def test_diff_drawings_label_repaint():
    live = {1: {}, 2: {"label": ["BUY|lup"]}, 3: {}, 4: {"line": 1}}
    hist = {0: {"label": ["BUY|lup"]}, 2: {}, 3: {"label": ["SELL|ldn"]}, 4: {"line": 1},
            9: {"label": ["SELL|ldn"]}}  # BUY gone at 2, SELL appeared in the past at 3
    out = {p["kind"]: p for p in sw.diff_drawings(live, hist)}
    assert set(out) == {"label", "line"}  # no boxes anywhere: not reported
    lb = out["label"]
    assert lb["col"] == -1 and lb["checked"] == 4 and lb["changed"] == 2
    assert lb["examples"] == [[2, "BUY", None], [3, None, "SELL"]]
    assert out["line"]["changed"] == 0


def test_diff_drawings_ignores_bars_before_pine_drawing_limit():
    hist = {t: {"label": ["X|ldn"]} for t in range(100, 100 + sw.DRAW_CAP)}
    live = {50: {"label": ["X|ldn"]}, 100: {"label": ["X|ldn"]}}  # bar 50's label was deleted by max_labels_count
    lb = sw.diff_drawings(live, hist)[0]
    assert lb["checked"] == 1 and lb["changed"] == 0


def test_repaint_verdict_counts_drawings():
    c = sw.RepaintCheck.__new__(sw.RepaintCheck)
    c.watcher = type("W", (), {"spec": {"plots": []}, "status": "connected"})()
    c.result = {"at": 1, "plots": [{"col": -1, "title": "Labels", "kind": "label", "hidden": False,
                                    "checked": 5, "changed": 1, "examples": []}]}
    c.flicker, c.snapshots = {}, {}
    for k in ("id", "symbol", "interval", "name", "study", "state", "error", "started", "target", "comparing",
              "spec", "finished_at"):
        setattr(c, k, None)
    info = c.info()
    assert info["verdict"] == "repaints" and info["signals_changed"] == 1


def test_repaint_history_starts_at_watcher_first_bar(monkeypatch):
    c = sw.RepaintCheck.__new__(sw.RepaintCheck)
    c.id, c.symbol, c.interval, c.study = "x", "S", "1", {}
    c.watcher = type("W", (), {})()
    c.watcher.tv = type("T", (), {"datas": [{"datetime": t} for t in range(10, 20)]})()  # 10 bars from t=10
    asked = []

    def fake(symbol, interval, study, candles, graphics):
        asked.append(candles)
        bars = [{"datetime": t} for t in range(22 - candles, 22)]  # two new bars since: ends at 21
        return {b["datetime"]: [b["datetime"]] for b in bars}, bars, {}, []
    monkeypatch.setattr(sw, "fetch_history", fake)
    rows, _ = c._history_by_segment({})
    assert min(rows) == 10 and asked == [50, 12]


def test_last_bar_only_labels_are_markers():
    hist = {1: {"label": ["BUY|lup"]}, 9: {"label": ["U-R2: 3|to"]}}  # 9 = newest bar
    live = {2: {"label": ["U-S3: 0.5|to"]},           # status text, never left on a closed bar: skipped
            3: {"label": ["BUY|lup"]}}                # a BUY gone from history: repaint
    lb = sw.diff_drawings(live, hist)[0]
    assert lb["changed"] == 1 and lb["examples"] == [[3, "BUY", None]]



class _Mgr:
    def __init__(self):
        self.sent, self.saved = [], 0

    def changed(self, c):
        pass

    def finished(self, c):
        sw.RepaintChecks.finished(self, c)

    def save(self):
        self.saved += 1


def _check(monkeypatch, target=5):
    w = type("W", (), {"spec": {"plots": [{"col": 1, "title": "Buy", "kind": "shape"}]}, "status": "connected",
                       "tv": type("T", (), {"datas": [{"datetime": 600}]})()})()
    monkeypatch.setattr(sw, "acquire", lambda *a: w)
    monkeypatch.setattr(sw, "release", lambda *a: None)
    mgr = _Mgr()
    mgr.notify = mgr.sent.append
    return sw.RepaintCheck(mgr, "CME_MINI:ES1!", "1", {"id": "USER;x"}, "My ind", target), mgr


def test_running_check_survives_a_restart(monkeypatch):
    c, _ = _check(monkeypatch)
    c.compare = lambda final=False: None
    for t in (660, 720):
        c._on_event({"time": t, "row": [t, 1], "flicker": [], "drawings": []})
    st = json.loads(json.dumps(c.to_state()))  # through the file format
    assert st["bars"] == 2 and st["seg_of"] == {"660": 600, "720": 600}
    c2, _ = _check(monkeypatch)
    c2.__init__(c2.manager, st["symbol"], st["interval"], st["study"], st["name"], st["target"], saved=st)
    assert c2.id == c.id and c2.state == "running" and c2.snapshots == {660: [660, 1], 720: [720, 1]}
    assert c2.seg_of == {660: 600, 720: 600} and c2.watcher is not None


def test_finished_check_keeps_its_result_without_recordings(monkeypatch):
    c, mgr = _check(monkeypatch)
    c.result = {"at": 1, "plots": [{"col": 1, "title": "Buy", "kind": "shape", "hidden": False,
                                    "checked": 5, "changed": 2, "examples": []}]}
    c.snapshots = {t: [t] for t in range(5)}
    c._finish("done")
    st = json.loads(json.dumps(c.to_state()))
    assert st["snapshots"] == {} and st["bars"] == 5 and st["spec"]["plots"][0]["title"] == "Buy"
    c2 = sw.RepaintCheck(mgr, st["symbol"], st["interval"], st["study"], st["name"], st["target"], saved=st)
    i = c2.info()
    assert c2.watcher is None and i["watcher"] == "closed" and i["bars"] == 5 and i["verdict"] == "repaints"
    assert mgr.saved == 1 and mgr.sent == []  # short check: no notification


def test_long_check_notifies_when_done(monkeypatch):
    c, mgr = _check(monkeypatch)
    c.started -= 3600
    c.result = {"at": 1, "plots": []}
    c._finish("done")
    assert len(mgr.sent) == 1 and "My ind" in mgr.sent[0] and "no repainting seen" in mgr.sent[0]
    c2, mgr2 = _check(monkeypatch)
    c2.started -= 3600
    c2.stop()
    assert mgr2.sent == []  # stopped by the user: no message


def test_bars_recorded_before_a_restart_use_their_own_history(monkeypatch):
    c, _ = _check(monkeypatch)
    c.watcher.tv.datas = [{"datetime": t} for t in range(6000, 9000, 60)]  # new watcher series starts at 6000

    def fake(symbol, interval, study, candles, graphics):
        end = 9000
        bars = [{"datetime": t} for t in range(end - candles * 60, end, 60)]
        first = bars[0]["datetime"]
        # a recursive plot: its value depends on where the series starts
        rows = {b["datetime"]: [b["datetime"], b["datetime"] - first] for b in bars}
        return rows, bars, {}, []
    monkeypatch.setattr(sw, "fetch_history", fake)
    seg_of = {3000: 600, 7200: 6000}  # 3000 recorded before the restart (series from 600), 7200 after
    rows, _ = c._history_by_segment(seg_of)
    assert rows[3000][1] == 3000 - 600 and rows[7200][1] == 7200 - 6000


def test_compare_every_scales_with_the_check_length():
    assert sw.compare_every(20) == 5 and sw.compare_every(400) == 20 and sw.compare_every(1000) == 50


def _gate_with(verdict_plots):
    """A RepaintChecks holding one finished check of USER;abc on X 5 with these result plots."""
    mgr = sw.RepaintChecks(lambda m: None)
    c = sw.RepaintCheck.__new__(sw.RepaintCheck)
    c.id, c.symbol, c.interval, c.name, c.study = "c1", "X", "5", "My Ind", {"id": "USER;abc", "version": "last", "inputs": {}}
    c.state, c.error, c.started, c.target, c.comparing, c.finished_at = "done", None, 1.0, 20, False, 2.0
    c.watcher, c.spec, c.flicker, c.snapshots, c._saved_bars = None, {"plots": []}, {}, {}, 20
    c.result = {"at": 2, "plots": verdict_plots}
    mgr.checks[c.id] = c
    return mgr


def _plot(col, kind, changed, title):
    return {"col": col, "title": title, "kind": kind, "hidden": False, "checked": 20, "changed": changed, "examples": []}


STUDY = {"id": "USER;abc", "version": "last", "inputs": {}}


def test_gate_signals_repaint_blocks_any_alert():
    mgr = _gate_with([_plot(2, "shape", 3, "Buy"), _plot(5, "line", 0, "basis")])
    assert "3 buy / sell signal" in mgr.gate("X", "5", STUDY, [7])
    assert mgr.gate("X", "15", STUDY, [7]) is None  # another interval: not this check
    assert mgr.gate("X", "5", {**STUDY, "inputs": {"in_0": 9}}, [7]) is None  # other inputs: not this check


def test_gate_lines_repaint_blocks_only_alerts_that_use_them():
    mgr = _gate_with([_plot(2, "shape", 0, "Buy"), _plot(5, "line", 20, "basis3")])
    assert mgr.gate("X", "5", STUDY, [2]) is None  # fires on the Buy signal, which held
    assert "basis3, used by this alert" in mgr.gate("X", "5", STUDY, [2, 5])  # stop from basis3


def test_alert_with_trade_signals_is_refused_then_allowed_when_confirmed(tmp_path):
    eng = al.AlertEngine(str(tmp_path / "a.json"), lambda: None, lambda m: None)
    eng._sync_watchers = lambda: None
    eng.repaint_gate = _gate_with([_plot(2, "shape", 3, "Buy")]).gate
    kw = dict(interval="5", study=STUDY, name="My Ind", cond={"col": 2, "op": "signal", "title": "Buy"})
    with pytest.raises(al.RepaintBlocked):
        eng.create("X", "study", action="buy", **kw)
    n = eng.create("X", "study", action="none", **kw)  # notify only: fine
    with pytest.raises(al.RepaintBlocked):
        eng.update(n["id"], action="buy")
    assert eng.list("X")[0]["action"] == "none"  # refused update changed nothing
    ok = eng.update(n["id"], action="buy", allow_repaint=True)
    assert ok["action"] == "buy" and ok["allow_repaint"] is True
    assert eng.create("X", "study", action="sell", allow_repaint=True, **kw)["action"] == "sell"


def test_firing_alert_does_not_send_signals_once_its_indicator_repaints(tmp_path, monkeypatch):
    texts, emitted = [], []
    eng = al.AlertEngine(str(tmp_path / "a.json"), lambda: None, lambda m: texts.append(m.get("text")))
    eng._sync_watchers = lambda: None
    eng.signals = type("S", (), {"emit": lambda self, *a: emitted.append(a) or ("queued", None)})()
    a = eng.create("X", "study", action="buy", interval="5", study=STUDY, name="My Ind",
                   cond={"col": 2, "op": "signal", "title": "Buy"})  # no check yet: allowed
    eng.repaint_gate = _gate_with([_plot(2, "shape", 3, "Buy")]).gate  # a check finished later
    monkeypatch.setattr(al, "send_external", lambda text: None)
    eng._fire(a, 100.0)
    assert emitted == [] and "signal not sent" in texts[-1] and "repaint check" in texts[-1]
    eng._fire({**a, "allow_repaint": True}, 100.0)
    assert len(emitted) == 1
