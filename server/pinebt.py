"""Backtest the user's own Pine indicator on TradingView history, and say why it may still lose live.

A backtest that looks good and a live account that loses usually differ for known reasons. Each one is
measured here instead of assumed away:

  repaint     the indicator shows different signals in history than it did at the bar close. Checked with
              the repaint check (server/studywatch.py) for the same symbol / interval / inputs, and with the
              user's own live alerts on this indicator: signals that fired live but are missing from history
              now (or the other way round) are repaints that cost real money.
  fill        Pine strategies fill at the signal bar's close by default; a real order is placed after the
              close and fills at the next bar's open at best. Both are simulated; the verdict uses next open.
  cost        spread + slippage per round trip, measured on the user's MT5 reports when there are enough
              for the symbol's root (server/signals.cost_by_root), else 2 ticks.
  same bar    a bar that touches both the stop and the target counts as the stop (sigstats.simulate).
  luck        bootstrap 95% interval of the average R, both halves of the history must agree, and at least
              MIN_TRADES trades.

Signals come from the indicator's own plots with the same conditions as study alerts (studywatch.study_hit),
evaluated on closed bars only, then replayed like the MT5 EA trades (sigstats.simulate).
R = points / initial stop distance; without a stop, R = points / ATR(14) at the signal bar.

Nothing here places orders or is advice.
"""

import math

from . import lab, sigstats
from .signals import compute_levels, interval_seconds, plots_of
from .studywatch import study_hit, truthy, val

MIN_TRADES = 30
FILLS = ("close", "next_open")
# exits first: on a bar with both, the old position is closed before the new one opens
ROLES = {"exit_long": "close_long", "exit_short": "close_short", "long": "buy", "short": "sell"}
OPS = ("signal", "cross", "cross_up", "cross_down")


# ------------------------------------------------------------------ pure (unit tested)
def clean_rule(d):
    """Rule from the browser -> {long, short, exit_long, exit_short: cond | None}. Needs an entry."""
    if not isinstance(d, dict):
        raise ValueError("rule must be an object")
    out = {}
    for role in ROLES:
        c = d.get(role)
        if not c:
            out[role] = None
            continue
        if not isinstance(c, dict):
            raise ValueError(f"{role}: bad condition")
        try:
            col = int(c.get("col"))
        except (TypeError, ValueError):
            raise ValueError(f"{role}: bad plot column")
        if not 1 <= col <= 500:
            raise ValueError(f"{role}: bad plot column")
        op = c.get("op") or "signal"
        if op not in OPS:
            raise ValueError(f"{role}: op must be one of {OPS}")
        cond = {"col": col, "op": op, "title": str(c.get("title") or "")[:120]}
        if op != "signal":
            ref = c.get("ref") or "close"
            if ref not in ("close", "value"):
                raise ValueError(f"{role}: ref must be close or value")
            cond["ref"] = ref
            if ref == "value":
                try:
                    cond["value"] = float(c.get("value"))
                except (TypeError, ValueError):
                    raise ValueError(f"{role}: value must be a number")
        out[role] = cond
    if not out["long"] and not out["short"]:
        raise ValueError("choose a long or a short signal")
    return out


def closed_bars(bars):
    """Ascending, sane bars without the last one (still forming)."""
    bars = sorted((b for b in bars if b["high"] >= b["low"]), key=lambda b: b["datetime"])
    return bars[:-1]


def actions_at(rule, row, prev, close, prev_close):
    """Actions whose condition holds on one closed bar, in ROLES order."""
    if row is None:
        return []
    return [a for role, a in ROLES.items() if rule.get(role) and study_hit(rule[role], row, prev, close, prev_close)]


