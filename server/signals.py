"""Signal out: turn fired alerts into structured trade signals for the user's own receiver.

The app never places orders. An alert with an ``action`` (buy / sell / close_*) becomes a signal that is
written to <data dir>/signals.db and delivered to the user's own receiver(s):

  webhook  POST to a URL (an EA, a NinjaScript strategy, a bridge service), HMAC-signed, retried
  file     one JSON file per signal in <file_dir>/tvws/inbox/ (MetaTrader 5 "Common/Files" folder) for the
           sample EA in mql5/TvwsSignalReceiver.mq5 - no network, no WebRequest whitelist, survives the EA being off

Whatever receives the signal decides whether and how to trade.

Safety rules
  * off by default; the user must enable it (and accept the disclaimer) in Settings
  * blocked unless the symbol's quotes are realtime (TradingView quote field ``update_mode`` ==
    "streaming"); delayed or not-yet-known data -> status "blocked", still logged and notified
  * every signal has a unique ``id`` (receivers de-duplicate on it) and an ``expires_at``: retries
    stop there and receivers must drop stale signals
  * body signed with HMAC-SHA256: header ``X-TVWS-Signature: sha256=<hex of hmac(secret, raw body)>``

Schema v1 (webhook body)::

    {"v": 1, "id": "<uuid4 hex>", "test": false, "symbol": "CME_MINI:ES1!", "root": "ES",
     "interval": "5", "action": "buy", "price": 5321.25, "bar_time": 1733130000,
     "created_at": 1733130301.2, "expires_at": 1733130421.2, "data_mode": "realtime",
     "source": {"alert_id": "…", "kind": "study", "name": "…", "desc": "…"},
     "plots": {"3": 1.0}, "note": "",
     "sl": 5311.25, "tp": 5341.25, "price_time": 1733130300}

``sl`` / ``tp`` (optional, null = none) are price levels on the TradingView symbol, from the alert's ``risk``
settings (points, %, a study plot, or TP as a multiple of the stop). ``price_time`` is when ``price`` was the
market price (bar close for bar-based alerts). A receiver on another instrument (ES signal -> US500 CFD) moves
both levels by the basis at ``price_time``: broker_level = level + (broker mid at price_time - price).
"""

import hashlib
import hmac
import glob
import ipaddress
import json
import logging
import os
import queue
import re
import secrets
import sqlite3
import threading
import time
import uuid
from urllib.parse import urlsplit

import requests

log = logging.getLogger("signals")

VERSION = 1
ACTIONS = ("none", "buy", "sell", "close_long", "close_short", "close_all")
EXPIRES_DEFAULT = 120
EXPIRES_MIN, EXPIRES_MAX = 10, 3600
RETRY_DELAYS = (2, 10, 30)  # seconds before attempt 2, 3, 4
TIMEOUT = 5
MAX_PLOTS = 64


# ------------------------------------------------------------------ pure helpers (unit tested)
def data_mode(update_mode):
    """TradingView quote ``update_mode`` -> realtime | delayed | unknown."""
    if not update_mode:
        return "unknown"
    if update_mode == "streaming":
        return "realtime"
    if str(update_mode).startswith("delayed"):
        return "delayed"
    return "unknown"


def block_reason(mode, enabled):
    """None = allowed, else why the signal is not sent."""
    if not enabled:
        return "disabled"
    if mode == "delayed":
        return "delayed_data"
    if mode != "realtime":
        return "unknown_data"
    return None


def root_of(symbol):
    """'CME_MINI:ES1!' -> 'ES', 'CME:MESZ2026' -> 'MES', 'OANDA:XAUUSD' -> 'XAUUSD'."""
    s = symbol.split(":")[-1]
    m = re.fullmatch(r"([A-Z0-9]+?)\d+!", s)
    if m:
        return m.group(1)
    m = re.fullmatch(r"([A-Z]+)[FGHJKMNQUVXZ](?:\d{2}|\d{4})", s)  # ESZ26 / ESZ2026, not SPX500 / NDX100
    if m:
        return m.group(1)
    return s


def clamp_expires(v):
    try:
        v = int(v)
    except (TypeError, ValueError):
        return EXPIRES_DEFAULT
    return max(EXPIRES_MIN, min(EXPIRES_MAX, v))


SL_MODES = ("none", "points", "pct", "plot")
TP_MODES = ("none", "points", "pct", "r", "plot")


