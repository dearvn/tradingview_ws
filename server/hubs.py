"""One upstream TradingView stream per (bars|quote, symbol, interval), fanned out to browsers."""

import asyncio
import logging
import threading
import time

from tradingview_ws import TradingViewWs

from .core import get_user, session_cookies, session_listeners

log = logging.getLogger("hubs")

QUOTE_FIELDS_UI = ("lp", "lp_time", "ch", "chp", "bid", "ask", "volume", "update_mode",
                   "current_session", "description", "exchange", "type", "pricescale",
                   "minmov", "currency_code", "short_name", "symbol", "received_at",
                   "prev_close_price", "has_settlement", "timezone")


class Hub:
    def __init__(self, key, kind, symbol, interval=None, candles=1000):
        self.key, self.kind, self.symbol = key, kind, symbol
        self.interval, self.candles = interval, candles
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
        if t in ("history", "quote"):
            self.last = msg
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

    def _run(self):
        try:
            if self.kind == "bars":
                self.tv.realtime_bar_chart(self.interval, self.candles, self._on_bars)
            else:
                self.tv.realtime_quote(self._on_quote)
        except Exception as e:  # bad symbol etc.
            log.exception("hub %s failed", self.key)
            self._emit({"type": "error", "key": self.key, "message": str(e)})

    def more(self, count):
        if self.kind == "bars":
            self.tv.fetch_more(count)

    def stop(self):
        self.tv.stop()

    def info(self):
        return {"key": self.key, "state": self.status["state"], "detail": self.status["detail"],
                "subscribers": len(self.subscribers),
                "last_data_age": round(time.time() - self.last_data_at, 1) if self.last_data_at else None}


hubs = {}


def hub_key(kind, symbol, interval=None):
    return f"{kind}|{symbol}|{interval or ''}"


def acquire(kind, symbol, interval=None, candles=1000):
    key = hub_key(kind, symbol, interval)
    hub = hubs.get(key)
    if hub is None:
        hub = hubs[key] = Hub(key, kind, symbol, interval, candles)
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