def build_signals(bars, rows, iv_s, rule, risk=None, fill="next_open", pit=None, only=None):
    """Indicator rows + closed bars -> (signals for sigstats.simulate, events, blocked).

    events: [(bar_time, action)] where a condition held at a bar close (what a live alert would fire on),
    used to compare with live signals. blocked: entries whose stop / target could not be placed.
    With fill="next_open" a signal on bar i fills at bar i+1's open (no signal on the last closed bar).
    pit: {time: point-in-time record} - use what the chart showed at each close instead of history (bars
    without a record give no signal). only: set of bar times that may signal."""
    atr = lab.atr(bars)
    out, events, blocked = [], [], 0
    for i in range(1, len(bars)):
        b, pb = bars[i], bars[i - 1]
        t = int(b["datetime"])
        if only is not None and t not in only:
            continue
        if pit is not None:
            rec = pit.get(t)
            if not rec or rec.get("missing"):
                continue
            row, acts = rec["row"], actions_at(rule, rec["row"], rec["prev"], rec["close"], rec["prev_close"])
        else:
            row = rows.get(t)
            acts = actions_at(rule, row, rows.get(int(pb["datetime"])), b["close"], pb["close"])
        for action in acts:
            events.append((t, action))
            if fill == "next_open":
                if i + 1 >= len(bars):
                    continue
                price, t = bars[i + 1]["open"], bars[i + 1]["datetime"]
            else:
                price, t = b["close"], b["datetime"] + iv_s
            sl = tp = None
            if action in ("buy", "sell") and risk:
                try:
                    sl, tp = compute_levels(action, price, risk, plots_of(row))
                except ValueError:
                    blocked += 1
                    continue
            out.append({"id": f"{i}{action}", "action": action, "price": price, "price_time": t, "created_at": t,
                        "sl": sl, "tp": tp, "symbol": "", "interval": None, "atr": atr[i],
                        "bar_time": int(b["datetime"]), "source": {"alert_id": None, "name": ""}})
    return out, events, blocked


def trades_net(signals, bars, iv_s, cost):
    """Simulated trades with points net of ``cost`` and R (stop distance, else ATR at the signal)."""
    by_id = {s["id"]: s for s in signals}
    trades, _ = sigstats.simulate(signals, bars, iv_s)
    out = []
    for t in trades:
        if t["reason"] == "no_data" or t["pts"] is None:
            continue
        s = by_id.get(t["id"]) or {}
        unit = abs(t["entry"] - t["sl"]) if t["sl"] else s.get("atr")
        t["pts_gross"], t["pts"] = t["pts"], t["pts"] - cost
        t["r_gross"] = round(t["pts_gross"] / unit, 3) if unit else None
        t["r"] = round(t["pts"] / unit, 3) if unit else None
        t["bar_time"] = s.get("bar_time")
        out.append(t)
    return out


def stats(trades):
    closed = [t for t in trades if t["reason"] != "open" and t["r"] is not None]
    s = lab.summarize(trades)
    gross = [t["r_gross"] for t in closed if t["r_gross"] is not None]
    s["avg_r_gross"] = round(sum(gross) / len(gross), 3) if gross else None
    s["ambiguous"] = sum(t["ambiguous"] for t in closed)
    return s


def halves(trades):
    closed = sorted((t for t in trades if t["reason"] != "open" and t["r"] is not None), key=lambda t: t["t0"])
    k = len(closed) // 2
    return [stats(closed[:k]), stats(closed[k:])]


def regimes(trades, bars):
    er = lab.efficiency_ratio([b["close"] for b in bars])
    times = [b["datetime"] for b in bars]
    groups = {}
    for t in trades:
        j = max(0, min(len(times) - 1, lab._idx(times, t["t0"]) - 1))
        if er[j] is not None:
            groups.setdefault("trend" if er[j] >= lab.ER_TREND else "range", []).append(t)
    return {g: {k: v for k, v in stats(ts).items() if k in ("n", "avg_r", "win_rate")} for g, ts in groups.items()}


def reconcile(events, live, start, end):
    """History events vs live signals on the same bars: [(bar_time, action)] each.

    Only bars in [start, end] and actions the live alerts can emit are compared. A live signal missing from
    history (or a history signal that never fired live) means the indicator changed its past: a repaint."""
    acts = {a for _, a in live}
    h = {(t, a) for t, a in events if start <= t <= end and a in acts}
    lv = {(t, a) for t, a in live if start <= t <= end}
    return {"from": start, "to": end, "live": len(lv), "history": len(h), "matched": len(h & lv),
            "live_only": sorted(lv - h)[:20], "history_only": sorted(h - lv)[:20],
            "n_live_only": len(lv - h), "n_history_only": len(h - lv)}


