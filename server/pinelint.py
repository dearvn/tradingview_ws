"""Static repaint / realism check of a Pine source: what a backtest cannot see by replaying history.

The point-in-time check (pit.py) recomputes the script on a series that ends at bar T, but TradingView does not
cut the data of request.security() at T, and timenow is "now" in both runs. So a script that reads a higher
timeframe with lookahead, or keys logic off the wall clock, passes point in time as clean while its history is
not what it showed live. Only the source shows it (or a live repaint check that runs for many bars).

Found by auditing real futures scripts (2026-12-08): a "No Repaint" strategy whose 10m Bollinger basis changed on
30 of 30 bars after the close (open with lookahead_off), daily high/low with lookahead_on, timenow session
anchors, plotshapes outside the bar-close gate, a v6 strategy that never filled an order (margin 100%).

lint(source) -> {"version", "kind", "findings": [{code, severity, line, text}], "counts", "pit_blind"}
severity: error = history is not what the script showed live (the backtest is not trustworthy);
          warn  = live results will differ (intrabar, fills, sessions); info = worth a look.
"""

import re

SAFE_WITHOUT_OFFSET = {"open", "time", "time_close", "time_tradingday", "syminfo.tickerid", "syminfo.ticker"}
MARGIN_CAPITAL = 500_000   # below this a v6 strategy without margin_long may not afford one index future
SAME_TF = {"timeframe.period", '""', "''", "timeframe.main_period"}

_OFFSET = re.compile(r"\[\s*([1-9]\d*)\s*\]\s*$")
_VERSION = re.compile(r"//\s*@version\s*=\s*(\d+)")


def _strip_comments(src):
    """Source with // comments blanked (strings kept), same line count."""
    out = []
    for line in src.splitlines():
        q, i, cut = None, 0, len(line)
        while i < len(line):
            ch = line[i]
            if q:
                if ch == "\\":
                    i += 1
                elif ch == q:
                    q = None
            elif ch in "\"'":
                q = ch
            elif line.startswith("//", i):
                cut = i
                break
            i += 1
        out.append(line[:cut])
    return "\n".join(out)


