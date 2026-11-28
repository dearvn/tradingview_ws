import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ColorType, CrosshairMode, HistogramSeries, LineSeries, LineStyle, createChart,
  type IChartApi, type IPriceLine, type ISeriesApi, type LogicalRange, type SeriesType, type UTCTimestamp,
} from "lightweight-charts";
import { api, barsKey, quoteKey, stream, type Bar, type Quote, type Session } from "./api";
import { bollinger, ema, rsi, vwap, type Point } from "./indicators";
import { Coords, hitTest, renderDrawings, renderMeasure, uid, type Drawing, type Hit, type Pt, type Tool } from "./drawings";
import { EM_COLORS, OptionsPanel, useExpectedMoves, useOptions } from "./options";
import { AlertsPanel, Toasts, useAlerts } from "./alerts";
import {
  CHART_TYPES, TIMEZONES, addMainSeries, applyTimezone, countdown, heikinAshi, mainData, resolveTz, type ChartType,
} from "./chartkit";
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
const PALETTE = ["#2962ff", "#f23645", "#089981", "#ff9800", "#e040fb", "#d1d4dc"];
const ALERT_COLOR = "#f7a600";

type Menu = { x: number; y: number; price: number | null; hit: Hit | null; alertId: string | null } | null;
type TA = Record<string, { All: number | null; MA: number | null; Other: number | null }>;
type Drag =
  | { kind: "drawing"; hit: Hit; start: Pt; orig: Drawing }
  | { kind: "alert"; id: string; start: number; orig: number };

const tvTime = (t: number) => t as UTCTimestamp;
const toLine = (p: Point[]) => p.map((x) => ({ time: tvTime(x.time), value: x.value }));
const volColor = (b: Bar) => (b.close >= b.open ? "rgba(8,153,129,0.45)" : "rgba(242,54,69,0.45)");
const isTyping = (t: EventTarget | null) => {
  const el = t as HTMLElement | null;
  return !!el && (el.tagName === "INPUT" || el.tagName === "SELECT" || el.tagName === "TEXTAREA" || el.isContentEditable);
};