def clean_risk(d):
    """Alert ``risk`` settings -> a clean dict, or None for no stop / no target.

    sl_mode  points: sl = price -/+ sl   pct: sl% of price   plot: value of study plot column sl
    tp_mode  same, plus r: tp at tp x the stop distance (needs a stop)
    """
    if not d:
        return None
    if not isinstance(d, dict):
        raise ValueError("risk must be an object")
    out = {}
    for side, modes in (("sl", SL_MODES), ("tp", TP_MODES)):
        mode = d.get(side + "_mode") or "none"
        if mode not in modes:
            raise ValueError(f"{side}_mode must be one of {modes}")
        out[side + "_mode"] = mode
        if mode == "none":
            continue
        try:
            v = float(d.get(side))
        except (TypeError, ValueError):
            raise ValueError(f"{side} must be a number")
        if mode == "plot":
            if v != int(v) or not 1 <= v <= 500:
                raise ValueError(f"{side}: bad plot column")
            v = int(v)
            out[side + "_title"] = str(d.get(side + "_title") or "")[:120]
        elif not 0 < v < 1e9 or (mode == "pct" and v >= 100) or (mode == "r" and v > 100):
            raise ValueError(f"{side} out of range")
        out[side] = v
    if out["tp_mode"] == "r" and out["sl_mode"] == "none":
        raise ValueError("a target in R needs a stop")
    if out["sl_mode"] == "none" and out["tp_mode"] == "none":
        return None
    return out


def compute_levels(action, price, risk, plots=None):
    """(sl, tp) price levels on the signal's own symbol, None = not set. ValueError when a level cannot be
    computed or is on the wrong side of the price (a buy's stop must be below it): the signal is then blocked,
    never sent without the stop the user asked for."""
    side = {"buy": 1, "sell": -1}.get(action)
    if not side or not risk:
        return None, None
    plots = plots or {}

    def level(which):
        mode = risk.get(which + "_mode", "none")
        v = risk.get(which)
        if mode == "none":
            return None
        if mode == "plot":
            x = plots.get(str(v))
            if x is None:
                raise ValueError(f"{which}: plot {risk.get(which + '_title') or v} has no value on this bar")
            return float(x)
        sign = -side if which == "sl" else side
        if mode == "points":
            return price + sign * v
        if mode == "pct":
            return price * (1 + sign * v / 100)
        return None  # r: below

    if not price or price <= 0:
        raise ValueError("no price to place the stop from")
    sl, tp = level("sl"), level("tp")
    if risk.get("tp_mode") == "r":
        tp = price + side * risk["tp"] * abs(price - sl)
    if sl is not None and (sl - price) * side >= 0:
        raise ValueError(f"stop {sl:g} is not {'below' if side > 0 else 'above'} price {price:g}")
    if tp is not None and (tp - price) * side <= 0:
        raise ValueError(f"target {tp:g} is not {'above' if side > 0 else 'below'} price {price:g}")
    r = lambda x: None if x is None else round(x, 10)
    return r(sl), r(tp)


_IV_RE = re.compile(r"(\d*)([SHDWM]?)")


def interval_seconds(iv):
    """TradingView interval -> seconds: '5' -> 300, '1H'/'60' -> 3600, 'D' -> 86400, '30S' -> 30. None if unknown."""
    m = _IV_RE.fullmatch(str(iv or ""))
    if not m or not (m.group(1) or m.group(2)):
        return None
    n = int(m.group(1) or 1)
    unit = {"": 60, "S": 1, "H": 3600, "D": 86400, "W": 604800, "M": None}[m.group(2)]
    return n * unit if unit and n else None


def price_time(ctx, interval, now):
    """When the signal's price was the market price: the bar's close for bar-based alerts, else now."""
    bt = (ctx or {}).get("bar_time")
    secs = interval_seconds(interval)
    if bt and secs:
        return min(round(now, 3), bt + secs)
    return round(now, 3)


def valid_action(v):
    v = v or "none"
    if v not in ACTIONS:
        raise ValueError(f"action must be one of {ACTIONS}")
    return v


def check_webhook_url(url):
    """https anywhere; plain http only to this machine (a bridge running next to the app)."""
    if len(url) > 2000:
        raise ValueError("webhook URL is too long")
    try:
        u = urlsplit(url)
        host = u.hostname
    except ValueError:
        raise ValueError("webhook URL is not a valid URL")
    if not host or u.username or u.password:
        raise ValueError("webhook URL must be https://host/… (no user:password@)")
    if u.scheme == "https":
        return url
    if u.scheme == "http":
        loop = host == "localhost"
        try:
            loop = loop or ipaddress.ip_address(host).is_loopback
        except ValueError:
            pass
        if loop:
            return url
        raise ValueError("plain http:// is only allowed to localhost / 127.0.0.1 - use https://")
    raise ValueError("webhook URL must start with https://")


FILE_SUBDIR = ("tvws", "inbox")


def check_file_dir(path):
    """The folder the receiver watches (MT5: Terminal/Common/Files). Must exist; tvws/inbox is created in it."""
    path = os.path.expanduser((path or "").strip())
    if not os.path.isabs(path):
        raise ValueError("file folder must be an absolute path")
    if not os.path.isdir(path):
        raise ValueError(f"folder does not exist: {path}")
    return os.path.normpath(path)


