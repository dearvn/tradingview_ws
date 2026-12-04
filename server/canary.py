"""Protocol canary: check, against the real TradingView, every undocumented call this app depends on.

    python -m server.canary                 # uses the session saved in Settings (OS keychain) or TV_SESSIONID
    python -m server.canary --notify        # also send a Telegram/Discord message when something broke
    python -m server.canary --json          # machine-readable result

TradingView can change its private protocol at any time (it already moved the compiled Pine code once).
Run this daily (cron / launchd / Task Scheduler) to hear about it before users do. Exit code 0 = all
passed, 1 = something broke, 2 = cannot run (no session). Read-only: it never changes anything on the
account. The result is also saved to <data dir>/canary.json.
"""

import argparse
import json
import os
import sys
import threading
import time

from .core import DATA, get_user, session_cookies

from tradingview_ws import TradingViewWs  # noqa: E402
from tradingview_ws import pine  # noqa: E402

SYMBOL = "BINANCE:BTCUSDT"   # trades 24/7
FUTURES = "CME_MINI:ES1!"    # info only: realtime vs delayed depends on the user's data plan


def _stream(symbol, start, done, timeout):
    """Run a blocking TradingViewWs call in a thread until done(tv) or timeout. Returns (tv, error)."""
    sid, sign = session_cookies()
    tv = TradingViewWs(symbol, "", session_id=sid, session_sign=sign, user=get_user(), reconnect=False)
    err = {}

    def run():
        try:
            start(tv)
        except Exception as e:
            err["e"] = e

    th = threading.Thread(target=run, daemon=True, name=f"canary:{symbol}")
    th.start()
    deadline = time.time() + timeout
    try:
        while time.time() < deadline and th.is_alive() and not done(tv):
            time.sleep(0.2)
    finally:
        tv.stop()
    return tv, err.get("e")


def check_auth():
    u = get_user(force=True)
    assert u and u.get("auth_token"), "no auth_token from sessionid (session expired, or the login page changed)"
    return {"user": u.get("username"), "plan": u.get("pro_plan") or "free"}


def check_quote(symbol=SYMBOL, require=True):
    seen = {}
    tv, err = _stream(symbol, lambda tv: tv.realtime_quote(lambda q: seen.update(q),
                                                           fields=["lp", "lp_time", "update_mode", "description"]),
                      lambda tv: "lp" in seen and "update_mode" in seen, 25)
    if require:
        assert "lp" in seen, f"no last price for {symbol} ({err or 'timeout'})"
        assert "update_mode" in seen, "quote has no update_mode (needed to block signals on delayed data)"
    return {"symbol": symbol, "lp": seen.get("lp"), "update_mode": seen.get("update_mode")}


def check_bars():
    got = {}
    tv, err = _stream(SYMBOL, lambda tv: tv.realtime_bar_chart("5", 100, lambda d: got.update(n=len(d), last=d[-1])),
                      lambda tv: got.get("n", 0) >= 50, 25)
    assert got.get("n", 0) >= 50, f"bar history: {got.get('n', 0)} bars ({err or 'timeout'})"
    last = got["last"]
    for k in ("datetime", "open", "high", "low", "close", "volume"):
        assert k in last, f"bar field {k} missing"
    return {"bars": got["n"]}


def check_scripts():
    sid, sign = session_cookies()
    scripts = pine.list_scripts(sid, sign)
    assert isinstance(scripts, list), "pine-facade/list did not return a list"
    studies = [s for s in scripts if s["kind"] == "study"]
    return {"scripts": len(scripts), "studies": len(studies)}, studies


def check_translate(study):
    sid, sign = session_cookies()
    pine._meta_cache.clear()
    meta = pine.script_meta(study["id"], study["version"], sid, sign)
    il = ((meta.get("defaults") or {}).get("inputs") or {}).get("text")
    assert il, "translate: compiled IL not at metaInfo.defaults.inputs.text any more"
    spec = pine.build_spec(meta)
    return {"script": study["name"], "il_chars": len(il), "plots": len(spec["plots"])}, meta


def check_study(study, meta):
    params = pine.study_params(study["id"], meta)
    tv, err = _stream(SYMBOL, lambda tv: tv.realtime_study("5", 300, params, lambda *a: None),
                      lambda tv: len(getattr(tv, "study_rows", {}) or {}) > 10, 40)
    rows = getattr(tv, "study_rows", {}) or {}
    assert rows, f"create_study returned no rows ({err or 'timeout'})"
    row = next(iter(rows.values()))
    assert isinstance(row, list) and len(row) >= 2, f"unexpected study row {row!r:.80}"
    return {"rows": len(rows), "cols": len(row)}


def check_layouts():
    sid, sign = session_cookies()
    items = pine.list_layouts(sid, sign)
    assert isinstance(items, list), "my-charts did not return a list"
    out = {"layouts": len(items)}
    if items:
        lay = pine.get_layout(items[0]["url"], sid, sign)
        assert lay["charts"] and lay["charts"][0]["symbol"], "layout content parsed without charts/symbol"
        out["first"] = {"charts": len(lay["charts"]), "studies": sum(len(c["studies"]) for c in lay["charts"])}
    return out


def run():
    results = []

    def step(name, fn, *a):
        t0 = time.time()
        try:
            detail = fn(*a)
            extra = None
            if isinstance(detail, tuple):
                detail, extra = detail
            results.append({"check": name, "ok": True, "detail": detail, "secs": round(time.time() - t0, 1)})
            return extra if extra is not None else True
        except Exception as e:
            results.append({"check": name, "ok": False, "error": f"{type(e).__name__}: {e}",
                            "secs": round(time.time() - t0, 1)})
            return None

    if not step("auth", check_auth):
        return results
    step("quote", check_quote)
    step("quote_futures_info", check_quote, FUTURES, False)
    step("bars", check_bars)
    studies = step("pine_list", check_scripts)
    if studies:
        study = studies[0]
        meta = step("pine_translate", check_translate, study)
        if meta:
            step("study_rows", check_study, study, meta)
    else:
        results.append({"check": "pine_translate", "ok": True, "detail": "skipped: no saved/published study"})
    step("layouts", check_layouts)
    return results


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--notify", action="store_true", help="Telegram/Discord message when a check fails")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    if not session_cookies()[0]:
        print("no TradingView session: save one in Settings or set TV_SESSIONID", file=sys.stderr)
        return 2
    results = run()
    failed = [r for r in results if not r["ok"]]
    report = {"at": time.time(), "ok": not failed, "results": results}
    try:
        with open(os.path.join(DATA, "canary.json"), "w", encoding="utf-8") as f:
            json.dump(report, f, indent=1)
    except OSError:
        pass
    if args.json:
        print(json.dumps(report, indent=1))
    else:
        for r in results:
            mark = "PASS" if r["ok"] else "FAIL"
            print(f"{mark}  {r['check']:<20} {r.get('detail') if r['ok'] else r['error']}")
        print("all checks passed" if not failed else f"{len(failed)} check(s) failed")
    if failed and args.notify:
        from .alerts import send_external
        send_external("⚠️ tradingview_ws canary: TradingView protocol check failed\n" +
                      "\n".join(f"- {r['check']}: {r['error']}" for r in failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