def verify(bars, rows, rule, pit, cols=(), tol=1e-4, limit=10):
    """History vs point in time on the bars in ``pit``: did each signal exist at its bar's close?

    only_history: signals history shows now that were NOT there at the close (made up afterwards)
    only_pit:     signals that were there at the close and are gone from history (erased afterwards)
    drift:        bars where a plot the rule / stop uses has a different value now than at the close"""
    prev_t = {int(b["datetime"]): int(bars[i - 1]["datetime"]) for i, b in enumerate(bars) if i}
    by_t = {int(b["datetime"]): b for b in bars}
    checked = missing = drift = 0
    conf, only_h, only_p, examples = 0, 0, 0, []
    for t in sorted(pit):
        rec = pit[t]
        if rec.get("missing") or t not in prev_t:
            missing += 1
            continue
        checked += 1
        b, pt = by_t[t], prev_t[t]
        h = set(actions_at(rule, rows.get(t), rows.get(pt), b["close"], by_t[pt]["close"]))
        p = set(actions_at(rule, rec["row"], rec["prev"], rec["close"], rec["prev_close"]))
        conf += len(h & p)
        only_h += len(h - p)
        only_p += len(p - h)
        for a in sorted(h - p):
            if len(examples) < limit:
                examples.append({"t": t, "action": a, "history": True, "at_close": False})
        for a in sorted(p - h):
            if len(examples) < limit:
                examples.append({"t": t, "action": a, "history": False, "at_close": True})
        hv, pv = rows.get(t), rec["row"]
        if hv is not None and any(not _close_enough(val(hv, c), val(pv, c), tol) for c in cols):
            drift += 1
    return {"checked": checked, "missing": missing, "confirmed": conf, "only_history": only_h, "only_pit": only_p,
            "drift": drift, "examples": examples}


def _close_enough(a, b, tol):
    if a is None or b is None:
        return a is None and b is None
    return abs(a - b) <= tol * max(1.0, abs(a), abs(b))


def rule_cols(rule, risk):
    cols = {c["col"] for c in rule.values() if c}
    for side in ("sl", "tp"):
        if risk and risk.get(side + "_mode") == "plot":
            cols.add(int(risk[side]))
    return sorted(cols)


def repaint_for_rule(check, rule, risk):
    """The live repaint check's verdict as it matters to this rule. "values" (signals held, some lines changed after
    the close) is a repaint for a rule or stop that uses one of the changed plots, else only a note."""
    if not check:
        return None
    v = check.get("verdict")
    if v == "values" and set(check.get("changed_cols") or ()) & set(rule_cols(rule, risk)):
        return "repaints"
    return v


def pit_times(bars, rows, rule, window, older):
    """Bars to check at their own close: every bar of the last ``window`` closed bars (both kinds of repaint)
    + up to ``older`` older bars where history shows a signal (signals made up afterwards)."""
    closed = closed_bars(bars)
    win = [int(b["datetime"]) for b in closed[-window:]] if window else []
    first = win[0] if win else float("inf")
    sig = []
    for i in range(1, len(closed)):
        t = int(closed[i]["datetime"])
        if t >= first:
            break
        pb = closed[i - 1]
        if actions_at(rule, rows.get(t), rows.get(int(pb["datetime"])), closed[i]["close"], pb["close"]):
            sig.append(t)
    return win, sig[-older:] if older else []


def verdict(main, half, repaint, recon, pv=None):
    """promising | unproven | no_edge | insufficient | repaints (worst first)."""
    if repaint == "repaints" or (recon and (recon["n_live_only"] or recon["n_history_only"])):
        return "repaints"
    if pv and (pv["only_history"] or pv["only_pit"]):
        return "repaints"
    if main["n"] < MIN_TRADES:
        return "insufficient"
    if (main["avg_r"] or 0) <= 0:
        return "no_edge"
    lo = main["ci"][0]
    if lo is not None and lo > 0 and all((h["avg_r"] or 0) > 0 for h in half):
        return "promising"
    return "unproven"


