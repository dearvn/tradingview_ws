"""Strategy lab: test simple, well-known rule families on TradingView bars, honestly.

For someone without a strategy yet: instead of guessing, measure. Each family below is a textbook idea with
few parameters. For one (symbol, interval):

  1. walk-forward: the last half of the bars (up to 5000) is cut into 5 windows; each window is traded with the
     parameter set that was best on all bars BEFORE it, so every out-of-sample (OOS) trade was chosen blind
  2. every parameter set of every family is replayed like the MT5 EA trades (server/sigstats.simulate:
     signals at bar close, stop / target checked bar by bar, opposite signal reverses, one position per side)
  3. each trade pays a round-trip cost (spread + slippage, in price units) -> net R
  4. per family the OOS trades of the 5 windows decide the verdict: bootstrap 95% interval of their average R
       candidate     interval entirely above 0, IS average > 0, and the same trades entered at random bars
                     (same side / stop / target / holding time) do clearly worse (placebo p <= PLACEBO_P)
       unproven      average > 0 but the interval includes 0, or random entries do about as well
       reject        average <= 0
       insufficient  fewer than MIN_TRADES OOS trades
  5. trades are tagged with the market regime at entry (Kaufman efficiency ratio: trend / range) so a
     family that only works in one regime shows it

Nothing here places orders or is advice; a candidate is a hypothesis to forward-test (server/monitor.py).
"""

import math
import random

from . import sigstats
from .signals import interval_seconds

OOS_FRACTION = 0.5     # walk-forward: the last half of the bars ...
FOLDS = 5              # ... in 5 windows, each judged with parameters chosen on the bars before it
MIN_TRADES = 20
BOOT = 2000
ER_TREND = 0.3


# ------------------------------------------------------------------ indicators (lists, None until defined)
def ema(xs, n):
    out, k, e = [], 2 / (n + 1), None
    for i, x in enumerate(xs):
        if i + 1 < n:
            out.append(None)
            continue
        e = sum(xs[:n]) / n if e is None else e + k * (x - e)
        out.append(e)
    return out


def atr(bars, n=14):
    out, a = [], None
    for i, b in enumerate(bars):
        tr = b["high"] - b["low"] if i == 0 else max(b["high"] - b["low"], abs(b["high"] - bars[i - 1]["close"]),
                                                       abs(b["low"] - bars[i - 1]["close"]))
        if i + 1 < n:
            a = (a or 0) + tr
            out.append(None)
            continue
        a = (a + tr) / n if i + 1 == n else (a * (n - 1) + tr) / n
        out.append(a)
    return out


def rsi(xs, n=2):
    out, g, l = [None], 0.0, 0.0
    for i in range(1, len(xs)):
        d = xs[i] - xs[i - 1]
        up, dn = max(d, 0), max(-d, 0)
        if i <= n:
            g, l = g + up / n, l + dn / n
            out.append(None if i < n else (100.0 if l == 0 else 100 - 100 / (1 + g / l)))
            continue
        g, l = (g * (n - 1) + up) / n, (l * (n - 1) + dn) / n
        out.append(100.0 if l == 0 else 100 - 100 / (1 + g / l))
    return out


def efficiency_ratio(xs, n=20):
    out = []
    for i in range(len(xs)):
        if i < n:
            out.append(None)
            continue
        path = sum(abs(xs[j] - xs[j - 1]) for j in range(i - n + 1, i + 1))
        out.append(abs(xs[i] - xs[i - n]) / path if path else 0.0)
    return out


def tick_of(bars):
    """Smallest price step seen in the bars (the symbol's tick, near enough)."""
    vals = sorted({round(v, 8) for b in bars[-500:] for v in (b["open"], b["high"], b["low"], b["close"])})
    diffs = [round(b - a, 8) for a, b in zip(vals, vals[1:]) if b - a > 1e-9]
    return min(diffs) if diffs else 0.01


