import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  CandlestickSeries, ColorType, CrosshairMode, HistogramSeries, LineSeries, LineStyle, createChart,
  type IChartApi, type IPriceLine, type ISeriesApi, type LogicalRange, type UTCTimestamp,
} from "lightweight-charts";
import { api, barsKey, quoteKey, stream, type Bar, type Quote, type Session } from "./api";
import { bollinger, ema, rsi, vwap, type Point } from "./indicators";
import { Coords, hitTest, renderDrawings, renderMeasure, uid, type Drawing, type Hit, type Pt, type Tool } from "./drawings";
import { OptionsPanel, useOptions } from "./options";
import { SymbolSearch } from "./SymbolSearch";
import { load, save } from "./storage";

export const INTERVALS = ["1", "3", "5", "15", "30", "60", "240", "1D", "1W", "1M"];
const ivLabel = (i: string) => (/^\d+$/.test(i) ? (+i >= 60 ? `${+i / 60}h` : `${i}m`) : i);

type Ind = { ema20: boolean; ema50: boolean; vwap: boolean; bb: boolean; volume: boolean; rsi: boolean };
const IND_DEFAULT: Ind = { ema20: true, ema50: true, vwap: false, bb: false, volume: true, rsi: false };
const IND_LABEL: Record<keyof Ind, string> = {
  ema20: "EMA 20", ema50: "EMA 50", vwap: "VWAP", bb: "Bollinger 20,2", volume: "Volume", rsi: "RSI 14",
};
const COLORS = { ema20: "#f7a600", ema50: "#2962ff", vwap: "#e040fb", bb: "#26a69a", rsi: "#7e57c2" };
const DRAW_COLOR = "#2962ff";

type Menu = { x: number; y: number; price: number | null; hit: Hit | null } | null;
type TA = Record<string, { All: number | null; MA: number | null; Other: number | null }>;

const tvTime = (t: number) => t as UTCTimestamp;
const toLine = (p: Point[]) => p.map((x) => ({ time: tvTime(x.time), value: x.value }));
const volColor = (b: Bar) => (b.close >= b.open ? "rgba(8,153,129,0.45)" : "rgba(242,54,69,0.45)");