def suggested_file_dirs():
    """MetaTrader 5 'Common\\Files' folders found on this machine (Windows, or MT5 for macOS under Wine)."""
    pats = []
    appdata = os.getenv("APPDATA")
    if appdata:
        pats.append(os.path.join(appdata, "MetaQuotes", "Terminal", "Common", "Files"))
    home = os.path.expanduser("~")
    pats.append(os.path.join(home, "Library", "Application Support", "net.metaquotes.wine.metatrader5", "drive_c",
                             "users", "*", "AppData", "Roaming", "MetaQuotes", "Terminal", "Common", "Files"))
    pats.append(os.path.join(home, ".wine", "drive_c", "users", "*", "AppData", "Roaming", "MetaQuotes", "Terminal",
                             "Common", "Files"))
    out = []
    for p in pats:
        out += [d for d in glob.glob(p) if os.path.isdir(d)]
    return sorted(set(out))


def write_signal_file(file_dir, sig):
    """Atomic: write <id>.tmp then rename to <ms>_<id>.json so a reader never sees half a file."""
    d = os.path.join(file_dir, *FILE_SUBDIR)
    os.makedirs(d, exist_ok=True)
    name = f"{int(sig['created_at'] * 1000)}_{sig['id']}.json"
    tmp = os.path.join(d, sig["id"] + ".tmp")
    with open(tmp, "wb") as f:
        f.write(encode(sig))  # ASCII (json ensure_ascii) - simple for MQL5 FILE_ANSI
    os.replace(tmp, os.path.join(d, name))
    return os.path.join(d, name)


# ------------------------------------------------------------------ execution reports (receiver -> app)
# The receiver (sample EA) writes one report per handled signal to <file_dir>/tvws/outbox/<signal id>.json:
#   {"v": 1, "id": "<signal id>", "status": "filled", "reason": "", "symbol": "US500", "account": "demo",
#    "bid": 5302.6, "ask": 5303.1, "quote_ms": 1733130301712, "received_at": 1733130302,
#    "fill_price": 5303.6, "fill_ms": 1733130302130, "volume": 0.1, "profit": -0.35, "ticket": 123,
#    "retcode": 10009, "point": 0.1, "tick_size": 0.1, "tick_value": 0.1, "dry_run": false, "ea": "1.20",
#    "sl": 5293.6, "tp": 5323.6, "basis": -18.4, "basis_src": "tick"}
# sl / tp: broker levels the order was sent with (0 = none); basis: what the EA added to the signal's levels,
# measured at the signal's price_time ("tick" history) or at receipt ("now" fallback).
# Times are GMT (unix seconds / ms). The app joins it to the signal to show where the edge goes
# between the TradingView signal and the broker fill (basis, spread, slippage, latency).
OUTBOX_SUBDIR = ("tvws", "outbox")
EXEC_STATUSES = ("filled", "closed", "dry_run", "skipped", "failed", "expired", "test", "nosym", "no_quote")
REPORT_MAX_BYTES = 64 * 1024
_ID_RE = re.compile(r"[0-9a-f]{32}")
_REPORT_NUM = ("bid", "ask", "quote_ms", "received_at", "fill_price", "fill_ms", "volume", "profit", "point",
               "tick_size", "tick_value", "retcode", "ticket", "sl", "tp", "basis")
_REPORT_STR = ("status", "reason", "symbol", "account", "ea", "basis_src")


def parse_report(raw):
    """Bytes of an outbox file -> a clean report dict, or None when it is not one."""
    if len(raw) > REPORT_MAX_BYTES:
        return None
    try:
        d = json.loads(raw.decode("utf-8", "replace").strip().lstrip("﻿"))
    except ValueError:
        return None
    if not isinstance(d, dict) or not _ID_RE.fullmatch(str(d.get("id", ""))):
        return None
    out = {"id": d["id"], "dry_run": bool(d.get("dry_run"))}
    for k in _REPORT_STR:
        v = d.get(k)
        out[k] = str(v)[:200] if v is not None else ""
    if out["status"] not in EXEC_STATUSES:
        return None
    for k in _REPORT_NUM:
        v = d.get(k)
        out[k] = float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and abs(v) < 1e300 else None
    for k in ("bid", "ask", "fill_price", "point", "tick_size", "volume", "sl", "tp"):   # 0 = "not known" / none
        if out[k] is not None and out[k] <= 0:
            out[k] = None
    return out


EXIT_REASONS = ("sl", "tp", "so", "ea", "manual", "other")
_REF_RE = re.compile(r"[0-9a-f]{8}")


