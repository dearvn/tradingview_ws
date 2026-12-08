"""The user's own TradingView content: Pine scripts (private / invite-only / built-in) and saved chart layouts.

Everything here runs with the user's own ``sessionid`` against TradingView's internal endpoints
(undocumented, may change). Nothing is cached outside this process.

- ``list_scripts``  -> scripts saved in the account (``USER;…``) and the user's published ones (``PUB;…``)
- ``script_meta``   -> metaInfo of a script; its compiled IL lives at ``metaInfo.defaults.inputs.text``
- ``study_params``  -> the ``create_study`` payload for ``Script@tv-scripting-101!``
- ``build_spec``    -> a small, render-ready description of the plots (lines, shapes, colorers…)
- ``list_layouts`` / ``get_layout`` -> saved chart layouts (symbol, interval, studies with saved inputs)
"""

import json
import re
import threading
import time
import urllib.parse

import requests

from .auth import TV_URL, USER_AGENT

PINE_URL = "https://pine-facade.tradingview.com/pine-facade"
NA = 1e100  # TradingView's "na" in study rows

_HEADERS = {"Origin": TV_URL, "Referer": TV_URL + "/", "User-Agent": USER_AGENT}
_meta_cache = {}  # (pine_id, version) -> (fetched_at, metaInfo)
_meta_lock = threading.Lock()
_META_TTL = 600


def _cookies(session_id, session_sign=None):
    if not session_id:
        raise ValueError("TradingView session required")
    ck = {"sessionid": session_id}
    if session_sign:
        ck["sessionid_sign"] = session_sign
    return ck


def _get(url, session_id, session_sign=None, **kw):
    last = None
    for _ in range(2):  # TradingView occasionally drops the TLS handshake
        try:
            r = requests.get(url, cookies=_cookies(session_id, session_sign), headers=_HEADERS, timeout=30, **kw)
            r.raise_for_status()
            return r
        except requests.ConnectionError as e:
            last = e
            time.sleep(1)
    raise last


# ------------------------------------------------------------------ scripts
def list_scripts(session_id, session_sign=None):
    """[{id, name, version, kind, access, source}] - kind: "study" | "strategy"; source: "saved" | "published"."""
    out, seen = [], set()
    for flt in ("saved", "published"):
        for s in _get(f"{PINE_URL}/list?filter={flt}", session_id, session_sign).json() or []:
            sid = s.get("scriptIdPart")
            if not sid or sid in seen:
                continue
            seen.add(sid)
            extra = s.get("extra") if isinstance(s.get("extra"), dict) else {}
            out.append({"id": sid, "name": s.get("scriptName") or sid, "version": str(s.get("version") or "last"),
                        "kind": extra.get("kind") or "study", "access": s.get("scriptAccess"), "source": flt})
    return out


def script_meta(pine_id, version, session_id, session_sign=None):
    version = str(version or "last")
    key = (pine_id, version)
    with _meta_lock:
        hit = _meta_cache.get(key)
        if hit and time.time() - hit[0] < _META_TTL:
            return hit[1]
    url = f"{PINE_URL}/translate/{urllib.parse.quote(pine_id, safe='')}/{urllib.parse.quote(version, safe='.')}"
    j = _get(url, session_id, session_sign).json()
    if not j.get("success"):
        raise ValueError(f"cannot load script {pine_id}: {j.get('reason') or j}")
    meta = j["result"]["metaInfo"]
    with _meta_lock:
        _meta_cache[key] = (time.time(), meta)
    return meta


def script_source(pine_id, version, session_id, session_sign=None):
    """Pine source of a script the user can read (their own); None for protected / invite-only ones."""
    url = f"{PINE_URL}/get/{urllib.parse.quote(pine_id, safe='')}/{urllib.parse.quote(str(version or 'last'), safe='.')}"
    try:
        j = _get(url, session_id, session_sign).json()
    except Exception:
        return None
    src = j.get("source") if isinstance(j, dict) else None
    return src if isinstance(src, str) and src.strip() else None


