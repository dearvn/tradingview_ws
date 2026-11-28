"""Option chains (strikes, bid/ask, IV, Greeks) from the TradingView options scanner.

Works for US stock/ETF options (OPRA, e.g. AMEX:SPY, NASDAQ:AAPL) and futures
options (CME/COMEX). Futures options hang off a *specific* contract
(CME_MINI:ESZ2026), so continuous symbols like CME_MINI:ES1! are resolved first.

Notes from testing:
- The chain snapshot (IV/Greeks/bid/ask) is returned without login.
- Streaming an option via the websocket: OPRA options are delayed (900s) unless
  your plan includes OPRA realtime; CME futures options follow your CME data plan.
- volume / open_interest columns come back empty from the scanner.
"""

import re

import requests

from .auth import TV_URL, USER_AGENT

SCAN_URL = "https://scanner.tradingview.com/options/scan2?label-product=options-builder"
SEARCH_URL = "https://symbol-search.tradingview.com/symbol_search/"

CHAIN_COLUMNS = ["name", "strike", "option-type", "expiration", "bid", "ask", "theoPrice",
                 "iv", "delta", "gamma", "theta", "vega", "rho"]

_HEADERS = {"Origin": TV_URL, "Referer": TV_URL + "/", "User-Agent": USER_AGENT}


def _scan(underlying, columns, filters=None, limit=20000, timeout=30):
    body = {
        "columns": columns,
        "filter": [{"left": "type", "operation": "equal", "right": "option"}] + (filters or []),
        "range": [0, limit],
        "index_filters": [{"name": "underlying_symbol", "values": [underlying]}],
    }
    r = requests.post(SCAN_URL, json=body, headers=_HEADERS, timeout=timeout)
    r.raise_for_status()
    j = r.json()
    fields = j.get("fields", columns)
    return [dict(zip(fields, row["f"]), symbol=row["s"]) for row in j.get("symbols", [])]


def resolve_underlying(symbol):
    """CME_MINI:ES1! -> CME_MINI:ESZ2026 (front dated contract). Others unchanged."""
    if ":" not in symbol or not symbol.endswith("!"):
        return symbol
    prefix, name = symbol.split(":", 1)
    root = name.rstrip("!").rstrip("0123456789")
    r = requests.get(SEARCH_URL, params={"text": root, "type": "futures"},
                     headers=_HEADERS, timeout=10)
    r.raise_for_status()
    for item in r.json():
        if item.get("symbol") != root:
            continue
        for c in item.get("contracts", []):
            if not c["symbol"].endswith("!") and (c.get("prefix") or prefix) == prefix:
                return f"{prefix}:{c['symbol']}"
    return symbol


def expirations(underlying):
    """Sorted list of expirations (YYYYMMDD ints) with option counts."""
    rows = _scan(underlying, ["expiration"])
    counts = {}
    for r in rows:
        counts[r["expiration"]] = counts.get(r["expiration"], 0) + 1
    return [{"expiration": e, "count": counts[e]} for e in sorted(counts)]


def chain(underlying, expiration=None, strike_min=None, strike_max=None):
    """Rows sorted by strike; each row has call_* and put_* fields for that strike."""
    filters = []
    if expiration:
        filters.append({"left": "expiration", "operation": "equal", "right": int(expiration)})
    if strike_min is not None and strike_max is not None:
        filters.append({"left": "strike", "operation": "in_range",
                        "right": [float(strike_min), float(strike_max)]})
    rows = _scan(underlying, CHAIN_COLUMNS, filters)

    by_strike = {}
    for r in rows:
        side = "call" if r.get("option-type") == "call" else "put"
        # same expiration can have several option series (ES monthly + weeklies)
        m = re.match(r"^(.*?)\d{6}[CP]", r.get("name") or "")
        root = m.group(1) if m else ""
        key = (r["expiration"], root, r["strike"])
        entry = by_strike.setdefault(key, {"expiration": r["expiration"], "root": root,
                                           "strike": r["strike"]})
        entry[side] = {k: r.get(k) for k in
                       ("symbol", "bid", "ask", "theoPrice", "iv", "delta", "gamma", "theta",
                        "vega", "rho")}
    return [by_strike[k] for k in sorted(by_strike)]


def expected_moves(underlying, price, targets=(1, 7, 30), width_pct=1.5):
    """Expected move for the expirations closest to each target DTE (days).

    Returns [{expiration, dte, atm_strike, atm_iv, em, label}] (unique expirations).
    EM = price * ATM_IV * sqrt(DTE / 365).
    """
    import datetime as _dt
    import math

    now = _dt.datetime.now(_dt.timezone.utc)

    def dte(e):
        s = str(e)
        d = _dt.datetime(int(s[:4]), int(s[4:6]), int(s[6:8]), 21, tzinfo=_dt.timezone.utc)
        return (d - now).total_seconds() / 86400

    exps = [e["expiration"] for e in expirations(underlying) if dte(e["expiration"]) > 0]
    chosen = []
    for t in targets:
        if not exps:
            break
        e = min(exps, key=lambda x: abs(dte(x) - t))
        if e not in chosen:
            chosen.append(e)

    out = []
    for e in chosen:
        rows = chain(underlying, e, price * (1 - width_pct / 100), price * (1 + width_pct / 100))
        if not rows:
            continue
        # main series = root with most strikes
        roots = {}
        for r in rows:
            roots[r["root"]] = roots.get(r["root"], 0) + 1
        main = max(roots, key=roots.get)
        rows = [r for r in rows if r["root"] == main]
        atm = min(rows, key=lambda r: abs(r["strike"] - price))
        ivs = [s["iv"] for s in (atm.get("call"), atm.get("put")) if s and s.get("iv")]
        if not ivs:
            continue
        iv = sum(ivs) / len(ivs)
        d = dte(e)
        out.append({"expiration": e, "dte": round(d, 2), "atm_strike": atm["strike"], "atm_iv": iv,
                    "em": price * iv * math.sqrt(max(d, 0.5) / 365),
                    "label": f"{d:.0f}d" if d >= 1 else f"{d * 24:.0f}h"})
    return out
