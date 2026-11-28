"""Background sampler: ATM IV + expected move for tracked underlyings, every N minutes.

data/iv/<SYMBOL>.csv  columns: ts, price, label, expiration, dte, atm_iv, em
Tracked symbols: data/iv/tracked.json (defaults below; any symbol whose options panel is
opened gets added automatically). Interval: IV_SAMPLE_MIN (default 5).
"""

import csv
import logging
import os
import threading
import time

import requests

from tradingview_ws import options as tv_options
from tradingview_ws.auth import TV_URL, USER_AGENT

from .core import DATA, JsonStore

log = logging.getLogger("ivhistory")

DIR = os.path.join(DATA, "iv")
DEFAULT = ["CME_MINI:ES1!", "CME_MINI:NQ1!", "AMEX:SPY"]
COLS = ["ts", "price", "label", "expiration", "dte", "atm_iv", "em"]


def _file(symbol):
    return os.path.join(DIR, symbol.replace(":", "_").replace("!", "") + ".csv")


def last_prices(symbols):
    r = requests.post("https://scanner.tradingview.com/global/scan",
                      json={"symbols": {"tickers": list(symbols)}, "columns": ["close"]},
                      headers={"Origin": TV_URL, "User-Agent": USER_AGENT}, timeout=15)
    r.raise_for_status()
    return {row["s"]: row["d"][0] for row in r.json().get("data", []) if row["d"][0]}


class IVHistory:
    def __init__(self):
        self.tracked = JsonStore(os.path.join(DIR, "tracked.json"), list(DEFAULT))
        self.minutes = float(os.getenv("IV_SAMPLE_MIN", "5"))
        self.last_run = None
        self.last_error = None
        self._wake = threading.Event()

    def track(self, symbol):
        symbol = symbol.upper()
        with self.tracked.lock:
            if symbol in self.tracked.data:
                return False
            self.tracked.data.append(symbol)
            self.tracked.save()
        self._wake.set()  # sample the new symbol right away
        return True

    def start(self):
        threading.Thread(target=self._loop, daemon=True, name="ivhistory").start()

    def _loop(self):
        while True:
            try:
                self.sample()
                self.last_error = None
            except Exception as e:
                self.last_error = str(e)
                log.warning("IV sample failed: %s", e)
            self._wake.wait(self.minutes * 60)
            self._wake.clear()

    def sample(self):
        symbols = list(self.tracked.data)
        if not symbols:
            return
        prices = last_prices(symbols)
        now = int(time.time())
        os.makedirs(DIR, exist_ok=True)
        for sym in symbols:
            price = prices.get(sym)
            if not price:
                continue
            try:
                moves = tv_options.expected_moves(tv_options.resolve_underlying(sym), price)
            except Exception as e:
                log.warning("IV %s: %s", sym, e)
                continue
            path = _file(sym)
            new = not os.path.exists(path)
            with open(path, "a", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                if new:
                    w.writerow(COLS)
                for m in moves:
                    w.writerow([now, price, m["label"], m["expiration"], m["dte"], round(m["atm_iv"], 6), round(m["em"], 4)])
        self.last_run = now

    def history(self, symbol, days=30):
        """Nearest-expiry ATM IV per sample time: [{ts, price, iv, em, dte}] + rank/percentile."""
        path = _file(symbol.upper())
        if not os.path.exists(path):
            return {"points": [], "rank": None, "percentile": None}
        since = time.time() - days * 86400
        by_ts = {}
        with open(path, encoding="utf-8") as f:
            for row in csv.DictReader(f):
                ts = int(row["ts"])
                if ts < since:
                    continue
                cur = by_ts.get(ts)
                if cur is None or float(row["dte"]) < cur["dte"]:
                    by_ts[ts] = {"ts": ts, "price": float(row["price"]), "iv": float(row["atm_iv"]),
                                 "em": float(row["em"]), "dte": float(row["dte"]), "label": row["label"]}
        pts = [by_ts[k] for k in sorted(by_ts)]
        rank = pct = None
        if len(pts) >= 2:
            ivs = [p["iv"] for p in pts]
            lo, hi, cur = min(ivs), max(ivs), ivs[-1]
            rank = (cur - lo) / (hi - lo) * 100 if hi > lo else 50.0
            pct = sum(1 for v in ivs if v <= cur) / len(ivs) * 100
        return {"points": pts, "rank": rank, "percentile": pct}