def study_params(pine_id, meta, inputs=None):
    """create_study payload: compiled IL + every ``in_N`` input (saved/overridden values win over defaults)."""
    defaults = (meta.get("defaults") or {}).get("inputs") or {}
    il = defaults.get("text")
    if not il:
        raise ValueError(f"script {pine_id} has no compiled code (no access?)")
    inputs = inputs or {}
    params = {"text": il, "pineId": pine_id, "pineVersion": str((meta.get("pine") or {}).get("version", "last"))}
    for i in meta.get("inputs") or []:
        iid = i.get("id", "")
        if iid == "pineFeatures":
            params[iid] = {"v": i.get("defval", ""), "f": True, "t": "text"}
        elif iid.startswith("in_"):
            v = inputs.get(iid, defaults.get(iid, i.get("defval")))
            params[iid] = {"v": v, "f": True, "t": i.get("type")}
    return params


def inputs_list(meta):
    """User-facing inputs (for an edit dialog): [{id, name, type, value, options?, min?, max?}]."""
    defaults = (meta.get("defaults") or {}).get("inputs") or {}
    out = []
    for i in meta.get("inputs") or []:
        iid = i.get("id", "")
        if not iid.startswith("in_") or i.get("isHidden"):
            continue
        d = {"id": iid, "name": i.get("name") or iid, "type": i.get("type"), "value": defaults.get(iid, i.get("defval"))}
        for k in ("options", "min", "max", "step", "group", "tooltip"):
            if k in i:
                d[k] = i[k]
        out.append(d)
    return out


# ------------------------------------------------------------------ render spec
_LINE_TYPES = {0: "line", 1: "histogram", 2: "line", 3: "cross", 4: "area", 5: "columns", 6: "circles",
               7: "line", 8: "area", 9: "step", 10: "step", 11: "step"}


def _rgba(color, transparency=0):
    """TradingView stores transparency 0..100 next to a hex color; fold it into rgba()."""
    if not isinstance(color, str):
        return None
    if transparency and color.startswith("#") and len(color) in (7, 9):
        r, g, b = (int(color[i:i + 2], 16) for i in (1, 3, 5))
        return f"rgba({r},{g},{b},{round(1 - transparency / 100, 3)})"
    return color


def build_spec(meta):
    """Plots in row order (row ``v[k+1]`` belongs to ``plots[k]``), each with what the UI needs to draw it.

    kind: line | histogram | area | step | circles | cross | columns | shape | char | arrow |
          colorer (recolors ``target``) | bar_colorer | bg_colorer | alert | other
    """
    styles = meta.get("styles") or {}
    dstyles = (meta.get("defaults") or {}).get("styles") or {}
    palettes = meta.get("palettes") or {}
    dpalettes = (meta.get("defaults") or {}).get("palettes") or {}
    plots, unsupported = [], set()
    for idx, p in enumerate(meta.get("plots") or []):
        pid, ptype = p.get("id"), p.get("type")
        st, ds = styles.get(pid) or {}, dstyles.get(pid) or {}
        item = {"id": pid, "col": idx + 1, "title": st.get("title") or pid,
                "hidden": bool(st.get("isHidden")) or ds.get("display") == 0}
        if ptype == "line":
            pt = ds.get("plottype", 0)
            item.update(kind=_LINE_TYPES.get(pt, "line") if isinstance(pt, int) else "line",
                        color=_rgba(ds.get("color"), ds.get("transparency", 0)) or "#2962ff",
                        width=ds.get("linewidth", 1), dashed=ds.get("linestyle", 0) != 0,
                        base=st.get("histogramBase", 0))
        elif ptype in ("shapes", "chars", "arrows"):
            item.update(kind={"shapes": "shape", "chars": "char", "arrows": "arrow"}[ptype],
                        color=_rgba(ds.get("color"), ds.get("transparency", 0)) or "#2962ff",
                        shape=ds.get("plottype"), location=ds.get("location", "AboveBar"),
                        text=st.get("text") or "", char=st.get("char") or "", size=st.get("size", "auto"),
                        textColor=ds.get("textColor"))
        elif ptype in ("colorer", "bar_colorer", "bg_colorer", "text_colorer", "ohlc_colorer", "wick_colorer",
                       "border_colorer", "up_colorer", "down_colorer"):
            pal = p.get("palette")
            val2idx = (palettes.get(pal) or {}).get("valToIndex") or {}
            colors = (dpalettes.get(pal) or {}).get("colors") or {}
            cmap = {}
            for val, ix in val2idx.items():
                c = colors.get(str(ix)) or {}
                if c.get("color"):
                    cmap[str(val)] = c["color"]
            kind = {"colorer": "colorer", "bar_colorer": "bar_colorer", "bg_colorer": "bg_colorer"}.get(ptype)
            if kind is None:
                unsupported.add(ptype)
                kind = "other"
            item.update(kind=kind, target=p.get("target"), colors=cmap)
        elif ptype == "alertcondition":
            item.update(kind="alert")
        else:
            unsupported.add(ptype)
            item.update(kind="other", type=ptype)
        plots.append(item)
    graphics = [k for k, v in (meta.get("graphics") or {}).items() if v]
    return {"title": meta.get("shortDescription") or meta.get("description") or "",
            "overlay": bool(meta.get("is_price_study")), "plots": plots, "rgb": bool(meta.get("isRGB")),
            "unsupported": sorted(x for x in unsupported if x), "graphics": graphics}


