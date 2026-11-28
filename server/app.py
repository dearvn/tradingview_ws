"""Local realtime chart server.

    pip install -r server/requirements.txt
    uvicorn server.app:app --port 8000          # from repo root

One TradingView connection per (bars, symbol, interval) / (quote, symbol), shared by
all browser tabs. Browser protocol on /ws (JSON):

  -> {"op": "sub",   "type": "bars",  "symbol": "CME_MINI:ES1!", "interval": "5", "candles": 1000}
  -> {"op": "sub",   "type": "quote", "symbol": "CME_MINI:ES1!"}
  -> {"op": "unsub", "key": "<key>"}
  -> {"op": "more",  "key": "<bars key>", "count": 500}   load older history
  <- {"type": "history", "key", "bars": [...]}      full series (first load / resync)
  <- {"type": "bar",     "key", "bars": [...]}      last 1-2 bars changed
  <- {"type": "quote",   "key", "quote": {...}}
  <- {"type": "error",   "key", "message"}
"""

import asyncio
import logging
import os
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

import requests  # noqa: E402
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402
from pydantic import BaseModel  # noqa: E402
from typing import Optional  # noqa: E402

from tradingview_ws import TradingViewWs, get_user_from_session, load_env  # noqa: E402
from tradingview_ws import options as tv_options  # noqa: E402
from tradingview_ws.auth import TV_URL, USER_AGENT  # noqa: E402
from server.alerts import AlertEngine, notify_channels, send_external  # noqa: E402

load_env(os.path.join(ROOT, ".env"))
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("server")

app = FastAPI(title="tradingview_ws chart server")

_user_lock = threading.Lock()
_user = {"value": None, "at": 0.0}
QUOTE_FIELDS_UI = ("lp", "lp_time", "ch", "chp", "bid", "ask", "volume", "update_mode",
                   "current_session", "description", "exchange", "type", "pricescale",
                   "minmov", "currency_code", "short_name", "symbol", "received_at",
                   "prev_close_price", "has_settlement", "timezone")


def get_user():
    """Shared login, refreshed every 30 min (each stream also refreshes on reconnect)."""
    sid = os.getenv("TV_SESSIONID")
    if not sid:
        return None
    with _user_lock:
        if not _user["value"] or time.time() - _user["at"] > 1800:
            _user["value"] = get_user_from_session(sid, os.getenv("TV_SESSIONID_SIGN"))
            _user["at"] = time.time()
        return _user["value"]


# ---------------------------------------------------------------------- hubs
class Hub:
    """One upstream TradingView stream fanned out to many browser sockets."""

    def __init__(self, key, kind, symbol, interval=None, candles=1000):
        self.key, self.kind, self.symbol = key, kind, symbol
        self.interval, self.candles = interval, candles
        self.subscribers = set()  # asyncio.Queue
        self.loop = asyncio.get_running_loop()
        self.last = None  # last message, replayed to late subscribers
        self._prev_len = 0
        self._prev_first = None
        self.tv = TradingViewWs(symbol, "", user=get_user())
        self.thread = threading.Thread(target=self._run, name=key, daemon=True)
        self.thread.start()

    def _emit(self, msg):
        self.loop.call_soon_threadsafe(self._broadcast, msg)

    def _broadcast(self, msg):
        if msg["type"] in ("history", "quote"):
            self.last = msg
        elif msg["type"] == "bar" and self.last and self.last["type"] == "history":
            bars = self.last["bars"]
            for b in msg["bars"]:
                if bars and bars[-1]["time"] == b["time"]:
                    bars[-1] = b
                elif not bars or bars[-1]["time"] < b["time"]:
                    bars.append(b)
        for q in list(self.subscribers):
            q.put_nowait(msg)

    @staticmethod
    def _fmt(b):
        return {"time": int(b["datetime"]), "open": b["open"], "high": b["high"],
                "low": b["low"], "close": b["close"], "volume": b["volume"]}

    def _on_bars(self, datas):
        first = datas[0]["datetime"] if datas else None
        n = len(datas)
        if self._prev_len == 0 or first != self._prev_first or n < self._prev_len \
                or n - self._prev_len > 1:
            self._emit({"type": "history", "key": self.key,
                        "bars": [self._fmt(b) for b in datas]})
        else:
            self._emit({"type": "bar", "key": self.key,
                        "bars": [self._fmt(b) for b in datas[-2:]]})
        self._prev_len, self._prev_first = n, first

    def _on_quote(self, q):
        self._emit({"type": "quote", "key": self.key,
                    "quote": {k: q.get(k) for k in QUOTE_FIELDS_UI}})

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


