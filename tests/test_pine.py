import json

import pytest

from tradingview_ws import pine

META = {
    "id": "Script$USER;abc@tv-scripting-101", "shortDescription": "My Script", "is_price_study": True,
    "pine": {"version": "7.0"},
    "inputs": [
        {"id": "text", "type": "text", "defval": ""},
        {"id": "pineFeatures", "type": "text", "defval": '{"indicator":1}'},
        {"id": "in_0", "name": "Length", "type": "integer", "defval": 18},
        {"id": "in_1", "name": "Show", "type": "bool", "defval": True},
        {"id": "__profile", "type": "bool", "defval": False},
    ],
    "plots": [
        {"id": "plot_0", "type": "line"},
        {"id": "plot_1", "type": "colorer", "palette": "palette_0", "target": "plot_0"},
        {"id": "plot_2", "type": "shapes"},
        {"id": "plot_3", "type": "dataoffset"},
    ],
    "styles": {"plot_0": {"title": "EMA 18"}, "plot_2": {"title": "Buy", "text": "BUY"}},
    "palettes": {"palette_0": {"valToIndex": {"0": 0, "1": 1}}},
    "defaults": {
        "inputs": {"text": "bmI9IL", "in_0": 21},
        "styles": {"plot_0": {"color": "#FF0000", "linewidth": 2, "plottype": 1, "transparency": 50},
                   "plot_2": {"color": "#00E676", "plottype": "shape_triangle_up", "location": "BelowBar"}},
        "palettes": {"palette_0": {"colors": {"0": {"color": "#4CAF50"}, "1": {"color": "#FF5252"}}}},
    },
    "graphics": {"dwglabels": {}, "dwgboxes": {"x": 1}},
}


def test_study_params_uses_il_and_overrides():
    p = pine.study_params("USER;abc", META, {"in_1": False})
    assert p["text"] == "bmI9IL" and p["pineId"] == "USER;abc" and p["pineVersion"] == "7.0"
    assert p["in_0"] == {"v": 21, "f": True, "t": "integer"}  # saved default beats defval
    assert p["in_1"]["v"] is False  # explicit override wins
    assert p["pineFeatures"]["v"] == '{"indicator":1}'
    assert "__profile" not in p


def test_study_params_without_il_is_an_error():
    with pytest.raises(ValueError):
        pine.study_params("USER;abc", {**META, "defaults": {"inputs": {}}})


def test_build_spec():
    spec = pine.build_spec(META)
    assert spec["title"] == "My Script" and spec["overlay"] is True
    line, colorer, shape, other = spec["plots"]
    assert line == {**line, "kind": "histogram", "col": 1, "title": "EMA 18", "color": "rgba(255,0,0,0.5)", "width": 2}
    assert colorer["kind"] == "colorer" and colorer["target"] == "plot_0"
    assert colorer["colors"] == {"0": "#4CAF50", "1": "#FF5252"}
    assert shape["kind"] == "shape" and shape["shape"] == "shape_triangle_up" and shape["text"] == "BUY"
    assert other["kind"] == "other" and spec["unsupported"] == ["dataoffset"]
    assert spec["graphics"] == ["dwgboxes"]


def test_parse_rows_maps_na_to_none():
    rows = pine.parse_rows([{"i": 0, "v": [1700000000.0, 1.5, 1e100, 0.0]}, {"v": []}])
    assert rows == [[1700000000, 1.5, None, 0.0]]


def test_parse_layout():
    content = {"name": "SPX", "layout": "s", "charts": [{"chartId": "1", "panes": [{"sources": [
        {"type": "MainSeries", "state": {"symbol": "SPREADEX:SPX", "interval": "5", "style": 1}},
        {"type": "Study", "metaInfo": "Script$USER;abc@tv-scripting-101[v.7.0]",
         "state": {"inputs": {"in_0": 2, "text": "x", "pineFeatures": "{}"}, "visible": False}},
        {"type": "Study", "metaInfo": "Volume@tv-basicstudies-251", "state": {}},
        {"type": "LineToolTrendLine", "state": {}},
    ]}]}]}
    out = pine.parse_layout(content)
    ch = out["charts"][0]
    assert out["name"] == "SPX" and ch["symbol"] == "SPREADEX:SPX" and ch["interval"] == "5"
    assert ch["studies"] == [{"id": "USER;abc", "version": "7.0", "inputs": {"in_0": 2}, "title": "", "visible": False}]
    assert ch["skipped"] == ["Volume@tv-basicstudies-251"]


def test_layout_content_extracts_json():
    html = 'x; initData.content = {"name": "A", "charts": []};\n initData.other = 1'
    assert pine._layout_content(html) == {"name": "A", "charts": []}
    with pytest.raises(ValueError):
        pine._layout_content("<html></html>")


