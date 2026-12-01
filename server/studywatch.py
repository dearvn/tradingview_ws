"""Headless Pine studies on the server: alerts on indicator signals and the repaint check.

A ``StudyWatcher`` runs one (symbol, interval, script+inputs) on TradingView with the user's session,
independent of any browser, and reports every *closed* bar to its listeners:

    {"time", "row", "prev", "close", "prev_close", "flicker"}

``row`` / ``prev`` are the study values of the closed bar and the bar before it (column k = plot k-1,
na -> None), ``flicker`` = signal plots that fired while the bar was forming but are gone at its close.

Watchers are shared and reference counted (``acquire`` / ``release``).

``RepaintChecks`` records what a script showed at each bar close and later compares it with what
TradingView computes for the same bars from history (a fresh connection). A script that repaints shows
different values or signals in history than it did live.
"""

import logging
import threading
import time
import uuid

from tradingview_ws import TradingViewWs, pine

from .core import get_user, session_cookies, session_listeners
from .hubs import study_hash

log = logging.getLogger("studywatch")

SIGNAL_KINDS = ("shape", "char", "arrow", "alert")
COMPARE_KINDS = ("line", "histogram", "area", "step", "circles", "cross", "columns",
                 "shape", "char", "arrow", "alert", "colorer", "bar_colorer", "bg_colorer")


# ------------------------------------------------------------------ pure helpers (unit tested)
def val(row, col):
    """Value of plot column ``col`` (1-based, as in the spec) of a raw study row; na -> None."""
    if not row or col >= len(row):
        return None
    x = row[col]
    if x is None or not isinstance(x, (int, float)) or abs(x) >= pine.NA:
        return None
    return float(x)


def truthy(x):
    return x is not None and x != 0


def signal_cols(spec):
    return [p["col"] for p in (spec or {}).get("plots", []) if p.get("kind") in SIGNAL_KINDS]


def same(a, b, tol=1e-6):
    if a is None or b is None:
        return a is None and b is None
    return abs(a - b) <= tol * max(1.0, abs(a), abs(b))


def diff_rows(snapshots, current, spec, limit=5):
    """Compare values recorded at bar close with values TradingView shows now for the same bars.

    snapshots/current: {time: raw row}. Returns one entry per comparable plot:
    {col, title, kind, checked, changed, examples: [[time, was, now], …]}.
    Signal plots are compared on/off (a moved price of a shape is not a repaint).
    """
    out = []
    for p in (spec or {}).get("plots", []):
        if p.get("kind") not in COMPARE_KINDS:
            continue
        col, is_sig = p["col"], p.get("kind") in SIGNAL_KINDS
        checked = changed = 0
        examples = []
        for t in sorted(snapshots):
            cur = current.get(t)
            if cur is None:
                continue
            a, b = val(snapshots[t], col), val(cur, col)
            checked += 1
            differs = truthy(a) != truthy(b) if is_sig else not same(a, b)
            if differs:
                changed += 1
                if len(examples) < limit:
                    examples.append([t, a, b])
        out.append({"col": col, "title": p.get("title") or p.get("id"), "kind": p.get("kind"),
                    "hidden": bool(p.get("hidden")), "checked": checked, "changed": changed, "examples": examples})
    return out


def study_hit(cond, row, prev, close, prev_close):
    """Does a study alert condition hold on a closed bar?

    cond: {"col", "op": signal|cross|cross_up|cross_down, "ref": close|value, "value"}
      signal      the plot is on (plotshape / plotchar / plotarrow / alertcondition)
      cross_*     ref=close: price crosses the plot; ref=value: the plot crosses ``value``
    """
    col, op = int(cond["col"]), cond.get("op", "signal")
    v = val(row, col)
    if op == "signal":
        return truthy(v)
    pv = val(prev, col)
    if cond.get("ref", "close") == "close":
        a0, b0, a1, b1 = prev_close, pv, close, v
    else:
        level = float(cond.get("value") or 0)
        a0, b0, a1, b1 = pv, level, v, level
    if None in (a0, b0, a1, b1):
        return False
    d0, d1 = a0 - b0, a1 - b1
    up, down = d0 <= 0 < d1, d0 >= 0 > d1
    return {"cross_up": up, "cross_down": down, "cross": up or down}.get(op, False)


