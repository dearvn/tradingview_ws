"""One upstream TradingView stream per (bars|quote, symbol, interval), fanned out to browsers."""

import asyncio
import hashlib
import json
import logging
import threading
import time

from tradingview_ws import TradingViewWs, pine

from .core import get_user, session_cookies, session_listeners

log = logging.getLogger("hubs")

QUOTE_FIELDS_UI = ("lp", "lp_time", "ch", "chp", "bid", "ask", "volume", "update_mode",
                   "current_session", "description", "exchange", "type", "pricescale",
                   "minmov", "currency_code", "short_name", "symbol", "received_at",
                   "prev_close_price", "has_settlement", "timezone", "pointvalue")


class Hub:
    def __init__(self, key, kind, symbol, interval=None, candles=1000, study=None):
        self.key, self.kind, self.symbol = key, kind, symbol
        self.interval, self.candles = interval, candles
        self.study = study  # {"id", "version", "inputs"} for kind == "study"
        self.meta = None  # study_meta message, replayed first
        self.graphics = None  # last study_graphics message
        self._resolve_color = None
        self._study_full = True
        self.subscribers = set()  # asyncio.Queue
        self.loop = asyncio.get_running_loop()
        self.last = None  # last data message, replayed to late subscribers
        self.status = {"type": "status", "key": key, "state": "connecting", "detail": ""}
        self.last_data_at = None
        self.started_at = time.time()
        self._prev_len = 0
        self._prev_first = None
        sid, sign = session_cookies()
        self.tv = TradingViewWs(symbol, "", session_id=sid, session_sign=sign, user=get_user())
        self.tv.on_status = self._on_status
        self.thread = threading.Thread(target=self._run, name=key, daemon=True)
        self.thread.start()

    def _emit(self, msg):
        self.loop.call_soon_threadsafe(self._broadcast, msg)

    def _broadcast(self, msg):
        t = msg["type"]
        if t in ("history", "quote", "study_history"):
            self.last = msg
        elif t == "study_meta":
            self.meta = msg
        elif t == "study_graphics":
            self.graphics = msg
        elif t == "study_update" and self.last and self.last["type"] == "study_history":
            rows = self.last["rows"]
            for r in msg["rows"]:
                if rows and rows[-1][0] == r[0]:
                    rows[-1] = r
                elif not rows or rows[-1][0] < r[0]:
                    rows.append(r)
        elif t == "bar" and self.last and self.last["type"] == "history":
            bars = self.last["bars"]
            for b in msg["bars"]:
                if bars and bars[-1]["time"] == b["time"]:
                    bars[-1] = b
                elif not bars or bars[-1]["time"] < b["time"]:
                    bars.append(b)
        elif t == "status":
            self.status = msg
        for q in list(self.subscribers):
            q.put_nowait(msg)

    def _on_status(self, state, detail):
        if state == "connected":
            self._prev_len = 0  # a reconnect re-sends full history
            self._study_full = True
        self._emit({"type": "status", "key": self.key, "state": state, "detail": detail})

    @staticmethod
    def _fmt(b):
        return {"time": int(b["datetime"]), "open": b["open"], "high": b["high"],
                "low": b["low"], "close": b["close"], "volume": b["volume"]}

    def _on_bars(self, datas):
        self.last_data_at = time.time()
        first = datas[0]["datetime"] if datas else None
        n = len(datas)
        if self._prev_len == 0 or first != self._prev_first or n < self._prev_len \
                or n - self._prev_len > 1:
            self._emit({"type": "history", "key": self.key, "bars": [self._fmt(b) for b in datas]})
        else:
            self._emit({"type": "bar", "key": self.key, "bars": [self._fmt(b) for b in datas[-2:]]})
        self._prev_len, self._prev_first = n, first

    def _on_quote(self, q):
        self.last_data_at = time.time()
        self._emit({"type": "quote", "key": self.key, "quote": {k: q.get(k) for k in QUOTE_FIELDS_UI}})

    def _on_study(self, rows, changed, bars, graphics_changed=False):
        self.last_data_at = time.time()
        # TradingView adds warm-up rows dated before the first bar; on the chart they would add time
        # points the bar series doesn't have and shift every time->x mapping
        first = int(bars[0]["datetime"]) if bars else None
        if self._study_full or len(changed) > 3:
            self._study_full = False
            self._emit({"type": "study_history", "key": self.key,
                        "rows": pine.parse_rows([{"v": rows[t]} for t in sorted(rows) if first is None or t >= first])})
            graphics_changed = True  # history rebuilt: bar indexes may have moved
        elif changed:
            self._emit({"type": "study_update", "key": self.key,
                        "rows": pine.parse_rows([{"v": rows[t]} for t in sorted(changed)])})
        if graphics_changed and self._resolve_color:
            tv = self.tv
            self._emit({"type": "study_graphics", "key": self.key,
                        "graphics": pine.graphics_snapshot(tv.study_graphics, self._resolve_color, tv.bar_times, tv.bar_hl)})

    def _run_study(self):
        sid, sign = session_cookies()
        st = self.study
        meta = pine.script_meta(st["id"], st.get("version"), sid, sign)
        self._resolve_color = pine.color_resolver(meta)
        self._emit({"type": "study_meta", "key": self.key, "spec": pine.build_spec(meta),
                    "inputs": pine.inputs_list(meta)})
        params = pine.study_params(st["id"], meta, st.get("inputs"))
        self.tv.realtime_study(self.interval, self.candles, params, self._on_study)

    def _run(self):
        try:
            if self.kind == "bars":
                self.tv.realtime_bar_chart(self.interval, self.candles, self._on_bars)
            elif self.kind == "study":
                self._run_study()
            else:
                self.tv.realtime_quote(self._on_quote)
        except Exception as e:  # bad symbol etc.
            log.exception("hub %s failed", self.key)
            self._emit({"type": "error", "key": self.key, "message": str(e)})

    def replay(self):
        """Messages a late subscriber needs: status, study spec, last full snapshot."""
        return [m for m in (self.status, self.meta, self.last, self.graphics) if m]

    def more(self, count):
        if self.kind in ("bars", "study"):
            self.tv.fetch_more(count)

    def stop(self):
        self.tv.stop()

    def info(self):
        return {"key": self.key, "state": self.status["state"], "detail": self.status["detail"],
                "subscribers": len(self.subscribers),
                "last_data_age": round(time.time() - self.last_data_at, 1) if self.last_data_at else None}