def test_get_layout_rejects_bad_id():
    with pytest.raises(ValueError):
        pine.get_layout("../etc", "sid")


def test_study_ref_validation():
    from server.app import _study_ref
    ok = _study_ref({"id": "PUB;9c0ae6ec0b07", "version": "2.0", "inputs": {"in_0": "#4CAF50", "in_1": 0.1, "x": 1}})
    assert ok == {"id": "PUB;9c0ae6ec0b07", "version": "2.0", "inputs": {"in_0": "#4CAF50", "in_1": 0.1}}
    for bad in [{"id": "../x"}, {"id": "USER;a", "version": "1;2"}, {"id": "USER;a", "inputs": {"in_0": {"a": 1}}}, None]:
        with pytest.raises(ValueError):
            _study_ref(bad)


def test_study_hub_key_is_stable():
    from server.hubs import hub_key
    a = hub_key("study", "X", "5", {"id": "USER;a", "version": "1.0", "inputs": {"in_1": 1, "in_0": 2}})
    b = hub_key("study", "X", "5", {"id": "USER;a", "version": "1.0", "inputs": {"in_0": 2, "in_1": 1}})
    assert a == b and a.startswith("study|X|5|")
    assert hub_key("bars", "X", "5") == "bars|X|5"


def _ns(create=None, erase=None, indexes=None):
    ns = {"d": json.dumps({"graphicsCmds": {"create": create or {}, "erase": erase or []}})}
    if indexes is not None:
        ns["indexes"] = indexes
    return ns


def test_graphics_create_erase_and_snapshot():
    g = pine.Graphics()
    assert g.apply(_ns(indexes=[pine.INVALID_INDEX, 0, 1, 5], create={
        "dwglabels": [{"data": [{"id": 1, "x": 1, "y": 10.0, "yl": "pr", "t": "BUY", "st": "lup", "ci": 0.0, "tci": 1.0},
                                {"id": 2, "x": 0, "y": 9.0, "t": "gone"},           # x -> INVALID: not drawn
                                {"id": 3, "x": 2, "y": 0, "yl": "ab", "t": "top"}]}],
        "dwglines": [{"data": [{"id": 7, "x1": 1, "y1": 1.0, "x2": 3, "y2": 2.0, "ci": 1.0, "w": 2, "st": "dsh", "ex": "r"}]}],
        "dwgtables": [{"data": [{"id": 9, "pos": "top_right", "rows": 1, "cols": 1}]}],
        "dwgtablecells": [{"data": [{"id": 10, "tid": 9, "row": 0, "col": 0, "t": "Trend: up", "tc": 1.0, "bgc": 0.0}]}],
    }))
    meta = {"defaults": {"palettes": {"palette_common": {"colors": {"0": {"color": "#4CAF50"}, "1": {"color": "#FFFFFF"}}}}}}
    times = {0: 1000, 1: 1300}  # bar 5 is in the future -> extrapolated with the 300s step
    snap = pine.graphics_snapshot(g, pine.color_resolver(meta), times, {1: (12.0, 8.0)})
    labels = {x["id"]: x for x in snap["labels"]}
    assert set(labels) == {1, 3}
    assert labels[1] == {**labels[1], "t": 1000, "y": 10.0, "text": "BUY", "color": "#4CAF50", "textColor": "#FFFFFF"}
    assert labels[3]["t"] == 1300 and labels[3]["y"] == 12.0  # abovebar -> high of that bar
    (line,) = snap["lines"]
    assert line["t1"] == 1000 and line["t2"] == 1300 + 4 * 300 and line["extend"] == "r" and line["color"] == "#FFFFFF"
    (table,) = snap["tables"]
    assert table["pos"] == "top_right" and table["cells"][0]["text"] == "Trend: up" and table["cells"][0]["bg"] == "#4CAF50"
    # erase one + erase all of a type
    assert g.apply(_ns(erase=[{"action": "one", "id": 1, "type": "dwglabels"}, {"action": "all", "type": "dwglines"}]))
    assert g.count() == {"dwglabels": 2, "dwgtables": 1, "dwgtablecells": 1}
    assert g.apply(_ns(erase=[{"action": "all"}])) and g.count() == {}
    assert not g.apply({"indexes": "nochange"}) and not g.apply(None)


def test_rgba_from_int_matches_tradingview_packing():
    assert pine.rgba_from_int(255 + 256 * 128 + 65536 * 0 + 16777216 * 255) == "rgba(255,128,0,1.0)"
    rgb = pine.color_resolver({"isRGB": True})
    assert rgb(None) is None and rgb(16777216 * 51) == "rgba(0,0,0,0.2)"