def warnings(by_fill, half, repaint, recon, cost_src, entries=0, blocked=0, pv=None):
    """Codes + numbers the UI turns into sentences: why the live result may be worse than this."""
    w = []
    if pv and (pv["only_history"] or pv["only_pit"]):
        w.append({"code": "pit_repaint", "only_history": pv["only_history"], "only_pit": pv["only_pit"],
                  "checked": pv["checked"]})
    if pv and pv["drift"]:
        w.append({"code": "pit_drift", "count": pv["drift"], "checked": pv["checked"]})
    pit_ok = bool(pv and pv["checked"])
    if blocked and blocked >= 0.1 * max(1, entries):
        # same as live: an alert whose stop / target cannot be placed is blocked, never sent without it
        w.append({"code": "blocked", "count": blocked, "of": entries})
    c, n = by_fill["close"], by_fill["next_open"]
    if repaint in (None, "pending") and not pit_ok:
        w.append({"code": "repaint_unchecked"})
    elif repaint == "repaints":
        w.append({"code": "repaints"})
    elif repaint == "intrabar":
        w.append({"code": "intrabar"})
    elif repaint == "values":
        w.append({"code": "repaint_values"})
    if recon and (recon["n_live_only"] or recon["n_history_only"]):
        w.append({"code": "live_mismatch", "live_only": recon["n_live_only"], "history_only": recon["n_history_only"]})
    if c["avg_r"] is not None and n["avg_r"] is not None and c["avg_r"] - n["avg_r"] >= 0.05:
        w.append({"code": "fill", "close": c["avg_r"], "next_open": n["avg_r"]})
    g, net = n.get("avg_r_gross"), n["avg_r"]
    if g and g > 0 and net is not None and (g - net) / g >= 0.25:
        w.append({"code": "cost", "share": round((g - net) / g, 3), "src": cost_src})
    if n["n"] and n.get("ambiguous", 0) / n["n"] >= 0.05:
        w.append({"code": "same_bar", "count": n["ambiguous"]})
    if len(half) == 2 and half[0]["n"] and half[1]["n"] and ((half[0]["avg_r"] or 0) > 0) != ((half[1]["avg_r"] or 0) > 0):
        w.append({"code": "unstable", "first": half[0]["avg_r"], "second": half[1]["avg_r"]})
    if n["n"] < MIN_TRADES:
        w.append({"code": "few_trades", "n": n["n"], "min": MIN_TRADES})
    return w


def run(bars, rows, interval, rule, risk=None, cost=None, cost_src=None, repaint=None, live=None,
        pit=None, window=None):
    """Everything above for one (symbol, interval, indicator) -> report dict (``trades`` = next-open fills).

    pit / window: point-in-time records ({time: record}) and the bar times of the exact window. Adds
    ``verified``: history vs at-the-close on every checked bar, and on the window a backtest of the signals
    as they were at the close next to the history replay of the same bars."""
    iv_s = interval_seconds(interval) or 300
    bars = closed_bars(bars)
    if len(bars) < 100:
        raise ValueError(f"only {len(bars)} bars")
    with_rows = [b for b in bars if int(b["datetime"]) in rows]
    if len(with_rows) < 50:
        raise ValueError("TradingView sent no indicator history for these bars")
    tick = lab.tick_of(bars)
    if cost is None:
        cost, cost_src = 2 * tick, "2 ticks"
    by_fill, trades, events, blocked = {}, {}, [], 0
    for fill in FILLS:
        sigs, ev, bl = build_signals(bars, rows, iv_s, rule, risk, fill)
        trades[fill] = trades_net(sigs, bars, iv_s, cost)
        by_fill[fill] = stats(trades[fill])
        if fill == "next_open":
            events, blocked = ev, bl
    main = by_fill["next_open"]
    half = halves(trades["next_open"])
    recon = None
    if live:
        start = min(t for t, _ in live)
        recon = reconcile(events, live, start, int(bars[-1]["datetime"]))
    verified = None
    if pit:
        pv = verify(bars, rows, rule, pit, rule_cols(rule, risk))
        verified = {**pv, "window": None}
        win = set(window or [])
        if win:
            t_pit = trades_net(build_signals(bars, rows, iv_s, rule, risk, "next_open", pit=pit, only=win)[0], bars, iv_s, cost)
            t_his = trades_net(build_signals(bars, rows, iv_s, rule, risk, "next_open", only=win)[0], bars, iv_s, cost)
            verified["window"] = {"from": min(win), "to": max(win), "bars": len(win),
                                  "at_close": stats(t_pit), "history": stats(t_his),
                                  "trades": sorted(t_pit, key=lambda t: t["t0"], reverse=True)[:100]}
    else:
        pv = None
    return {
        "verified": verified,
        "interval": interval, "bars": len(bars), "from": bars[0]["datetime"], "to": bars[-1]["datetime"],
        "indicator_from": with_rows[0]["datetime"], "tick": tick, "cost": cost, "cost_src": cost_src or "given",
        "fills": by_fill, "halves": half, "regimes": regimes(trades["next_open"], bars),
        "signals": len(events), "blocked": blocked, "repaint": repaint or "unchecked", "reconcile": recon,
        "verdict": verdict(main, half, repaint, recon, pv),
        "warnings": warnings(by_fill, half, repaint, recon, cost_src or "given",
                             sum(a in ("buy", "sell") for _, a in events), blocked, pv),
        "trades": sorted(trades["next_open"], key=lambda t: t["t0"], reverse=True)[:300],
        "equity": _equity(trades["next_open"]),
    }