hubs = {}


def study_hash(study):
    """Short stable id of (script, version, inputs) - part of the study hub key."""
    raw = json.dumps([study.get("id"), str(study.get("version") or "last"), study.get("inputs") or {}],
                     sort_keys=True, separators=(",", ":"))
    return hashlib.sha1(raw.encode()).hexdigest()[:12]


def hub_key(kind, symbol, interval=None, study=None):
    key = f"{kind}|{symbol}|{interval or ''}"
    return f"{key}|{study_hash(study)}" if kind == "study" else key


def acquire(kind, symbol, interval=None, candles=1000, study=None):
    key = hub_key(kind, symbol, interval, study)
    hub = hubs.get(key)
    if hub is None:
        hub = hubs[key] = Hub(key, kind, symbol, interval, candles, study)
        log.info("open %s (%d hubs)", key, len(hubs))
    return hub


def release(hub, q):
    hub.subscribers.discard(q)
    if not hub.subscribers and hubs.get(hub.key) is hub:
        del hubs[hub.key]
        hub.stop()
        log.info("close %s (%d hubs)", hub.key, len(hubs))


def _reauth_all(sid, sign, user):
    for hub in list(hubs.values()):
        hub.tv.reauth(sid, sign, user)
    if hubs:
        log.info("session changed - reconnecting %d streams", len(hubs))


session_listeners.append(_reauth_all)
