"""Signal statistics: what the logged signals would have done, replayed on TradingView bars.

Every buy / sell / close_* signal in signals.db (test signals excluded, blocked ones included: a blocked
signal is still the strategy's signal) is replayed per symbol the way the sample EA trades with its
default inputs:

  * buy closes an open short first, sell closes an open long (InpCloseOpposite)
  * a buy while a long is open (sell while short) is skipped (InpOnePosition)
  * close_long / close_short / close_all close at the signal's price
  * the stop / target (sl / tp) are checked on every bar after the signal's price_time; a bar that touches
    both counts as the stop (it cannot be known which came first), unless it opened through the target;
    a gap through a level exits at the bar's open

Per trade: exit reason (tp | sl | reverse | close | open | no_data), points, R (points / initial risk when
the signal had a stop), MFE / MAE (best / worst excursion before the exit). ``aggregate`` turns trades into
win rate, average R, profit factor, max drawdown in R ...

This is the TradingView side only. The broker's fills (spread, slippage, basis) are in signals.summarize.
"""

import bisect
import logging
import math
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from .signals import interval_seconds

log = logging.getLogger("sigstats")

LADDER = ("1", "5", "15", "60", "240", "1D")
MAX_BARS = 5000           # bars one series request returns
CACHE_S = 120
CLOSES = {"close_long": ("long",), "close_short": ("short",), "close_all": ("long", "short")}


# ------------------------------------------------------------------ pure (unit tested)
def event_time(sig):
    return sig.get("price_time") or sig["created_at"]


def pick_interval(signals, now, max_bars=MAX_BARS):
    """Finest bar interval that is no coarser than needed for the signals and covers the oldest one."""
    secs = [interval_seconds(s.get("interval")) for s in signals]
    finest = min([x for x in secs if x] or [300])
    span = now - min(event_time(s) for s in signals)
    for iv in LADDER:
        s = interval_seconds(iv)
        if s >= min(finest, 86400) and span / s + 20 <= max_bars:
            return iv, min(max_bars, int(span / s) + 50)
    return "1D", max_bars


def _r(x, d=6):
    return None if x is None else round(x, d)


class _Pos:
    def __init__(self, sig, side, t0):
        self.sig, self.side, self.t0 = sig, side, t0
        self.k = 1 if side == "long" else -1
        self.entry = float(sig["price"])
        self.sl, self.tp = sig.get("sl"), sig.get("tp")
        self.risk = abs(self.entry - self.sl) if self.sl else None
        self.mfe = self.mae = 0.0
        self.bars = 0
        self.ambiguous = False
        self.last = None   # last close seen

    def bar(self, b):
        """Apply one bar. Returns (exit_price, reason) when the stop or the target is hit."""
        k, op, hi, lo = self.k, b["open"], b["high"], b["low"]
        self.bars += 1
        self.last = b["close"]
        best, worst = (hi, lo) if k > 0 else (lo, hi)
        sl_hit = self.sl is not None and k * (worst - self.sl) <= 0
        tp_hit = self.tp is not None and k * (best - self.tp) >= 0
        if tp_hit and (not sl_hit or k * (op - self.tp) >= 0):
            ex = op if k * (op - self.tp) > 0 else self.tp
            self.mfe = max(self.mfe, k * (ex - self.entry))
            return ex, "tp"
        if sl_hit:
            self.ambiguous = tp_hit
            ex = op if k * (op - self.sl) < 0 else self.sl
            self.mae = max(self.mae, -k * (ex - self.entry))
            return ex, "sl"
        self.mfe = max(self.mfe, k * (best - self.entry))
        self.mae = max(self.mae, -k * (worst - self.entry))
        return None

    def result(self, exit_price, reason, t1):
        pts = self.k * (exit_price - self.entry) if exit_price is not None else None
        r = (lambda x: _r(x / self.risk, 3)) if self.risk else (lambda x: None)
        src = self.sig.get("source") or {}
        return {"id": self.sig["id"], "symbol": self.sig["symbol"], "side": self.side,
                "alert_id": src.get("alert_id"), "name": src.get("name") or "", "interval": self.sig.get("interval"),
                "entry": self.entry, "t0": self.t0, "sl": self.sl, "tp": self.tp,
                "exit": exit_price, "t1": t1, "reason": reason, "ambiguous": self.ambiguous,
                "pts": _r(pts), "r": r(pts) if pts is not None else None,
                "mfe": _r(self.mfe), "mae": _r(self.mae), "mfe_r": r(self.mfe), "mae_r": r(self.mae), "bars": self.bars}


