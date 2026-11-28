"""Research helpers on top of the realtime stream.

- TickRecorder: append every quote update (price, bid/ask, volume) to CSV.
  TradingView does not give you tick history, so recording it yourself is how
  you build a dataset for spread / microstructure / latency research.
- BarRecorder: append each *closed* bar to CSV (forming bar is not written).
- Indicators (pandas): EMA, RSI, ATR, VWAP, Bollinger, and a snapshot helper.
- data_delay(): seconds between the exchange timestamp and now -
  the quickest way to verify the sessionid really gives realtime data.
"""

import csv
import os
import time
from datetime import datetime, timezone

import pandas as pd

TICK_COLUMNS = ["received_at", "lp_time", "symbol", "price", "bid", "ask",
                "bid_size", "ask_size", "volume", "update_mode"]
BAR_COLUMNS = ["datetime", "open", "high", "low", "close", "volume"]


def _safe_name(symbol):
    return symbol.replace(":", "_").replace("!", "")


class _CsvAppender:
    def __init__(self, path, columns):
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        new = not os.path.exists(path) or os.path.getsize(path) == 0
        self.path = path
        self._f = open(path, "a", newline="", encoding="utf-8")
        self._w = csv.DictWriter(self._f, fieldnames=columns, extrasaction="ignore")
        if new:
            self._w.writeheader()

    def write(self, row):
        self._w.writerow(row)
        self._f.flush()

    def close(self):
        self._f.close()


class TickRecorder:
    """Use as a quote callback: ``trading.realtime_quote(TickRecorder(...))``.

    Only rows where price/bid/ask changed are written. ``on_tick`` is called after writing.
    """

    def __init__(self, symbol, data_dir="data", on_tick=None):
        day = datetime.now(timezone.utc).strftime("%Y%m%d")
        self.out = _CsvAppender(os.path.join(data_dir, f"ticks_{_safe_name(symbol)}_{day}.csv"),
                                TICK_COLUMNS)
        self.on_tick = on_tick

    def __call__(self, quote):
        if not {"lp", "bid", "ask"} & set(quote.get("changed", [])):
            return
        self.out.write(quote)
        if self.on_tick:
            self.on_tick(quote)


class BarRecorder:
    """Use as a bar callback. Writes a bar once the next bar opens (= bar closed).

    ``on_bars(df)`` receives the full DataFrame (incl. forming bar) on each update.
    """

    def __init__(self, symbol, interval, data_dir="data", on_bars=None, on_close=None):
        self.out = _CsvAppender(
            os.path.join(data_dir, f"bars_{_safe_name(symbol)}_{interval}.csv"), BAR_COLUMNS)
        self.on_bars = on_bars
        self.on_close = on_close
        self._last_written = self._read_last_ts(self.out.path)

    @staticmethod
    def _read_last_ts(path):
        try:
            df = pd.read_csv(path, usecols=["datetime"])
            return float(df["datetime"].iloc[-1]) if len(df) else 0.0
        except (FileNotFoundError, ValueError, KeyError, pd.errors.EmptyDataError):
            return 0.0

    def __call__(self, bars):
        closed = bars[:-1]  # last bar is still forming
        new_closed = [b for b in closed if b["datetime"] > self._last_written]
        for b in new_closed:
            self.out.write(b)
            self._last_written = b["datetime"]
        df = bars_to_df(bars)
        if new_closed and self.on_close:
            self.on_close(df)
        if self.on_bars:
            self.on_bars(df)


# ---------------------------------------------------------------- indicators
def bars_to_df(bars):
    df = pd.DataFrame(bars, columns=BAR_COLUMNS)
    df.index = pd.to_datetime(df["datetime"], unit="s", utc=True)
    return df


def load_bars(path):
    return bars_to_df(pd.read_csv(path).drop_duplicates("datetime").to_dict("records"))


def ema(s, n):
    return s.ewm(span=n, adjust=False).mean()


def rsi(close, n=14):
    delta = close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    return 100 - 100 / (1 + gain / loss)


def atr(df, n=14):
    prev = df["close"].shift()
    tr = pd.concat([df["high"] - df["low"], (df["high"] - prev).abs(),
                    (df["low"] - prev).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False).mean()


def vwap(df):
    """Session VWAP, reset each UTC day."""
    tp = (df["high"] + df["low"] + df["close"]) / 3
    day = df.index.date
    pv = (tp * df["volume"]).groupby(day).cumsum()
    vol = df["volume"].groupby(day).cumsum()
    return pv / vol.replace(0, float("nan"))


def bollinger(close, n=20, k=2.0):
    mid = close.rolling(n).mean()
    sd = close.rolling(n).std()
    return mid - k * sd, mid, mid + k * sd


def add_indicators(df):
    df = df.copy()
    df["ema20"] = ema(df["close"], 20)
    df["ema50"] = ema(df["close"], 50)
    df["rsi14"] = rsi(df["close"])
    df["atr14"] = atr(df)
    df["vwap"] = vwap(df)
    df["bb_low"], df["bb_mid"], df["bb_up"] = bollinger(df["close"])
    return df


def snapshot(df):
    """One-line summary of the latest bar + indicators."""
    d = add_indicators(df).iloc[-1]
    trend = "UP" if d["ema20"] > d["ema50"] else "DOWN"
    return (f"{d.name:%Y-%m-%d %H:%M} close={d['close']:.2f} ema20={d['ema20']:.2f} "
            f"ema50={d['ema50']:.2f} ({trend}) rsi={d['rsi14']:.1f} atr={d['atr14']:.2f} "
            f"vwap={d['vwap']:.2f}")


def data_delay(quote, now=None):
    """Seconds between exchange last-trade time and now (None if unknown)."""
    lp_time = quote.get("lp_time")
    if not lp_time:
        return None
    return (now or time.time()) - float(lp_time)
