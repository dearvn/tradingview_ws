"""Protocol canary runner (the live checks themselves need a real session: python -m server.canary)."""

import json

from server import canary


def test_no_session_exit_2(monkeypatch):
    monkeypatch.setattr(canary, "session_cookies", lambda: (None, None))
    assert canary.main([]) == 2


def test_failures_exit_1_and_report(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(canary, "session_cookies", lambda: ("sid", None))
    monkeypatch.setattr(canary, "DATA", str(tmp_path))
    monkeypatch.setattr(canary, "check_auth", lambda: {"user": "u"})
    monkeypatch.setattr(canary, "check_quote", lambda *a: {"ok": 1})
    monkeypatch.setattr(canary, "check_bars", lambda: (_ for _ in ()).throw(AssertionError("bar history: 0 bars")))
    monkeypatch.setattr(canary, "check_scripts", lambda: ({"scripts": 1}, [{"id": "USER;x", "version": "1", "name": "x"}]))
    monkeypatch.setattr(canary, "check_translate", lambda s: (_ for _ in ()).throw(AssertionError("IL moved")))
    monkeypatch.setattr(canary, "check_layouts", lambda: {"layouts": 0})
    sent = []
    import server.alerts as al
    monkeypatch.setattr(al, "send_external", sent.append)
    assert canary.main(["--notify"]) == 1
    rep = json.loads((tmp_path / "canary.json").read_text())
    failed = {r["check"] for r in rep["results"] if not r["ok"]}
    assert failed == {"bars", "pine_translate"} and not rep["ok"]
    assert "study_rows" not in {r["check"] for r in rep["results"]}  # skipped when translate fails
    assert sent and "IL moved" in sent[0]
    assert "FAIL  bars" in capsys.readouterr().out
