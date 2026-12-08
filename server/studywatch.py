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
import re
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


DRAW_KINDS = {"label": -1, "line": -2, "box": -3}  # pseudo plot columns of drawings in a repaint result
DRAW_TITLES = {"label": "Labels", "line": "Lines", "box": "Boxes"}
DRAW_CAP = 45  # a kind with this many drawings is probably at Pine's max_*_count: older ones were deleted


def draw_items(snapshot):
    """Flat drawings of a pine.graphics_snapshot: [{"k": label|line|box, "id", "t", "key"}].

    Labels are signals: keyed by text and style (a moved price is not a repaint). Lines and boxes are placed by where
    they start; their right end and levels may legitimately follow live price (extend, set_x2)."""
    out = []
    for lb in (snapshot or {}).get("labels") or []:
        out.append({"k": "label", "id": lb.get("id"), "t": int(lb["t"]),
                    "key": f'{lb.get("text") or ""}|{lb.get("style") or ""}'})
    for kind, key in (("line", "lines"), ("box", "boxes")):
        for d in (snapshot or {}).get(key) or []:
            out.append({"k": kind, "id": d.get("id"), "t": int(min(d["t1"], d["t2"])), "key": None})
    return out


def drawings_by_bar(items, skip=()):
    """{time: {"label": [sorted "text|style"], "line": n, "box": n}} of draw_items; ``skip``: {(kind, id)}."""
    out = {}
    for it in items:
        if (it["k"], it["id"]) in skip:
            continue
        slot = out.setdefault(it["t"], {})
        if it["k"] == "label":
            slot.setdefault("label", []).append(it["key"])
        else:
            slot[it["k"]] = slot.get(it["k"], 0) + 1
    for slot in out.values():
        if "label" in slot:
            slot["label"].sort()
    return out


def _shape(key):
    """A label's text and style without its numbers: "U-R2: 2.5|to" -> "U-R#: #|to"."""
    return re.sub(r"\d[\d.,]*", "#", key or "")


def moved_drawings(recorded, now):
    """Drawings recorded at a bar close that only marked the newest bar: {(kind, id)}. Not repaints.

    - moved since: the same drawing now sits on another bar (label.set_x to the last bar, a line re-anchored);
    - re-created: deleted, and a label of the same text (numbers aside) and style now sits on the newest bar, later
      than the recorded one (label.delete + label.new on every bar).
    Other deleted drawings are kept: a signal that vanished from a closed bar is a repaint."""
    pos = {(it["k"], it["id"]): it["t"] for it in now}
    newest = max((it["t"] for it in now), default=None)
    fresh = {_shape(it["key"]) for it in now if it["k"] == "label" and it["t"] == newest}
    out = set()
    for it in recorded:
        k = (it["k"], it["id"])
        if k in pos:
            if pos[k] != it["t"]:
                out.add(k)
        elif it["k"] == "label" and newest is not None and it["t"] < newest and _shape(it["key"]) in fresh:
            out.add(k)
    return out


def _draw_desc(kind, v):
    if kind == "label":
        return ", ".join(x.split("|")[0] or x.split("|")[1] for x in v) if v else None
    return f"{v} {kind}{'s' if v != 1 else ''}" if v else None


