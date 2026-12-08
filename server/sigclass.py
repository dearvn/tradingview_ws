"""Which plots of a Pine indicator are buy / sell / exit signals, guessed from what the user sees.

Pine scripts do not declare "this is a buy signal". What they do show: the plot's title and text ("Buy",
"Strong Sell", "ENTER CALL", "EXIT PUT"), the shape (triangle up / down), where it sits (below the bar = a
bottom / buy, above = a top / sell) and its color (green / red). Each clue adds to a score; the strongest
clue is the words. alertcondition() titles are the script author's own "this is a signal", so they rank
first when picking the default pair.

classify(plot)   -> {"side": buy | sell | exit | None, "score", "why": [clues]}
suggest(plots)   -> {"long": col | None, "short": col | None} the clearest buy and sell signals
"""

import re

SIGNAL_KINDS = ("shape", "char", "arrow", "alert")

_W = r"(?:^|[^a-z])"     # word start: CALL in "ENTER CALL", not in "recall"
_E = r"(?:$|[^a-z])"
EXIT = re.compile(_W + r"(exit|take profit|tp|stop loss|sl|out|close long|close short|close position|"
                  r"cover short|flat)" + _E)
BUY = re.compile(_W + r"(buy|long|call|calls|bull|bullish|bottom|support|up|rise|pump|hammer|sb|b|hl|ll|"
                 r"golden)" + _E)
SELL = re.compile(_W + r"(sell|short|put|puts|bear|bearish|top|resistance|down|dn|drop|fall|dump|"
                  r"dark cloud|ss|s|hh|lh|death)" + _E)
STRONG = re.compile(_W + r"(buy|sell|long|short|call|put|calls|puts)" + _E)
SUFFIX = re.compile(r"[-_ ](u|up|d|dn|down)$")      # "R-U" / "R-D"


def _rgb(color):
    c = (color or "").strip().lower()
    m = re.match(r"#([0-9a-f]{6})", c)
    if m:
        h = m.group(1)
        return int(h[:2], 16), int(h[2:4], 16), int(h[4:], 16)
    m = re.match(r"rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)", c)
    return tuple(int(x) for x in m.groups()) if m else None


def color_side(color):
    """+1 green-ish, -1 red-ish, 0 otherwise."""
    rgb = _rgb(color)
    if not rgb:
        return 0
    r, g, _ = rgb
    return 1 if g > r + 40 else -1 if r > g + 40 else 0


def _text(p):
    raw = " ".join(str(x) for x in (p.get("title"), p.get("text"), p.get("char")) if x)
    return raw.lower().replace("&gt;", ">").replace("&lt;", "<").replace("&amp;", "&")


def classify(p):
    """One spec plot -> {"side", "score", "why"}. side None = not a signal or no clear direction."""
    if p.get("kind") not in SIGNAL_KINDS:
        return {"side": None, "score": 0, "why": []}
    txt = _text(p)
    if EXIT.search(txt):
        return {"side": "exit", "score": 3, "why": ["text"]}
    s, why = 0, []
    b, se = bool(BUY.search(txt)), bool(SELL.search(txt))
    m = SUFFIX.search(txt)
    if m and not (b or se):
        b, se = m.group(1) in ("u", "up"), m.group(1) in ("d", "dn", "down")
    if b != se:                       # words for both sides ("BUY A Put") are read by the stronger word below
        s += 4 if b else -4          # words beat shape + location + color together
        why.append("text")
    elif b and se:
        strong = [x for x in STRONG.findall(txt)]
        if strong:
            last = strong[-1]        # "BUY A Put": what is bought decides
            s += 4 if last in ("buy", "long", "call", "calls") else -4
            why.append("text")
    shape = (p.get("shape") or "").lower()
    if "up" in shape:
        s += 2
        why.append("shape")
    elif "down" in shape:
        s -= 2
        why.append("shape")
    loc = p.get("location") or ""
    if loc == "BelowBar":
        s += 1
        why.append("below bar")
    elif loc == "AboveBar":
        s -= 1
        why.append("above bar")
    cs = color_side(p.get("color"))
    if cs:
        s += cs
        why.append("color")
    side = "buy" if s >= 2 else "sell" if s <= -2 else None
    return {"side": side, "score": abs(s), "why": why}


def rank(p, c):
    """How clearly this plot is the script's main signal (higher = better default)."""
    txt = _text(p)
    r = c["score"]
    if STRONG.search(txt):
        r += 3
    if p.get("kind") == "alert":       # the author's own "this is a signal"
        r += 5
    if re.search(r"strong|enter|entry|good", txt):
        r += 1
    if re.search(r"weak|bad", txt):
        r -= 1
    if p.get("hidden"):
        r -= 2
    return r


def classify_all(plots):
    return [{"col": p["col"], **classify(p)} for p in plots]


def suggest(plots):
    best = {"buy": None, "sell": None}
    for p in plots:
        c = classify(p)
        if c["side"] in best:
            r = rank(p, c)
            if best[c["side"]] is None or r > best[c["side"]][0]:
                best[c["side"]] = (r, p["col"])
    return {"long": best["buy"] and best["buy"][1], "short": best["sell"] and best["sell"][1]}