# ------------------------------------------------------------------ strategy families
def _sig(bars, i, iv_s, action, price, sl=None, tp_r=None):
    tp = None
    if sl is not None and tp_r:
        tp = price + tp_r * (price - sl)
    return {"id": f"{i}{action[0]}", "action": action, "price": price, "price_time": bars[i]["datetime"] + iv_s,
            "created_at": bars[i]["datetime"] + iv_s, "sl": sl, "tp": tp, "symbol": "", "interval": None,
            "source": {"alert_id": None, "name": ""}}


def ema_trend(bars, iv_s, p):
    """EMA fast crosses EMA slow: buy above / sell below (stop-and-reverse), stop k ATR, optional target in R."""
    c = [b["close"] for b in bars]
    f, s, a = ema(c, p["fast"]), ema(c, p["slow"]), atr(bars)
    out = []
    for i in range(1, len(bars)):
        if None in (f[i - 1], s[i - 1], a[i]):
            continue
        if f[i - 1] <= s[i - 1] and f[i] > s[i]:
            out.append(_sig(bars, i, iv_s, "buy", c[i], c[i] - p["k"] * a[i], p.get("tp_r")))
        elif f[i - 1] >= s[i - 1] and f[i] < s[i]:
            out.append(_sig(bars, i, iv_s, "sell", c[i], c[i] + p["k"] * a[i], p.get("tp_r")))
    return out


def donchian(bars, iv_s, p):
    """Close breaks the highest high / lowest low of the previous n bars: buy / sell, stop k ATR."""
    n, a = p["n"], atr(bars)
    out = []
    for i in range(n, len(bars)):
        if a[i] is None:
            continue
        hi = max(b["high"] for b in bars[i - n:i])
        lo = min(b["low"] for b in bars[i - n:i])
        c = bars[i]["close"]
        if c > hi:
            out.append(_sig(bars, i, iv_s, "buy", c, c - p["k"] * a[i], p.get("tp_r")))
        elif c < lo:
            out.append(_sig(bars, i, iv_s, "sell", c, c + p["k"] * a[i], p.get("tp_r")))
    return out


def rsi2_revert(bars, iv_s, p):
    """Pullback in a trend: above EMA200, RSI(2) below `lo` -> buy, close when the close is back above EMA5
    (mirror for shorts). Stop k ATR. Connors-style mean reversion."""
    c = [b["close"] for b in bars]
    r, trend, fast, a = rsi(c, 2), ema(c, 200), ema(c, 5), atr(bars)
    out = []
    for i in range(len(bars)):
        if None in (r[i], trend[i], fast[i], a[i]):
            continue
        if c[i] > trend[i] and r[i] < p["lo"]:
            out.append(_sig(bars, i, iv_s, "buy", c[i], c[i] - p["k"] * a[i]))
        elif c[i] < trend[i] and r[i] > 100 - p["lo"]:
            out.append(_sig(bars, i, iv_s, "sell", c[i], c[i] + p["k"] * a[i]))
        elif c[i] > fast[i]:
            out.append(_sig(bars, i, iv_s, "close_long", c[i]))
        elif c[i] < fast[i]:
            out.append(_sig(bars, i, iv_s, "close_short", c[i]))
    return out


FAMILIES = {
    "ema_trend": (ema_trend, "EMA trend", [
        {"fast": f, "slow": s, "k": k, "tp_r": tp} for f, s in ((9, 21), (20, 50)) for k in (1.5, 3) for tp in (None, 2)]),
    "donchian": (donchian, "Donchian breakout", [
        {"n": n, "k": k, "tp_r": tp} for n in (20, 55) for k in (2,) for tp in (None, 2)]),
    "rsi2_revert": (rsi2_revert, "RSI(2) pullback", [
        {"lo": lo, "k": k} for lo in (5, 10) for k in (2, 3)]),
}


def label(family, p):
    return FAMILIES[family][1] + " " + " ".join(f"{k}={'-' if v is None else v}" for k, v in p.items())


