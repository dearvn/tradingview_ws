"""Server-side alerts: keep running when the browser is closed.

Kinds
  price      cross / above / below a level
  range      price leaves [price, price2] (e.g. an expected-move band)
  trend      price crosses a trend line (t1,p1)-(t2,p2), optionally extended
  ema_cross  EMA(fast) crosses EMA(slow) on closed bars of `interval` (up / down / any)
  study      a signal of the user's own Pine indicator on closed bars of `interval`
  strategy   a strategy-lab rule set (server/lab.py: family + params) on closed bars of `interval`; it keeps its own
             position like the EA and fires only on changes (buy / sell / close_*), with the strategy's stop / target.
             ``action`` is "auto" (send those signals) or "none" (notify only)
             (plotshape / plotchar / plotarrow / alertcondition, or price / a level crossing a plot)

Stored in data/alerts.json. Quote streams are opened per symbol for price/range/trend,
bar streams per (symbol, interval) for ema_cross, a headless study (server/studywatch.py) per (symbol, interval, script+inputs) for study.
Study alerts only look at closed bars, so a signal that appears and vanishes inside a bar never fires. Triggers go to browsers (websocket),
Telegram (TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID) and Discord (DISCORD_WEBHOOK_URL).
An alert with an ``action`` (buy / sell / close_*) also becomes a trade signal (server/signals.py);
its symbol then gets a quote stream too, so the signal bus knows whether the data is realtime.
"""

import logging
import threading
import time
import uuid

import requests

from tradingview_ws import TradingViewWs

from . import lab
from . import signals as sig_mod
from . import studywatch
from .core import SECRETS, JsonStore, session_cookies, session_listeners

log = logging.getLogger("alerts")

KINDS = ("price", "range", "trend", "ema_cross", "study", "strategy")
BAR_KINDS = ("ema_cross", "study", "strategy")   # not driven by quotes
STUDY_OPS = ("signal", "cross", "cross_up", "cross_down")
OPS = ("cross", "above", "below")
REPEAT_COOLDOWN = 60  # seconds between repeated triggers of the same alert


# ------------------------------------------------------------------ pure logic (unit tested)
def trend_level(line, t):
    """Price of the trend line at unix time t, or None outside the segment (when not extended)."""
    t1, p1, t2, p2 = line["t1"], line["p1"], line["t2"], line["p2"]
    if t2 == t1:
        return None
    lo, hi = min(t1, t2), max(t1, t2)
    if not line.get("extend") and not (lo <= t <= hi):
        return None
    if line.get("extend") and t < lo:
        return None  # rays extend forward only
    return p1 + (p2 - p1) * (t - t1) / (t2 - t1)


def crossed(prev, cur, level):
    return prev is not None and level is not None and min(prev, cur) < level <= max(prev, cur)


def price_hit(a, prev, cur, now, prev_t=None):
    k = a.get("kind", "price")
    if k == "price":
        lvl = a["price"]
        return (a["op"] == "above" and cur >= lvl) or (a["op"] == "below" and cur <= lvl) or \
               (a["op"] == "cross" and crossed(prev, cur, lvl))
    if k == "range":
        lo, hi = sorted((a["price"], a["price2"]))
        return cur > hi or cur < lo
    if k == "trend":
        lvl = trend_level(a["line"], now)
        if lvl is None or prev is None:
            return False
        prev_lvl = trend_level(a["line"], prev_t if prev_t is not None else now)
        if prev_lvl is None:
            prev_lvl = lvl
        return (prev - prev_lvl) * (cur - lvl) < 0 or (cur == lvl and prev != prev_lvl)
    return False


def ema_series(values, n):
    k = 2 / (n + 1)
    out, prev = [], None
    for v in values:
        prev = v if prev is None else v * k + prev * (1 - k)
        out.append(prev)
    return out