def _blank_strings(code):
    """Code with the inside of every string literal blanked (same length): keywords in text are not code."""
    return re.sub(r'"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'', lambda m: m.group(0)[0] + " " * (len(m.group(0)) - 2) + m.group(0)[-1], code)


def _line_of(code, pos):
    return code.count("\n", 0, pos) + 1


def _calls(code, name):
    """(line, args text) of every call ``name(...)`` (multi-line calls included)."""
    out = []
    for m in re.finditer(r"(?<![\w.])" + re.escape(name) + r"\s*\(", code):
        i, depth, q = m.end(), 1, None
        while i < len(code) and depth:
            ch = code[i]
            if q:
                if ch == "\\":
                    i += 1
                elif ch == q:
                    q = None
            elif ch in "\"'":
                q = ch
            elif ch in "([":
                depth += 1
            elif ch in ")]":
                depth -= 1
            i += 1
        out.append((_line_of(code, m.start()), code[m.end():i - 1]))
    return out


def _split_args(s):
    parts, depth, q, cur = [], 0, None, ""
    for i, ch in enumerate(s):
        if q:
            cur += ch
            if ch == q and s[i - 1] != "\\":
                q = None
            continue
        if ch in "\"'":
            q = ch
        elif ch in "([":
            depth += 1
        elif ch in ")]":
            depth -= 1
        elif ch == "," and depth == 0:
            parts.append(cur.strip())
            cur = ""
            continue
        cur += ch
    if cur.strip():
        parts.append(cur.strip())
    return parts


def _args(s, names):
    """Positional + named arguments -> {name: text} for the given positional names."""
    out, pos = {}, 0
    for p in _split_args(s):
        m = re.match(r"^([A-Za-z_]\w*)\s*=(?!=)\s*(.*)$", p, re.S)
        if m and m.group(1) in names:
            out[m.group(1)] = m.group(2).strip()
        elif not m:
            if pos < len(names):
                out[names[pos]] = p
            pos += 1
    return out


def _has_offset(expr):
    expr = re.sub(r"\s+", " ", expr).strip()
    if expr.startswith("[") and expr.endswith("]"):      # tuple: every element needs its own offset
        items = _split_args(expr[1:-1])
        return bool(items) and all(_has_offset(x) for x in items)
    return bool(_OFFSET.search(expr))


def _snip(code, line):
    return code.splitlines()[line - 1].strip()[:160] if 0 < line <= code.count("\n") + 1 else ""


def lint(source):
    code = _strip_comments(source or "")
    bare = _blank_strings(code)     # for keyword searches; `code` keeps strings for argument / timezone parsing
    vm = _VERSION.search(source or "")
    version = int(vm.group(1)) if vm else None
    kind = "strategy" if re.search(r"(?m)^\s*strategy\s*\(", code) else "indicator" if re.search(r"(?m)^\s*(indicator|study)\s*\(", code) else "library"
    found = []

    def add(code_, severity, line, **extra):
        found.append({"code": code_, "severity": severity, "line": line, "text": _snip(code, line), **extra})

    # 1. request.security: future leak / history-live mismatch (invisible to point in time)
    for line, a in _calls(code, "request.security") + _calls(code, "security"):
        arg = _args(a, ["symbol", "timeframe", "expression", "gaps", "lookahead"])
        tf, expr, la = arg.get("timeframe", ""), arg.get("expression", ""), arg.get("lookahead", "")
        if not expr or tf.strip() in SAME_TF:
            continue
        on = "lookahead_on" in la
        if on and not _has_offset(expr) and re.sub(r"\s+", "", expr) not in SAFE_WITHOUT_OFFSET:
            add("future_leak", "error", line, expr=expr[:80])
        elif not on:
            add("htf_mismatch", "warn", line, expr=expr[:80])

    # 2. wall clock: the same historical bar evaluates differently depending on when the chart loads
    for m in re.finditer(r"\btimenow\b", bare):
        add("timenow", "error", _line_of(code, m.start()))
        break

    # 3. drawn back in time: a mark that looks earlier than it was known
    for m in re.finditer(r"\boffset\s*=\s*-\s*[\w(]", bare):
        add("negative_offset", "warn", _line_of(code, m.start()))
    for m in re.finditer(r"\b(label|line|box)\.new\s*\(\s*(x1\s*=\s*)?bar_index\s*-\s*[\w(]", bare):
        add("drawn_back", "info", _line_of(code, m.start()))
    if re.search(r"\b(label|line|box)\.delete\s*\(", bare):
        m = re.search(r"\b(label|line|box)\.delete\s*\(", bare)
        add("deletes_drawings", "info", _line_of(code, m.start()))

    # 4. intrabar: signals decided on the forming bar
    if re.search(r"\bcalc_on_every_tick\s*=\s*true\b", bare):
        m = re.search(r"\bcalc_on_every_tick\s*=\s*true\b", bare)
        add("every_tick", "warn", _line_of(code, m.start()))
    for m in re.finditer(r"\bvarip\b", bare):
        add("varip", "warn", _line_of(code, m.start()))
        break
    alerts = re.search(r"(?<![\w.])(alertcondition|alert)\s*\(", bare)
    if alerts and kind == "indicator" and "barstate.isconfirmed" not in bare:
        add("unconfirmed_alerts", "warn", _line_of(code, alerts.start()))

    # 5. sessions on a fixed UTC offset: one hour off for ~8 months of the year in the US
    for m in re.finditer(r"[\"'](UTC|GMT)\s*[+-]\s*\d{1,2}(:\d\d)?[\"']", code):
        add("fixed_utc", "warn", _line_of(code, m.start()))
        break

    # 6. Pine v6 specifics
    if version and version >= 6:
        if kind == "strategy":
            # v6 defaults margin to 100%: one ES (~$340k notional) on a $25k account is rejected -> 0 trades.
            # The default capital (1,000,000) covers one contract, so only a small declared capital is flagged.
            st = _calls(code, "strategy")
            if st and "margin_long" not in st[0][1]:
                cap = re.search(r"\binitial_capital\s*=\s*([\d_.]+)", st[0][1])
                if cap and float(cap.group(1).replace("_", "")) < MARGIN_CAPITAL:
                    add("v6_margin", "warn", st[0][0], capital=float(cap.group(1).replace("_", "")))
        for m in re.finditer(r"\b(and|or)\s+(not\s+)?ta\.\w+\s*\(", bare):
            add("v6_short_circuit", "warn", _line_of(code, m.start()))

    counts = {s: sum(f["severity"] == s for f in found) for s in ("error", "warn", "info")}
    pit_blind = any(f["code"] in ("future_leak", "htf_mismatch", "timenow") for f in found)
    return {"version": version, "kind": kind, "findings": found, "counts": counts, "pit_blind": pit_blind}


def leaks(result):
    """Error findings: the history of this script is not what it showed live."""
    return [f for f in (result or {}).get("findings") or [] if f["severity"] == "error"]
