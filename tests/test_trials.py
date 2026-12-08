"""Variants tried per indicator + chart (server/trials.py)."""

from server.core import JsonStore
from tests.test_api import client  # noqa: F401  (fixture)
from server.trials import TrialLog, backtest_variant, family_key, signal_variant


def test_variants_count_once_and_script_edits_count(tmp_path):
    clock = {"t": 100.0}
    log = TrialLog(JsonStore(str(tmp_path / "t.json"), {}), clock=lambda: clock["t"])
    st = {"id": "USER;abc", "version": "3", "inputs": {"in_0": 14}}
    fam = family_key(st, "CME_MINI:ES1!", "60")
    rule = {"long": {"col": 1, "op": "signal"}}
    a = backtest_variant(st, rule, None)
    assert log.count(fam) == 0 and log.count(fam, [a]) == 1
    log.record(fam, a, "backtest", "long #1", "unproven", 40, 0.1)
    clock["t"] += 10
    log.record(fam, a, "backtest", "long #1", "unproven", 40, 0.1)           # same variant again: not a new try
    assert log.count(fam) == 1 and log.summary(fam)["runs"] == 2
    b = backtest_variant({**st, "inputs": {"in_0": 21}}, rule, None)          # tweaked input
    c = backtest_variant({**st, "version": "4"}, rule, None)                  # edited script
    d = signal_variant(st, 1, "buy", None)                                    # a scan of the same plot
    assert len({a, b, c, d}) == 4 and log.count(fam, [a, b, c, d]) == 4
    other = family_key(st, "CME_MINI:NQ1!", "60")
    assert log.count(other, [a]) == 1                                          # another chart has its own count
    reloaded = TrialLog(JsonStore(str(tmp_path / "t.json"), {}))
    s = reloaded.summary(fam)
    assert s["variants"] == 1 and s["since"] == 100.0 and s["recent"][0]["label"] == "long #1"


def test_trials_api(client):  # noqa: F811
    r = client.get("/api/pinebt/trials", params={"symbol": "es", "interval": "60", "id": "USER;x"},
                   headers={"Authorization": "Bearer s3cret"})
    assert r.status_code == 200 and r.json()["variants"] == 0 and r.json()["family"] == "USER;x|ES|60"


def test_backtest_job_records_tries_and_widens(client, monkeypatch, tmp_path):  # noqa: F811
    import random

    import server.app as app_mod
    from server.trials import TrialLog
    from tests.test_pinebt import NA, mk

    rnd = random.Random(2)
    c = [1000.0]
    for _ in range(800):
        c.append(c[-1] + rnd.gauss(0, 2))
    bars = mk(c, spread=1.0)
    rows = {int(b["datetime"]): [b["datetime"], 1.0 if rnd.random() < 0.08 else NA] for b in bars}
    spec = {"title": "T", "plots": [{"col": 1, "kind": "shape", "title": "Buy"}]}
    monkeypatch.setattr(app_mod, "fetch_history", lambda *a, **k: (rows, bars, spec))
    monkeypatch.setattr(app_mod, "trial_log", TrialLog(JsonStore(str(tmp_path / "t.json"), {})))
    study = {"id": "USER;abc", "version": "1", "inputs": {}}
    results = []
    for sl in (5, 6, 5, 7):                         # 3 distinct variants, one run twice
        body = app_mod.PineBacktestIn(symbol="X:SYN", interval="60", study=study, verify_window=0, verify_older=0,
                                      rule={"long": {"col": 1}}, risk={"sl_mode": "points", "sl": sl, "tp_mode": "r", "tp": 2})
        job = {"id": "j", "symbol": "X:SYN", "cancel": False}
        app_mod._bt_run(job, body, study, app_mod.pinebt.clean_rule(body.rule), app_mod.sig_mod.clean_risk(body.risk))
        assert job["state"] == "done", job.get("error")
        results.append(job["result"])
    assert [r["trials"]["k"] for r in results] == [1, 2, 2, 3]
    assert results[-1]["trial_log"]["variants"] == 3 and results[-1]["trial_log"]["runs"] == 4
    body = app_mod.PineBacktestIn(symbol="X:SYN", interval="60", study=study, mode="scan", verify_window=0, verify_older=0)
    job = {"id": "s", "symbol": "X:SYN", "cancel": False}
    app_mod._bt_run(job, body, study, None, None)
    assert job["state"] == "done", job.get("error")
    assert job["result"]["trials"] == 4 and job["result"]["trial_log"]["variants"] == 4


def test_backtest_job_robust_inputs(client, monkeypatch, tmp_path):  # noqa: F811
    import random

    import server.app as app_mod
    from server.trials import TrialLog
    from tests.test_pinebt import NA, mk

    rnd = random.Random(2)
    c = [1000.0]
    for _ in range(800):
        c.append(c[-1] + rnd.gauss(0, 2))
    bars = mk(c, spread=1.0)
    asked = []

    def fake_fetch(symbol, iv, study, **kw):
        asked.append(dict(study["inputs"]))
        r = random.Random(study["inputs"].get("in_0", 0))
        return {int(b["datetime"]): [b["datetime"], 1.0 if r.random() < 0.08 else NA] for b in bars}, bars, {"title": "T"}

    monkeypatch.setattr(app_mod, "fetch_history", fake_fetch)
    monkeypatch.setattr(app_mod, "session_cookies", lambda: ("sid", "sign"))
    monkeypatch.setattr(app_mod.pine, "script_meta", lambda *a: {})
    monkeypatch.setattr(app_mod.pine, "inputs_list", lambda meta: [{"id": "in_0", "name": "Len", "type": "integer", "value": 10}])
    monkeypatch.setattr(app_mod, "trial_log", TrialLog(JsonStore(str(tmp_path / "t.json"), {})))
    study = {"id": "USER;abc", "version": "1", "inputs": {}}
    body = app_mod.PineBacktestIn(symbol="X:SYN", interval="60", study=study, verify_window=0, verify_older=0, robust=True,
                                  rule={"long": {"col": 1}}, risk={"sl_mode": "points", "sl": 5, "tp_mode": "r", "tp": 2})
    job = {"id": "j", "symbol": "X:SYN", "cancel": False}
    app_mod._bt_run(job, body, study, app_mod.pinebt.clean_rule(body.rule), app_mod.sig_mod.clean_risk(body.risk))
    assert job["state"] == "done", job.get("error")
    assert asked == [{}, {"in_0": 8}, {"in_0": 12}]
    rob = job["result"]["robustness"]
    assert [x["label"] for x in rob["neighbours"] if x["kind"] == "input"] == ["Len 10 -> 8", "Len 10 -> 12"]
    assert job["result"]["trial_log"]["variants"] == 1          # neighbours are a test, not a try