def ema_cross_dir(closes, fast, slow):
    """'up' / 'down' if EMA(fast) crossed EMA(slow) on the last close, else None."""
    if len(closes) < slow + 2:
        return None
    f, s = ema_series(closes, fast), ema_series(closes, slow)
    d0, d1 = f[-2] - s[-2], f[-1] - s[-1]
    if d0 <= 0 < d1:
        return "up"
    if d0 >= 0 > d1:
        return "down"
    return None


def _study_cond(c):
    if not isinstance(c, dict):
        raise ValueError("cond required")
    op = c.get("op", "signal")
    if op not in STUDY_OPS:
        raise ValueError(f"cond.op must be one of {STUDY_OPS}")
    col = int(c["col"])
    if not 1 <= col <= 500:
        raise ValueError("bad cond.col")
    ref = c.get("ref", "close")
    if ref not in ("close", "value"):
        raise ValueError("cond.ref must be close or value")
    out = {"col": col, "op": op, "ref": ref, "title": str(c.get("title") or "")[:120]}
    if op != "signal" and ref == "value":
        out["value"] = float(c.get("value") or 0)
    return out


class RepaintBlocked(ValueError):
    """Trade signals refused: the indicator's repaint check found the plots this alert uses change after the close."""


def alert_cols(a):
    """Plot columns a study alert depends on: the one it fires on and those its stop / target come from."""
    cols = {int(a["cond"]["col"])} if a.get("cond") else set()
    r = a.get("risk") or {}
    for side in ("sl", "tp"):
        if r.get(side + "_mode") == "plot" and r.get(side) is not None:
            cols.add(int(r[side]))
    return sorted(cols)


def _risk(d, kind):
    r = sig_mod.clean_risk(d)
    if r and kind != "study" and "plot" in (r["sl_mode"], r["tp_mode"]):
        raise ValueError("stop / target from a plot needs an indicator alert")
    return r


# ------------------------------------------------------------------ notifications
def notify_channels():
    return {
        "telegram": bool(SECRETS.get("telegram_bot_token") and SECRETS.get("telegram_chat_id")),
        "discord": bool(SECRETS.get("discord_webhook_url")),
    }


def send_external(text):
    """Telegram + Discord, best effort, never raises."""
    token, chat = SECRETS.get("telegram_bot_token"), SECRETS.get("telegram_chat_id")
    if token and chat:
        try:
            requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                          json={"chat_id": chat, "text": text}, timeout=10)
        except Exception as e:
            log.warning("telegram failed: %s", e)
    hook = SECRETS.get("discord_webhook_url")
    if hook:
        try:
            requests.post(hook, json={"content": text}, timeout=10)
        except Exception as e:
            log.warning("discord failed: %s", e)


def describe(a):
    k = a.get("kind", "price")
    if k == "price":
        return {"cross": "crosses", "above": "rises above", "below": "falls below"}[a["op"]] + f" {a['price']:g}"
    if k == "range":
        lo, hi = sorted((a["price"], a["price2"]))
        return f"leaves range {lo:g} – {hi:g}"
    if k == "trend":
        return "crosses trend line"
    if k == "strategy":
        return f"{a['name']} ({a['interval']})"
    if k == "study":
        c = a["cond"]
        title = c.get("title") or f"plot {c['col']}"
        if c["op"] == "signal":
            what = f"{title} signal"
        else:
            way = {"cross": "crosses", "cross_up": "crosses above", "cross_down": "crosses below"}[c["op"]]
            what = f"price {way} {title}" if c.get("ref", "close") == "close" else f"{title} {way} {c.get('value', 0):g}"
        return f"{a.get('name') or a['study']['id']}: {what} ({a['interval']})"
    return f"EMA{a['fast']} crosses {'above' if a['direction'] == 'up' else 'below' if a['direction'] == 'down' else ''} EMA{a['slow']} ({a['interval']})".replace("  ", " ")