# ------------------------------------------------------------------ watcher
class StudyWatcher:
    def __init__(self, key, symbol, interval, study, candles=300):
        self.key, self.symbol, self.interval, self.study = key, symbol, interval, study
        self.candles = candles
        self.spec = None
        self.error = None
        self.listeners = set()
        self.refs = 0
        self.last_closed = None
        self._seen = {}  # forming bar time -> signal cols that were on during the bar
        sid, sign = session_cookies()
        self.tv = TradingViewWs(symbol, "", session_id=sid, session_sign=sign, user=get_user())
        threading.Thread(target=self._run, name=f"study:{key}", daemon=True).start()

    @property
    def status(self):
        return "error" if self.error else self.tv.status

    def _run(self):
        try:
            sid, sign = session_cookies()
            meta = pine.script_meta(self.study["id"], self.study.get("version"), sid, sign)
            self.spec = pine.build_spec(meta)
            params = pine.study_params(self.study["id"], meta, self.study.get("inputs"))
            self.tv.realtime_study(self.interval, self.candles, params, self._on_study)
        except Exception as e:
            self.error = str(e)
            log.error("study watcher %s failed: %s", self.key, e)
            self._emit({"error": self.error})

    def _emit(self, ev):
        for fn in list(self.listeners):
            try:
                fn(ev)
            except Exception:
                log.exception("study listener failed")

    def _on_study(self, rows, changed, bars, graphics_changed=False):
        if len(bars) < 3:
            return
        forming = int(bars[-1]["datetime"])
        sig = signal_cols(self.spec)
        row = rows.get(forming)
        if row is not None and sig:
            on = {c for c in sig if truthy(val(row, c))}
            if on:
                self._seen.setdefault(forming, set()).update(on)
        closed = int(bars[-2]["datetime"])
        if self.last_closed is None:  # history: nothing has closed while we watched
            self.last_closed = closed
            return
        if closed <= self.last_closed or row is None:  # wait until the study has moved to the new bar
            return
        self.last_closed = closed
        crow, prev = rows.get(closed), rows.get(int(bars[-3]["datetime"]))
        if crow is None:
            return
        flicker = self._seen.pop(closed, set()) - {c for c in sig if truthy(val(crow, c))}
        for t in [t for t in self._seen if t < closed]:
            del self._seen[t]
        self._emit({"time": closed, "row": list(crow), "prev": list(prev) if prev else None,
                    "close": bars[-2]["close"], "prev_close": bars[-3]["close"], "flicker": sorted(flicker)})

    def current_rows(self):
        return dict(getattr(self.tv, "study_rows", {}) or {})

    def stop(self):
        self.tv.stop()


_watchers = {}
_lock = threading.Lock()


def watcher_key(symbol, interval, study):
    return f"{symbol}|{interval}|{study_hash(study)}"


def acquire(symbol, interval, study, listener):
    key = watcher_key(symbol, interval, study)
    with _lock:
        w = _watchers.get(key)
        if w is None:
            w = _watchers[key] = StudyWatcher(key, symbol, interval, study)
            log.info("watching study %s", key)
        w.refs += 1
        w.listeners.add(listener)
        return w


def release(w, listener):
    with _lock:
        w.listeners.discard(listener)
        w.refs -= 1
        if w.refs <= 0 and _watchers.get(w.key) is w:
            del _watchers[w.key]
            w.stop()
            log.info("stopped study %s", w.key)


def watchers_info():
    with _lock:
        return {k: w.status for k, w in _watchers.items()}


def _reauth(sid, sign, user):
    with _lock:
        for w in _watchers.values():
            w.tv.reauth(sid, sign, user)


session_listeners.append(_reauth)


def fetch_rows(symbol, interval, study, candles=300, timeout=60, settle=3.0):
    """Study rows as TradingView computes them from history right now (one-off connection)."""
    sid, sign = session_cookies()
    meta = pine.script_meta(study["id"], study.get("version"), sid, sign)
    params = pine.study_params(study["id"], meta, study.get("inputs"))
    tv = TradingViewWs(symbol, "", session_id=sid, session_sign=sign, user=get_user(), reconnect=False)
    state = {"last": None, "error": None}

    def cb(rows, changed, bars, g=False):
        state["last"] = time.time()

    def run():
        try:
            tv.realtime_study(interval, candles, params, cb)
        except Exception as e:
            state["error"] = e

    th = threading.Thread(target=run, daemon=True, name=f"fetch:{symbol}")
    th.start()
    deadline = time.time() + timeout
    try:
        while time.time() < deadline and th.is_alive():
            # wait for the history (some scripts only ever send live rows - then we time out)
            if state["last"] and time.time() - state["last"] > settle and len(tv.study_rows) > 10:
                break
            time.sleep(0.2)
    finally:
        tv.stop()
    if state["error"] and not state["last"]:
        raise RuntimeError(str(state["error"]))
    if not state["last"]:
        raise TimeoutError("TradingView did not send the study in time")
    return dict(tv.study_rows)


# ------------------------------------------------------------------ repaint check
COMPARE_EVERY = 5  # closed bars between history comparisons