hubs = {}
clients = set()  # asyncio.Queue per browser socket
LOOP = {"loop": None}


def broadcast(msg):
    """Thread-safe push to every connected browser."""
    loop = LOOP["loop"]
    if loop is None:
        return
    def _do():
        for q in list(clients):
            q.put_nowait(msg)
    loop.call_soon_threadsafe(_do)


alert_engine = AlertEngine(os.path.join(ROOT, "data", "alerts.json"), lambda: get_user(), broadcast)


@app.on_event("startup")
async def _startup():
    LOOP["loop"] = asyncio.get_running_loop()
    await asyncio.to_thread(alert_engine.start)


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


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket):
    await ws.accept()
    q = asyncio.Queue()
    mine = {}
    clients.add(q)

    async def pump():
        while True:
            await ws.send_json(await q.get())

    sender = asyncio.create_task(pump())
    try:
        while True:
            msg = await ws.receive_json()
            if msg.get("op") == "sub":
                kind = "bars" if msg.get("type") == "bars" else "quote"
                symbol = str(msg["symbol"]).upper()
                interval = str(msg.get("interval", "5")) if kind == "bars" else None
                key = hub_key(kind, symbol, interval)
                if key in mine:
                    continue
                try:
                    await asyncio.to_thread(get_user)  # warm login cache off the event loop
                    hub = acquire(kind, symbol, interval, int(msg.get("candles", 1000)))
                except Exception as e:
                    await ws.send_json({"type": "error", "key": key, "message": str(e)})
                    continue
                hub.subscribers.add(q)
                mine[key] = hub
                if hub.last:
                    q.put_nowait(hub.last)
            elif msg.get("op") == "more":
                hub = mine.get(msg.get("key"))
                if hub:
                    await asyncio.to_thread(hub.more, int(msg.get("count", 500)))
            elif msg.get("op") == "unsub":
                hub = mine.pop(msg.get("key"), None)
                if hub:
                    release(hub, q)
    except WebSocketDisconnect:
        pass
    finally:
        clients.discard(q)
        sender.cancel()
        for hub in mine.values():
            release(hub, q)


# ----------------------------------------------------------------------- REST
@app.get("/api/session")
def session():
    try:
        u = get_user()
    except Exception as e:
        return {"logged_in": False, "error": str(e)}
    if not u:
        return {"logged_in": False, "error": "TV_SESSIONID not set - data may be delayed"}
    return {"logged_in": True, "username": u["username"], "pro_plan": u["pro_plan"],
            "is_pro": u["is_pro"]}


@app.get("/api/search")
def search(q: str, type: str = ""):
    params = {"text": q}
    if type:
        params["type"] = type
    r = requests.get("https://symbol-search.tradingview.com/symbol_search/", params=params,
                     headers={"Origin": TV_URL, "Referer": TV_URL + "/",
                              "User-Agent": USER_AGENT}, timeout=10)
    if r.status_code != 200:
        raise HTTPException(r.status_code, r.text[:200])
    out = []
    for d in r.json()[:30]:
        prefix = d.get("prefix") or d.get("source_id") or d.get("exchange", "")
        name = d["symbol"]
        if d.get("type") == "futures" and d.get("contracts"):
            prefix = d["contracts"][0].get("prefix") or prefix
            name = d["contracts"][0]["symbol"]
        clean = lambda s: s.replace("<em>", "").replace("</em>", "")  # noqa: E731
        out.append({"id": f"{prefix.upper()}:{clean(name).upper()}",
                    "description": clean(d.get("description", "")),
                    "type": d.get("type"), "exchange": d.get("exchange")})
    return out