def _equity(trades, points=400):
    closed = sorted((t for t in trades if t["reason"] != "open" and t["r"] is not None), key=lambda t: t["t1"] or 0)
    eq, out = 0.0, []
    for t in closed:
        eq += t["r"]
        out.append([t["t1"], round(eq, 3)])
    if len(out) > points:
        step = math.ceil(len(out) / points)
        out = out[::step] + ([out[-1]] if (len(out) - 1) % step else [])
    return out


# ------------------------------------------------------------------ scan: every signal of the script, ranked
SCAN_HOLD = 20        # bars: time exit when neither the stop nor the target was hit
SCAN_K = 1.5          # stop = k x ATR(14) at the signal bar ...
SCAN_TP_R = 2.0       # ... target = 2R  (the user's own stop / target replace both when given)


def bootstrap_ci_alpha(xs, alpha, n=4000, seed=7):
    """Two-sided (1 - alpha) percentile bootstrap interval of the mean."""
    if len(xs) < 2:
        return None, None
    import random
    rnd, k = random.Random(seed), len(xs)
    means = sorted(sum(rnd.choice(xs) for _ in range(k)) / k for _ in range(n))
    lo = means[max(0, int(alpha / 2 * n))]
    hi = means[min(n - 1, int((1 - alpha / 2) * n) - 1)]
    return round(lo, 3), round(hi, 3)


def signal_trades(bars, rows, iv_s, col, side, cost, risk=None, pit=None, hold=SCAN_HOLD):
    """One signal plot as its own entry rule: enter at the next bar's open in ``side`` (buy | sell), exit at the
    stop / target or after ``hold`` bars; signals while a trade is open are ignored (no overlap)."""
    cond = {"col": col, "op": "signal"}
    atr = lab.atr(bars)
    k = 1 if side == "buy" else -1
    sigs, busy, blocked = [], -1, 0
    for i in range(1, len(bars) - 1):
        if i <= busy:
            continue
        t = int(bars[i]["datetime"])
        if pit is not None:
            rec = pit.get(t)
            if not rec or rec.get("missing"):
                continue
            row, hit = rec["row"], study_hit(cond, rec["row"], rec["prev"], rec["close"], rec["prev_close"])
        else:
            row = rows.get(t)
            hit = row is not None and study_hit(cond, row, rows.get(int(bars[i - 1]["datetime"])),
                                                bars[i]["close"], bars[i - 1]["close"])
        if not hit or atr[i] is None:
            continue
        price, t_in = bars[i + 1]["open"], bars[i + 1]["datetime"]
        if risk and risk.get("sl_mode", "none") != "none":
            try:
                sl, tp = compute_levels(side, price, risk, plots_of(row))
            except ValueError:
                blocked += 1
                continue
        else:
            sl = price - k * SCAN_K * atr[i]
            tp = price + k * SCAN_TP_R * SCAN_K * atr[i]
        j = min(len(bars) - 1, i + hold)
        sigs.append({"id": f"{i}", "action": side, "price": price, "price_time": t_in, "created_at": t_in,
                     "sl": sl, "tp": tp, "symbol": "", "interval": None, "atr": atr[i], "bar_time": t,
                     "source": {"alert_id": None, "name": ""}})
        if j > i + 1:
            t_out = bars[j]["datetime"] + iv_s
            sigs.append({"id": f"{i}x", "action": "close_long" if k > 0 else "close_short",
                         "price": bars[j]["close"], "price_time": t_out, "created_at": t_out, "symbol": "",
                         "interval": None, "source": {"alert_id": None, "name": ""}})
        busy = j
    return trades_net(sigs, bars, iv_s, cost), blocked