export function ChartView({ symbol, interval, onSymbol, onInterval, onBack, session, connected }: {
  symbol: string; interval: string; onSymbol: (s: string) => void; onInterval: (i: string) => void;
  onBack: (() => void) | null; session: Session | null; connected: boolean;
}) {
  const box = useRef<HTMLDivElement>(null);
  const svg = useRef<SVGSVGElement>(null);
  const legendRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const mainRef = useRef<ISeriesApi<SeriesType> | null>(null);
  const volRef = useRef<ISeriesApi<"Histogram"> | null>(null);
  const indRef = useRef<Record<string, ISeriesApi<"Line">>>({});
  const bars = useRef<Bar[]>([]);
  const more = useRef({ loading: false, exhausted: false });

  const [quote, setQuote] = useState<Quote>({});
  const [hover, setHover] = useState<Bar | null>(null);
  const [last, setLast] = useState<Bar | null>(null);
  const [ind, setInd] = useState<Ind>(() => load("ind", IND_DEFAULT));
  const [chartType, setChartType] = useState<ChartType>(() => load("chartType", "candles"));
  const [tzSel, setTzSel] = useState<string>(() => load("tz", "exchange"));
  const [seriesVer, setSeriesVer] = useState(0);
  const [tool, setTool] = useState<Tool>("cursor");
  const [drawings, setDrawingsRaw] = useState<Drawing[]>(() => load(`draw:${symbol}`, []));
  const [selected, setSelected] = useState<string | null>(null);
  const [menu, setMenu] = useState<Menu>(null);
  const [openMenu, setOpenMenu] = useState<"ind" | "type" | "tz" | null>(null);
  const [search, setSearch] = useState<string | null>(null);
  const [optOn, setOptOn] = useState<boolean>(() => load("optOn", false));
  const [optLines, setOptLines] = useState<boolean>(() => load("optLines", true));
  const [emOn, setEmOn] = useState<boolean>(() => load("emOn", true));
  const [alertsOpen, setAlertsOpen] = useState(false);
  const [alertDrag, setAlertDrag] = useState<{ id: string; price: number } | null>(null);
  const [ta, setTa] = useState<TA | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [ivInput, setIvInput] = useState<string | null>(null);

  const al = useAlerts();
  const symAlerts = useMemo(() => al.alerts.filter((a) => a.symbol === symbol && a.active), [al.alerts, symbol]);

  // undo / redo for drawings
  const hist = useRef<{ undo: Drawing[][]; redo: Drawing[][] }>({ undo: [], redo: [] });
  const drawingsRef = useRef(drawings);
  drawingsRef.current = drawings;
  const setDrawings = useCallback((next: Drawing[] | ((d: Drawing[]) => Drawing[]), record = true) => {
    const prev = drawingsRef.current;
    const value = typeof next === "function" ? next(prev) : next;
    if (record) { hist.current.undo.push(prev); hist.current.redo = []; if (hist.current.undo.length > 100) hist.current.undo.shift(); }
    drawingsRef.current = value;
    setDrawingsRaw(value);
  }, []);
  const undo = useCallback(() => {
    const h = hist.current, prev = h.undo.pop();
    if (!prev) return;
    h.redo.push(drawingsRef.current); drawingsRef.current = prev; setDrawingsRaw(prev); setSelected(null);
  }, []);
  const redo = useCallback(() => {
    const h = hist.current, next = h.redo.pop();
    if (!next) return;
    h.undo.push(drawingsRef.current); drawingsRef.current = next; setDrawingsRaw(next); setSelected(null);
  }, []);

  // mutable interaction state read by the render loop / pointer handlers
  const ix = useRef<{ pending: Pt | null; mouse: { x: number; y: number } | null; measure: [Pt, Pt] | null; drag: Drag | null }>({
    pending: null, mouse: null, measure: null, drag: null,
  });

  const isOption = quote.type === "option";
  const lastPx = last?.close ?? quote.lp ?? undefined;
  const opt = useOptions(symbol, optOn && !isOption, lastPx);
  const ems = useExpectedMoves(symbol, optOn && emOn && !isOption, lastPx);
  const decimals = quote.pricescale ? Math.max(0, Math.round(Math.log10(quote.pricescale))) : 2;
  const tz = resolveTz(tzSel, quote.timezone);

  const live = useRef({ tool, drawings, selected, optLines, optOn, opt, ems, emOn, interval, decimals, symAlerts, chartType });
  live.current = { tool, drawings, selected, optLines, optOn: optOn && !isOption, opt, ems, emOn, interval, decimals, symAlerts, chartType };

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
    chartRef.current = chart;
    chart.subscribeCrosshairMove((p) => {
      const main = mainRef.current;
      if (!p.time || !main || !p.seriesData.get(main)) { setHover(null); return; }
      const t = p.time as number, b = bars.current;
      let lo = 0, hi = b.length - 1;
      while (lo < hi) { const m = (lo + hi) >> 1; if (b[m].time < t) lo = m + 1; else hi = m; }
      setHover(b[lo]?.time === t ? b[lo] : null);
    });
    return () => {
      chart.remove();
      chartRef.current = null; mainRef.current = null; volRef.current = null; indRef.current = {};
    };
  }, []);

  // main series (re)creation on chart type change
  useEffect(() => {
    const chart = chartRef.current!;
    if (mainRef.current) chart.removeSeries(mainRef.current);
    mainRef.current = addMainSeries(chart, chartType);
    mainRef.current.setData(mainData(bars.current, chartType));
    save("chartType", chartType);
    setSeriesVer((v) => v + 1);
  }, [chartType]);

  useEffect(() => {
    if (!quote.pricescale || !mainRef.current) return;
    const precision = Math.max(0, Math.round(Math.log10(quote.pricescale)));
    mainRef.current.applyOptions({ priceFormat: { type: "price", precision, minMove: (quote.minmov || 1) / quote.pricescale } });
  }, [quote.pricescale, quote.minmov, seriesVer]);

  useEffect(() => {
    save("tz", tzSel);
    if (chartRef.current) applyTimezone(chartRef.current, tz, /^\d+$/.test(interval));
  }, [tz, tzSel, interval]);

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
    const chart = chartRef.current!;
    bars.current = []; more.current = { loading: false, exhausted: false };
    mainRef.current?.setData([]); setLast(null); setError(""); setLoading(true);
    Object.values(indRef.current).forEach((x) => x.setData([]));
    volRef.current?.setData([]);
    const key = barsKey(symbol, interval);
    let first = true;

    const setMain = () => mainRef.current?.setData(mainData(bars.current, live.current.chartType));
    const updateMain = (x: Bar, historical: boolean) => {
      const main = mainRef.current, type = live.current.chartType;
      if (!main) return;
      if (type === "heikin") {
        if (historical) { setMain(); return; }
        const ha = heikinAshi(bars.current.slice(-300));
        const h = ha[ha.length - 1];
        main.update({ time: tvTime(h.time), open: h.open, high: h.high, low: h.low, close: h.close });
      } else if (type === "line") main.update({ time: tvTime(x.time), value: x.close }, historical);
      else main.update({ time: tvTime(x.time), open: x.open, high: x.high, low: x.low, close: x.close }, historical);
    };

    const unsub = stream.subscribe(key, { type: "bars", symbol, interval, candles: 1000 }, (m) => {
      if (m.type === "error") { setError(m.message); return; }
      if (m.type === "history") {
        const old = bars.current;
        const nb = m.bars;
        const range = chart.timeScale().getVisibleLogicalRange();
        const added = old.length && nb.length > old.length && nb[0].time < old[0].time
          ? nb.findIndex((b) => b.time === old[0].time) : -1;
        setLoading(false);
        if (more.current.loading && nb.length <= old.length) more.current.exhausted = true;
        more.current.loading = false;
        bars.current = nb;
        setMain();
        refreshIndicators(true);
        if (added > 0 && range) chart.timeScale().setVisibleLogicalRange({ from: range.from + added, to: range.to + added });
        else if (first) chart.timeScale().setVisibleLogicalRange({ from: nb.length - 150, to: nb.length + 8 });
        first = false;
      } else if (m.type === "bar") {
        const b = bars.current;
        for (const x of m.bars) {
          const lb = b[b.length - 1];
          if (!lb || x.time > lb.time) { b.push(x); updateMain(x, false); }
          else if (x.time === lb.time) { b[b.length - 1] = x; updateMain(x, false); }
          else {
            const i = b.findIndex((y) => y.time === x.time);
            if (i >= 0) { b[i] = x; updateMain(x, true); }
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
    let alive = true;
    setTa(null);
    const run = () => api.ta(symbol).then((r) => alive && setTa(r)).catch(() => alive && setTa(null));
    run();
    const t = setInterval(run, 60000);
    return () => { alive = false; clearInterval(t); };
  }, [symbol]);

  // ------------------------------------------------------------ persistence
  useEffect(() => {
    const d = load<Drawing[]>(`draw:${symbol}`, []);
    drawingsRef.current = d; setDrawingsRaw(d);
    hist.current = { undo: [], redo: [] };
    setSelected(null); ix.current.measure = null; ix.current.pending = null;
  }, [symbol]);
  useEffect(() => { save(`draw:${symbol}`, drawings); }, [symbol, drawings]);
  useEffect(() => { save("optOn", optOn); save("optLines", optLines); save("emOn", emOn); }, [optOn, optLines, emOn]);

  // ------------------------------------------------------------ native price lines: hlines + alerts
  useEffect(() => {
    const main = mainRef.current;
    if (!main) return;
    const lines: IPriceLine[] = [];
    for (const d of drawings) {
      if (d.kind !== "hline") continue;
      lines.push(main.createPriceLine({ price: d.price, color: d.color, lineWidth: ((d.width ?? 1) + (d.id === selected ? 1 : 0)) as 1,
        lineStyle: d.dash ? LineStyle.Dashed : LineStyle.Solid, axisLabelVisible: true, title: "" }));
    }
    for (const a of symAlerts) {
      const p = alertDrag?.id === a.id ? alertDrag.price : a.price;
      lines.push(main.createPriceLine({ price: p, color: ALERT_COLOR, lineWidth: 1, lineStyle: LineStyle.SparseDotted,
        axisLabelVisible: true, axisLabelColor: ALERT_COLOR, axisLabelTextColor: "#131722",
        title: `🔔 ${a.op === "cross" ? "" : a.op === "above" ? "≥" : "≤"}${a.note ? " " + a.note.slice(0, 18) : ""}` }));
    }
    return () => { lines.forEach((l) => main.removePriceLine(l)); };
  }, [drawings, selected, symAlerts, alertDrag, seriesVer]);

  // ------------------------------------------------------------ overlay render loop (SVG)
  useEffect(() => {
    let raf = 0;
    const frame = () => {
      raf = requestAnimationFrame(frame);
      const chart = chartRef.current, main = mainRef.current, el = svg.current;
      if (!chart || !main || !el) return;
      const width = chart.timeScale().width();
      const c = new Coords(chart, main, bars.current);
      const L = live.current, st = ix.current, o = L.opt;
      const top = (legendRef.current?.offsetHeight ?? 100) + 12;
      const plotH = (box.current?.clientHeight ?? 600) - 30;
      let html = "";
      // off-screen level -> small arrow label at the top/bottom edge
      let nTop = 0, nBot = 0;
      const edge = (y: number, text: string, col: string) => {
        if (y < top) html += `<text x="${width - 8}" y="${top + 2 + 13 * nTop++}" text-anchor="end" fill="${col}" font-size="10">↑ ${text}</text>`;
        else if (y > plotH) html += `<text x="${width - 8}" y="${plotH - 4 - 13 * nBot++}" text-anchor="end" fill="${col}" font-size="10">↓ ${text}</text>`;
      };

      // expected-move bands (multi expiry)
      if (L.optOn && L.emOn && L.ems.anchor) {
        L.ems.moves.forEach((m, i) => {
          const col = EM_COLORS[i % EM_COLORS.length];
          const hi = L.ems.anchor! + m.em, lo = L.ems.anchor! - m.em;
          const y1 = c.y(hi), y2 = c.y(lo);
          if (y1 === null || y2 === null) return;
          edge(y1, `EM ${m.label} ${hi.toFixed(L.decimals)}`, col);
          edge(y2, `EM ${m.label} ${lo.toFixed(L.decimals)}`, col);
          html += `<rect x="0" y="${y1}" width="${width}" height="${y2 - y1}" fill="${col}" fill-opacity="${0.05 - i * 0.012}"/>` +
            `<line x1="0" x2="${width}" y1="${y1}" y2="${y1}" stroke="${col}" stroke-opacity=".7" stroke-dasharray="8 4"/>` +
            `<line x1="0" x2="${width}" y1="${y2}" y2="${y2}" stroke="${col}" stroke-opacity=".7" stroke-dasharray="8 4"/>`;
          const lbl = `EM ${m.label} ±${m.em.toFixed(L.decimals)} (${((m.em / L.ems.anchor!) * 100).toFixed(2)}%) · IV ${(m.atm_iv * 100).toFixed(1)}%`;
          html += `<text x="${width - 8}" y="${y1 - 4}" text-anchor="end" fill="${col}" font-size="10">${lbl}</text>` +
            `<text x="${width - 8}" y="${y2 + 12}" text-anchor="end" fill="${col}" font-size="10">EM ${m.label} −</text>`;
        });
      }

      // strike levels around ATM
      if (L.optOn && L.optLines && o.chain.length && o.atm) {
        const atmIdx = o.chain.findIndex((r) => r.strike === o.atm!.strike);
        const near = o.chain.slice(Math.max(0, atmIdx - 8), atmIdx + 9).sort((a, b) => b.strike - a.strike);
        let lastY = -1e9;
        for (const r of near) {
          const y = c.y(r.strike);
          if (y === null || y < top || Math.abs(y - lastY) < 15) continue;
          lastY = y;
          const atm = o.atm.strike === r.strike;
          const mid = (s?: { bid: number | null; ask: number | null }) =>
            s && s.bid !== null && s.ask !== null ? ((s.bid + s.ask) / 2).toFixed(2) : "–";
          const iv = r.call?.iv ?? r.put?.iv;
          const label = `${r.strike}  C ${mid(r.call)}  P ${mid(r.put)}  IV ${iv ? (iv * 100).toFixed(1) + "%" : "–"}`;
          html += `<line x1="0" x2="${width}" y1="${y}" y2="${y}" stroke="${atm ? "#ff9800" : "#787b86"}" stroke-opacity="${atm ? 0.9 : 0.3}" stroke-dasharray="2 4"/>` +
            `<text x="6" y="${y - 3}" fill="${atm ? "#ff9800" : "#9598a1"}" font-size="10">${label}</text>`;
        }
      }

      html += renderDrawings(L.drawings, c, width, L.selected);

      if (st.pending && st.mouse) {
        const b = c.pt(st.mouse.x, st.mouse.y);
        if (b) {
          if (L.tool === "measure") html += renderMeasure(st.pending, b, c, L.decimals);
          else {
            const preview: Drawing = L.tool === "rect"
              ? { id: "_p", kind: "rect", a: st.pending, b, color: PALETTE[0] }
              : { id: "_p", kind: "trend", a: st.pending, b, color: PALETTE[0], extend: L.tool === "ray" };
            html += renderDrawings([preview], c, width, "_p");
          }
        }
      } else if (st.measure) {
        html += renderMeasure(st.measure[0], st.measure[1], c, L.decimals);
      }

      // bar-close countdown under the last price label
      const lb = bars.current[bars.current.length - 1];
      if (lb) {
        const cd = countdown(lb.time, L.interval);
        const y = c.y(lb.close);
        if (cd && y !== null) {
          const up = lb.close >= lb.open;
          html += `<rect x="${width + 1}" y="${y + 10}" width="62" height="16" rx="2" fill="${up ? "#089981" : "#f23645"}"/>` +
            `<text x="${width + 32}" y="${y + 22}" text-anchor="middle" fill="#fff" font-size="11" class="mono">${cd}</text>`;
        }
      }
      if (el.dataset.html !== html) { el.innerHTML = html; el.dataset.html = html; }
    };
    raf = requestAnimationFrame(frame);
    return () => cancelAnimationFrame(raf);
  }, []);

  // ------------------------------------------------------------ alerts helpers
  const mousePrice = () => {
    const m = ix.current.mouse, main = mainRef.current;
    const p = m && main ? main.coordinateToPrice(m.y) : null;
    return p ?? lastPx ?? null;
  };
  const addAlert = useCallback(async (price: number) => {
    const a = await al.create(symbol, Number(price.toFixed(decimals)));
    if (a) al.toast({ text: `🔔 Đã đặt cảnh báo ${symbol} cắt ${a.price.toFixed(decimals)}`, kind: "info",
      action: { label: "Tùy chỉnh", run: () => setAlertsOpen(true) } });
  }, [al, symbol, decimals]);

  // ------------------------------------------------------------ pointer interaction
  const alertsLive = useRef(symAlerts);
  alertsLive.current = symAlerts;
  const alUpdate = useRef(al.update);
  alUpdate.current = al.update;
  useEffect(() => {
    const el = box.current!;
    const local = (e: PointerEvent | MouseEvent) => {
      const r = el.getBoundingClientRect();
      return { x: e.clientX - r.left, y: e.clientY - r.top };
    };
    const coords = () => new Coords(chartRef.current!, mainRef.current!, bars.current);
    const inPlot = (x: number) => x < chartRef.current!.timeScale().width();
    const alertAt = (y: number) => {
      const main = mainRef.current!;
      return alertsLive.current.find((a) => { const ay = main.priceToCoordinate(a.price); return ay !== null && Math.abs(ay - y) < 5; }) ?? null;
    };
    let swallowMouse = false;

    const onDown = (e: PointerEvent) => {
      if (e.button !== 0) return;
      const { x, y } = local(e);
      if (!inPlot(x) || !mainRef.current) return;
      const c = coords();
      const pt = c.pt(x, y);
      if (!pt) return;
      const L = live.current, st = ix.current;
      setMenu(null); setOpenMenu(null);
      const stop = () => { e.stopPropagation(); swallowMouse = true; };

      if (L.tool === "cursor" && e.shiftKey) { setTool("measure"); st.pending = pt; st.measure = null; stop(); return; }
      if (L.tool === "hline") {
        const id = uid();
        setDrawings((d) => [...d, { id, kind: "hline", price: pt.price, color: PALETTE[0] }]);
        setSelected(id); setTool("cursor"); stop(); return;
      }
      if (L.tool === "trend" || L.tool === "ray" || L.tool === "rect" || L.tool === "measure") {
        if (!st.pending) { st.pending = pt; st.measure = null; }
        else {
          const a = st.pending;
          st.pending = null;
          if (L.tool === "measure") st.measure = [a, pt];
          else {
            const id = uid();
            setDrawings((d) => [...d, L.tool === "rect"
              ? { id, kind: "rect", a, b: pt, color: PALETTE[0] }
              : { id, kind: "trend", a, b: pt, color: PALETTE[0], extend: L.tool === "ray" }]);
            setSelected(id);
          }
          setTool("cursor");
        }
        stop(); return;
      }
      st.measure = null;
      const alert = alertAt(y);
      if (alert) {
        st.drag = { kind: "alert", id: alert.id, start: pt.price, orig: alert.price };
        el.setPointerCapture(e.pointerId); stop(); return;
      }
      const hit = hitTest(L.drawings, c, x, y, chartRef.current!.timeScale().width());
      if (hit) {
        setSelected(hit.id);
        const orig = L.drawings.find((d) => d.id === hit.id)!;
        setDrawings((d) => d); // snapshot for undo before dragging
        st.drag = { kind: "drawing", hit, start: pt, orig: JSON.parse(JSON.stringify(orig)) };
        el.setPointerCapture(e.pointerId);
        stop();
      } else setSelected(null);
    };

    const onMove = (e: PointerEvent) => {
      const p = local(e);
      ix.current.mouse = p;
      const st = ix.current;
      if (!st.drag) {
        if (!mainRef.current) return;
        const L = live.current;
        let cur = "";
        if (L.tool !== "cursor") cur = "crosshair";
        else if (inPlot(p.x)) {
          if (alertAt(p.y)) cur = "ns-resize";
          else {
            const h = hitTest(L.drawings, coords(), p.x, p.y, chartRef.current!.timeScale().width());
            if (h) cur = h.handle === "body" ? "move" : "pointer";
          }
        }
        el.style.cursor = cur;
        return;
      }
      e.stopPropagation();
      const pt = coords().pt(p.x, p.y);
      if (!pt) return;
      if (st.drag.kind === "alert") {
        setAlertDrag({ id: st.drag.id, price: st.drag.orig + (pt.price - st.drag.start) });
        return;
      }
      const { hit, start, orig } = st.drag;
      const dt = pt.time - start.time, dp = pt.price - start.price;
      const moved: Drawing = orig.kind === "hline"
        ? { ...orig, price: orig.price + dp }
        : hit.handle === "a" ? { ...orig, a: pt }
        : hit.handle === "b" ? { ...orig, b: pt }
        : { ...orig, a: { time: orig.a.time + dt, price: orig.a.price + dp }, b: { time: orig.b.time + dt, price: orig.b.price + dp } };
      setDrawings((ds) => ds.map((d) => (d.id === moved.id ? moved : d)), false);
    };

    const onUp = (e: PointerEvent) => {
      const d = ix.current.drag;
      if (!d) return;
      ix.current.drag = null;
      el.releasePointerCapture(e.pointerId);
      e.stopPropagation();
      if (d.kind === "alert") {
        setAlertDrag((cur) => {
          if (cur && Math.abs(cur.price - d.orig) > 1e-9) {
            const dec = live.current.decimals;
            alUpdate.current(d.id, { price: Number(cur.price.toFixed(dec)) });
          }
          return null;
        });
      }
    };
    const swallow = (e: MouseEvent) => { if (swallowMouse) { e.stopPropagation(); if (e.type === "mouseup") swallowMouse = false; } };
    const onLeave = () => { ix.current.mouse = null; };

    const onContext = (e: MouseEvent) => {
      e.preventDefault();
      if (!mainRef.current) return;
      const { x, y } = local(e);
      const c = coords();
      const plot = inPlot(x);
      const pt = plot ? c.pt(x, y) : null;
      const alert = plot ? alertAt(y) : null;
      const hit = plot && !alert ? hitTest(live.current.drawings, c, x, y, chartRef.current!.timeScale().width()) : null;
      if (hit) setSelected(hit.id);
      setMenu({ x, y, price: pt?.price ?? null, hit, alertId: alert?.id ?? null });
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
  }, [setDrawings]);

  // ------------------------------------------------------------ keyboard
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (isTyping(e.target) || search !== null) return;
      const mod = e.metaKey || e.ctrlKey;
      const k = e.key.toLowerCase();
      if (mod && k === "z") { e.preventDefault(); if (e.shiftKey) redo(); else undo(); return; }
      if (mod && k === "y") { e.preventDefault(); redo(); return; }
      if (mod) return;
      if (e.key === "Escape") {
        setIvInput(null);
        ix.current.pending = null; ix.current.measure = null;
        setTool("cursor"); setMenu(null); setOpenMenu(null); setSelected(null);
      } else if ((e.key === "Delete" || e.key === "Backspace") && live.current.selected) {
        const id = live.current.selected;
        setDrawings((d) => d.filter((x) => x.id !== id)); setSelected(null);
      } else if (e.altKey && e.code === "KeyA") {
        e.preventDefault();
        const p = mousePrice(); if (p) addAlert(p);
      } else if (e.altKey && ["KeyH", "KeyT", "KeyR", "KeyB", "KeyM"].includes(e.code)) {
        e.preventDefault();
        setTool(({ KeyH: "hline", KeyT: "trend", KeyR: "ray", KeyB: "rect", KeyM: "measure" } as const)[e.code as "KeyH"]);
        ix.current.pending = null;
      } else if (e.altKey && e.code === "KeyO") {
        e.preventDefault(); setOptOn((v) => !v);
      } else if (!e.altKey && /^[0-9]$/.test(e.key)) {
        setIvInput((v) => ((v ?? "") + e.key).replace(/^0+/, "").slice(0, 4) || null);
      } else if (e.key === "Enter" && ivRef.current) {
        const n = parseInt(ivRef.current, 10);
        if (n >= 1 && n <= 1440) onInterval(String(n));
        setIvInput(null);
      } else if (!e.altKey && /^[a-z]$/i.test(e.key)) {
        setSearch(e.key.toUpperCase());
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [search, undo, redo, addAlert, setDrawings, onInterval]);
  const ivRef = useRef<string | null>(null);
  ivRef.current = ivInput;
  useEffect(() => {
    if (ivInput === null) return;
    const t = setTimeout(() => setIvInput(null), 4000);
    return () => clearTimeout(t);
  }, [ivInput]);

  // ------------------------------------------------------------ view
  const bar = hover ?? last;
  const prevClose = useMemo(() => {
    if (!bar) return undefined;
    const b = bars.current;
    const i = b.findIndex((x) => x.time === bar.time);
    return i > 0 ? b[i - 1].close : undefined;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [bar]);
  const f = (v?: number | null) => (v == null ? "–" : v.toFixed(decimals));
  const chg = bar && prevClose ? bar.close - prevClose : undefined;
  const ref = quote.prev_close_price ?? (quote.lp != null && quote.ch != null ? quote.lp - quote.ch : undefined);
  const dayChg = lastPx != null && ref ? lastPx - ref : undefined;
  const up = (dayChg ?? 0) >= 0;
  const closed = quote.current_session === "out_of_session";
  const showSettle = closed && quote.has_settlement && quote.lp != null && lastPx != null && Math.abs(quote.lp - lastPx) > 1e-9;
  const mode = quote.update_mode;
  const realtime = mode === "streaming";
  const delayMin = mode?.startsWith("delayed_streaming_") ? Math.round(+mode.split("_").pop()! / 60) : null;
  const taVal = ta?.[taKey(interval)]?.All ?? null;
  const sel = drawings.find((d) => d.id === selected) ?? null;
  const patchSel = (p: Partial<Drawing>) => sel && setDrawings((ds) => ds.map((d) => (d.id === sel.id ? ({ ...d, ...p } as Drawing) : d)));

  const resetView = () => {
    const chart = chartRef.current!;
    chart.priceScale("right").applyOptions({ autoScale: true });
    const n = bars.current.length;
    chart.timeScale().setVisibleLogicalRange({ from: n - 150, to: n + 8 });
  };
  const closeMenu = () => setMenu(null);

  return (
    <div className={optOn && !isOption ? "chart-wrap with-side" : "chart-wrap"} onMouseDown={() => setOpenMenu(null)}>
      <div ref={box} className="chart" />
      {loading && !error && <div className="loading"><span className="spinner" />Đang tải {symbol}…</div>}
      {ivInput !== null && <div className="iv-input">Khung thời gian: <b>{ivInput}</b><span className="muted"> phút · Enter</span></div>}
      <svg ref={svg} className="overlay" />

      {/* legend + top controls */}
      <div ref={legendRef} className="legend" onMouseDown={(e) => e.stopPropagation()}>
        <div className="row">
          {onBack && <button className="chip" onClick={onBack} title="Quay lại mã trước">←</button>}
          <button className="sym" onClick={() => setSearch("")} title="Đổi mã (gõ chữ bất kỳ)">{symbol}</button>
          <span className="desc">{quote.description}</span>
          <span className="intervals">
            {INTERVALS.map((i) => (
              <button key={i} className={i === interval ? "iv on" : "iv"} onClick={() => onInterval(i)}>{ivLabel(i)}</button>
            ))}
          </span>
          <span className="dd">
            <button className="chip" onClick={() => setOpenMenu(openMenu === "ind" ? null : "ind")}>ƒx Chỉ báo</button>
            {openMenu === "ind" && (
              <div className="dropdown">
                {(Object.keys(IND_LABEL) as (keyof Ind)[]).map((k) => (
                  <label key={k}><input type="checkbox" checked={ind[k]} onChange={() => setInd({ ...ind, [k]: !ind[k] })} />{IND_LABEL[k]}</label>
                ))}
              </div>
            )}
          </span>
          {!isOption && <button className={optOn ? "chip on" : "chip"} onClick={() => setOptOn(!optOn)} title="Options (Alt+O)">Options</button>}
          {optOn && !isOption && <>
            <button className={emOn ? "chip on" : "chip"} onClick={() => setEmOn(!emOn)} title="Expected move nhiều kỳ hạn">EM</button>
            <button className={optLines ? "chip on" : "chip"} onClick={() => setOptLines(!optLines)} title="Strike quanh ATM">Strikes</button>
          </>}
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
          {showSettle && <span className="muted" title="Giá settlement / đóng phiên">Settle {f(quote.lp)}</span>}
          {quote.bid != null && quote.ask != null && <span className="muted">bid {f(quote.bid)} · ask {f(quote.ask)}</span>}
          {mode && <span className={realtime ? "badge ok" : "badge warn"}>{realtime ? "Realtime" : delayMin ? `Trễ ${delayMin}p` : mode}</span>}
          {quote.current_session && quote.current_session !== "market" && <span className="badge">{sessionLabel(quote.current_session)}</span>}
          {taVal !== null && <span className={`badge ${taVal > 0.1 ? "ok" : taVal < -0.1 ? "bad" : ""}`} title="TradingView technical rating">TA {taLabel(taVal)}</span>}
        </div>
        {indLegend(ind)}
      </div>

      {/* top-right: chart type, timezone, alerts */}
      <div className="topright" onMouseDown={(e) => e.stopPropagation()}>
        <span className="dd">
          <button className="chip" title="Kiểu chart" onClick={() => setOpenMenu(openMenu === "type" ? null : "type")}>
            {CHART_TYPES.find((t) => t[0] === chartType)?.[2]} {CHART_TYPES.find((t) => t[0] === chartType)?.[1]}
          </button>
          {openMenu === "type" && (
            <div className="dropdown right">
              {CHART_TYPES.map(([t, label, icon]) => (
                <button key={t} className={t === chartType ? "on" : ""} onClick={() => { setChartType(t); setOpenMenu(null); }}>{icon} {label}</button>
              ))}
            </div>
          )}
        </span>
        <span className="dd">
          <button className="chip" title="Múi giờ" onClick={() => setOpenMenu(openMenu === "tz" ? null : "tz")}>
            🕑 {TIMEZONES.find((t) => t[0] === tzSel)?.[1]}
          </button>
          {openMenu === "tz" && (
            <div className="dropdown right">
              {TIMEZONES.map(([t, label]) => (
                <button key={t} className={t === tzSel ? "on" : ""} onClick={() => { setTzSel(t); setOpenMenu(null); }}>
                  {label} <span className="muted small">{t === "exchange" ? quote.timezone ?? "" : t === "local" ? "" : t}</span>
                </button>
              ))}
            </div>
          )}
        </span>
        <button className={alertsOpen ? "chip on" : "chip"} onClick={() => setAlertsOpen(!alertsOpen)} title="Cảnh báo (Alt+A để đặt nhanh)">
          🔔 {al.alerts.filter((a) => a.active).length || ""}
        </button>
      </div>

      {/* drawing toolbar */}
      <div className="tools" onMouseDown={(e) => e.stopPropagation()}>
        {([
          ["cursor", "↖", "Con trỏ (Esc)"], ["hline", "—", "Đường ngang (Alt+H)"], ["trend", "╱", "Trend line (Alt+T)"],
          ["ray", "↗", "Ray (Alt+R)"], ["rect", "▭", "Vùng giá (Alt+B)"], ["measure", "⇕", "Đo (Alt+M / Shift+click)"],
        ] as [Tool, string, string][]).map(([t, icon, title]) => (
          <button key={t} className={tool === t ? "tool on" : "tool"} title={title}
            onClick={() => { setTool(t); ix.current.pending = null; }}>{icon}</button>
        ))}
        <button className="tool" title="Đặt cảnh báo tại giá hiện tại (Alt+A)" onClick={() => lastPx && addAlert(lastPx)}>🔔</button>
        <div className="sep" />
        <button className="tool" title="Hoàn tác (⌘Z)" disabled={!hist.current.undo.length} onClick={undo}>↶</button>
        <button className="tool" title="Làm lại (⇧⌘Z)" disabled={!hist.current.redo.length} onClick={redo}>↷</button>
        <div className="sep" />
        <button className="tool" title="Xóa tất cả hình vẽ" onClick={() => { setDrawings([]); setSelected(null); ix.current.measure = null; }}>🗑</button>
        <button className="tool" title="Reset view" onClick={resetView}>⟲</button>
      </div>

      {/* floating style toolbar for the selected drawing */}
      {sel && (
        <div className="selbar" onMouseDown={(e) => e.stopPropagation()}>
          {PALETTE.map((c) => (
            <button key={c} className={sel.color === c ? "swatch on" : "swatch"} style={{ background: c }} onClick={() => patchSel({ color: c })} title={c} />
          ))}
          <span className="vsep" />
          {[1, 2, 3].map((w) => (
            <button key={w} className={(sel.width ?? (sel.kind === "trend" ? 1.5 : 1)) === w ? "chip on" : "chip"} onClick={() => patchSel({ width: w })} title={`Độ dày ${w}`}>
              <span className="wline" style={{ height: w }} />
            </button>
          ))}
          <button className={sel.dash ? "chip on" : "chip"} onClick={() => patchSel({ dash: !sel.dash })} title="Nét đứt">┄</button>
          {sel.kind === "trend" && <button className={sel.extend ? "chip on" : "chip"} onClick={() => patchSel({ extend: !sel.extend } as Partial<Drawing>)} title="Kéo dài (ray)">↗</button>}
          {sel.kind === "hline" && <button className="chip" onClick={() => addAlert(sel.price)} title="Đặt cảnh báo tại đường này">🔔</button>}
          <button className="chip" title="Nhân bản" onClick={() => {
            const id = uid(), shift = (x: Pt): Pt => ({ time: x.time, price: x.price * 1.002 });
            const copy: Drawing = sel.kind === "hline" ? { ...sel, id, price: sel.price * 1.002 } : { ...sel, id, a: shift(sel.a), b: shift(sel.b) };
            setDrawings((d) => [...d, copy]); setSelected(id);
          }}>⧉</button>
          <button className="chip danger" title="Xóa (Del)" onClick={() => { setDrawings((d) => d.filter((x) => x.id !== sel.id)); setSelected(null); }}>🗑</button>
        </div>
      )}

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
        <div className="menu" style={{ left: Math.min(menu.x, (box.current?.clientWidth ?? 800) - 250), top: Math.max(4, Math.min(menu.y, (box.current?.clientHeight ?? 800) - 290)) }} onMouseDown={(e) => e.stopPropagation()}>
          {menu.alertId && <>
            <button onClick={() => { setAlertsOpen(true); closeMenu(); }}>Sửa cảnh báo…</button>
            <button onClick={() => { al.remove(menu.alertId!); closeMenu(); }}>Xóa cảnh báo</button>
            <hr />
          </>}
          {menu.price !== null && !menu.alertId && <>
            <button onClick={() => { addAlert(menu.price!); closeMenu(); }}>🔔 Đặt cảnh báo tại {menu.price.toFixed(decimals)} <kbd>Alt A</kbd></button>
            <button onClick={() => { const id = uid(); setDrawings((d) => [...d, { id, kind: "hline", price: menu.price!, color: PALETTE[0] }]); setSelected(id); closeMenu(); }}>
              Đường ngang tại {menu.price.toFixed(decimals)} <kbd>Alt H</kbd>
            </button>
          </>}
          {menu.hit && <>
            <hr />
            <button onClick={() => { setDrawings((d) => d.filter((x) => x.id !== menu.hit!.id)); setSelected(null); closeMenu(); }}>Xóa hình vẽ <kbd>Del</kbd></button>
          </>}
          <hr />
          <button disabled={!hist.current.undo.length} onClick={() => { undo(); closeMenu(); }}>Hoàn tác <kbd>⌘Z</kbd></button>
          <button onClick={() => { setOptOn(!optOn); closeMenu(); }}>{optOn ? "Ẩn" : "Hiện"} options <kbd>Alt O</kbd></button>
          <button onClick={() => { setDrawings([]); setSelected(null); closeMenu(); }}>Xóa tất cả hình vẽ</button>
          <button onClick={() => { resetView(); closeMenu(); }}>Reset view</button>
        </div>
      )}

      {optOn && !isOption && <OptionsPanel o={opt} price={lastPx} onPickContract={onSymbol} onClose={() => setOptOn(false)} />}
      {alertsOpen && <AlertsPanel s={al} symbol={symbol} decimals={decimals} onSymbol={onSymbol} onClose={() => setAlertsOpen(false)} />}
      <Toasts s={al} onSymbol={onSymbol} />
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