def parse_rows(rows):
    """Study rows ``[{i, v:[time, p0, p1…]}]`` -> ``[[time, p0|None, …]]`` (na -> None)."""
    out = []
    for r in rows or []:
        v = r.get("v") or []
        if not v:
            continue
        out.append([int(v[0])] + [None if (x is None or (isinstance(x, (int, float)) and abs(x) >= NA)) else x
                                  for x in v[1:]])
    return out


# ------------------------------------------------------------------ layouts
def list_layouts(session_id, session_sign=None):
    """Saved chart layouts: [{id, url, name, symbol, interval, modified}] newest first."""
    r = _get(f"{TV_URL}/my-charts/", session_id, session_sign, params=None)
    out = []
    for c in r.json() or []:
        out.append({"id": c.get("id"), "url": c.get("image_url"), "name": c.get("name") or "Unnamed",
                    "symbol": c.get("symbol") or c.get("short_symbol") or "", "interval": str(c.get("interval") or ""),
                    "modified": c.get("modified_iso")})
    out.sort(key=lambda x: x["modified"] or 0, reverse=True)
    return out


_STUDY_ID = re.compile(r"^Script\$(?P<id>[^@]+)@tv-scripting-101(?:\[v\.(?P<ver>[\d.]+)\])?")


def _layout_content(html):
    marker = "initData.content = "
    i = html.find(marker)
    if i < 0:
        raise ValueError("layout content not found (no access, or TradingView changed the page)")
    content, _ = json.JSONDecoder().raw_decode(html[i + len(marker):])
    return content


def parse_layout(content):
    """``initData.content`` -> {name, layout, charts:[{symbol, interval, style, studies:[{id, version, inputs, title}], skipped}]}.

    Only Pine studies (``Script$…@tv-scripting-101``) are kept; other built-ins are counted in ``skipped``.
    """
    charts = []
    for ch in content.get("charts") or []:
        main, studies, skipped = {}, [], []
        for pane in ch.get("panes") or []:
            for s in pane.get("sources") or []:
                st = s.get("state") if isinstance(s.get("state"), dict) else {}
                if s.get("type") == "MainSeries":
                    main = st
                    continue
                if not s.get("type", "").startswith("Study"):
                    continue
                mi = s.get("metaInfo")
                mid = mi if isinstance(mi, str) else (mi or {}).get("id", "")
                m = _STUDY_ID.match(mid or "")
                if not m:
                    skipped.append(mid or s.get("type"))
                    continue
                inputs = {k: v for k, v in (st.get("inputs") or {}).items() if k.startswith("in_")}
                studies.append({"id": m.group("id"), "version": m.group("ver") or "last", "inputs": inputs,
                                "title": st.get("shortTitle") or st.get("title") or "",
                                "visible": st.get("visible", True) is not False})
        charts.append({"symbol": main.get("symbol") or "", "interval": str(main.get("interval") or ""),
                       "style": main.get("style"), "studies": studies, "skipped": skipped,
                       "chart_id": ch.get("chartId")})
    return {"name": content.get("name") or "", "layout": content.get("layout") or "s", "charts": charts}