# ------------------------------------------------------------------ evaluation
PLACEBO_RUNS = 200
PLACEBO_P = 0.05


def placebo(trades, bars, iv_s, cost, runs=PLACEBO_RUNS, seed=11):
    """Same trades entered at random bars: does the signal beat a coin flip with the same exits?

    Each closed trade is replayed ``runs`` times at a random bar (entry at its open): same side, same stop and
    target as multiples of ATR(14) at the bar before, same cost, held at most as long as the real trade when it
    was closed by a rule / time (a stop / target exit may run up to the longest real trade). A signal with an
    edge should give an average R that random entries rarely reach: p = chance that random entries average at
    least the real R (one-sided). Win rate / R of the placebo = what the exits alone
    give, so a high win rate that the placebo also has is the exits, not the signal."""
    closed = [t for t in trades if t["reason"] not in ("open", "no_data") and t["r"] is not None]
    atrs = atr(bars)
    pool = [j for j in range(1, len(bars)) if atrs[j - 1]]
    if len(closed) < 2 or len(pool) < 20:
        return None
    times = [b["datetime"] for b in bars]
    longest = max(t["bars"] or 1 for t in closed)
    specs = []
    for t in closed:
        i = max(1, min(len(bars) - 1, _idx(times, t["t0"])))
        a = atrs[i - 1] or atrs[i]
        if not a:
            continue
        sl = abs(t["entry"] - t["sl"]) / a if t.get("sl") else None
        tp = abs(t["tp"] - t["entry"]) / a if t.get("tp") else None
        hold = longest if t["reason"] in ("sl", "tp") else max(1, t["bars"] or 1)
        specs.append(("long" if t["side"] == "long" else "short", sl, tp, hold))
    if len(specs) < 2:
        return None
    real = sum(t["r"] for t in closed) / len(closed)
    rnd = random.Random(seed)
    means, wins = [], []
    for _ in range(runs):
        rs = []
        for side, sl, tp, hold in specs:
            j = rnd.choice(pool)
            r = _placebo_trade(bars, j, atrs[j - 1], side, sl, tp, hold, cost)
            if r is not None:
                rs.append(r)
        if rs:
            means.append(sum(rs) / len(rs))
            wins.append(sum(r > 0 for r in rs) / len(rs))
    if not means:
        return None
    mu = sum(means) / len(means)
    sd = math.sqrt(sum((m - mu) ** 2 for m in means) / max(1, len(means) - 1))
    # the average of many trades is close to normal, so the tail is read from mean / sd of the runs: an empirical
    # count could not go below 1 / runs, too coarse for the Bonferroni levels of a scan
    p = 0.5 * math.erfc((real - mu) / sd / math.sqrt(2)) if sd > 0 else (0.0 if real > mu else 1.0)
    means.sort()
    return {"runs": len(means), "avg_r": round(mu, 3), "win_rate": round(sum(wins) / len(wins), 3),
            "p95": round(means[min(len(means) - 1, int(0.95 * len(means)))], 3), "real": round(real, 3),
            "p": round(p, 5)}


def _placebo_trade(bars, j, a, side, sl_atr, tp_atr, hold, cost):
    """One random entry at bar j's open -> R net of cost (stop distance, else ATR, as in trades_net)."""
    k = 1 if side == "long" else -1
    entry = bars[j]["open"]
    sl = entry - k * sl_atr * a if sl_atr else None
    tp = entry + k * tp_atr * a if tp_atr else None
    pos = sigstats._Pos({"id": "p", "price": entry, "sl": sl, "tp": tp, "symbol": ""}, side, bars[j]["datetime"])
    end = min(len(bars), j + hold)
    for b in bars[j:end]:
        hit = pos.bar(b)
        if hit:
            break
    else:
        hit = (pos.last, "time")
    if hit[0] is None:
        return None
    unit = pos.risk or a
    return (k * (hit[0] - entry) - cost) / unit