def diff_drawings(live, history, limit=5):
    """Drawings recorded at each bar close (``live``: {time: drawings_by_bar slot}) vs the drawings TradingView
    builds from history now (``history``: drawings_by_bar of a fresh snapshot), for the bars recorded live.

    One plot-like entry per drawing kind the script uses: {col, title, kind, checked, changed, examples}."""
    out = []
    for kind, col in DRAW_KINDS.items():
        empty = [] if kind == "label" else 0
        hist_times = sorted(t for t, slot in history.items() if slot.get(kind))
        if not hist_times and not any(slot.get(kind) for slot in live.values()):
            continue
        n_hist = sum(len(history[t][kind]) if kind == "label" else history[t][kind] for t in hist_times)
        oldest = hist_times[0] if hist_times and n_hist >= DRAW_CAP else None
        # label patterns the script leaves on closed bars. One it only ever shows on the newest bar ("U-S3: 0.5"
        # status text, deleted and drawn again each bar) is a live marker: recorded at a close, never in history.
        on_closed = {_shape(x) for t in hist_times[:-1] for x in history[t][kind]} if kind == "label" else None
        checked = changed = 0
        examples = []
        for t in sorted(live):
            if oldest is not None and t < oldest:
                continue  # older drawings were deleted by Pine's drawing limit, not by a repaint
            a, b = live[t].get(kind, empty), history.get(t, {}).get(kind, empty)
            if kind == "label":
                a = [x for x in a if x in b or _shape(x) in on_closed]
            checked += 1
            if a != b:
                changed += 1
                if len(examples) < limit:
                    examples.append([t, _draw_desc(kind, a), _draw_desc(kind, b)])
        out.append({"col": col, "title": DRAW_TITLES[kind], "kind": kind, "hidden": False,
                    "checked": checked, "changed": changed, "examples": examples})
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
        self._plots_forming = False  # the script sends rows for the forming bar (not only confirmed bars)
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
        if row is not None:
            self._plots_forming = True
        if row is not None and sig:
            on = {c for c in sig if truthy(val(row, c))}
            if on:
                self._seen.setdefault(forming, set()).update(on)
        closed = int(bars[-2]["datetime"])
        if self.last_closed is None:  # history: nothing has closed while we watched
            self.last_closed = closed
            return
        if closed <= self.last_closed:
            return
        # wait until the study has moved to the new bar. Scripts that only ever plot confirmed bars send no row
        # for the forming bar: for them the closed bar's own row arriving is the move.
        if row is None and (self._plots_forming or closed not in {int(t) for t in (changed or ())}):
            return
        self.last_closed = closed
        crow, prev = rows.get(closed), rows.get(int(bars[-3]["datetime"]))
        if crow is None:
            return
        flicker = self._seen.pop(closed, set()) - {c for c in sig if truthy(val(crow, c))}
        for t in [t for t in self._seen if t < closed]:
            del self._seen[t]
        self._emit({"time": closed, "row": list(crow), "prev": list(prev) if prev else None,
                    "close": bars[-2]["close"], "prev_close": bars[-3]["close"], "flicker": sorted(flicker),
                    "drawings": self.drawings_at(closed)})

    def drawings_now(self):
        """draw_items of what the chart shows right now."""
        tv = self.tv
        g = getattr(tv, "study_graphics", None)
        if g is None or not any(g.items.values()):
            return []
        try:
            return draw_items(pine.graphics_snapshot(g, lambda v: None, tv.bar_times, tv.bar_hl))
        except Exception:
            log.exception("drawings snapshot failed")
            return []

    def drawings_at(self, t):
        """draw_items anchored at bar ``t`` right now."""
        return [it for it in self.drawings_now() if it["t"] == t]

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
    return fetch_history(symbol, interval, study, candles, timeout, settle)[0]