def get_layout(url_id, session_id, session_sign=None):
    if not re.fullmatch(r"[A-Za-z0-9]{4,16}", url_id or ""):
        raise ValueError("bad layout id")
    html = _get(f"{TV_URL}/chart/{url_id}/", session_id, session_sign).text
    return parse_layout(_layout_content(html))


# ------------------------------------------------------------------ drawings (label / box / line / table)
INVALID_INDEX = -2000000  # time point outside the loaded history
GRAPHIC_KINDS = ("dwglabels", "dwgboxes", "dwglines", "dwgtables", "dwgtablecells", "dwgpolylines", "dwglinefills")


class Graphics:
    """Pine drawings of one study, rebuilt from the ``ns`` part of study updates.

    TradingView sends ``graphicsCmds`` = {erase: [{action: all|one, id?, type?}], create: {kind: [{data: [...]}]}}
    plus ``indexes``: drawing x coordinates are positions in that list, whose values are series bar indexes.
    """

    def __init__(self):
        self.items = {k: {} for k in GRAPHIC_KINDS}
        self.indexes = []

    def apply(self, ns):
        """Apply one ``ns`` payload; True if anything changed."""
        if not isinstance(ns, dict):
            return False
        changed = False
        idx = ns.get("indexes")
        if isinstance(idx, list):
            self.indexes, changed = idx, True
        d = ns.get("d")
        if isinstance(d, str) and d:
            try:
                d = json.loads(d)
            except ValueError:
                d = None
        gc = (d or {}).get("graphicsCmds") if isinstance(d, dict) else None
        if not gc:
            return changed
        for e in gc.get("erase") or []:
            if e.get("action") == "all":
                kinds = [e["type"]] if e.get("type") else list(self.items)
                for k in kinds:
                    self.items.get(k, {}).clear()
            elif e.get("action") == "one":
                self.items.get(e.get("type"), {}).pop(e.get("id"), None)
            changed = True
        for kind, groups in (gc.get("create") or {}).items():
            store = self.items.setdefault(kind, {})
            for g in groups or []:
                for it in g.get("data") or []:
                    if "id" in it:
                        store[it["id"]] = it
                        changed = True
        return changed

    def count(self):
        return {k: len(v) for k, v in self.items.items() if v}