def bootstrap_ci(xs, n=BOOT, seed=7):
    """95% interval of the mean (percentile bootstrap, fixed seed: the same data gives the same answer)."""
    if len(xs) < 2:
        return None, None
    rnd, k = random.Random(seed), len(xs)
    means = sorted(sum(rnd.choice(xs) for _ in range(k)) / k for _ in range(n))
    return round(means[int(0.025 * n)], 3), round(means[int(0.975 * n) - 1], 3)


def run_config(bars, iv_s, family, p, cost, er):
    """All trades of one parameter set; R and points are net of `cost` (price units per round trip)."""
    fn = FAMILIES[family][0]
    trades, _ = sigstats.simulate(fn(bars, iv_s, p), bars, iv_s)
    times = [b["datetime"] for b in bars]
    out = []
    for t in trades:
        if t["reason"] == "no_data" or t["pts"] is None:
            continue
        risk = abs(t["entry"] - t["sl"]) if t["sl"] else None
        t["pts_gross"], t["pts"] = t["pts"], t["pts"] - cost
        t["r"] = round(t["pts"] / risk, 3) if risk else None
        j = max(0, min(len(times) - 1, _idx(times, t["t0"]) - 1))
        t["regime"] = None if er[j] is None else ("trend" if er[j] >= ER_TREND else "range")
        out.append(t)
    return out


def _idx(times, t):
    lo, hi = 0, len(times)
    while lo < hi:
        m = (lo + hi) // 2
        if times[m] < t:
            lo = m + 1
        else:
            hi = m
    return lo


def summarize(trades):
    closed = [t for t in trades if t["reason"] != "open" and t["r"] is not None]
    rs = [t["r"] for t in closed]
    lo, hi = bootstrap_ci(rs)
    agg = sigstats.aggregate(trades)
    return {"n": len(closed), "avg_r": agg["avg_r"], "sum_r": agg["sum_r"], "win_rate": agg["win_rate"],
            "profit_factor": agg["profit_factor"], "max_dd_r": agg["max_dd_r"], "ci": [lo, hi],
            "avg_bars": agg["avg_bars"]}


def verdict(is_s, oos_s, plc=None):
    if oos_s["n"] < MIN_TRADES:
        return "insufficient"
    if (oos_s["avg_r"] or 0) <= 0:
        return "reject"
    lo = oos_s["ci"][0]
    ok = lo is not None and lo > 0 and (is_s["avg_r"] or 0) > 0 and (plc is None or plc["p"] <= PLACEBO_P)
    return "candidate" if ok else "unproven"


def reasons(is_s, oos_s, plc=None):
    """Every gate a family failed, as codes + numbers (empty for a candidate): kept in the journal so the
    gates themselves can be scored later (server/monitor.py)."""
    out = []
    if oos_s["n"] < MIN_TRADES:
        out.append({"code": "few_trades", "n": oos_s["n"], "min": MIN_TRADES})
    if oos_s["avg_r"] is not None and oos_s["avg_r"] <= 0:
        out.append({"code": "loses", "avg_r": oos_s["avg_r"]})
    lo, hi = oos_s["ci"]
    if oos_s["n"] >= MIN_TRADES and (oos_s["avg_r"] or 0) > 0 and (lo is None or lo <= 0):
        out.append({"code": "ci_includes_0", "lo": lo, "hi": hi})
    if (is_s["avg_r"] or 0) <= 0:
        out.append({"code": "in_sample_loses", "avg_r": is_s["avg_r"]})
    if plc and plc["p"] > PLACEBO_P:
        out.append({"code": "placebo", "real": plc["real"], "placebo": plc["avg_r"], "p": plc["p"]})
    return out


