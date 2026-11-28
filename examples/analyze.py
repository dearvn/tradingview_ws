"""Offline research on data recorded by stream_bars.py / stream_quotes.py.

    python examples/analyze.py data/bars_CME_MINI_ES1_5.csv
    python examples/analyze.py data/ticks_BINANCE_BTCUSDT_20261128.csv

Bars  -> return distribution, volatility by hour (UTC), EMA20/50 cross forward returns,
         RSI extremes forward returns.
Ticks -> spread stats, tick rate, data delay (is the feed really realtime?).
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import pandas as pd  # noqa: E402

from tradingview_ws.research import add_indicators, load_bars  # noqa: E402

pd.set_option("display.width", 140)


def forward_returns(df, mask, horizons=(1, 3, 6, 12)):
    rows = {}
    for h in horizons:
        fwd = df["close"].shift(-h) / df["close"] - 1
        r = fwd[mask].dropna()
        rows[f"+{h} bars"] = {"n": len(r), "mean_%": r.mean() * 100,
                              "win_rate_%": (r > 0).mean() * 100 if len(r) else float("nan")}
    return pd.DataFrame(rows).T.round(3)


def analyze_bars(path):
    df = add_indicators(load_bars(path))
    ret = df["close"].pct_change().dropna()
    print(f"== {path}: {len(df)} bars  {df.index[0]} -> {df.index[-1]}")
    print("\n-- returns per bar (%)")
    print((ret * 100).describe(percentiles=[.01, .05, .5, .95, .99]).round(4).to_string())

    print("\n-- volatility by hour UTC (std of returns %, avg range %)")
    by_hour = pd.DataFrame({
        "std_ret_%": ret.groupby(ret.index.hour).std() * 100,
        "avg_range_%": ((df["high"] - df["low"]) / df["close"]).groupby(df.index.hour).mean() * 100,
        "avg_volume": df["volume"].groupby(df.index.hour).mean(),
    }).round(4)
    print(by_hour.to_string())

    up = (df["ema20"] > df["ema50"]) & (df["ema20"].shift() <= df["ema50"].shift())
    down = (df["ema20"] < df["ema50"]) & (df["ema20"].shift() >= df["ema50"].shift())
    print(f"\n-- EMA20 crosses above EMA50 (n={int(up.sum())}): forward returns")
    print(forward_returns(df, up).to_string())
    print(f"\n-- EMA20 crosses below EMA50 (n={int(down.sum())}): forward returns")
    print(forward_returns(df, down).to_string())

    print("\n-- RSI14 < 30 (oversold): forward returns")
    print(forward_returns(df, df["rsi14"] < 30).to_string())
    print("\n-- RSI14 > 70 (overbought): forward returns")
    print(forward_returns(df, df["rsi14"] > 70).to_string())


def analyze_ticks(path):
    t = pd.read_csv(path)
    t.index = pd.to_datetime(t["received_at"], unit="s", utc=True)
    print(f"== {path}: {len(t)} ticks  {t.index[0]} -> {t.index[-1]}")
    print("update_mode:", t["update_mode"].dropna().unique().tolist())

    spread = (t["ask"] - t["bid"]).dropna()
    if len(spread):
        rel = (spread / t["price"].reindex(spread.index)).dropna() * 1e4
        print("\n-- spread (absolute)")
        print(spread.describe().round(6).to_string())
        print("\n-- spread (bps)")
        print(rel.describe().round(3).to_string())

    secs = max((t.index[-1] - t.index[0]).total_seconds(), 1)
    print(f"\n-- tick rate: {len(t) / secs:.2f} ticks/s")

    delay = (t["received_at"] - t["lp_time"]).dropna()
    if len(delay):
        print("\n-- delay received_at - lp_time (s). lp_time has 1s resolution;")
        print("   ~0-2s = realtime, ~600-900s = delayed feed (sessionid not applied / no data plan)")
        print(delay.describe().round(2).to_string())


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    for p in sys.argv[1:]:
        (analyze_ticks if os.path.basename(p).startswith("ticks_") else analyze_bars)(p)
        print()