def rgba_from_int(n):
    """TradingView packs colors as r + 256·g + 65536·b + 16777216·alpha(0..255)."""
    n = int(round(n))
    r = n % 256
    n //= 256
    g = n % 256
    n //= 256
    b = n % 256
    a = (n // 256) / 255
    return f"rgba({r},{g},{b},{round(a, 3)})"


def color_resolver(meta):
    """Drawing colors are indexes into ``palette_common`` (or packed RGBA when ``isRGB``)."""
    if meta.get("isRGB"):
        return lambda v: None if v is None else rgba_from_int(v)
    pal = (((meta.get("defaults") or {}).get("palettes") or {}).get("palette_common") or {}).get("colors") or {}
    table = {str(k): (c or {}).get("color") for k, c in pal.items()}
    return lambda v: None if v is None else table.get(str(int(v)))


def graphics_snapshot(g, resolve, bar_times, bar_hl=None):
    """Render-ready drawings with times instead of bar indexes.

    bar_times: {series bar index: unix time}; indexes past the last bar are extrapolated (Pine draws into the future).
    bar_hl:    {series bar index: (high, low)} for labels placed above/below the bar.
    """
    bar_hl = bar_hl or {}
    known = sorted(bar_times)
    step = 60
    if len(known) >= 2:
        tail = known[-50:]
        diffs = sorted(bar_times[b] - bar_times[a] for a, b in zip(tail, tail[1:]) if b == a + 1)
        step = diffs[len(diffs) // 2] if diffs else step

    def bar_of(x):
        if not isinstance(x, (int, float)):
            return None
        x = int(x)
        if not 0 <= x < len(g.indexes):
            return None
        i = g.indexes[x]
        return None if i == INVALID_INDEX else i

    def time_of(i):
        if i is None:
            return None
        t = bar_times.get(i)
        if t is not None:
            return t
        if known and i > known[-1]:
            return bar_times[known[-1]] + (i - known[-1]) * step
        if known and i < known[0]:
            return bar_times[known[0]] - (known[0] - i) * step
        return None

    labels, boxes, lines, tables = [], [], [], {}
    for it in g.items.get("dwglabels", {}).values():
        i = bar_of(it.get("x"))
        t = time_of(i)
        if t is None:
            continue
        y, yl = it.get("y"), it.get("yl", "pr")
        if yl in ("ab", "bl") and i in bar_hl:
            y = bar_hl[i][0] if yl == "ab" else bar_hl[i][1]
        if y is None:
            continue
        labels.append({"id": it["id"], "t": t, "y": y, "yl": yl, "text": it.get("t") or "", "style": it.get("st", "ldn"),
                       "size": it.get("sz", "normal"), "color": resolve(it.get("ci")), "textColor": resolve(it.get("tci")),
                       "align": it.get("ta", "center"), "tooltip": it.get("tt") or ""})
    for it in g.items.get("dwgboxes", {}).values():
        t1, t2 = time_of(bar_of(it.get("x1"))), time_of(bar_of(it.get("x2")))
        if t1 is None or t2 is None:
            continue
        boxes.append({"id": it["id"], "t1": t1, "t2": t2, "y1": it.get("y1"), "y2": it.get("y2"),
                      "border": resolve(it.get("c")), "bg": resolve(it.get("bc")), "width": it.get("w", 1),
                      "style": it.get("st", "sol"), "extend": it.get("ex", "n"), "text": it.get("t") or "",
                      "textColor": resolve(it.get("tc")), "textSize": it.get("ts", "auto"),
                      "valign": it.get("tva", "center"), "halign": it.get("tha", "center")})
    for it in g.items.get("dwglines", {}).values():
        t1, t2 = time_of(bar_of(it.get("x1"))), time_of(bar_of(it.get("x2")))
        if t1 is None or t2 is None:
            continue
        lines.append({"id": it["id"], "t1": t1, "y1": it.get("y1"), "t2": t2, "y2": it.get("y2"),
                      "color": resolve(it.get("ci")), "width": it.get("w", 1), "style": it.get("st", "sol"),
                      "extend": it.get("ex", "n")})
    for it in g.items.get("dwgtables", {}).values():
        tables[it["id"]] = {"id": it["id"], "pos": it.get("pos", "top_right"), "rows": it.get("rows", 0),
                            "cols": it.get("cols", 0), "bg": resolve(it.get("bgc")), "frame": resolve(it.get("frmc")),
                            "frameWidth": it.get("frmw", 0), "border": resolve(it.get("brdc")),
                            "borderWidth": it.get("brdw", 0), "cells": []}
    for it in g.items.get("dwgtablecells", {}).values():
        tb = tables.get(it.get("tid"))
        if tb is None:
            continue
        tb["cells"].append({"row": it.get("row", 0), "col": it.get("col", 0), "text": it.get("t") or "",
                            "color": resolve(it.get("tc")), "bg": resolve(it.get("bgc")),
                            "halign": it.get("tha", "center"), "valign": it.get("tva", "center"),
                            "size": it.get("ts", "auto"), "width": it.get("w"), "height": it.get("h"),
                            "colspan": it.get("colspan", 1) or 1, "rowspan": it.get("rowspan", 1) or 1,
                            "tooltip": it.get("tt") or ""})
    skipped = {k: len(g.items.get(k, {})) for k in ("dwgpolylines", "dwglinefills") if g.items.get(k)}
    return {"labels": labels, "boxes": boxes, "lines": lines,
            "tables": [t for t in tables.values() if t["cells"]], "skipped": skipped}