def reason_text(r):
    c = r["code"]
    if c == "few_trades":
        return f"{r['n']} OOS trades < {r['min']}"
    if c == "loses":
        return f"OOS avg {r['avg_r']:+.2f}R <= 0"
    if c == "ci_includes_0":
        lo = "-" if r["lo"] is None else f"{r['lo']:+.2f}"
        hi = "-" if r["hi"] is None else f"{r['hi']:+.2f}"
        return f"95% interval {lo}..{hi} includes 0"
    if c == "in_sample_loses":
        return "in-sample avg <= 0"
    if c == "placebo":
        return f"random entries do as well ({r['placebo']:+.2f}R vs {r['real']:+.2f}R, p={r['p']:.3f})"
    return c


def _best(rows, lo, hi):
    """Parameter set with the best average R on trades that started in [lo, hi) (>= MIN_TRADES if possible)."""
    scored = []
    for p, tr in rows:
        s = summarize([t for t in tr if lo <= t["t0"] < hi])
        scored.append((p, s))
    ok = [x for x in scored if x[1]["n"] >= MIN_TRADES] or scored
    return max(ok, key=lambda x: x[1]["avg_r"] if x[1]["avg_r"] is not None else -math.inf)


def evaluate(bars, interval, cost=None, families=None, folds=FOLDS, oos_fraction=OOS_FRACTION, cost_src=None):
    """One (symbol bars, interval) -> per family: walk-forward OOS stats, verdict, parameters for live use.

    Walk-forward (anchored): the last ``oos_fraction`` of the bars is cut into ``folds`` windows; for each window
    the parameter set is chosen on ALL bars before it, and only its trades inside the window are kept. The
    windows together are the out-of-sample result of the whole procedure (choose, then trade), not of one
    lucky parameter set. ``params`` for live use / forward tests is then chosen on all bars ("is").
    Each parameter set is simulated once over all bars (its signals only ever use past bars), so a trade
    that spans a window border belongs to the window it started in."""
    bars = [b for b in bars if b["high"] >= b["low"]]
    iv_s = interval_seconds(interval) or 300
    if len(bars) < 300:
        raise ValueError(f"only {len(bars)} bars")
    bars = bars[:-1]                                   # the last bar is still forming
    tick = tick_of(bars)
    if cost is None:
        cost, cost_src = 2 * tick, "2 ticks"
    n = len(bars)
    first = int(n * (1 - oos_fraction))
    edges = [bars[first + (n - first) * k // folds]["datetime"] for k in range(folds)] + [math.inf]
    t_from = bars[0]["datetime"]
    er = efficiency_ratio([b["close"] for b in bars])
    out = {"interval": interval, "bars": n, "from": t_from, "split": edges[0], "to": bars[-1]["datetime"],
           "tick": tick, "cost": cost, "cost_src": cost_src or "given", "folds": folds, "configs": 0, "families": []}
    for fam in families or FAMILIES:
        rows = [(p, run_config(bars, iv_s, fam, p, cost, er)) for p in FAMILIES[fam][2]]
        out["configs"] += len(rows)
        oos_t, fold_rows = [], []
        for k in range(folds):
            p, _ = _best(rows, t_from, edges[k])
            tr = next(t for q, t in rows if q is p)
            got = [t for t in tr if edges[k] <= t["t0"] < edges[k + 1]]
            oos_t += got
            s = summarize(got)
            fold_rows.append({"start": edges[k], "label": label(fam, p), "n": s["n"], "avg_r": s["avg_r"]})
        oos_s = summarize(oos_t)
        p, is_s = _best(rows, t_from, math.inf)
        # random entries over the OOS bars only (same market period); skipped when the gate is already lost
        plc = (placebo(oos_t, bars[max(0, first - 20):], iv_s, cost)
               if oos_s["n"] >= MIN_TRADES and (oos_s["avg_r"] or 0) > 0 else None)
        regimes = {}
        for g in ("trend", "range"):
            sub = [t for t in oos_t if t["regime"] == g]
            if sub:
                s = summarize(sub)
                regimes[g] = {"n": s["n"], "avg_r": s["avg_r"], "win_rate": s["win_rate"]}
        oos_all = [summarize([t for t in tr if t["t0"] >= edges[0]])["avg_r"] for _, tr in rows]
        oos_all = [x for x in oos_all if x is not None]
        out["families"].append({
            "family": fam, "name": FAMILIES[fam][1], "params": p, "label": label(fam, p), "is": is_s, "oos": oos_s,
            "oos_regime": regimes, "verdict": verdict(is_s, oos_s, plc), "folds": fold_rows,
            "placebo": plc, "reasons": reasons(is_s, oos_s, plc),
            # how many different parameter sets the windows picked: 1 = stable, = folds = the choice is noise
            "stability": len({f["label"] for f in fold_rows}),
            # average OOS over ALL parameter sets: if only the chosen one is good, it was probably luck
            "oos_all_avg_r": round(sum(oos_all) / len(oos_all), 3) if oos_all else None,
        })
    return out


def forward_trades(bars, interval, family, params, since, cost):
    """Trades of a frozen parameter set that started after `since` (the last, forming bar is dropped)."""
    bars = bars[:-1]
    iv_s = interval_seconds(interval) or 300
    er = efficiency_ratio([b["close"] for b in bars])
    return [t for t in run_config(bars, iv_s, family, params, cost, er) if t["t0"] >= since]


def forward(bars, interval, family, params, since, cost):
    """Forward test on new bars: (stats, open trades)."""
    tr = forward_trades(bars, interval, family, params, since, cost)
    return summarize(tr), sum(t["reason"] == "open" for t in tr)


# ------------------------------------------------------------------ live (server/alerts.py kind "strategy")
LIVE_BARS = 1000      # bar history a live strategy alert keeps (EMA200 needs a few hundred bars to settle)


def clean_params(family, params):
    """Validate a family + parameters from the browser: known keys only, positive numbers in a sane range."""
    if family not in FAMILIES:
        raise ValueError(f"family must be one of {tuple(FAMILIES)}")
    keys = set().union(*(p.keys() for p in FAMILIES[family][2]))
    out = {}
    for k in sorted(keys):
        v = (params or {}).get(k)
        if v is None and k == "tp_r":
            out[k] = None
            continue
        if not isinstance(v, (int, float)) or isinstance(v, bool) or not 0 < v <= 500:
            raise ValueError(f"bad parameter {k}")
        out[k] = int(v) if float(v).is_integer() else float(v)
        if k in ("fast", "slow", "n") and not isinstance(out[k], int):
            raise ValueError(f"{k} must be a whole number of bars")
    if family == "ema_trend" and out["fast"] >= out["slow"]:
        raise ValueError("fast must be shorter than slow")
    if family == "rsi2_revert" and out["lo"] >= 50:
        raise ValueError("lo must be below 50")
    return out


def live_actions(bars, interval, family, params):
    """Closed bars (oldest first, the forming bar already removed) -> the signals of the LAST bar that change
    the strategy's own position, the way the EA would act on them:

      buy   when flat or short (the EA closes the short first)    sell  when flat or long
      close_long only while long, close_short only while short   same-direction entries are dropped

    The position before the last bar comes from replaying all earlier signals with their stops / targets
    (sigstats.simulate), so it matches the backtest: after a stop-out the strategy is flat again."""
    if len(bars) < 3:
        return []
    iv_s = interval_seconds(interval) or 300
    sigs = FAMILIES[family][0](bars, iv_s, params)
    t_last = bars[-1]["datetime"] + iv_s
    now = [s for s in sigs if s["price_time"] == t_last]
    if not now:
        return []
    trades, _ = sigstats.simulate([s for s in sigs if s["price_time"] < t_last], bars, iv_s)
    pos = next((t["side"] for t in trades if t["reason"] == "open"), None)
    out = []
    for s in now:
        a = s["action"]
        if a == "buy" and pos != "long":
            out.append(s)
            pos = "long"
        elif a == "sell" and pos != "short":
            out.append(s)
            pos = "short"
        elif (a == "close_long" and pos == "long") or (a == "close_short" and pos == "short"):
            out.append(s)
            pos = None
    return out