class RepaintCheck:
    def __init__(self, manager, symbol, interval, study, name, bars):
        self.id = uuid.uuid4().hex[:10]
        self.manager = manager
        self.symbol, self.interval, self.study, self.name = symbol, interval, study, name
        self.target = bars
        self.started = time.time()
        self.state = "running"  # running | done | error | stopped
        self.error = None
        self.snapshots = {}
        self.flicker = {}  # col -> count
        self.result = None  # last comparison: {"at", "plots", "source"}
        self.comparing = False
        self._lock = threading.Lock()
        self.watcher = acquire(symbol, interval, study, self._on_event)

    def _on_event(self, ev):
        if self.state != "running":
            return
        if "error" in ev:
            self._finish("error", ev["error"])
            return
        with self._lock:
            self.snapshots[ev["time"]] = ev["row"]
            for c in ev["flicker"]:
                self.flicker[c] = self.flicker.get(c, 0) + 1
            n = len(self.snapshots)
        done = n >= self.target
        if done or n % COMPARE_EVERY == 0:
            self.compare(final=done)
        self.manager.changed(self)

    def compare(self, final=False):
        """Fetch history in the background and diff it with the snapshots."""
        if self.comparing:
            return
        self.comparing = True

        def job():
            try:
                self.error = None
                rows = fetch_rows(self.symbol, self.interval, self.study, candles=max(300, self.target + 50))
                with self._lock:
                    snaps = dict(self.snapshots)
                if not any(t in rows for t in snaps):
                    raise RuntimeError("TradingView sent no history for this script, nothing to compare")
                self.result = {"at": time.time(), "plots": diff_rows(snaps, rows, self.watcher.spec)}
            except Exception as e:
                log.warning("repaint compare %s failed: %s", self.id, e)
                self.error = f"history comparison failed: {e}"
            finally:
                self.comparing = False
            if final:
                self._finish("done" if self.result else "error", self.error)
            else:
                self.manager.changed(self)

        threading.Thread(target=job, daemon=True, name=f"repaint:{self.id}").start()

    def _finish(self, state, error=None):
        if self.state != "running":
            return
        self.state, self.error = state, error or self.error
        release(self.watcher, self._on_event)
        self.manager.changed(self)

    def stop(self):
        self._finish("stopped")

    def info(self):
        spec = self.watcher.spec or {}
        titles = {p["col"]: p.get("title") for p in spec.get("plots", [])}
        plots = (self.result or {}).get("plots") or []
        visible = [p for p in plots if not p["hidden"]]
        sig_changed = sum(p["changed"] for p in visible if p["kind"] in SIGNAL_KINDS)
        val_changed = sum(p["changed"] for p in visible if p["kind"] not in SIGNAL_KINDS)
        flicker = sum(self.flicker.values())
        if self.result is None:
            verdict = "pending"
        elif sig_changed or val_changed:
            verdict = "repaints"
        elif flicker:
            verdict = "intrabar"  # history is stable but signals appear and vanish inside the bar
        else:
            verdict = "clean"
        return {"id": self.id, "symbol": self.symbol, "interval": self.interval, "name": self.name,
                "study": self.study, "state": self.state, "error": self.error, "started": self.started,
                "bars": len(self.snapshots), "target": self.target, "watcher": self.watcher.status,
                "comparing": self.comparing, "verdict": verdict,
                "signals_changed": sig_changed, "values_changed": val_changed,
                "flicker": [{"col": c, "title": titles.get(c), "count": n} for c, n in sorted(self.flicker.items())],
                "compared_at": (self.result or {}).get("at"), "plots": plots}


class RepaintChecks:
    MAX = 10

    def __init__(self, broadcast):
        self.broadcast = broadcast
        self.checks = {}

    def start(self, symbol, interval, study, name, bars):
        running = [c for c in self.checks.values() if c.state == "running"]
        if len(running) >= self.MAX:
            raise ValueError(f"at most {self.MAX} checks at a time")
        c = RepaintCheck(self, symbol, interval, study, name, bars)
        self.checks[c.id] = c
        # keep the list short: drop the oldest finished checks
        finished = sorted((x for x in self.checks.values() if x.state != "running"), key=lambda x: x.started)
        for x in finished[:-20]:
            self.checks.pop(x.id, None)
        self.changed(c)
        return c.info()

    def get(self, cid):
        return self.checks[cid]

    def list(self):
        return [c.info() for c in sorted(self.checks.values(), key=lambda x: -x.started)]

    def remove(self, cid):
        c = self.checks.pop(cid, None)
        if c:
            c.stop()

    def changed(self, c):
        self.broadcast({"type": "repaint", "check": c.info()})