def scan(bars, rows, interval, plots, cost=None, cost_src=None, risk=None, pit=None):
    """Every buy / sell signal plot of the script, tested alone on history and (when ``pit``) checked at the
    bar close. Intervals are widened for the number of signals tested (Bonferroni): with 30 signals one
    of them looks good by luck alone at the usual 95%."""
    from .sigclass import classify
    iv_s = interval_seconds(interval) or 300
    bars = closed_bars(bars)
    if len(bars) < 100:
        raise ValueError(f"only {len(bars)} bars")
    tick = lab.tick_of(bars)
    if cost is None:
        cost, cost_src = 2 * tick, "2 ticks"
    cands = []
    for p in plots:
        c = classify(p)
        if c["side"] in ("buy", "sell"):
            cands.append((p, c))
    runs = []
    for p, c in cands:
        tr, blocked = signal_trades(bars, rows, iv_s, p["col"], c["side"], cost, risk)
        runs.append((p, c, tr, blocked))
    # only signals that traded are tests; one that never fired cannot be lucky
    alpha = 0.05 / max(1, sum(1 for *_, tr, _b in runs if tr))
    out = []
    for p, c, tr, blocked in runs:
        side, col = c["side"], p["col"]
        s = stats(tr)
        closed = [t["r"] for t in tr if t["reason"] != "open" and t["r"] is not None]
        s["ci_adj"] = list(bootstrap_ci_alpha(closed, alpha))
        half = halves(tr)
        ver = None
        if pit:
            rule = clean_rule({"long" if side == "buy" else "short": {"col": col}})
            pv = verify(bars, rows, rule, pit, [col])
            ver = {k: pv[k] for k in ("checked", "confirmed", "only_history", "only_pit")}
        if ver and (ver["only_history"] or ver["only_pit"]):
            v = "repaints"
        elif not tr and not blocked:
            v = "silent"
        elif s["n"] < MIN_TRADES:
            v = "insufficient"
        elif (s["avg_r"] or 0) <= 0:
            v = "no_edge"
        elif s["ci_adj"][0] is not None and s["ci_adj"][0] > 0 and all((h["avg_r"] or 0) > 0 for h in half):
            v = "promising"
        else:
            v = "unproven"
        out.append({"col": col, "title": p.get("title") or p.get("id"), "text": p.get("text") or p.get("char") or "",
                    "kind": p.get("kind"), "side": side, "why": c["why"], "stats": s,
                    "halves": [h["avg_r"] for h in half], "blocked": blocked, "verified": ver, "verdict": v})
    order = {"promising": 0, "unproven": 1, "no_edge": 2, "insufficient": 3, "repaints": 4, "silent": 5}
    out.sort(key=lambda x: (order[x["verdict"]], -(x["stats"]["avg_r"] if x["stats"]["avg_r"] is not None else -9)))
    return {"interval": interval, "bars": len(bars), "from": bars[0]["datetime"], "to": bars[-1]["datetime"],
            "cost": cost, "cost_src": cost_src or "given", "tested": sum(1 for x in out if x["verdict"] != "silent"),
            "candidates": len(cands), "alpha": round(alpha, 5),
            "hold": SCAN_HOLD, "k_atr": SCAN_K, "tp_r": SCAN_TP_R, "own_risk": bool(risk and risk.get("sl_mode", "none") != "none"),
            "signals": out}


def scan_pit_times(bars, rows, cols, window, older_per, cap=400):
    """Shared exact window + up to ``older_per`` older signal bars of each column (one record serves all)."""
    closed = closed_bars(bars)
    win = [int(b["datetime"]) for b in closed[-window:]] if window else []
    first = win[0] if win else float("inf")
    older = set()
    for col in cols:
        hits = [int(b["datetime"]) for b in closed if int(b["datetime"]) < first
                and truthy(val(rows.get(int(b["datetime"])), col))]
        older.update(hits[-older_per:] if older_per else [])
    rest = sorted(older)[-max(0, cap - len(win)):] if cap > len(win) else []
    return win, rest