def parse_exit(raw):
    """Bytes of an outbox x_<deal>.json (EA 1.30+: a position the EA opened was closed) -> dict, or None.

    ``ref`` is the first 8 chars of the id of the signal that opened the position (the order comment)."""
    if len(raw) > REPORT_MAX_BYTES:
        return None
    try:
        d = json.loads(raw.decode("utf-8", "replace").strip().lstrip("\ufeff"))
    except ValueError:
        return None
    if not isinstance(d, dict) or d.get("event") != "exit" or not _REF_RE.fullmatch(str(d.get("ref", ""))):
        return None
    num = lambda v: float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and abs(v) < 1e300 else None
    deal, price, t = d.get("deal"), num(d.get("price")), num(d.get("time_ms"))
    if not isinstance(deal, int) or isinstance(deal, bool) or deal <= 0 or not price or price <= 0 or not t:
        return None
    side = d.get("side") if d.get("side") in ("long", "short") else None
    reason = d.get("reason") if d.get("reason") in EXIT_REASONS else "other"
    pos = d.get("position")
    return {"ref": d["ref"], "deal": deal, "position": pos if isinstance(pos, int) and not isinstance(pos, bool) else None,
            "symbol": str(d.get("symbol") or "")[:40], "account": str(d.get("account") or "")[:20],
            "ea": str(d.get("ea") or "")[:20], "side": side, "price": price, "time_ms": t,
            "volume": num(d.get("volume")), "profit": num(d.get("profit")), "reason": reason,
            "comment": str(d.get("comment") or "")[:60]}


def exit_metrics(ex, execution):
    """An exit + the execution report of the signal that opened it -> points / R on the broker, and the exit
    price moved back to the TradingView symbol (minus the basis) so it can be drawn on the TradingView chart."""
    out = {"pts": None, "r": None, "tv_price": None}
    k = {"long": 1, "short": -1}.get(ex.get("side"))
    if not execution:
        return out
    fill, sl = execution.get("fill_price"), execution.get("sl")
    if k and fill:
        out["pts"] = round(k * (ex["price"] - fill), 10)
        if sl and abs(fill - sl) > 0:
            out["r"] = round(out["pts"] / abs(fill - sl), 3)
    basis = (execution.get("metrics") or {}).get("basis")
    if basis is not None:
        out["tv_price"] = round(ex["price"] - basis, 10)
    return out


def execution_metrics(sig, rep):
    """Signal (TradingView data) + execution report (broker) -> where the price went.

    basis     broker mid - TradingView price at the signal (e.g. US500 CFD vs ES futures)
    spread    ask - bid at the broker when the receiver got the signal
    slippage  fill vs the quote at receipt, positive = worse for you (buy: fill - ask, sell: bid - fill)
    *_pts     the same in broker points; *_money for the filled volume, in account currency
    latency   receive_s: signal created -> receiver read it; fill_s: signal created -> broker fill
    """
    side = {"buy": 1, "sell": -1}.get(sig.get("action"))
    bid, ask, fill, point = rep.get("bid"), rep.get("ask"), rep.get("fill_price"), rep.get("point")
    created = sig.get("created_at")
    m = {"basis": None, "spread": None, "spread_pts": None, "slippage": None, "slippage_pts": None,
         "slippage_money": None, "receive_s": None, "fill_s": None, "risk_money": None, "risk_pts": None}
    pts = (lambda x: round(x / point, 1)) if point else (lambda x: None)
    if bid and ask:
        m["spread"] = ask - bid
        m["spread_pts"] = pts(ask - bid)
        if sig.get("price"):
            m["basis"] = (bid + ask) / 2 - sig["price"]
    if rep.get("basis") is not None and rep.get("basis_src") == "tick":
        m["basis"] = rep["basis"]   # measured at the signal's own price_time: no drift from latency
    if side and fill and rep["status"] == "filled" and (ask if side > 0 else bid):
        slip = (fill - ask) if side > 0 else (bid - fill)
        m["slippage"] = slip
        m["slippage_pts"] = pts(slip)
        ts, tv, vol = rep.get("tick_size"), rep.get("tick_value"), rep.get("volume")
        if ts and tv and vol:
            m["slippage_money"] = round(slip / ts * tv * vol, 2)
        if rep.get("sl"):
            m["risk_pts"] = pts(abs(fill - rep["sl"]))
            if ts and tv and vol:
                m["risk_money"] = round(abs(fill - rep["sl"]) / ts * tv * vol, 2)
    if created:
        if rep.get("received_at"):
            m["receive_s"] = round(rep["received_at"] - created, 3)
        if rep.get("fill_ms"):
            m["fill_s"] = round(rep["fill_ms"] / 1000 - created, 3)
    return m


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return round(sum(xs) / len(xs), 4) if xs else None