def fetch_history(symbol, interval, study, candles=300, timeout=60, settle=3.0, to=None, meta=None, graphics=False):
    """(rows {time: raw row}, bars [{datetime, open, high, low, close, volume}], spec) from history.

    to: point in time - the series ends before this time (exclusive), so the study is computed only with data
    TradingView had then; its last row is what the chart showed at that bar's close."""
    sid, sign = session_cookies()
    meta = meta or pine.script_meta(study["id"], study.get("version"), sid, sign)
    spec = pine.build_spec(meta)
    params = pine.study_params(study["id"], meta, study.get("inputs"))
    tv = TradingViewWs(symbol, "", session_id=sid, session_sign=sign, user=get_user(), reconnect=False)
    tv.series_to = to
    state = {"last": None, "error": None}

    def cb(rows, changed, bars, g=False):
        state["last"] = time.time()

    def complete():   # point in time: the study has reached the series' last bar
        return to is None or (tv.datas and int(tv.datas[-1]["datetime"]) in tv.study_rows)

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
            if state["last"] and time.time() - state["last"] > settle and len(tv.study_rows) > 10 and complete():
                break
            time.sleep(0.2)
    finally:
        tv.stop()
    if state["error"] and not state["last"]:
        raise RuntimeError(str(state["error"]))
    if not state["last"]:
        raise TimeoutError("TradingView did not send the study in time")
    if graphics:  # 4th item: draw_items of the script's drawings
        g = getattr(tv, "study_graphics", None)
        snap = pine.graphics_snapshot(g, lambda v: None, tv.bar_times, tv.bar_hl) if g is not None else {}
        return dict(tv.study_rows), list(tv.datas), spec, draw_items(snap)
    return dict(tv.study_rows), list(tv.datas), spec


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
        self.drawings = {}  # time -> draw_items anchored at that bar at its close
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
            self.drawings[ev["time"]] = ev.get("drawings") or []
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
                rows, hist_draw = self._history()
                with self._lock:
                    snaps, draws = dict(self.snapshots), dict(self.drawings)
                if not any(t in rows for t in snaps):
                    raise RuntimeError("TradingView sent no history for this script, nothing to compare")
                recorded = [it for t, items in draws.items() if t in rows for it in items]
                live = drawings_by_bar(recorded, skip=moved_drawings(recorded, self.watcher.drawings_now()))
                live = {t: live.get(t, {}) for t in draws if t in rows}  # bars with no drawings count as checked
                self.result = {"at": time.time(), "plots": diff_rows(snaps, rows, self.watcher.spec)
                               + diff_drawings(live, drawings_by_bar(hist_draw))}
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

    def _history(self):
        """Study rows + drawings from history over the same bars the watcher computed on.

        Recursive / cumulative plots (EMA, running sums) depend on the first bar of the series: history fetched from
        a later first bar differs slightly everywhere, which is not a repaint. So ask for as many bars as the watcher
        holds now (it started N bars back and appended the new ones) and check the first bar matches."""
        wdatas = list(getattr(self.watcher.tv, "datas", None) or [])
        first = int(wdatas[0]["datetime"]) if wdatas else None
        n = max(len(wdatas), 50)
        for _ in range(3):
            rows, bars, _, draws = fetch_history(self.symbol, self.interval, self.study, candles=n, graphics=True)
            got = int(bars[0]["datetime"]) if bars else None
            if first is None or got is None or got == first:
                return rows, draws
            if got > first:  # bars closed meanwhile: ask for the watcher's bars before ``got`` too
                n += sum(1 for b in wdatas if int(b["datetime"]) < got) or 1
            else:  # started earlier than the watcher: ask for fewer
                n -= sum(1 for b in bars if int(b["datetime"]) < first) or 1
        log.warning("repaint %s: history starts at %s, the watcher at %s", self.id, got, first)
        return rows, draws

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
        # drawings (col < 0) are signals; a plot of kind "line" is a value, not a drawn line
        plots = [{**p, "signal": p["kind"] in SIGNAL_KINDS or p["col"] < 0} for p in (self.result or {}).get("plots") or []]
        visible = [p for p in plots if not p["hidden"]]
        sig_changed = sum(p["changed"] for p in visible if p["signal"])
        val_changed = sum(p["changed"] for p in visible if not p["signal"])
        flicker = sum(self.flicker.values())
        if self.result is None:
            verdict = "pending"
        elif sig_changed:
            verdict = "repaints"  # a buy / sell signal (plotshape, alertcondition, label...) changed after the close
        elif val_changed:
            verdict = "values"  # signals held; some lines / values changed after the close
        elif flicker:
            verdict = "intrabar"  # history is stable but signals appear and vanish inside the bar
        else:
            verdict = "clean"
        return {"id": self.id, "symbol": self.symbol, "interval": self.interval, "name": self.name,
                "study": self.study, "state": self.state, "error": self.error, "started": self.started,
                "bars": len(self.snapshots), "target": self.target, "watcher": self.watcher.status,
                "comparing": self.comparing, "verdict": verdict,
                "signals_changed": sig_changed, "values_changed": val_changed,
                "changed_cols": sorted(p["col"] for p in visible if p["changed"]),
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