@app.get("/api/options/expirations")
def option_expirations(symbol: str):
    underlying = tv_options.resolve_underlying(symbol.upper())
    return {"underlying": underlying, "expirations": tv_options.expirations(underlying)}


@app.get("/api/options/chain")
def option_chain(symbol: str, expiration: int, price: float = None, width_pct: float = 5.0):
    underlying = tv_options.resolve_underlying(symbol.upper())
    lo = hi = None
    if price:
        lo, hi = price * (1 - width_pct / 100), price * (1 + width_pct / 100)
    return {"underlying": underlying,
            "rows": tv_options.chain(underlying, expiration, lo, hi)}


_em_cache = {}


@app.get("/api/options/em")
def option_expected_moves(symbol: str, price: float):
    """Expected move bands for ~1d / ~1w / ~1m expirations (cached 2 min)."""
    key = (symbol.upper(), round(price, -1 if price > 1000 else 0))
    hit = _em_cache.get(key)
    if hit and time.time() - hit[0] < 120:
        return hit[1]
    underlying = tv_options.resolve_underlying(symbol.upper())
    res = {"underlying": underlying, "price": price,
           "moves": tv_options.expected_moves(underlying, price)}
    _em_cache[key] = (time.time(), res)
    return res


# ---------------------------------------------------------------- alerts
class AlertIn(BaseModel):
    symbol: str
    price: float
    op: str = "cross"
    note: str = ""
    repeat: bool = False


class AlertPatch(BaseModel):
    price: Optional[float] = None
    op: Optional[str] = None
    note: Optional[str] = None
    repeat: Optional[bool] = None
    active: Optional[bool] = None


@app.get("/api/alerts")
def list_alerts(symbol: str = ""):
    return alert_engine.list(symbol.upper() or None)


@app.post("/api/alerts")
def create_alert(a: AlertIn):
    try:
        return alert_engine.create(a.symbol, a.price, a.op, a.note, a.repeat)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.patch("/api/alerts/{alert_id}")
def update_alert(alert_id: str, a: AlertPatch):
    try:
        return alert_engine.update(alert_id, **a.model_dump())
    except KeyError:
        raise HTTPException(404, "alert not found")


@app.delete("/api/alerts/{alert_id}")
def delete_alert(alert_id: str):
    alert_engine.delete(alert_id)
    return {"ok": True}


@app.get("/api/notify")
def notify_status():
    return notify_channels()


@app.post("/api/notify/test")
def notify_test():
    send_external("✅ tradingview_ws: kênh thông báo hoạt động")
    return notify_channels()


TA_PERIODS = ["1", "5", "15", "60", "240", "1D", "1W", "1M"]
TA_KINDS = ["Recommend.All", "Recommend.MA", "Recommend.Other"]


@app.get("/api/ta")
def technical_analysis(symbol: str):
    """TradingView technical ratings per timeframe, -1 (strong sell) .. 1 (strong buy)."""
    cols = [k if p == "1D" else f"{k}|{p}" for p in TA_PERIODS for k in TA_KINDS]
    r = requests.post("https://scanner.tradingview.com/global/scan",
                      json={"symbols": {"tickers": [symbol.upper()]}, "columns": cols},
                      headers={"Origin": TV_URL, "User-Agent": USER_AGENT}, timeout=10)
    data = (r.json().get("data") or [{}])[0].get("d") if r.ok else None
    if not data:
        return {}
    out = {}
    for col, val in zip(cols, data):
        name, _, period = col.partition("|")
        out.setdefault(period or "1D", {})[name.split(".")[-1]] = val
    return out


DIST = os.path.join(ROOT, "web", "dist")
if os.path.isdir(DIST):
    app.mount("/", StaticFiles(directory=DIST, html=True), name="web")