def summarize(items, now=None, report_grace=60):
    """Recent signal rows (SignalLog.list) -> one 'where did the edge go' summary for the UI."""
    now = now or time.time()
    s = {"signals": 0, "blocked": 0, "delivered": 0, "no_report": 0, "by_status": {},
         "filled": 0, "avg_slippage_pts": None, "slippage_money": 0.0, "avg_spread_pts": None,
         "avg_fill_s": None, "avg_receive_s": None, "realized_profit": 0.0, "basis": {},
         "exits": 0, "exit_wins": 0, "avg_exit_r": None}
    exit_profit, exit_rs = 0.0, []
    slips, spreads, fills, recvs, basis = [], [], [], [], {}
    for it in items:
        sig = it["signal"]
        if sig.get("test"):
            continue
        s["signals"] += 1
        if it["status"] == "blocked":
            s["blocked"] += 1
            continue
        s["delivered"] += 1
        for e in it.get("exits") or []:
            s["exits"] += 1
            exit_profit += e.get("profit") or 0
            s["exit_wins"] += (e.get("profit") or 0) > 0
            exit_rs.append((e.get("metrics") or {}).get("r"))
        ex = it.get("execution")
        if not ex:
            if it["status"] in ("sent", "partial") and now - sig["created_at"] > report_grace and \
                    any(d["target"] == "file" for d in it.get("deliveries", [])):
                s["no_report"] += 1
            continue
        st = ex["status"]
        s["by_status"][st] = s["by_status"].get(st, 0) + 1
        m = ex.get("metrics") or {}
        if st == "filled":
            s["filled"] += 1
            slips.append(m.get("slippage_pts"))
            fills.append(m.get("fill_s"))
            s["slippage_money"] += m.get("slippage_money") or 0
        if st in ("filled", "closed"):
            s["realized_profit"] += ex.get("profit") or 0
        if st in ("filled", "closed", "dry_run"):
            spreads.append(m.get("spread_pts"))
            recvs.append(m.get("receive_s"))
            if m.get("basis") is not None:
                basis.setdefault(f"{sig['root']}→{ex.get('symbol') or '?'}", []).append(m["basis"])
    s["avg_slippage_pts"], s["avg_spread_pts"] = _mean(slips), _mean(spreads)
    s["avg_fill_s"], s["avg_receive_s"] = _mean(fills), _mean(recvs)
    s["slippage_money"] = round(s["slippage_money"], 2)
    # exit reports (EA 1.30+) hold every close of the EA's positions, including the ones a close / opposite
    # signal made, so they replace the per-signal P/L instead of adding to it
    s["realized_profit"] = round(exit_profit if s["exits"] else s["realized_profit"], 2)
    s["avg_exit_r"] = _mean(exit_rs)
    s["basis"] = {k: {"avg": _mean(v), "min": min(v), "max": max(v), "n": len(v)} for k, v in basis.items()}
    return s


COST_MIN_REPORTS = 5


def cost_by_root(items, min_reports=COST_MIN_REPORTS):
    """Measured round-trip cost per signal root from the EA's reports: average spread (paid once per round
    trip) + 2 x average slippage at entry (assumed the same at exit; negative slippage counts as 0).
    In broker price units, which for index CFDs / spot FX are the TradingView symbol's units too.
    Roots with fewer than ``min_reports`` reports are left out (too noisy)."""
    acc = {}
    for it in items:
        sig, ex = it["signal"], it.get("execution")
        if sig.get("test") or not ex or ex["status"] not in ("filled", "dry_run", "closed"):
            continue
        m = ex.get("metrics") or {}
        a = acc.setdefault(sig.get("root") or root_of(sig["symbol"]), {"spread": [], "slip": []})
        if m.get("spread") is not None:
            a["spread"].append(m["spread"])
        if ex["status"] == "filled" and m.get("slippage") is not None:
            a["slip"].append(max(0.0, m["slippage"]))
    out = {}
    for root, a in acc.items():
        if len(a["spread"]) < min_reports:
            continue
        spread = sum(a["spread"]) / len(a["spread"])
        slip = sum(a["slip"]) / len(a["slip"]) if a["slip"] else 0.0
        out[root] = {"n": len(a["spread"]), "fills": len(a["slip"]), "spread": round(spread, 10),
                     "slippage": round(slip, 10), "cost": round(spread + 2 * slip, 10)}
    return out


def overall_status(results):
    """{target: ok} -> sent | partial | failed."""
    if results and all(results.values()):
        return "sent"
    return "partial" if any(results.values()) else "failed"


def plots_of(row, limit=MAX_PLOTS):
    """Raw study row [time, p0, …] -> {"col": value} without na (1e100) values."""
    out = {}
    for col, x in enumerate(row or [], start=0):
        if col == 0 or not isinstance(x, (int, float)) or abs(x) >= 1e99:
            continue
        out[str(col)] = float(x)
        if len(out) >= limit:
            break
    return out


