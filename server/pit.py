"""Point-in-time indicator values: what the chart showed at the close of a bar, with no data after it.

TradingView recomputes an indicator over the whole history every time it is loaded. A script that looks into
the future (request.security with lookahead, pivots confirmed bars later, signals drawn back in time, values
that depend on the last bar) shows signals in history that it never showed live. Replaying history is then a
backtest of trades nobody could have taken.

Here every checked bar T gets its own series that ENDS at T (create_series with ["bar_count", T + 1, n]), so
the script only ever sees data up to T. Its last row is the value at T's close, the previous row is what a
cross condition compares it with. That is the same thing a live alert would have seen (minus intrabar ticks,
which the live repaint check in studywatch.py covers).

Past bars never change, so every result is cached in <data>/pit.db, keyed by the compiled script code +
inputs (a new script version gets new entries). Re-runs are instant and the checked window only grows.
"""

import hashlib
import json
import logging
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

from tradingview_ws import pine

from .core import session_cookies
from .studywatch import fetch_history

log = logging.getLogger("pit")

WORKERS = 4          # parallel TradingView connections
CANDLES = 1000       # bars before T: warm-up for the script's own lookbacks
MAX_BARS = 400       # point-in-time requests one run may make (cache hits are free)


def code_key(meta, inputs):
    """Identity of exactly this script source + inputs: TradingView's digest of the source (the compiled IL
    text is re-encrypted from time to time, so it cannot be the key), else the IL."""
    pv = meta.get("pine") or {}
    src = pv.get("digest") or ((meta.get("defaults") or {}).get("inputs") or {}).get("text") or ""
    raw = json.dumps([meta.get("scriptIdPart") or meta.get("id"), src, inputs or {}], sort_keys=True, separators=(",", ":"))
    return hashlib.sha1(raw.encode()).hexdigest()[:20]


class PitStore:
    def __init__(self, path):
        self.lock = threading.Lock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("CREATE TABLE IF NOT EXISTS pit(symbol TEXT, interval TEXT, code TEXT, t INTEGER, body TEXT, "
                        "at REAL, PRIMARY KEY(symbol, interval, code, t))")
        self.db.commit()

    def get(self, symbol, interval, code, times):
        out = {}
        times = list(times)
        with self.lock:
            for i in range(0, len(times), 500):
                chunk = times[i:i + 500]
                q = ("SELECT t, body FROM pit WHERE symbol=? AND interval=? AND code=? AND t IN (%s)"
                     % ",".join("?" * len(chunk)))
                for t, body in self.db.execute(q, [symbol, interval, code, *chunk]):
                    out[t] = json.loads(body)
        return out

    def put(self, symbol, interval, code, t, rec):
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO pit VALUES (?,?,?,?,?,?)",
                            (symbol, interval, code, int(t), json.dumps(rec), time.time()))
            self.db.commit()

    def count(self, symbol, interval, code):
        with self.lock:
            return self.db.execute("SELECT COUNT(*) FROM pit WHERE symbol=? AND interval=? AND code=?",
                                   (symbol, interval, code)).fetchone()[0]


def record(rows, bars, t):
    """The point-in-time record of bar t from a series that ends at t, or None when it does not."""
    bars = [b for b in bars if int(b["datetime"]) <= t]
    if len(bars) < 2 or int(bars[-1]["datetime"]) != t:
        return None
    row, prev = rows.get(t), rows.get(int(bars[-2]["datetime"]))
    if row is None:
        return None
    return {"row": list(row), "prev": list(prev) if prev else None,
            "close": bars[-1]["close"], "prev_close": bars[-2]["close"]}


def point_in_time(store, symbol, interval, study, times, progress=None, cancel=None,
                  workers=WORKERS, candles=CANDLES, fetch=fetch_history):
    """{t: record} for every bar time in ``times`` (cache first, then TradingView), plus the number fetched.

    record = {"row", "prev", "close", "prev_close"} or {"missing": True} when TradingView had no such bar.
    progress(done, total) is called as results arrive; cancel() -> True stops early."""
    sid, sign = session_cookies()
    meta = pine.script_meta(study["id"], study.get("version"), sid, sign)
    code = code_key(meta, study.get("inputs"))
    times = sorted({int(t) for t in times})
    have = store.get(symbol, interval, code, times)
    todo = [t for t in times if t not in have][:MAX_BARS]
    total = len(have) + len(todo)
    if progress:
        progress(len(have), total)

    def one(t):
        if cancel and cancel():
            return t, None
        for attempt in range(2):
            try:
                rows, bars, _ = fetch(symbol, interval, study, candles=candles, timeout=45, settle=0.8, to=t + 1, meta=meta)
                return t, record(rows, bars, t) or {"missing": True}
            except Exception as e:   # flaky TLS / throttling: one retry, then leave it for the next run
                log.warning("pit %s %s %s: %s", symbol, interval, t, e)
                time.sleep(1 + attempt)
        return t, None

    fetched = 0
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(one, t) for t in todo]
        for f in as_completed(futs):
            t, rec = f.result()
            if rec is not None:
                have[t] = rec
                fetched += 1
                store.put(symbol, interval, code, t, rec)
            if progress:
                progress(len(have), total)
    return have, {"code": code, "fetched": fetched, "cached": len(have) - fetched, "asked": len(times),
                  "capped": len(times) - total}
