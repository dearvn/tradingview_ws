"""Server-side price alerts: keep running when the browser is closed.

Alerts live in data/alerts.json. For every symbol with an active alert a dedicated
TradingView quote stream is kept open; each tick is checked against the alerts.
Triggers are pushed to open browsers (websocket) and to Telegram / Discord if configured:

  TELEGRAM_BOT_TOKEN=...   TELEGRAM_CHAT_ID=...
  DISCORD_WEBHOOK_URL=https://discord.com/api/webhooks/...
"""

import json
import logging
import os
import threading
import time
import uuid

import requests

from tradingview_ws import TradingViewWs

log = logging.getLogger("alerts")

OPS = ("cross", "above", "below")
REPEAT_COOLDOWN = 60  # seconds between repeated triggers of the same alert


def notify_channels():
    return {
        "telegram": bool(os.getenv("TELEGRAM_BOT_TOKEN") and os.getenv("TELEGRAM_CHAT_ID")),
        "discord": bool(os.getenv("DISCORD_WEBHOOK_URL")),
    }


def send_external(text):
    """Telegram + Discord, best effort, never raises."""
    token, chat = os.getenv("TELEGRAM_BOT_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    if token and chat:
        try:
            requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                          json={"chat_id": chat, "text": text}, timeout=10)
        except Exception as e:
            log.warning("telegram failed: %s", e)
    hook = os.getenv("DISCORD_WEBHOOK_URL")
    if hook:
        try:
            requests.post(hook, json={"content": text}, timeout=10)
        except Exception as e:
            log.warning("discord failed: %s", e)


class AlertEngine:
    def __init__(self, path, get_user, broadcast):
        self.path = path
        self.get_user = get_user
        self.broadcast = broadcast  # callable(dict), thread-safe
        self.lock = threading.RLock()
        self.alerts = []
        self.last_price = {}
        self.watchers = {}  # symbol -> TradingViewWs
        self._load()

    # ------------------------------------------------------------ storage
    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                self.alerts = json.load(f)
        except (FileNotFoundError, ValueError):
            self.alerts = []

    def _save(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.alerts, f, indent=1)
        os.replace(tmp, self.path)

    # ------------------------------------------------------------ CRUD
    def list(self, symbol=None):
        with self.lock:
            return [dict(a) for a in self.alerts if not symbol or a["symbol"] == symbol]

    def create(self, symbol, price, op="cross", note="", repeat=False):
        if op not in OPS:
            raise ValueError(f"op must be one of {OPS}")
        a = {"id": uuid.uuid4().hex[:10], "symbol": symbol.upper(), "price": float(price), "op": op,
             "note": note or "", "repeat": bool(repeat), "active": True,
             "created": time.time(), "triggered_at": None, "trigger_count": 0}
        with self.lock:
            self.alerts.append(a)
            self._save()
        self._sync_watchers()
        self._push_list(a["symbol"])
        return a

    def update(self, alert_id, **fields):
        with self.lock:
            a = next((x for x in self.alerts if x["id"] == alert_id), None)
            if not a:
                raise KeyError(alert_id)
            for k in ("price", "op", "note", "repeat", "active"):
                if k in fields and fields[k] is not None:
                    a[k] = float(fields[k]) if k == "price" else fields[k]
            if fields.get("active"):
                a["triggered_at"] = None
            self._save()
            out = dict(a)
        self._sync_watchers()
        self._push_list(out["symbol"])
        return out

    def delete(self, alert_id):
        with self.lock:
            a = next((x for x in self.alerts if x["id"] == alert_id), None)
            self.alerts = [x for x in self.alerts if x["id"] != alert_id]
            self._save()
        self._sync_watchers()
        if a:
            self._push_list(a["symbol"])

    def _push_list(self, symbol):
        self.broadcast({"type": "alerts", "symbol": symbol, "alerts": self.list(symbol)})

    # ------------------------------------------------------------ watching
    def start(self):
        self._sync_watchers()

    def _sync_watchers(self):
        with self.lock:
            wanted = {a["symbol"] for a in self.alerts if a["active"]}
            for sym in list(self.watchers):
                if sym not in wanted:
                    self.watchers.pop(sym).stop()
                    log.info("stop watching %s", sym)
            for sym in wanted - set(self.watchers):
                try:
                    tv = TradingViewWs(sym, "", user=self.get_user())
                except Exception as e:
                    log.error("cannot watch %s: %s", sym, e)
                    continue
                self.watchers[sym] = tv
                threading.Thread(target=tv.realtime_quote, args=(self._on_quote,),
                                 kwargs={"fields": ["lp", "lp_time", "description"]},
                                 daemon=True, name=f"alert:{sym}").start()
                log.info("watching %s for alerts", sym)

    def _on_quote(self, q):
        sym, price = q.get("symbol"), q.get("lp")
        if price is None or "lp" not in q.get("changed", []):
            return
        prev = self.last_price.get(sym)
        self.last_price[sym] = price
        fired = []
        now = time.time()
        with self.lock:
            for a in self.alerts:
                if a["symbol"] != sym or not a["active"]:
                    continue
                lvl = a["price"]
                hit = (a["op"] == "above" and price >= lvl) or (a["op"] == "below" and price <= lvl) or \
                      (a["op"] == "cross" and prev is not None and min(prev, price) < lvl <= max(prev, price))
                if not hit:
                    continue
                if a["repeat"] and a["triggered_at"] and now - a["triggered_at"] < REPEAT_COOLDOWN:
                    continue
                a["triggered_at"] = now
                a["trigger_count"] = a.get("trigger_count", 0) + 1
                if not a["repeat"]:
                    a["active"] = False
                fired.append(dict(a))
            if fired:
                self._save()
        for a in fired:
            self._fire(a, price, q.get("description") or "")
        if fired:
            self._sync_watchers()
            self._push_list(sym)

    def _fire(self, a, price, desc):
        word = {"cross": "cắt", "above": "vượt lên", "below": "xuống dưới"}[a["op"]]
        text = f"🔔 {a['symbol']} {word} {a['price']:g} — giá {price:g}"
        if a["note"]:
            text += f"\n{a['note']}"
        log.info("ALERT %s", text.replace("\n", " | "))
        self.broadcast({"type": "alert_fired", "alert": a, "price": price, "text": text})
        threading.Thread(target=send_external, args=(text,), daemon=True).start()