def simulate(signals, bars, iv_s):
    """Signals of ONE symbol + its bars (ascending {datetime, open, high, low, close}) -> (trades, skipped).

    A bar is used for a position when it starts at/after the entry's price_time and ends before the next
    signal's price_time (bar-close signals line up exactly; an intrabar price alert skips the rest of its bar).
    """
    times = [b["datetime"] for b in bars]
    evs = sorted((s for s in signals if s.get("action") in ("buy", "sell", *CLOSES) and not s.get("test")),
                 key=event_time)
    trades, skipped, pos = [], 0, None

    def walk(p, end):
        i = bisect.bisect_left(times, p.t0)
        p_i = getattr(p, "i", i)
        i = max(i, p_i)
        while i < len(bars) and bars[i]["datetime"] + iv_s <= end:
            hit = p.bar(bars[i])
            i += 1
            if hit:
                p.i = i
                return p.result(hit[0], hit[1], bars[i - 1]["datetime"] + iv_s)
        p.i = i
        return None

    def covered(t):
        return bool(bars) and bars[0]["datetime"] <= t

    for s in evs:
        t = event_time(s)
        if pos:
            done = walk(pos, t)
            if done:
                trades.append(done)
                pos = None
        a = s["action"]
        side = {"buy": "long", "sell": "short"}.get(a)
        if pos and (pos.side in CLOSES.get(a, ()) or (side and side != pos.side)):
            trades.append(pos.result(float(s["price"]), "close" if a in CLOSES else "reverse", t))
            pos = None
        if not side:
            continue
        if pos:
            skipped += 1
            continue
        pos = _Pos(s, side, t)
        if not covered(t):
            trades.append(pos.result(None, "no_data", None))
            pos = None
    if pos:
        done = walk(pos, math.inf)
        trades.append(done or pos.result(pos.last, "open", None))
    return trades, skipped


def _mean(xs, d=3):
    xs = [x for x in xs if x is not None]
    return round(sum(xs) / len(xs), d) if xs else None


def aggregate(trades):
    """Trades -> win rate, R, profit factor, max drawdown in R. Open trades count only in ``open``."""
    closed = [t for t in trades if t["reason"] not in ("open", "no_data")]
    wins = [t for t in closed if (t["pts"] or 0) > 0]
    losses = [t for t in closed if (t["pts"] or 0) < 0]
    rs = [t["r"] for t in closed if t["r"] is not None]
    gain, loss = sum(r for r in rs if r > 0), -sum(r for r in rs if r < 0)
    eq = peak = dd = 0.0
    for t in sorted((t for t in closed if t["r"] is not None), key=lambda t: t["t1"] or 0):
        eq += t["r"]
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
    return {
        "trades": len(trades), "closed": len(closed), "open": sum(t["reason"] == "open" for t in trades),
        "no_data": sum(t["reason"] == "no_data" for t in trades),
        "wins": len(wins), "losses": len(losses),
        "win_rate": round(len(wins) / len(closed), 4) if closed else None,
        "with_r": len(rs), "avg_r": _mean(rs), "sum_r": round(sum(rs), 3) if rs else None,
        "profit_factor": round(gain / loss, 3) if loss else None,
        "max_dd_r": round(dd, 3) if rs else None,
        "avg_mfe_r": _mean([t["mfe_r"] for t in closed]), "avg_mae_r": _mean([t["mae_r"] for t in closed]),
        "tp": sum(t["reason"] == "tp" for t in closed), "sl": sum(t["reason"] == "sl" for t in closed),
        "ambiguous": sum(t["ambiguous"] for t in closed), "avg_bars": _mean([t["bars"] for t in closed], 1),
    }