def build_signal(alert, price, ctx, mode, now, desc="", test=False, levels=(None, None)):
    ctx = ctx or {}
    exp = clamp_expires(alert.get("expires_s"))
    return {
        "v": VERSION, "id": uuid.uuid4().hex, "test": bool(test),
        "symbol": alert["symbol"], "root": root_of(alert["symbol"]), "interval": alert.get("interval"),
        "action": alert["action"], "price": float(price or 0), "bar_time": ctx.get("bar_time"),
        "created_at": round(now, 3), "expires_at": round(now + exp, 3), "data_mode": mode,
        "source": {"alert_id": alert.get("id"), "kind": alert.get("kind"), "name": alert.get("name") or "",
                   "desc": desc},
        "plots": ctx.get("plots") or {}, "note": alert.get("note") or "",
        "sl": levels[0], "tp": levels[1], "price_time": price_time(ctx, alert.get("interval"), now),
    }


def encode(sig):
    return json.dumps(sig, separators=(",", ":"), sort_keys=True).encode()


def sign(secret, body):
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


# ------------------------------------------------------------------ log (sqlite)
class SignalLog:
    def __init__(self, path):
        self.lock = threading.Lock()
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS signals(
                id TEXT PRIMARY KEY, created_at REAL, symbol TEXT, action TEXT, status TEXT, reason TEXT,
                body TEXT);
            CREATE INDEX IF NOT EXISTS signals_symbol ON signals(symbol, created_at);
            CREATE INDEX IF NOT EXISTS signals_created ON signals(created_at);
            CREATE TABLE IF NOT EXISTS deliveries(
                signal_id TEXT, target TEXT, attempt INTEGER, at REAL, ok INTEGER, http_code INTEGER, error TEXT);
            CREATE INDEX IF NOT EXISTS deliveries_signal ON deliveries(signal_id);
            CREATE TABLE IF NOT EXISTS executions(signal_id TEXT PRIMARY KEY, at REAL, body TEXT);
            CREATE TABLE IF NOT EXISTS exits(deal INTEGER PRIMARY KEY, signal_id TEXT, at REAL, body TEXT);
            CREATE INDEX IF NOT EXISTS exits_signal ON exits(signal_id);
        """)

    def has(self, sid):
        with self.lock:
            return self.db.execute("SELECT 1 FROM signals WHERE id=?", (sid,)).fetchone() is not None

    def add_execution(self, rep, at=None):
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO executions VALUES (?,?,?)",
                            (rep["id"], at or time.time(), json.dumps(rep, separators=(",", ":"))))

    def by_ref(self, ref):
        """Newest signal whose id starts with ``ref`` (8 hex chars, from the EA's order comment)."""
        if not _REF_RE.fullmatch(ref or ""):
            return None
        with self.lock:
            row = self.db.execute("SELECT id FROM signals WHERE id LIKE ? ORDER BY created_at DESC LIMIT 1",
                                  (ref + "%",)).fetchone()
        return row[0] if row else None

    def add_exit(self, sid, ex, at=None):
        """Store an exit deal once (the EA re-reports after a restart). True when it is new."""
        with self.lock:
            cur = self.db.execute("INSERT OR IGNORE INTO exits VALUES (?,?,?,?)",
                                  (ex["deal"], sid, at or time.time(), json.dumps(ex, separators=(",", ":"))))
            return cur.rowcount > 0

    def add(self, sig, status, reason=None):
        with self.lock:
            self.db.execute("INSERT INTO signals VALUES (?,?,?,?,?,?,?)",
                            (sig["id"], sig["created_at"], sig["symbol"], sig["action"], status, reason,
                             json.dumps(sig, separators=(",", ":"))))

    def set_status(self, sid, status, reason=None):
        with self.lock:
            self.db.execute("UPDATE signals SET status=?, reason=? WHERE id=?", (status, reason, sid))

    def delivery(self, sid, target, attempt, ok, http_code=None, error=None):
        with self.lock:
            self.db.execute("INSERT INTO deliveries VALUES (?,?,?,?,?,?,?)",
                            (sid, target, attempt, time.time(), int(ok), http_code, (error or "")[:300] or None))

    def get(self, sid):
        rows = self.list(ids=[sid])
        return rows[0] if rows else None

    def list(self, limit=50, symbol=None, ids=None):
        q, args = "SELECT id, status, reason, body FROM signals", []
        if ids:
            q += " WHERE id IN (%s)" % ",".join("?" * len(ids))
            args += ids
        elif symbol:
            q += " WHERE symbol=?"
            args.append(symbol)
        q += " ORDER BY created_at DESC LIMIT ?"
        args.append(int(limit))
        with self.lock:
            rows = self.db.execute(q, args).fetchall()
            out = []
            for sid, status, reason, body in rows:
                d = self.db.execute("SELECT target, attempt, at, ok, http_code, error FROM deliveries "
                                    "WHERE signal_id=? ORDER BY at", (sid,)).fetchall()
                sig = json.loads(body)
                x = self.db.execute("SELECT body FROM executions WHERE signal_id=?", (sid,)).fetchone()
                ex = None
                if x:
                    ex = json.loads(x[0])
                    ex["metrics"] = execution_metrics(sig, ex)
                exits = []
                for (b,) in self.db.execute("SELECT body FROM exits WHERE signal_id=?", (sid,)).fetchall():
                    e = json.loads(b)
                    e["metrics"] = exit_metrics(e, ex)
                    exits.append(e)
                exits.sort(key=lambda e: e["time_ms"])
                out.append({"signal": sig, "status": status, "reason": reason,
                            "deliveries": [{"target": t, "attempt": a, "at": at, "ok": bool(ok), "http_code": c,
                                            "error": e} for t, a, at, ok, c, e in d],
                            "execution": ex, "exits": exits})
        return out


# ------------------------------------------------------------------ bus
class SignalBus:
    """emit() logs + queues; a worker thread delivers to the webhook with retries until expires_at."""

    def __init__(self, path, settings, secrets_store, broadcast, post=None, sleep=None, clock=None):
        self.log = SignalLog(path)
        self.settings = settings          # JsonStore {"enabled": bool, "accepted_at": float|None}
        self.secrets = secrets_store      # core.SECRETS: signal_webhook_url, signal_secret
        self.broadcast = broadcast
        self.post = post or (lambda url, **kw: requests.post(url, allow_redirects=False, **kw))
        self.sleep = sleep or time.sleep
        self.clock = clock or time.time
        self.modes = {}                   # symbol -> realtime | delayed | unknown
        self.q = queue.Queue()
        self._worker = None

    # -- state
    @property
    def enabled(self):
        return bool(self.settings.data.get("enabled"))

    def set_mode(self, symbol, update_mode):
        self.modes[symbol] = data_mode(update_mode)

    def status(self):
        url = self.secrets.get("signal_webhook_url")
        sec = self.secrets.get("signal_secret")
        return {"enabled": self.enabled, "accepted_at": self.settings.data.get("accepted_at"),
                "webhook": url and _mask_url(url), "has_secret": bool(sec),
                "secret_hint": sec and "…" + sec[-4:], "file_dir": self.file_dir,
                "suggested_file_dirs": suggested_file_dirs(), "modes": dict(self.modes)}

    @property
    def file_dir(self):
        return self.settings.data.get("file_dir") or None

    def targets(self):
        return [t for t, on in (("file", self.file_dir), ("webhook", self.secrets.get("signal_webhook_url"))) if on]

    # -- emit
    def emit(self, alert, price, ctx=None, desc=""):
        """Returns (status, reason): ("queued", None) or ("blocked", disabled|delayed_data|unknown_data|no_target)."""
        now = self.clock()
        mode = self.modes.get(alert["symbol"], "unknown")
        try:
            if (ctx or {}).get("levels"):          # set by the alert itself (strategy alerts: k ATR stop, R target)
                levels, bad = tuple(ctx["levels"]), None
            else:
                levels, bad = compute_levels(alert["action"], float(price or 0), alert.get("risk"), (ctx or {}).get("plots")), None
        except ValueError as e:
            levels, bad = (None, None), f"bad_levels: {e}"
        sig = build_signal(alert, price, ctx, mode, now, desc, levels=levels)
        reason = block_reason(mode, self.enabled) or bad
        if not reason and not self.targets():
            reason = "no_target"
        if reason:
            self.log.add(sig, "blocked", reason)
            self._push(sig["id"])
            log.warning("signal %s %s %s blocked: %s", sig["symbol"], sig["action"], sig["id"][:8], reason)
            return "blocked", reason
        self.log.add(sig, "queued")
        self._dispatch(sig)
        return "queued", None

    def test(self):
        if not self.targets():
            raise ValueError("set a webhook URL or a file folder first")
        now = self.clock()
        alert = {"id": None, "symbol": "TEST:TEST", "kind": "test", "action": "buy", "interval": "1",
                 "note": "test signal - do not trade", "expires_s": 60}
        sig = build_signal(alert, 0, {}, "realtime", now, "test", test=True)
        self.log.add(sig, "queued")
        self._dispatch(sig)
        return sig

    # -- delivery
    def _dispatch(self, sig):
        """File target synchronously (local, instant); webhook on the worker thread."""
        results = {}
        if self.file_dir:
            try:
                write_signal_file(self.file_dir, sig)
                self.log.delivery(sig["id"], "file", 1, True)
                results["file"] = True
            except Exception as e:
                self.log.delivery(sig["id"], "file", 1, False, error=str(e))
                results["file"] = False
                log.warning("signal file write failed: %s", e)
        if self.secrets.get("signal_webhook_url"):
            self._push(sig["id"])
            self._enqueue(sig, results)
        else:
            self._final(sig, overall_status(results), None if all(results.values()) else "file write failed")

    def _enqueue(self, sig, results=None):
        self.start()
        self.q.put((sig, results or {}))

    def start(self):
        if self._worker is None or not self._worker.is_alive():
            self._worker = threading.Thread(target=self._run, daemon=True, name="signals")
            self._worker.start()

    def _run(self):
        while True:
            sig, results = self.q.get()
            try:
                self.deliver(sig, results)
            except Exception:
                log.exception("signal delivery crashed")

    def deliver(self, sig, results=None):
        """Webhook, synchronous: try, retry with backoff, stop at expires_at. ``results`` = other targets'
        outcome ({"file": True}); the signal's final status combines them. Returns the final status."""
        results = dict(results or {})
        status, reason = self._deliver_webhook(sig)
        if not results:
            return self._final(sig, status, reason)
        results["webhook"] = status == "sent"
        final = overall_status(results)
        return self._final(sig, final, None if final == "sent" else f"webhook: {status}{' ' + reason if reason else ''}")

    def _deliver_webhook(self, sig):
        """-> (sent | expired | failed, reason)"""
        body = encode(sig)
        for attempt in range(1, len(RETRY_DELAYS) + 2):
            if self.clock() >= sig["expires_at"]:
                return "expired", None
            url, secret = self.secrets.get("signal_webhook_url"), self.secrets.get("signal_secret") or ""
            if not url:
                return "failed", "no webhook"
            headers = {"Content-Type": "application/json", "User-Agent": "tvws-signal/1",
                       "X-TVWS-Signal-Id": sig["id"], "X-TVWS-Signature": sign(secret, body)}
            code, err = None, None
            try:
                r = self.post(url, data=body, headers=headers, timeout=TIMEOUT)
                code = r.status_code
                ok = 200 <= code < 300
                if not ok:
                    err = (r.text or "")[:200]
            except Exception as e:
                ok, err = False, str(e)
            self.log.delivery(sig["id"], "webhook", attempt, ok, code, err)
            if ok:
                return "sent", None
            if code is not None and 400 <= code < 500 and code not in (408, 429):
                return "failed", f"http {code}"  # receiver refused: retrying won't help
            if attempt <= len(RETRY_DELAYS):
                wait = min(RETRY_DELAYS[attempt - 1], max(0.0, sig["expires_at"] - self.clock()))
                self.sleep(wait)
        return "failed", "no 2xx answer"

    def _final(self, sig, status, reason=None):
        self.log.set_status(sig["id"], status, reason)
        self._push(sig["id"])
        if status != "sent":
            log.warning("signal %s %s: %s %s", sig["symbol"], sig["id"][:8], status, reason or "")
        return status

    # -- execution reports from the receiver (file bridge)
    def ingest_reports(self):
        """Read <file_dir>/tvws/outbox/*.json, store each report with its signal, delete the file.
        Returns the number stored. Files that are not reports, or for unknown signals, are removed too."""
        if not self.file_dir:
            return 0
        d = os.path.join(self.file_dir, *OUTBOX_SUBDIR)
        try:
            names = sorted(n for n in os.listdir(d) if n.endswith(".json"))
        except OSError:
            return 0
        n = 0
        for name in names:
            p = os.path.join(d, name)
            try:
                with open(p, "rb") as f:
                    raw = f.read(REPORT_MAX_BYTES + 1)
            except OSError:
                continue
            ex = parse_exit(raw)
            if ex:
                sid = self.log.by_ref(ex["ref"])
                if sid:
                    if self.log.add_exit(sid, ex):
                        self._push(sid)
                        n += 1
                else:
                    log.warning("exit deal %s: no signal %s…", ex["deal"], ex["ref"])
                try:
                    os.remove(p)
                except OSError:
                    pass
                continue
            rep = parse_report(raw)
            if rep and self.log.has(rep["id"]):
                self.log.add_execution(rep)
                self._push(rep["id"])
                n += 1
                if rep["status"] in ("failed", "no_quote", "nosym"):
                    log.warning("receiver %s on signal %s: %s", rep["status"], rep["id"][:8], rep["reason"])
            else:
                log.warning("ignored outbox file %s", name)
            try:
                os.remove(p)
            except OSError:
                pass
        return n

    def start_reports(self, every=1.0):
        if getattr(self, "_reports", None) and self._reports.is_alive():
            return

        def run():
            while True:
                try:
                    self.ingest_reports()
                except Exception:
                    log.exception("execution report ingest failed")
                self.sleep(every)

        self._reports = threading.Thread(target=run, daemon=True, name="signal-reports")
        self._reports.start()

    def summary(self, limit=200):
        return summarize(self.log.list(limit), self.clock())

    def _push(self, sid):
        try:
            row = self.log.get(sid)
            if row:
                self.broadcast({"type": "signal", "item": row})
        except Exception:
            log.exception("signal broadcast failed")


def new_secret():
    return secrets.token_urlsafe(32)


def _mask_url(url):
    u = urlsplit(url)
    path = u.path or "/"
    return f"{u.scheme}://{u.netloc}{path[:12]}{'…' if len(path) > 12 or u.query else ''}"