export function ChartView({ symbol, interval, onSymbol, onInterval, onBack, session, connected }: {
  symbol: string; interval: string; onSymbol: (s: string) => void; onInterval: (i: string) => void;
  onBack: (() => void) | null; session: Session | null; connected: boolean;
}) {
  const box = useRef<HTMLDivElement>(null);
  const svg = useRef<SVGSVGElement>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const candleRef = useRef<ISeriesApi<"Candlestick"> | null>(null);
  const volRef = useRef<ISeriesApi<"Histogram"> | null>(null);
  const indRef = useRef<Record<string, ISeriesApi<"Line">>>({});
  const bars = useRef<Bar[]>([]);
  const more = useRef({ loading: false, exhausted: false });

  const [quote, setQuote] = useState<Quote>({});
  const [hover, setHover] = useState<Bar | null>(null);
  const [last, setLast] = useState<Bar | null>(null);
  const [ind, setInd] = useState<Ind>(() => load("ind", IND_DEFAULT));
  const [tool, setTool] = useState<Tool>("cursor");
  const [drawings, setDrawings] = useState<Drawing[]>(() => load(`draw:${symbol}`, []));
  const [selected, setSelected] = useState<string | null>(null);
  const [menu, setMenu] = useState<Menu>(null);
  const [indMenu, setIndMenu] = useState(false);
  const [search, setSearch] = useState<string | null>(null);
  const [optOn, setOptOn] = useState<boolean>(() => load("optOn", false));
  const [optLines, setOptLines] = useState<boolean>(() => load("optLines", true));
  const [ta, setTa] = useState<TA | null>(null);
  const [error, setError] = useState("");

  // mutable interaction state read by the render loop / pointer handlers
  const ix = useRef<{ pending: Pt | null; mouse: { x: number; y: number } | null; measure: [Pt, Pt] | null;
    measuring: boolean; drag: { hit: Hit; start: Pt; orig: Drawing } | null }>({
    pending: null, mouse: null, measure: null, measuring: false, drag: null,
  });
  const live = useRef({ tool, drawings, selected, optLines, optOn });
  live.current = { tool, drawings, selected, optLines, optOn: optOn && quote.type !== "option" };

  const price = quote.lp ?? last?.close ?? undefined;
  const isOption = quote.type === "option";
  const opt = useOptions(symbol, optOn && !isOption, price);
  const optRef = useRef(opt);
  optRef.current = opt;
  const decimals = quote.pricescale ? Math.max(0, Math.round(Math.log10(quote.pricescale))) : 2;

  // ------------------------------------------------------------ chart setup
  useEffect(() => {
    const chart = createChart(box.current!, {
      autoSize: true,
      layout: { background: { type: ColorType.Solid, color: "#131722" }, textColor: "#d1d4dc",
        fontFamily: "-apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif",
        panes: { separatorColor: "#2a2e39" }, attributionLogo: true },
      grid: { vertLines: { color: "#1e222d" }, horzLines: { color: "#1e222d" } },
      crosshair: { mode: CrosshairMode.Normal },
      rightPriceScale: { borderColor: "#2a2e39" },
      timeScale: { borderColor: "#2a2e39", timeVisible: true, secondsVisible: false, rightOffset: 8 },
    });
    const candle = chart.addSeries(CandlestickSeries, {
      upColor: "#089981", downColor: "#f23645", borderVisible: false,
      wickUpColor: "#089981", wickDownColor: "#f23645",
    });
    chartRef.current = chart;
    candleRef.current = candle;

    chart.subscribeCrosshairMove((p) => {
      // candle series data has no volume - look the bar up in our own array
      if (!p.time || !p.seriesData.get(candle)) { setHover(null); return; }
      const t = p.time as number, b = bars.current;
      let lo = 0, hi = b.length - 1;
      while (lo < hi) { const m = (lo + hi) >> 1; if (b[m].time < t) lo = m + 1; else hi = m; }
      setHover(b[lo]?.time === t ? b[lo] : null);
    });
    return () => {
      chart.remove();
      chartRef.current = null; candleRef.current = null; volRef.current = null; indRef.current = {};
    };
  }, []);

  // ------------------------------------------------------------ indicators
  const refreshIndicators = useCallback((full: boolean) => {
    const chart = chartRef.current, b = bars.current;
    if (!chart || !b.length) return;
    const lines: Record<string, Point[]> = {};
    if (ind.ema20) lines.ema20 = ema(b, 20);
    if (ind.ema50) lines.ema50 = ema(b, 50);
    if (ind.vwap) lines.vwap = vwap(b);
    if (ind.bb) { const bb = bollinger(b); lines.bb_up = bb.up; lines.bb_mid = bb.mid; lines.bb_low = bb.low; }
    if (ind.rsi) lines.rsi = rsi(b);
    for (const [k, pts] of Object.entries(lines)) {
      const s = indRef.current[k];
      if (!s || !pts.length) continue;
      if (full) s.setData(toLine(pts));
      else s.update(toLine(pts.slice(-1))[0]);
    }
    const vol = volRef.current;
    if (vol) {
      if (full) vol.setData(b.map((x) => ({ time: tvTime(x.time), value: x.volume, color: volColor(x) })));
      else { const x = b[b.length - 1]; vol.update({ time: tvTime(x.time), value: x.volume, color: volColor(x) }); }
    }
  }, [ind]);

  useEffect(() => {
    const chart = chartRef.current;
    if (!chart) return;
    save("ind", ind);
    for (const s of Object.values(indRef.current)) chart.removeSeries(s);
    indRef.current = {};
    if (volRef.current) { chart.removeSeries(volRef.current); volRef.current = null; }
    const add = (k: string, color: string, pane = 0, extra = {}) => {
      indRef.current[k] = chart.addSeries(LineSeries, { color, lineWidth: 1, priceLineVisible: false,
        lastValueVisible: pane > 0, crosshairMarkerVisible: false, ...extra }, pane);
    };
    if (ind.volume) {
      const v = chart.addSeries(HistogramSeries, { priceScaleId: "vol", priceFormat: { type: "volume" },
        lastValueVisible: false, priceLineVisible: false });
      v.priceScale().applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });
      volRef.current = v;
    }
    if (ind.ema20) add("ema20", COLORS.ema20);
    if (ind.ema50) add("ema50", COLORS.ema50);
    if (ind.vwap) add("vwap", COLORS.vwap, 0, { lineWidth: 2 });
    if (ind.bb) {
      add("bb_up", COLORS.bb); add("bb_low", COLORS.bb);
      add("bb_mid", COLORS.bb, 0, { lineStyle: LineStyle.Dotted });
    }
    if (ind.rsi) {
      add("rsi", COLORS.rsi, 1, { lineWidth: 2 });
      const r = indRef.current.rsi;
      r.createPriceLine({ price: 70, color: "#787b86", lineStyle: LineStyle.Dashed, lineWidth: 1, axisLabelVisible: false, title: "" });
      r.createPriceLine({ price: 30, color: "#787b86", lineStyle: LineStyle.Dashed, lineWidth: 1, axisLabelVisible: false, title: "" });
      const panes = chart.panes();
      if (panes[1]) panes[1].setHeight(110);
    }
    refreshIndicators(true);
  }, [ind, refreshIndicators]);

  // ------------------------------------------------------------ data streams
  useEffect(() => {
    const candle = candleRef.current!, chart = chartRef.current!;
    bars.current = []; more.current = { loading: false, exhausted: false };
    candle.setData([]); setLast(null); setError("");
    const key = barsKey(symbol, interval);
    let first = true;

    const unsub = stream.subscribe(key, { type: "bars", symbol, interval, candles: 1000 }, (m) => {
      if (m.type === "error") { setError(m.message); return; }
      if (m.type === "history") {
        const old = bars.current;
        const nb = m.bars;
        const range = chart.timeScale().getVisibleLogicalRange();
        const added = old.length && nb.length > old.length && nb[0].time < old[0].time
          ? nb.findIndex((b) => b.time === old[0].time) : -1;
        if (more.current.loading && nb.length <= old.length) more.current.exhausted = true;
        more.current.loading = false;
        bars.current = nb;
        candle.setData(nb.map((b) => ({ ...b, time: tvTime(b.time) })));
        refreshIndicators(true);
        if (added > 0 && range) chart.timeScale().setVisibleLogicalRange({ from: range.from + added, to: range.to + added });
        else if (first) chart.timeScale().setVisibleLogicalRange({ from: nb.length - 150, to: nb.length + 8 });
        first = false;
      } else if (m.type === "bar") {
        const b = bars.current;
        for (const x of m.bars) {
          const lb = b[b.length - 1];
          if (!lb || x.time > lb.time) { b.push(x); candle.update({ ...x, time: tvTime(x.time) }); }
          else if (x.time === lb.time) { b[b.length - 1] = x; candle.update({ ...x, time: tvTime(x.time) }); }
          else {
            const i = b.findIndex((y) => y.time === x.time);
            if (i >= 0) { b[i] = x; candle.update({ ...x, time: tvTime(x.time) }, true); }
          }
        }
        refreshIndicators(false);
      }
      setLast(bars.current[bars.current.length - 1] ?? null);
    });

    const onRange = (r: LogicalRange | null) => {
      if (!r || !bars.current.length || more.current.loading || more.current.exhausted) return;
      if (r.from < 25) { more.current.loading = true; stream.more(key, 500); }
    };
    chart.timeScale().subscribeVisibleLogicalRangeChange(onRange);
    return () => { unsub(); chart.timeScale().unsubscribeVisibleLogicalRangeChange(onRange); };
  }, [symbol, interval, refreshIndicators]);

  useEffect(() => {
    setQuote({});
    return stream.subscribe(quoteKey(symbol), { type: "quote", symbol }, (m) => {
      if (m.type === "quote") setQuote(m.quote);
    });
  }, [symbol]);

  useEffect(() => {
    if (!quote.pricescale) return;
    const precision = Math.max(0, Math.round(Math.log10(quote.pricescale)));
    candleRef.current?.applyOptions({ priceFormat: { type: "price", precision,
      minMove: (quote.minmov || 1) / quote.pricescale } });
  }, [quote.pricescale, quote.minmov]);

  useEffect(() => {
    let alive = true;
    const run = () => api.ta(symbol).then((r) => alive && setTa(r)).catch(() => alive && setTa(null));
    run();
    const t = setInterval(run, 60000);
    return () => { alive = false; clearInterval(t); };
  }, [symbol]);

  // ------------------------------------------------------------ drawings persistence + hlines
  useEffect(() => { setDrawings(load(`draw:${symbol}`, [])); setSelected(null); ix.current.measure = null; }, [symbol]);
  useEffect(() => { save(`draw:${symbol}`, drawings); }, [symbol, drawings]);
  useEffect(() => { save("optOn", optOn); save("optLines", optLines); }, [optOn, optLines]);

  useEffect(() => {
    const candle = candleRef.current;
    if (!candle) return;
    const lines: IPriceLine[] = [];
    for (const d of drawings) {
      if (d.kind !== "hline") continue;
      lines.push(candle.createPriceLine({ price: d.price, color: d.color, lineWidth: d.id === selected ? 2 : 1,
        lineStyle: LineStyle.Solid, axisLabelVisible: true, title: "" }));
    }
    if (optOn && !isOption && opt.em && price) {
      for (const [p, t] of [[price + opt.em, "EM+"], [price - opt.em, "EM−"]] as const)
        lines.push(candle.createPriceLine({ price: p, color: "#ff9800", lineWidth: 1, lineStyle: LineStyle.LargeDashed,
          axisLabelVisible: true, title: t }));
    }
    return () => { lines.forEach((l) => candle.removePriceLine(l)); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [drawings, selected, optOn, opt.em, price && Number(price.toPrecision(4))]);

  // ------------------------------------------------------------ overlay render loop
  useEffect(() => {
    let raf = 0;
    const frame = () => {
      raf = requestAnimationFrame(frame);
      const chart = chartRef.current, candle = candleRef.current, el = svg.current;
      if (!chart || !candle || !el) return;
      const width = chart.timeScale().width();
      const c = new Coords(chart, candle, bars.current);
      const { drawings: ds, selected: sel, tool: tl, optLines: ol, optOn: oo } = live.current;
      const st = ix.current;
      let html = "";

      const o = optRef.current;
      if (oo && ol && o.chain.length && o.atm) {
        // nearest strikes around ATM only, labels right-aligned next to the price axis
        const atmIdx = o.chain.findIndex((r) => r.strike === o.atm!.strike);
        const near = o.chain.slice(Math.max(0, atmIdx - 8), atmIdx + 9).sort((a, b) => b.strike - a.strike);
        let lastY = -1e9;
        for (const r of near) {
          const y = c.y(r.strike);
          if (y === null || y < 110 || Math.abs(y - lastY) < 15) continue;
          lastY = y;
          const atm = o.atm.strike === r.strike;
          const mid = (s?: { bid: number | null; ask: number | null }) =>
            s && s.bid !== null && s.ask !== null ? ((s.bid + s.ask) / 2).toFixed(2) : "–";
          const iv = r.call?.iv ?? r.put?.iv;
          const label = `${r.strike}  C ${mid(r.call)}  P ${mid(r.put)}  IV ${iv ? (iv * 100).toFixed(1) + "%" : "–"}`;
          html += `<line x1="0" x2="${width}" y1="${y}" y2="${y}" stroke="${atm ? "#ff9800" : "#787b86"}" stroke-opacity="${atm ? 0.9 : 0.35}" stroke-dasharray="2 4"/>` +
            `<text x="6" y="${y - 3}" fill="${atm ? "#ff9800" : "#9598a1"}" font-size="10">${label}</text>`;
        }
      }
      if (oo && o.em) {
        const p = o.atm ? (quoteRefPrice.current ?? o.atm.strike) : quoteRefPrice.current;
        if (p) {
          const y1 = c.y(p + o.em), y2 = c.y(p - o.em);
          if (y1 !== null && y2 !== null)
            html += `<rect x="0" y="${y1}" width="${width}" height="${y2 - y1}" fill="#ff980012"/>`;
        }
      }

      html += renderDrawings(ds, c, width, sel);

      if (st.pending && st.mouse) {
        const b = c.pt(st.mouse.x, st.mouse.y);
        if (b) {
          if (tl === "measure") html += renderMeasure(st.pending, b, c, quoteDecimals.current);
          else {
            const preview: Drawing = tl === "rect"
              ? { id: "_p", kind: "rect", a: st.pending, b, color: DRAW_COLOR }
              : { id: "_p", kind: "trend", a: st.pending, b, color: DRAW_COLOR, extend: tl === "ray" };
            html += renderDrawings([preview], c, width, "_p");
          }
        }
      } else if (st.measure) {
        html += renderMeasure(st.measure[0], st.measure[1], c, quoteDecimals.current);
      }
      if (el.dataset.html !== html) { el.innerHTML = html; el.dataset.html = html; }
    };
    raf = requestAnimationFrame(frame);
    return () => cancelAnimationFrame(raf);
  }, []);
  const quoteRefPrice = useRef<number | undefined>(undefined);
  quoteRefPrice.current = price;
  const quoteDecimals = useRef(2);
  quoteDecimals.current = decimals;

  // ------------------------------------------------------------ pointer interaction
  useEffect(() => {
    const el = box.current!;
    const local = (e: PointerEvent | MouseEvent) => {
      const r = el.getBoundingClientRect();
      return { x: e.clientX - r.left, y: e.clientY - r.top };
    };
    const coords = () => new Coords(chartRef.current!, candleRef.current!, bars.current);
    const inPlot = (x: number) => x < chartRef.current!.timeScale().width();
    let swallowMouse = false;

    const onDown = (e: PointerEvent) => {
      if (e.button !== 0) return;
      const { x, y } = local(e);
      if (!inPlot(x)) return;
      const c = coords();
      const pt = c.pt(x, y);
      if (!pt) return;
      const { tool: tl, drawings: ds } = live.current;
      const st = ix.current;
      setMenu(null); setIndMenu(false);
      const stop = () => { e.stopPropagation(); swallowMouse = true; };

      if (tl === "cursor" && e.shiftKey) {  // shift+click = quick measure
        setTool("measure"); st.pending = pt; st.measure = null; stop(); return;
      }
      if (tl === "hline") {
        setDrawings((d) => [...d, { id: uid(), kind: "hline", price: pt.price, color: DRAW_COLOR }]);
        setTool("cursor"); stop(); return;
      }
      if (tl === "trend" || tl === "ray" || tl === "rect" || tl === "measure") {
        if (!st.pending) { st.pending = pt; st.measure = null; }
        else {
          const a = st.pending;
          st.pending = null;
          if (tl === "measure") st.measure = [a, pt];
          else {
            const id = uid();
            setDrawings((d) => [...d, tl === "rect"
              ? { id, kind: "rect", a, b: pt, color: DRAW_COLOR }
              : { id, kind: "trend", a, b: pt, color: DRAW_COLOR, extend: tl === "ray" }]);
            setSelected(id);
          }
          setTool("cursor");
        }
        stop(); return;
      }
      // cursor: select / drag
      st.measure = null;
      const hit = hitTest(ds, c, x, y, chartRef.current!.timeScale().width());
      if (hit) {
        setSelected(hit.id);
        const orig = ds.find((d) => d.id === hit.id)!;
        st.drag = { hit, start: pt, orig: JSON.parse(JSON.stringify(orig)) };
        el.setPointerCapture(e.pointerId);
        stop();
      } else setSelected(null);
    };

    const onMove = (e: PointerEvent) => {
      const p = local(e);
      ix.current.mouse = p;
      const st = ix.current;
      if (!st.drag) {
        const c = coords();
        const h = live.current.tool === "cursor" && inPlot(p.x)
          ? hitTest(live.current.drawings, c, p.x, p.y, chartRef.current!.timeScale().width()) : null;
        el.style.cursor = live.current.tool !== "cursor" ? "crosshair" : h ? (h.handle === "body" ? "move" : "pointer") : "";
        return;
      }
      e.stopPropagation();
      const pt = coords().pt(p.x, p.y);
      if (!pt) return;
      const { hit, start, orig } = st.drag;
      const dt = pt.time - start.time, dp = pt.price - start.price;
      const moved: Drawing = orig.kind === "hline"
        ? { ...orig, price: orig.price + dp }
        : hit.handle === "a" ? { ...orig, a: pt }
        : hit.handle === "b" ? { ...orig, b: pt }
        : { ...orig, a: { time: orig.a.time + dt, price: orig.a.price + dp }, b: { time: orig.b.time + dt, price: orig.b.price + dp } };
      setDrawings((ds) => ds.map((d) => (d.id === moved.id ? moved : d)));
    };

    const onUp = (e: PointerEvent) => {
      if (ix.current.drag) { ix.current.drag = null; el.releasePointerCapture(e.pointerId); e.stopPropagation(); }
    };
    const swallow = (e: MouseEvent) => { if (swallowMouse) { e.stopPropagation(); if (e.type === "mouseup") swallowMouse = false; } };
    const onLeave = () => { ix.current.mouse = null; };

    const onContext = (e: MouseEvent) => {
      e.preventDefault();
      const { x, y } = local(e);
      const c = coords();
      const pt = inPlot(x) ? c.pt(x, y) : null;
      const hit = inPlot(x) ? hitTest(live.current.drawings, c, x, y, chartRef.current!.timeScale().width()) : null;
      if (hit) setSelected(hit.id);
      setMenu({ x, y, price: pt?.price ?? null, hit });
    };

    el.addEventListener("pointerdown", onDown, true);
    el.addEventListener("pointermove", onMove, true);
    el.addEventListener("pointerup", onUp, true);
    el.addEventListener("pointerleave", onLeave);
    el.addEventListener("mousedown", swallow, true);
    el.addEventListener("mousemove", swallow, true);
    el.addEventListener("mouseup", swallow, true);
    el.addEventListener("contextmenu", onContext);
    return () => {
      el.removeEventListener("pointerdown", onDown, true);
      el.removeEventListener("pointermove", onMove, true);
      el.removeEventListener("pointerup", onUp, true);
      el.removeEventListener("pointerleave", onLeave);
      el.removeEventListener("mousedown", swallow, true);
      el.removeEventListener("mousemove", swallow, true);
      el.removeEventListener("mouseup", swallow, true);
      el.removeEventListener("contextmenu", onContext);
    };
  }, []);

  // ------------------------------------------------------------ keyboard
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement;
      if (t.tagName === "INPUT" || t.tagName === "SELECT" || t.tagName === "TEXTAREA" || search !== null) return;
      const k = e.key.toLowerCase();
      if (e.key === "Escape") {
        ix.current.pending = null; ix.current.measure = null;
        setTool("cursor"); setMenu(null); setIndMenu(false); setSelected(null);
      } else if ((e.key === "Delete" || e.key === "Backspace") && live.current.selected) {
        const id = live.current.selected;
        setDrawings((d) => d.filter((x) => x.id !== id)); setSelected(null);
      } else if (e.altKey && ["h", "t", "r", "b", "m"].includes(e.code.slice(-1).toLowerCase())) {
        e.preventDefault();
        const c = e.code.slice(-1).toLowerCase();
        setTool(({ h: "hline", t: "trend", r: "ray", b: "rect", m: "measure" } as const)[c as "h"]);
        ix.current.pending = null;
      } else if (!e.metaKey && !e.ctrlKey && !e.altKey && k === "o" && !e.shiftKey) {
        setOptOn((v) => !v);
      } else if (!e.metaKey && !e.ctrlKey && !e.altKey && /^[a-z]$/i.test(e.key)) {
        setSearch(e.key.toUpperCase());
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [search]);

  // ------------------------------------------------------------ view
  const bar = hover ?? last;
  const prevClose = useMemo(() => {
    if (!bar) return undefined;
    const b = bars.current;
    const i = b.findIndex((x) => x.time === bar.time);
    return i > 0 ? b[i - 1].close : undefined;
  }, [bar]);
  const f = (v?: number | null) => (v == null ? "–" : v.toFixed(decimals));
  const chg = bar && prevClose ? bar.close - prevClose : undefined;
  // Header price = last trade (same as price axis). Change vs previous session close.
  const lastPx = last?.close ?? quote.lp;
  const ref = quote.prev_close_price ?? (quote.lp != null && quote.ch != null ? quote.lp - quote.ch : undefined);
  const dayChg = lastPx != null && ref ? lastPx - ref : undefined;
  const up = (dayChg ?? 0) >= 0;
  const closed = quote.current_session === "out_of_session";
  const showSettle = closed && quote.has_settlement && quote.lp != null && lastPx != null && Math.abs(quote.lp - lastPx) > 1e-9;
  const mode = quote.update_mode;
  const realtime = mode === "streaming";
  const delayMin = mode?.startsWith("delayed_streaming_") ? Math.round(+mode.split("_").pop()! / 60) : null;
  const taVal = ta?.[taKey(interval)]?.All ?? null;

  const resetView = () => {
    const chart = chartRef.current!;
    chart.priceScale("right").applyOptions({ autoScale: true });
    const n = bars.current.length;
    chart.timeScale().setVisibleLogicalRange({ from: n - 150, to: n + 8 });
  };

  return (
    <div className="chart-wrap">
      <div ref={box} className="chart" />
      <svg ref={svg} className="overlay" />

      {/* legend + top controls, all on the chart */}
      <div className="legend" onMouseDown={(e) => e.stopPropagation()}>
        <div className="row">
          {onBack && <button className="chip" onClick={onBack} title="Về mã cơ sở">←</button>}
          <button className="sym" onClick={() => setSearch("")} title="Đổi mã (gõ chữ bất kỳ)">{symbol}</button>
          <span className="desc">{quote.description}</span>
          <span className="intervals">
            {INTERVALS.map((i) => (
              <button key={i} className={i === interval ? "iv on" : "iv"} onClick={() => onInterval(i)}>{ivLabel(i)}</button>
            ))}
          </span>
          <span className="dd">
            <button className="chip" onClick={() => setIndMenu((v) => !v)}>ƒx Chỉ báo</button>
            {indMenu && (
              <div className="dropdown">
                {(Object.keys(IND_LABEL) as (keyof Ind)[]).map((k) => (
                  <label key={k}><input type="checkbox" checked={ind[k]} onChange={() => setInd({ ...ind, [k]: !ind[k] })} />{IND_LABEL[k]}</label>
                ))}
              </div>
            )}
          </span>
          {!isOption && <button className={optOn ? "chip on" : "chip"} onClick={() => setOptOn(!optOn)} title="Options (O)">Options</button>}
          {optOn && !isOption && <button className={optLines ? "chip on" : "chip"} onClick={() => setOptLines(!optLines)} title="Hiện strike trên chart">Strikes</button>}
        </div>
        <div className="row ohlc">
          <span>O <b className={chg !== undefined && chg < 0 ? "dn" : "upc"}>{f(bar?.open)}</b></span>
          <span>H <b className={chg !== undefined && chg < 0 ? "dn" : "upc"}>{f(bar?.high)}</b></span>
          <span>L <b className={chg !== undefined && chg < 0 ? "dn" : "upc"}>{f(bar?.low)}</b></span>
          <span>C <b className={chg !== undefined && chg < 0 ? "dn" : "upc"}>{f(bar?.close)}</b></span>
          {chg !== undefined && prevClose && <span className={chg < 0 ? "dn" : "upc"}>{chg >= 0 ? "+" : ""}{chg.toFixed(decimals)} ({((chg / prevClose) * 100).toFixed(2)}%)</span>}
          <span className="muted">Vol {bar ? fmtVol(bar.volume) : "–"}</span>
        </div>
        <div className="row">
          <span className={up ? "big upc" : "big dn"} title="Giá khớp cuối">{f(lastPx)}</span>
          {dayChg !== undefined && ref && (
            <span className={up ? "upc" : "dn"} title={`So với đóng cửa phiên trước ${ref.toFixed(decimals)}`}>
              {dayChg >= 0 ? "+" : ""}{dayChg.toFixed(decimals)} ({((dayChg / ref) * 100).toFixed(2)}%)
              <span className="muted small"> vs {ref.toFixed(decimals)}</span>
            </span>
          )}
          {showSettle && <span className="muted" title="Giá settlement / đóng phiên của TradingView">Settle {f(quote.lp)}</span>}
          {quote.bid != null && quote.ask != null && (
            <span className="muted">bid {f(quote.bid)} · ask {f(quote.ask)}</span>
          )}
          {mode && <span className={realtime ? "badge ok" : "badge warn"}>{realtime ? "Realtime" : delayMin ? `Trễ ${delayMin}p` : mode}</span>}
          {quote.current_session && quote.current_session !== "market" && <span className="badge">{sessionLabel(quote.current_session)}</span>}
          {taVal !== null && <span className={`badge ${taVal > 0.1 ? "ok" : taVal < -0.1 ? "bad" : ""}`} title="TradingView technical rating">TA {taLabel(taVal)}</span>}
        </div>
        {indLegend(ind)}
      </div>

      {/* drawing toolbar */}
      <div className="tools" onMouseDown={(e) => e.stopPropagation()}>
        {([
          ["cursor", "↖", "Con trỏ (Esc)"], ["hline", "—", "Đường ngang (Alt+H)"], ["trend", "╱", "Trend line (Alt+T)"],
          ["ray", "↗", "Ray kéo dài (Alt+R)"], ["rect", "▭", "Vùng giá (Alt+B)"], ["measure", "⇕", "Đo (Alt+M / Shift+click)"],
        ] as [Tool, string, string][]).map(([t, icon, title]) => (
          <button key={t} className={tool === t ? "tool on" : "tool"} title={title}
            onClick={() => { setTool(t); ix.current.pending = null; }}>{icon}</button>
        ))}
        <div className="sep" />
        <button className="tool" title="Xóa tất cả hình vẽ" onClick={() => { setDrawings([]); setSelected(null); ix.current.measure = null; }}>🗑</button>
        <button className="tool" title="Reset view" onClick={resetView}>⟲</button>
      </div>

      {/* status, bottom-left */}
      <div className="status">
        <span className={connected ? "dot ok" : "dot bad"} />
        {connected ? "Server" : "Mất kết nối server"}
        {session && (session.logged_in
          ? <span className="muted"> · {session.username} ({session.pro_plan || "free"})</span>
          : <span className="warn-text"> · {session.error}</span>)}
        {error && <span className="warn-text"> · {error}</span>}
      </div>

      {menu && (
        <div className="menu" style={{ left: menu.x, top: menu.y }} onMouseDown={(e) => e.stopPropagation()}>
          {menu.price !== null && (
            <button onClick={() => { setDrawings((d) => [...d, { id: uid(), kind: "hline", price: menu.price!, color: DRAW_COLOR }]); setMenu(null); }}>
              Đường ngang tại {menu.price.toFixed(decimals)}
            </button>
          )}
          {menu.hit && (
            <button onClick={() => { setDrawings((d) => d.filter((x) => x.id !== menu.hit!.id)); setSelected(null); setMenu(null); }}>
              Xóa hình vẽ này <kbd>Del</kbd>
            </button>
          )}
          {menu.hit && drawings.find((d) => d.id === menu.hit!.id)?.kind === "trend" && (
            <button onClick={() => { setDrawings((d) => d.map((x) => (x.id === menu.hit!.id && x.kind === "trend" ? { ...x, extend: !x.extend } : x))); setMenu(null); }}>
              Bật/tắt kéo dài (ray)
            </button>
          )}
          <button onClick={() => { setOptOn(!optOn); setMenu(null); }}>{optOn ? "Ẩn" : "Hiện"} options <kbd>O</kbd></button>
          <button onClick={() => { setDrawings([]); setSelected(null); setMenu(null); }}>Xóa tất cả hình vẽ</button>
          <button onClick={() => { resetView(); setMenu(null); }}>Reset view</button>
        </div>
      )}

      {optOn && !isOption && <OptionsPanel o={opt} price={price} onPickContract={onSymbol} onClose={() => setOptOn(false)} />}
      {search !== null && <SymbolSearch initial={search} onPick={onSymbol} onClose={() => setSearch(null)} />}
    </div>
  );
}

function indLegend(ind: Ind) {
  const items: [string, string][] = [];
  if (ind.ema20) items.push(["EMA 20", COLORS.ema20]);
  if (ind.ema50) items.push(["EMA 50", COLORS.ema50]);
  if (ind.vwap) items.push(["VWAP", COLORS.vwap]);
  if (ind.bb) items.push(["BB 20,2", COLORS.bb]);
  if (!items.length) return null;
  return <div className="row inds">{items.map(([l, c]) => <span key={l} style={{ color: c }}>{l}</span>)}</div>;
}

function fmtVol(v?: number | null) {
  if (v == null) return "–";
  if (v >= 1e9) return (v / 1e9).toFixed(2) + "B";
  if (v >= 1e6) return (v / 1e6).toFixed(2) + "M";
  if (v >= 1e3) return (v / 1e3).toFixed(2) + "K";
  return v.toFixed(0);
}

function taKey(i: string) {
  if (["1", "5", "15", "60", "240", "1D", "1W", "1M"].includes(i)) return i;
  if (i === "3") return "5";
  if (i === "30") return "15";
  return "1D";
}
function taLabel(v: number) {
  if (v > 0.5) return "Strong buy";
  if (v > 0.1) return "Buy";
  if (v < -0.5) return "Strong sell";
  if (v < -0.1) return "Sell";
  return "Neutral";
}
function sessionLabel(s: string) {
  return ({ out_of_session: "Đóng cửa", pre_market: "Pre-market", post_market: "After-hours" } as Record<string, string>)[s] ?? s;
}