def group_stats(trades, key):
    out = {}
    for t in trades:
        out.setdefault(key(t), []).append(t)
    return out


def build_stats(signals, bars_for, now):
    """All signals -> {"overall", "by_alert", "by_symbol", "trades", "skipped", "errors"}.

    ``bars_for(symbol, interval, count)`` returns ascending bars (raises on failure).
    """
    by_sym = {}
    for s in signals:
        if not s.get("test") and s.get("action") in ("buy", "sell", *CLOSES):
            by_sym.setdefault(s["symbol"], []).append(s)
    trades, skipped, errors, ivs = [], 0, {}, {}

    def one(sym):
        sigs = by_sym[sym]
        iv, n = pick_interval(sigs, now)
        return sym, iv, bars_for(sym, iv, n)

    with ThreadPoolExecutor(max_workers=4) as ex:
        futs = {ex.submit(one, sym): sym for sym in by_sym}
    for f, sym in futs.items():
        try:
            _, iv, bars = f.result()
        except Exception as e:
            errors[sym] = str(e)[:200]
            continue
        ivs[sym] = iv
        tr, sk = simulate(by_sym[sym], bars, interval_seconds(iv))
        for t in tr:
            t["eval_interval"] = iv
        trades += tr
        skipped += sk
    trades.sort(key=lambda t: t["t0"], reverse=True)
    by_alert = []
    for aid, ts in group_stats(trades, lambda t: (t["alert_id"], t["symbol"])).items():
        st = aggregate(ts)
        st.update(alert_id=aid[0], symbol=aid[1], name=ts[0]["name"],
                  sum_pts=round(sum(t["pts"] or 0 for t in ts if t["reason"] not in ("open", "no_data")), 6))
        by_alert.append(st)
    by_alert.sort(key=lambda x: -x["trades"])
    by_symbol = {}
    for sym, ts in group_stats(trades, lambda t: t["symbol"]).items():
        st = aggregate(ts)
        st["sum_pts"] = round(sum(t["pts"] or 0 for t in ts if t["reason"] not in ("open", "no_data")), 6)
        st["interval"] = ivs.get(sym)
        by_symbol[sym] = st
    return {"overall": aggregate(trades), "by_alert": by_alert, "by_symbol": by_symbol,
            "trades": trades, "skipped": skipped, "errors": errors, "at": now}


# ------------------------------------------------------------------ bars from TradingView (one-off connection)
_cache, _cache_lock = {}, threading.Lock()


def fetch_bars(symbol, interval, count, timeout=30, settle=1.5):
    from .core import get_user, session_cookies   # first: puts src/ on sys.path

    from tradingview_ws import TradingViewWs

    key = (symbol, interval)
    with _cache_lock:
        hit = _cache.get(key)
        if hit and time.time() - hit[0] < CACHE_S and hit[1] >= count:
            return hit[2]
    sid, sign = session_cookies()
    tv = TradingViewWs(symbol, "", session_id=sid, session_sign=sign, user=get_user(), reconnect=False)
    st = {"last": None, "err": None, "bars": []}

    def cb(datas):   # live ticks keep calling back: "settled" = the bar count stopped growing
        if len(datas) != len(st["bars"]):
            st["last"] = time.time()
        st["bars"] = list(datas)

    def run():
        try:
            tv.realtime_bar_chart(interval, int(count), cb)
        except Exception as e:
            st["err"] = e

    th = threading.Thread(target=run, daemon=True, name=f"stats:{symbol}")
    th.start()
    deadline = time.time() + timeout
    try:
        while time.time() < deadline and th.is_alive():
            if st["last"] and (len(st["bars"]) >= count or time.time() - st["last"] > settle):
                break
            time.sleep(0.2)
    finally:
        tv.stop()
    if not st["bars"]:
        raise RuntimeError(str(st["err"] or "TradingView sent no bars"))
    with _cache_lock:
        _cache[key] = (time.time(), count, st["bars"])
    return st["bars"]