# ------------------------------------------------------------------ engine
class AlertEngine:
    def __init__(self, path, get_user, broadcast, signals=None):
        self.store = JsonStore(path, [])
        self.get_user = get_user
        self.broadcast = broadcast  # callable(dict), thread-safe
        self.signals = signals      # signals.SignalBus or None
        # (symbol, interval, study, cols) -> reason or None: refuses trade signals from a repainting indicator
        self.repaint_gate = None
        self.lock = threading.RLock()
        self.last_price = {}
        self.quote_watchers = {}  # symbol -> TradingViewWs
        self.bar_watchers = {}    # (symbol, interval) -> TradingViewWs
        self._closed_count = {}
        self.study_watchers = {}  # watcher key -> (StudyWatcher, listener)
        for a in self.store.data:  # migrate v1 alerts
            a.setdefault("kind", "price")
            a.setdefault("action", "none")
            a.setdefault("expires_s", sig_mod.EXPIRES_DEFAULT)
            a.setdefault("risk", None)

    @property
    def alerts(self):
        return self.store.data

    # ---------------------------------------------------------------- CRUD
    def list(self, symbol=None):
        with self.lock:
            return [dict(a) for a in self.alerts if not symbol or a["symbol"] == symbol]

    def repaint_block(self, a):
        """Why this alert's trade signals must not be sent (its indicator repaints), or None."""
        if a.get("kind") != "study" or a.get("action", "none") == "none" or a.get("allow_repaint") \
                or not self.repaint_gate:
            return None
        try:
            return self.repaint_gate(a["symbol"], a["interval"], a["study"], alert_cols(a))
        except Exception:
            log.exception("repaint gate failed")
            return None

    def create(self, symbol, kind="price", **f):
        if kind not in KINDS:
            raise ValueError(f"kind must be one of {KINDS}")
        a = {"id": uuid.uuid4().hex[:10], "symbol": symbol.upper(), "kind": kind,
             "note": f.get("note") or "", "repeat": bool(f.get("repeat")), "active": True,
             "created": time.time(), "triggered_at": None, "trigger_count": 0,
             "drawing_id": f.get("drawing_id"),
             "action": "none" if kind == "strategy" else sig_mod.valid_action(f.get("action")),
             "expires_s": sig_mod.clamp_expires(f.get("expires_s")), "risk": _risk(f.get("risk"), kind)}
        if kind == "price":
            if f.get("op", "cross") not in OPS:
                raise ValueError(f"op must be one of {OPS}")
            a.update(op=f.get("op", "cross"), price=float(f["price"]))
        elif kind == "range":
            a.update(op="exit", price=float(f["price"]), price2=float(f["price2"]))
        elif kind == "trend":
            line = f.get("line") or {}
            a.update(op="cross", line={k: float(line[k]) for k in ("t1", "p1", "t2", "p2")} | {"extend": bool(line.get("extend"))})
            a["price"] = a["line"]["p2"]
        elif kind == "strategy":
            iv = str(f.get("interval") or "1D")
            if not lab.interval_seconds(iv):
                raise ValueError("bad interval")
            params = lab.clean_params(f.get("family"), f.get("params"))
            a.update(op="signal", interval=iv, family=f["family"], params=params, price=0.0,
                     name=lab.label(f["family"], params)[:120],
                     action="auto" if f.get("action") not in (None, "none") else "none", risk=None)
        elif kind == "study":
            a.update(op="signal", interval=str(f.get("interval") or "5"), study=f["study"],
                     name=str(f.get("name") or "")[:120], cond=_study_cond(f.get("cond")), price=0.0,
                     allow_repaint=bool(f.get("allow_repaint")))
            why = self.repaint_block(a)
            if why:
                raise RepaintBlocked(f"{why}. Trade signals from it would not match its backtest; "
                                     "use notify only, or confirm you want to send them anyway")
        else:
            a.update(op="cross", interval=str(f.get("interval") or "5"), fast=int(f.get("fast") or 20),
                     slow=int(f.get("slow") or 50), direction=f.get("direction") or "any", price=0.0)
        with self.lock:
            self.alerts.append(a)
            self.store.save()
        self._sync_watchers()
        self._push_list(a["symbol"])
        return a

    def update(self, alert_id, **fields):
        with self.lock:
            a = next((x for x in self.alerts if x["id"] == alert_id), None)
            if not a:
                raise KeyError(alert_id)
            if fields.get("action") is not None or fields.get("allow_repaint") is not None:
                nxt = dict(a)
                if fields.get("action") is not None:
                    nxt["action"] = (("none" if fields["action"] == "none" else "auto") if a["kind"] == "strategy"
                                     else sig_mod.valid_action(fields["action"]))
                if fields.get("allow_repaint") is not None and a["kind"] == "study":
                    nxt["allow_repaint"] = bool(fields["allow_repaint"])
                if fields.get("risk") is not None:
                    nxt["risk"] = _risk(fields["risk"], a["kind"])
                why = self.repaint_block(nxt)
                if why:
                    raise RepaintBlocked(f"{why}. Keep it notify only, or confirm you want to send signals anyway")
                a["action"] = nxt["action"]
                if "allow_repaint" in nxt:
                    a["allow_repaint"] = nxt["allow_repaint"]
            if fields.get("expires_s") is not None:
                a["expires_s"] = sig_mod.clamp_expires(fields["expires_s"])
            if fields.get("risk") is not None:   # {} clears it
                a["risk"] = _risk(fields["risk"], a["kind"])
            for k in ("price", "price2", "op", "note", "repeat", "active", "line", "direction", "fast", "slow", "interval"):
                if k in fields and fields[k] is not None:
                    v = fields[k]
                    a[k] = float(v) if k in ("price", "price2") else v
            if fields.get("active"):
                a["triggered_at"] = None
            self.store.save()
            out = dict(a)
        self._sync_watchers()
        self._push_list(out["symbol"])
        return out

    def delete(self, alert_id):
        with self.lock:
            a = next((x for x in self.alerts if x["id"] == alert_id), None)
            self.store.data = [x for x in self.alerts if x["id"] != alert_id]
            self.store.save()
        self._sync_watchers()
        if a:
            self._push_list(a["symbol"])

    def _push_list(self, symbol):
        self.broadcast({"type": "alerts", "symbol": symbol, "alerts": self.list(symbol)})

    # ---------------------------------------------------------------- watchers
    def start(self):
        session_listeners.append(self._reauth)
        self._sync_watchers()

    def _reauth(self, sid, sign, user):
        with self.lock:
            for tv in [*self.quote_watchers.values(), *self.bar_watchers.values()]:
                tv.reauth(sid, sign, user)

    def watchers_info(self):
        return {"quotes": {s: w.status for s, w in self.quote_watchers.items()},
                "bars": {f"{s}|{i}": w.status for (s, i), w in self.bar_watchers.items()},
                "studies": {k: w.status for k, (w, _) in self.study_watchers.items()}}

    def _spawn(self, symbol, target, args, kwargs, name):
        sid, sign = session_cookies()
        tv = TradingViewWs(symbol, "", session_id=sid, session_sign=sign, user=self.get_user())
        threading.Thread(target=getattr(tv, target), args=args, kwargs=kwargs, daemon=True, name=name).start()
        return tv

    def _sync_watchers(self):
        with self.lock:
            active = [a for a in self.alerts if a["active"]]
            want_q = {a["symbol"] for a in active
                      if a["kind"] not in BAR_KINDS or a.get("action", "none") != "none"}
            want_b = {(a["symbol"], a["interval"]) for a in active if a["kind"] in ("ema_cross", "strategy")}
            for sym in list(self.quote_watchers):
                if sym not in want_q:
                    self.quote_watchers.pop(sym).stop()
            for key in list(self.bar_watchers):
                if key not in want_b:
                    self.bar_watchers.pop(key).stop()
            for sym in want_q - set(self.quote_watchers):
                try:
                    self.quote_watchers[sym] = self._spawn(sym, "realtime_quote", (self._on_quote,),
                                                           {"fields": ["lp", "lp_time", "description", "update_mode"]},
                                                           f"alert:{sym}")
                    log.info("watching quotes %s", sym)
                except Exception as e:
                    log.error("cannot watch %s: %s", sym, e)
            for sym, iv in want_b - set(self.bar_watchers):
                try:
                    self.bar_watchers[(sym, iv)] = self._spawn(
                        sym, "realtime_bar_chart", (iv, lab.LIVE_BARS, lambda d, s=sym, i=iv: self._on_bars(s, i, d)), {},
                        f"alert:{sym}:{iv}")
                    log.info("watching bars %s %s", sym, iv)
                except Exception as e:
                    log.error("cannot watch %s %s: %s", sym, iv, e)
            want_s = {}
            for a in active:
                if a["kind"] == "study":
                    want_s[studywatch.watcher_key(a["symbol"], a["interval"], a["study"])] = a
            for key in list(self.study_watchers):
                if key not in want_s:
                    w, fn = self.study_watchers.pop(key)
                    studywatch.release(w, fn)
            for key in set(want_s) - set(self.study_watchers):
                a = want_s[key]
                fn = (lambda ev, k=key: self._on_study(k, ev))
                try:
                    self.study_watchers[key] = (studywatch.acquire(a["symbol"], a["interval"], a["study"], fn), fn)
                except Exception as e:
                    log.error("cannot watch study %s: %s", key, e)

    def _fire_many(self, sym, fired, price, desc="", ctx=None):
        for a in fired:
            self._fire(a, price, desc, ctx)
        if fired:
            self._sync_watchers()
            self._push_list(sym)

    def _mark(self, a, now, cooldown=True):
        if cooldown and a["repeat"] and a["triggered_at"] and now - a["triggered_at"] < REPEAT_COOLDOWN:
            return False
        a["triggered_at"] = now
        a["trigger_count"] = a.get("trigger_count", 0) + 1
        if not a["repeat"]:
            a["active"] = False
        return True

    def _on_quote(self, q):
        sym, price = q.get("symbol"), q.get("lp")
        if self.signals and sym and "update_mode" in q:
            self.signals.set_mode(sym, q.get("update_mode"))
        if price is None or "lp" not in q.get("changed", []):
            return
        now = time.time()
        prev, prev_t = self.last_price.get(sym, (None, None))
        self.last_price[sym] = (price, now)
        fired = []
        with self.lock:
            for a in self.alerts:
                if a["symbol"] == sym and a["active"] and a["kind"] not in BAR_KINDS \
                        and price_hit(a, prev, price, now, prev_t) and self._mark(a, now):
                    fired.append(dict(a))
            if fired:
                self.store.save()
        self._fire_many(sym, fired, price, q.get("description") or "")

    def _on_bars(self, sym, interval, datas):
        closed = datas[:-1]
        if not closed:
            return
        key = (sym, interval)
        last = closed[-1]["datetime"]
        with self.lock:
            # only evaluate when a NEWER bar has closed. The bar count is no guide: the series keeps a rolling
            # window and its length goes back and forth (999 / 1000), which made the same bar fire twice.
            prev = self._closed_count.get(key)
            self._closed_count[key] = max(prev or last, last)
            if prev is None:
                # first data for this series: a new strategy alert takes the last bar that closed BEFORE it
                # existed as its starting point, so the very next close is acted on (a daily strategy would
                # otherwise skip a whole session). Alerts that already have a last_bar keep it: a bar that
                # closed while the app was off is never traded late.
                primed = False
                for a in self.alerts:
                    if a["kind"] == "strategy" and a["active"] and a["symbol"] == sym and a["interval"] == interval \
                            and a.get("last_bar") is None:
                        a["last_bar"] = int(last)
                        primed = True
                if primed:
                    self.store.save()
                return
            if last <= prev:
                return
        closes = [b["close"] for b in closed]
        now = time.time()
        fired, strat = [], []
        with self.lock:
            for a in self.alerts:
                if a["symbol"] != sym or not a["active"] or a["interval"] != interval:
                    continue
                if a["kind"] == "strategy":
                    strat.append(dict(a))
                    continue
                if a["kind"] != "ema_cross":
                    continue
                d = ema_cross_dir(closes, a["fast"], a["slow"])
                if d and (a["direction"] in ("any", d)) and self._mark(a, now):
                    fired.append(dict(a))
            if fired:
                self.store.save()
        bar_time = int(closed[-1]["datetime"]) if closed and "datetime" in closed[-1] else None
        self._fire_many(sym, fired, closes[-1] if closes else 0, ctx={"bar_time": bar_time})
        for a in strat:
            self._on_strategy(a, closed, bar_time, now)

    def _on_strategy(self, a, closed, bar_time, now):
        """A strategy alert on a newly closed bar: fire once per position change, with the strategy's levels.

        ``last_bar`` is stored with the alert: a bar is acted on once, also across restarts, and the first bar an
        alert sees (just created, or the app just started after a long pause) only sets it - a bar that closed
        before the alert was watching is never traded late."""
        with self.lock:
            live = next((x for x in self.alerts if x["id"] == a["id"]), None)
            if not live or not live["active"] or bar_time is None:
                return
            seen = live.get("last_bar")
            if seen is not None and bar_time <= seen:
                return
            live["last_bar"] = bar_time
            self.store.save()
            if seen is None:
                return
        try:
            acts = lab.live_actions(closed, a["interval"], a["family"], a["params"])
        except Exception:
            log.exception("strategy alert %s", a["id"])
            return
        if not acts:
            return
        with self.lock:
            live = next((x for x in self.alerts if x["id"] == a["id"]), None)
            if not live or not live["active"]:
                return
            live["triggered_at"] = now
            live["trigger_count"] = live.get("trigger_count", 0) + len(acts)
            live["position"] = {"buy": "long", "sell": "short"}.get(acts[-1]["action"], "flat")
            self.store.save()
        for s in acts:
            one = {**a, "action": s["action"] if a.get("action") == "auto" else "none", "risk": None}
            self._fire(one, s["price"], ctx={"bar_time": bar_time, "levels": (s["sl"], s["tp"])},
                       what=s["action"].replace("_", " "))
        self._push_list(a["symbol"])

    def _on_study(self, key, ev):
        if "error" in ev or "row" not in ev:
            return
        now = time.time()
        fired = []
        sym = None
        with self.lock:
            for a in self.alerts:
                if a["kind"] != "study" or not a["active"] or \
                        studywatch.watcher_key(a["symbol"], a["interval"], a["study"]) != key:
                    continue
                sym = a["symbol"]
                # one bar = one trigger at most, so no time-based cooldown
                if studywatch.study_hit(a["cond"], ev["row"], ev["prev"], ev["close"], ev["prev_close"]) \
                        and self._mark(a, now, cooldown=False):
                    fired.append(dict(a))
            if fired:
                self.store.save()
        if sym:
            self._fire_many(sym, fired, ev["close"],
                            ctx={"bar_time": int(ev["time"]), "plots": sig_mod.plots_of(ev["row"])})

    def _fire(self, a, price, desc="", ctx=None, what=None):
        text = f"🔔 {a['symbol']} {describe(a)}{' → ' + what.upper() if what else ''} — price {price:g}"
        if a["note"]:
            text += f"\n{a['note']}"
        action = a.get("action", "none")
        why = self.repaint_block(a) if self.signals and action != "none" else None
        if why:  # a repaint check finished after the alert was made: notify, do not trade
            text += f"\n⛔ {action.replace('_', ' ').upper()} signal not sent: {why}"
        elif self.signals and action != "none":
            try:
                status, reason = self.signals.emit(a, price, ctx, describe(a))
                label = action.replace("_", " ").upper()
                text += f"\n→ {label} signal sent" if status == "queued" else f"\n⛔ {label} signal not sent: {reason}"
            except Exception:
                log.exception("signal emit failed")
        log.info("ALERT %s", text.replace("\n", " | "))
        self.broadcast({"type": "alert_fired", "alert": a, "price": price, "text": text})
        threading.Thread(target=send_external, args=(text,), daemon=True).start()
