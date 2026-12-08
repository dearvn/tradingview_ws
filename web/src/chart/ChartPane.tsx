import { forwardRef, useCallback, useEffect, useImperativeHandle, useMemo, useRef, useState } from "react";
import {
  ColorType, CrosshairMode, HistogramSeries, LineSeries, LineStyle, createChart,
  type IChartApi, type IPriceLine, type ISeriesApi, type LogicalRange, type SeriesType, type UTCTimestamp,
} from "lightweight-charts";
import { api, barsKey, quoteKey, stream, studyKey, type Bar, type EM, type Quote, type SignalItem, type StreamState, type StudyGraphics, type StudyRef, type StudySpec, type StudyTable } from "../api";
import { tradeMarks } from "./trades";
import { StudyTables } from "./StudyTables";
import { RepaintDialog, StudyAlertDialog } from "../StudyTools";
import { BacktestDialog } from "../Backtest";
import { StudyLayer, unsupportedKinds } from "./studies";
import { bollinger, ema, rsi, vwap, type Point } from "../indicators";
import { Coords, hitTest, uid, type Drawing, type Hit, type Pt, type Tool } from "../drawings";
import type { OptionsState } from "../options";
import type { AlertsState } from "../alerts";
import { addMainSeries, applyTimezone, heikinAshi, mainData, resolveTz } from "../chartkit";
import { load } from "../storage";
import { renderOverlay } from "./overlay";
import { Legend } from "./Legend";
import { SelectionBar } from "./SelectionBar";
import { ContextMenu, type MenuState } from "./ContextMenu";
import { ALERT_COLOR, IND_COLORS, PALETTE, type PaneConfig } from "./types";
import type { CrosshairBus } from "./crosshair";
import { t } from "../i18n";
import { dragPosition, loadAccount, loadContract, newPosition, saveAccount, saveContract, sizingFor, type Account, type PositionDrawing } from "./position";

/** Stop / target of a position drawing as distances from the entry, for a price alert's signal (server risk). */
const positionRisk = (d: PositionDrawing, decimals: number) => ({
  sl_mode: "points" as const, sl: Number(Math.abs(d.a.price - d.sl).toFixed(decimals)),
  tp_mode: "points" as const, tp: Number(Math.abs(d.tp - d.a.price).toFixed(decimals)),
});

type TA = Record<string, { All: number | null; MA: number | null; Other: number | null }>;
type Drag =
  | { kind: "drawing"; hit: Hit; start: Pt; orig: Drawing }
  | { kind: "alert"; id: string; start: number; orig: number };

export type PaneHandle = {
  undo(): void; redo(): void; canUndo(): boolean; canRedo(): boolean;
  clearDrawings(): void; resetView(): void; addAlertAtCursor(): void;
};
export type PaneOptions = { opt: OptionsState; strikes: boolean; em: boolean; moves: EM[]; anchor: number | null } | null;

const tvTime = (t: number) => t as UTCTimestamp;
const toLine = (p: Point[]) => p.map((x) => ({ time: tvTime(x.time), value: x.value }));
const volColor = (b: Bar) => (b.close >= b.open ? "rgba(8,153,129,0.45)" : "rgba(242,54,69,0.45)");
const isTyping = (t: EventTarget | null) => {
  const el = t as HTMLElement | null;
  return !!el && (el.tagName === "INPUT" || el.tagName === "SELECT" || el.tagName === "TEXTAREA" || el.isContentEditable);
};

type Props = {
  config: PaneConfig; active: boolean; onActivate: () => void;
  tool: Tool; setTool: (t: Tool) => void; tz: string; tzSel: string;
  options: PaneOptions; alerts: AlertsState; bus: CrosshairBus;
  onOpenSearch: (initial: string) => void; onOpenAlerts: () => void; onPrice: (paneId: string, price: number | undefined) => void;
  onBack: (() => void) | null; onHistoryChange: () => void; showSymbolInLegend: boolean;
  onStudies: (studies: StudyRef[]) => void;
};
type StudyInfo = { state: "loading" | "ok" | "error"; error?: string; title?: string; unsupported?: string[]; spec?: StudySpec };
type StudyPatch = Partial<StudyInfo>;

export const ChartPane = forwardRef<PaneHandle, Props>(function ChartPane(props, ref) {
  const { config, active, tool, setTool, alerts: al, bus } = props;
  const { symbol, interval, chartType, ind } = config;
  const box = useRef<HTMLDivElement>(null);
  const svg = useRef<SVGSVGElement>(null);
  const legendRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const mainRef = useRef<ISeriesApi<SeriesType> | null>(null);
  const volRef = useRef<ISeriesApi<"Histogram"> | null>(null);
  const indRef = useRef<Record<string, ISeriesApi<"Line">>>({});
  const bars = useRef<Bar[]>([]);
  const more = useRef({ loading: false, exhausted: false });
  const clientId = useRef(uid());

  const [quote, setQuote] = useState<Quote>({});
  const [hover, setHover] = useState<Bar | null>(null);
  const [last, setLast] = useState<Bar | null>(null);
  const [seriesVer, setSeriesVer] = useState(0);
  const [drawings, setDrawingsRaw] = useState<Drawing[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [menu, setMenu] = useState<MenuState>(null);
  const [alertDrag, setAlertDrag] = useState<{ id: string; price: number } | null>(null);
  const [ta, setTa] = useState<TA | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [streamState, setStreamState] = useState<{ state: StreamState; detail: string } | null>(null);
  const [studyInfo, setStudyInfo] = useState<Record<string, StudyInfo>>({});
  const layers = useRef<Record<string, StudyLayer>>({});
  const graphics = useRef<Record<string, StudyGraphics>>({}); // read by the overlay render loop
  const [tables, setTables] = useState<Record<string, StudyTable[]>>({});
  const [studyTool, setStudyTool] = useState<{ kind: "alert" | "repaint" | "backtest"; uid: string } | null>(null);

  const [account, setAccountRaw] = useState<Account>(loadAccount);
  const [contract, setContractRaw] = useState<number | null>(() => loadContract(symbol));
  useEffect(() => setContractRaw(loadContract(symbol)), [symbol]);
  const setAccount = useCallback((a: Account) => { setAccountRaw(a); saveAccount(a); }, []);
  const setContract = useCallback((v: number | null) => { setContractRaw(v); saveContract(symbol, v); }, [symbol]);
  const sizing = useMemo(() => (quote.type ? sizingFor(symbol, quote, account, contract) : null),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [symbol, quote.type, quote.pointvalue, quote.currency_code, account, contract]);
  // signals of this symbol + what MT5 did with them (fills, exits), drawn on the chart
  const [sigItems, setSigItems] = useState<SignalItem[]>([]);
  const [showTrades, setShowTradesRaw] = useState(() => localStorage.getItem("chart:mt5trades") !== "0");
  const setShowTrades = (v: boolean) => { setShowTradesRaw(v); localStorage.setItem("chart:mt5trades", v ? "1" : "0"); };
  useEffect(() => {
    let alive = true;
    setSigItems([]);
    api.signals(300, symbol).then((x) => alive && setSigItems(x)).catch(() => {});
    const off = stream.onEvent((e) => {
      if (e.type === "signal" && e.item.signal.symbol === symbol)
        setSigItems((all) => [e.item, ...all.filter((x) => x.signal.id !== e.item.signal.id)]);
    });
    return () => { alive = false; off(); };
  }, [symbol]);
  const allMarks = useMemo(() => tradeMarks(sigItems), [sigItems]);
  const marks = showTrades ? allMarks : [];
  const symAlerts = useMemo(() => al.alerts.filter((a) => a.symbol === symbol && a.active), [al.alerts, symbol]);
  const priceAlerts = useMemo(() => symAlerts.filter((a) => a.kind === "price"), [symAlerts]);
  const decimals = quote.pricescale ? Math.max(0, Math.round(Math.log10(quote.pricescale))) : 2;
  const lastPx = last?.close ?? quote.lp ?? undefined;
  const isOption = quote.type === "option";

  // ------------------------------------------------------------ drawings: undo/redo + server sync
  const hist = useRef<{ undo: Drawing[][]; redo: Drawing[][] }>({ undo: [], redo: [] });
  const drawingsRef = useRef(drawings);
  drawingsRef.current = drawings;
  const saveTimer = useRef<number | undefined>(undefined);
  const dirty = useRef(false);
  const persist = useCallback((value: Drawing[]) => {
    dirty.current = true;
    window.clearTimeout(saveTimer.current);
    saveTimer.current = window.setTimeout(() => {
      dirty.current = false;
      api.saveDrawings(symbol, value, clientId.current).catch((e) => al.toast({ text: t("Could not save drawings: {e}", { e: String(e.message ?? e) }), kind: "error" }));
    }, 400);
  }, [symbol, al]);
  const setDrawings = useCallback((next: Drawing[] | ((d: Drawing[]) => Drawing[]), record = true) => {
    const prev = drawingsRef.current;
    const value = typeof next === "function" ? next(prev) : next;
    if (record) { hist.current.undo.push(prev); hist.current.redo = []; if (hist.current.undo.length > 100) hist.current.undo.shift(); }
    drawingsRef.current = value;
    setDrawingsRaw(value);
    persist(value);
    props.onHistoryChange();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [persist]);
  const undo = useCallback(() => {
    const h = hist.current, prev = h.undo.pop();
    if (!prev) return;
    h.redo.push(drawingsRef.current); drawingsRef.current = prev; setDrawingsRaw(prev); persist(prev); setSelected(null);
    props.onHistoryChange();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [persist]);
  const redo = useCallback(() => {
    const h = hist.current, next = h.redo.pop();
    if (!next) return;
    h.undo.push(drawingsRef.current); drawingsRef.current = next; setDrawingsRaw(next); persist(next); setSelected(null);
    props.onHistoryChange();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [persist]);

  useEffect(() => {
    let alive = true;
    setDrawingsRaw([]); drawingsRef.current = [];
    hist.current = { undo: [], redo: [] };
    setSelected(null); ix.current.measure = null; ix.current.pending = null;
    api.drawings(symbol).then((r) => {
      if (!alive) return;
      let d = r.drawings as Drawing[];
      const local = load<Drawing[]>(`draw:${symbol}`, []);
      if (!d.length && local.length) { d = local; api.saveDrawings(symbol, d, clientId.current).catch(() => {}); } // migrate v1 localStorage
      drawingsRef.current = d; setDrawingsRaw(d);
    }).catch(() => {});
    const off = stream.onEvent((e) => {
      if (e.type !== "drawings" || e.symbol !== symbol || e.client === clientId.current) return;
      if (ix.current.drag || dirty.current) return; // local edit in progress wins
      drawingsRef.current = e.drawings as Drawing[]; setDrawingsRaw(e.drawings as Drawing[]);
    });
    return () => { alive = false; off(); };
  }, [symbol]);

  // mutable interaction state read by the render loop / pointer handlers
  const ix = useRef<{ pending: Pt | null; mouse: { x: number; y: number } | null; measure: [Pt, Pt] | null; drag: Drag | null }>({
    pending: null, mouse: null, measure: null, drag: null,
  });
  const tick = quote.pricescale ? (quote.minmov || 1) / quote.pricescale : 0;
  const live = useRef({ tool, drawings, selected, interval, decimals, priceAlerts, symAlerts, chartType, options: props.options, active, sizing, tick, marks });
  live.current = { tool, drawings, selected, interval, decimals, priceAlerts, symAlerts, chartType, options: props.options, active, sizing, tick, marks };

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
      if (p.sourceEvent) bus.publish(config.id, p.time ? (p.time as number) : null); // only user moves
      if (!p.time || !main || !p.seriesData.get(main)) { setHover(null); return; }
      const t = p.time as number, b = bars.current;
      let lo = 0, hi = b.length - 1;
      while (lo < hi) { const m = (lo + hi) >> 1; if (b[m].time < t) lo = m + 1; else hi = m; }
      setHover(b[lo]?.time === t ? b[lo] : null);
    });
    const offBus = bus.subscribe(config.id, (time) => {
      const main = mainRef.current, b = bars.current;
      if (!main || !b.length) return;
      if (time === null) { chart.clearCrosshairPosition(); return; }
      let lo = 0, hi = b.length - 1; // last bar with time <= t
      while (lo < hi) { const m = (lo + hi + 1) >> 1; if (b[m].time <= time) lo = m; else hi = m - 1; }
      if (b[lo].time > time) return;
      chart.setCrosshairPosition(b[lo].close, tvTime(b[lo].time), main);
    });
    return () => {
      offBus();
      chart.remove();
      chartRef.current = null; mainRef.current = null; volRef.current = null; indRef.current = {};
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    const chart = chartRef.current!;
    if (mainRef.current) chart.removeSeries(mainRef.current);
    mainRef.current = addMainSeries(chart, chartType);
    mainRef.current.setData(mainData(bars.current, chartType));
    setSeriesVer((v) => v + 1);
  }, [chartType]);

  useEffect(() => {
    if (!quote.pricescale || !mainRef.current) return;
    const precision = Math.max(0, Math.round(Math.log10(quote.pricescale)));
    mainRef.current.applyOptions({ priceFormat: { type: "price", precision, minMove: (quote.minmov || 1) / quote.pricescale } });
  }, [quote.pricescale, quote.minmov, seriesVer]);

  const paneTz = resolveTz(props.tzSel, quote.timezone);
  useEffect(() => {
    if (chartRef.current) applyTimezone(chartRef.current, paneTz, /^\d+$/.test(interval));
  }, [paneTz, interval]);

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
    for (const s of Object.values(indRef.current)) chart.removeSeries(s);
    indRef.current = {};
    if (volRef.current) { chart.removeSeries(volRef.current); volRef.current = null; }
    const add = (k: string, color: string, pane = 0, extra = {}) => {
      indRef.current[k] = chart.addSeries(LineSeries, { color, lineWidth: 1, priceLineVisible: false,
        lastValueVisible: pane > 0, crosshairMarkerVisible: false, ...extra }, pane);
    };
    if (ind.volume) {
      const v = chart.addSeries(HistogramSeries, { priceScaleId: "vol", priceFormat: { type: "volume" }, lastValueVisible: false, priceLineVisible: false });
      v.priceScale().applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });
      volRef.current = v;
    }
    if (ind.ema20) add("ema20", IND_COLORS.ema20);
    if (ind.ema50) add("ema50", IND_COLORS.ema50);
    if (ind.vwap) add("vwap", IND_COLORS.vwap, 0, { lineWidth: 2 });
    if (ind.bb) { add("bb_up", IND_COLORS.bb); add("bb_low", IND_COLORS.bb); add("bb_mid", IND_COLORS.bb, 0, { lineStyle: LineStyle.Dotted }); }
    if (ind.rsi) {
      add("rsi", IND_COLORS.rsi, 1, { lineWidth: 2 });
      const r = indRef.current.rsi;
      r.createPriceLine({ price: 70, color: "#787b86", lineStyle: LineStyle.Dashed, lineWidth: 1, axisLabelVisible: false, title: "" });
      r.createPriceLine({ price: 30, color: "#787b86", lineStyle: LineStyle.Dashed, lineWidth: 1, axisLabelVisible: false, title: "" });
      const panes = chart.panes();
      if (panes[1]) panes[1].setHeight(110);
    }
    refreshIndicators(true);
  }, [ind, refreshIndicators]);

  // Pine often places labels a few bars to the right of the last bar: leave room for them (TradingView does too)
  const fitFutureDrawings = useCallback(() => {
    const chart = chartRef.current, b = bars.current;
    if (!chart || b.length < 2) return;
    const last = b[b.length - 1].time, step = b[b.length - 1].time - b[b.length - 2].time || 60;
    let ahead = 0;
    for (const g of Object.values(graphics.current)) {
      for (const l of g.labels) ahead = Math.max(ahead, (l.t - last) / step);
      for (const x of [...g.lines, ...g.boxes]) ahead = Math.max(ahead, (Math.max(x.t1, x.t2) - last) / step);
    }
    const offset = Math.min(30, Math.max(8, Math.ceil(ahead) + 4)), ts = chart.timeScale();
    // applying rightOffset scrolls back to the last bar: only do it when it changes and the user
    // isn't looking at history (graphics updates arrive on every tick)
    if (offset === ts.options().rightOffset || ts.scrollPosition() < 0) return;
    ts.applyOptions({ rightOffset: offset });
  }, []);

  // ------------------------------------------------------------ the user's own Pine studies (computed by TradingView)
  const studies = useMemo(() => config.studies ?? [], [config.studies]);
  const studiesSig = JSON.stringify(studies.filter((s) => !s.hidden).map((s) => [s.uid, s.id, s.version, s.inputs]));
  useEffect(() => {
    const chart = chartRef.current;
    if (!chart) return;
    const shown = studies.filter((s) => !s.hidden);
    const patch = (uid: string, p: StudyPatch) => setStudyInfo((x) => ({ ...x, [uid]: { ...({ state: "loading" } as StudyInfo), ...x[uid], ...p } }));
    setStudyInfo(Object.fromEntries(shown.map((s) => [s.uid, { state: "loading" } as StudyInfo])));
    const offs = shown.map((s) => {
      const key = studyKey(symbol, interval, s);
      let layer: StudyLayer | null = null;
      let overlay = true;
      const drop = () => {
        layer?.destroy(); layer = null; delete layers.current[s.uid]; delete graphics.current[s.uid];
        setTables((x) => { if (!(s.uid in x)) return x; const n = { ...x }; delete n[s.uid]; return n; });
      };
      const unsub = stream.subscribe(key, { type: "study", key, symbol, interval, candles: 1000,
        study: { id: s.id, version: s.version, inputs: s.inputs } }, (m) => {
        if (m.type === "error") { drop(); patch(s.uid, { state: "error", error: m.message }); }
        else if (m.type === "study_meta") {
          drop();
          if (!mainRef.current) return;
          overlay = m.spec.overlay;
          layer = new StudyLayer(chart, mainRef.current, m.spec, chart.panes().length);
          layers.current[s.uid] = layer;
          patch(s.uid, { title: m.spec.title, unsupported: unsupportedKinds(m.spec), spec: m.spec });
        } else if (m.type === "study_history") {
          const first = bars.current[0]?.time; // keep the chart's time scale = the bars' (see hubs._on_study)
          layer?.setRows(first === undefined ? m.rows : m.rows.filter((r) => r[0]! >= first));
          patch(s.uid, { state: "ok", error: undefined });
        }
        else if (m.type === "study_update") layer?.update(m.rows);
        else if (m.type === "study_graphics") {
          if (overlay) graphics.current[s.uid] = m.graphics; // drawings of pane studies would need their own price scale
          fitFutureDrawings();
          setTables((x) => (!m.graphics.tables.length && !(s.uid in x) ? x : { ...x, [s.uid]: m.graphics.tables }));
        }
        else if (m.type === "status" && m.state === "auth_error") patch(s.uid, { state: "error", error: m.detail });
      });
      return () => { unsub(); drop(); };
    });
    return () => offs.forEach((off) => off());
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [symbol, interval, studiesSig]);
  useEffect(() => {
    if (mainRef.current) for (const l of Object.values(layers.current)) l.setMain(mainRef.current);
  }, [seriesVer]);

  // ------------------------------------------------------------ data streams
  useEffect(() => {
    const chart = chartRef.current!;
    bars.current = []; more.current = { loading: false, exhausted: false };
    mainRef.current?.setData([]); setLast(null); setError(""); setLoading(true); setStreamState(null);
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
      if (m.type === "error") { setError(m.message); setLoading(false); return; }
      if (m.type === "status") { setStreamState({ state: m.state, detail: m.detail }); return; }
      if (m.type === "history") {
        const old = bars.current, nb = m.bars;
        const range = chart.timeScale().getVisibleLogicalRange();
        const added = old.length && nb.length > old.length && nb[0].time < old[0].time ? nb.findIndex((b) => b.time === old[0].time) : -1;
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
          else { const i = b.findIndex((y) => y.time === x.time); if (i >= 0) { b[i] = x; updateMain(x, true); } }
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
    return stream.subscribe(quoteKey(symbol), { type: "quote", symbol }, (m) => { if (m.type === "quote") setQuote(m.quote); });
  }, [symbol]);

  useEffect(() => {
    let alive = true;
    setTa(null);
    const run = () => api.ta(symbol).then((r) => alive && setTa(r)).catch(() => alive && setTa(null));
    run();
    const t = setInterval(run, 60000);
    return () => { alive = false; clearInterval(t); };
  }, [symbol]);

  // report rounded price upward (options sidebar for the active pane)
  const roundedPx = lastPx ? Number(lastPx.toPrecision(5)) : undefined;
  useEffect(() => { props.onPrice(config.id, roundedPx); /* eslint-disable-next-line react-hooks/exhaustive-deps */ }, [roundedPx, config.id]);

  // ------------------------------------------------------------ native price lines: hlines + price alerts
  useEffect(() => {
    const main = mainRef.current;
    if (!main) return;
    const lines: IPriceLine[] = [];
    for (const d of drawings) {
      if (d.kind !== "hline") continue;
      lines.push(main.createPriceLine({ price: d.price, color: d.color, lineWidth: ((d.width ?? 1) + (d.id === selected ? 1 : 0)) as 1,
        lineStyle: d.dash ? LineStyle.Dashed : LineStyle.Solid, axisLabelVisible: true, title: "" }));
    }
    for (const a of priceAlerts) {
      const p = alertDrag?.id === a.id ? alertDrag.price : a.price;
      lines.push(main.createPriceLine({ price: p, color: ALERT_COLOR, lineWidth: 1, lineStyle: LineStyle.SparseDotted,
        axisLabelVisible: true, axisLabelColor: ALERT_COLOR, axisLabelTextColor: "#131722",
        title: `🔔 ${a.op === "cross" ? "" : a.op === "above" ? "≥" : "≤"}${a.note ? " " + a.note.slice(0, 18) : ""}` }));
    }
    return () => { lines.forEach((l) => main.removePriceLine(l)); };
  }, [drawings, selected, priceAlerts, alertDrag, seriesVer]);

  // ------------------------------------------------------------ overlay render loop
  useEffect(() => {
    let raf = 0;
    const frame = () => {
      raf = requestAnimationFrame(frame);
      const chart = chartRef.current, main = mainRef.current, el = svg.current;
      if (!chart || !main || !el) return;
      const L = live.current, st = ix.current;
      const html = renderOverlay({
        c: new Coords(chart, main, bars.current), width: chart.timeScale().width(),
        top: (legendRef.current?.offsetHeight ?? 60) + 12, plotH: (box.current?.clientHeight ?? 600) - 30,
        bars: bars.current, drawings: L.drawings, selected: L.selected, tool: L.active ? L.tool : "cursor",
        decimals: L.decimals, interval: L.interval, pending: st.pending, mouse: st.mouse, measure: st.measure,
        options: L.options,
        alertedDrawings: new Set(L.symAlerts.map((a) => a.drawing_id).filter((x): x is string => !!x)),
        rangeAlerts: L.symAlerts.filter((a) => a.kind === "range").map((a) => ({ lo: Math.min(a.price, a.price2!), hi: Math.max(a.price, a.price2!), note: a.note })),
        studyGraphics: Object.values(graphics.current), sizing: L.sizing, trades: L.marks,
      });
      if (el.dataset.html !== html) { el.innerHTML = html; el.dataset.html = html; }
    };
    raf = requestAnimationFrame(frame);
    return () => cancelAnimationFrame(raf);
  }, []);

  // ------------------------------------------------------------ alert helpers
  const mousePrice = () => {
    const m = ix.current.mouse, main = mainRef.current;
    return (m && main ? main.coordinateToPrice(m.y) : null) ?? lastPx ?? null;
  };
  const addPriceAlert = useCallback(async (price: number) => {
    const a = await al.create({ symbol, kind: "price", price: Number(price.toFixed(decimals)), op: "cross" });
    if (a) al.toast({ text: t("🔔 Alert set: {sym} crosses {price}", { sym: symbol, price: a.price.toFixed(decimals) }), kind: "info", action: { label: t("Customize"), run: props.onOpenAlerts } });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [al, symbol, decimals]);
  const addDrawingAlert = useCallback(async (d: Drawing) => {
    if (d.kind === "hline") return addPriceAlert(d.price);
    if (d.kind === "position") {
      // price alert at the entry that sends a buy / sell signal with this stop and target (Signal out -> MT5)
      const a = await al.create({ symbol, kind: "price", drawing_id: d.id, price: Number(d.a.price.toFixed(decimals)), op: "cross",
        action: d.side === "long" ? "buy" : "sell", risk: positionRisk(d, decimals) });
      if (a) al.toast({ text: t("🔔 {side} signal when price reaches {p} (SL {sl} · TP {tp})", { side: d.side === "long" ? "Buy" : "Sell",
        p: d.a.price.toFixed(decimals), sl: d.sl.toFixed(decimals), tp: d.tp.toFixed(decimals) }), kind: "info", action: { label: t("Customize"), run: props.onOpenAlerts } });
      return;
    }
    if (d.kind === "trend") {
      const a = await al.create({ symbol, kind: "trend", drawing_id: d.id,
        line: { t1: d.a.time, p1: d.a.price, t2: d.b.time, p2: d.b.price, extend: !!d.extend } });
      if (a) al.toast({ text: t("🔔 Alert when price crosses the trend line{ray}", { ray: d.extend ? " (ray)" : "" }), kind: "info" });
    } else {
      const a = await al.create({ symbol, kind: "range", drawing_id: d.id, price: Math.max(d.a.price, d.b.price), price2: Math.min(d.a.price, d.b.price) });
      if (a) al.toast({ text: t("🔔 Alert when price leaves {lo} – {hi}", { lo: Math.min(d.a.price, d.b.price).toFixed(decimals), hi: Math.max(d.a.price, d.b.price).toFixed(decimals) }), kind: "info" });
    }
  }, [al, symbol, decimals, addPriceAlert]);
  // keep alerts attached to drawings in sync when the drawing moves
  const syncDrawingAlerts = useCallback((d: Drawing) => {
    for (const a of live.current.symAlerts) {
      if (a.drawing_id !== d.id) continue;
      if (a.kind === "trend" && d.kind === "trend") al.update(a.id, { line: { t1: d.a.time, p1: d.a.price, t2: d.b.time, p2: d.b.price, extend: !!d.extend } });
      if (a.kind === "range" && d.kind === "rect") al.update(a.id, { price: Math.max(d.a.price, d.b.price), price2: Math.min(d.a.price, d.b.price) });
      if (a.kind === "price" && d.kind === "hline") al.update(a.id, { price: d.price });
      if (a.kind === "price" && d.kind === "position")
        al.update(a.id, { price: Number(d.a.price.toFixed(live.current.decimals)), action: d.side === "long" ? "buy" : "sell", risk: positionRisk(d, live.current.decimals) });
    }
  }, [al]);

  // ------------------------------------------------------------ pointer + touch interaction
  const alUpdate = useRef(al.update);
  alUpdate.current = al.update;
  const syncRef = useRef(syncDrawingAlerts);
  syncRef.current = syncDrawingAlerts;
  useEffect(() => {
    const el = box.current!;
    const local = (e: { clientX: number; clientY: number }) => {
      const r = el.getBoundingClientRect();
      return { x: e.clientX - r.left, y: e.clientY - r.top };
    };
    const coords = () => new Coords(chartRef.current!, mainRef.current!, bars.current);
    const inPlot = (x: number) => x < chartRef.current!.timeScale().width();
    const alertAt = (y: number, tol: number) => {
      const main = mainRef.current!;
      return live.current.priceAlerts.find((a) => { const ay = main.priceToCoordinate(a.price); return ay !== null && Math.abs(ay - y) < 5 * tol; }) ?? null;
    };
    let swallow = false;
    let longPress: number | undefined;

    const openMenuAt = (x: number, y: number, tol: number) => {
      const c = coords();
      const plot = inPlot(x);
      const pt = plot ? c.pt(x, y) : null;
      const alert = plot ? alertAt(y, tol) : null;
      const hit = plot && !alert ? hitTest(live.current.drawings, c, x, y, chartRef.current!.timeScale().width(), tol) : null;
      if (hit) setSelected(hit.id);
      setMenu({ x, y, price: pt?.price ?? null, hit, alertId: alert?.id ?? null });
    };

    const onDown = (e: PointerEvent) => {
      props.onActivate();
      if (e.button !== 0 || !mainRef.current) return;
      const { x, y } = local(e);
      if (!inPlot(x)) return;
      const tol = e.pointerType === "touch" ? 2.2 : 1;
      const c = coords(), pt = c.pt(x, y);
      if (!pt) return;
      const L = live.current, st = ix.current;
      setMenu(null);
      const stop = () => { e.stopPropagation(); swallow = true; };
      if (e.pointerType === "touch") {
        window.clearTimeout(longPress);
        longPress = window.setTimeout(() => { if (!ix.current.drag) openMenuAt(x, y, tol); }, 550);
      }
      if (L.tool === "cursor" && e.shiftKey) { setTool("measure"); st.pending = pt; st.measure = null; stop(); return; }
      if (L.tool === "long" || L.tool === "short") {
        const id = uid();
        setDrawings((d) => [...d, newPosition(id, L.tool as "long" | "short", pt, bars.current, c.logicalToTime(c.timeToLogical(pt.time) + 20), PALETTE[0], L.tick)]);
        setSelected(id); setTool("cursor"); stop(); return;
      }
      if (L.tool === "hline") {
        const id = uid();
        setDrawings((d) => [...d, { id, kind: "hline", price: pt.price, color: PALETTE[0] }]);
        setSelected(id); setTool("cursor"); stop(); return;
      }
      if (L.tool === "trend" || L.tool === "ray" || L.tool === "rect" || L.tool === "measure") {
        if (!st.pending) { st.pending = pt; st.measure = null; st.mouse = { x, y }; }
        else {
          const a = st.pending;
          st.pending = null;
          if (L.tool === "measure") st.measure = [a, pt];
          else {
            const id = uid();
            setDrawings((d) => [...d, L.tool === "rect" ? { id, kind: "rect", a, b: pt, color: PALETTE[0] }
              : { id, kind: "trend", a, b: pt, color: PALETTE[0], extend: L.tool === "ray" }]);
            setSelected(id);
          }
          setTool("cursor");
        }
        stop(); return;
      }
      st.measure = null;
      const alert = alertAt(y, tol);
      if (alert) { st.drag = { kind: "alert", id: alert.id, start: pt.price, orig: alert.price }; el.setPointerCapture(e.pointerId); stop(); return; }
      const hit = hitTest(L.drawings, c, x, y, chartRef.current!.timeScale().width(), tol);
      if (hit) {
        setSelected(hit.id);
        const orig = L.drawings.find((d) => d.id === hit.id)!;
        setDrawings((d) => d); // undo snapshot before dragging
        st.drag = { kind: "drawing", hit, start: pt, orig: JSON.parse(JSON.stringify(orig)) };
        el.setPointerCapture(e.pointerId);
        stop();
      } else setSelected(null);
    };

    const onMove = (e: PointerEvent) => {
      const p = local(e);
      ix.current.mouse = p;
      const st = ix.current;
      if (e.pointerType === "touch" && Math.abs(e.movementX) + Math.abs(e.movementY) > 3) window.clearTimeout(longPress);
      if (!st.drag) {
        if (!mainRef.current || e.pointerType === "touch") return;
        const L = live.current;
        let cur = "";
        if (L.active && L.tool !== "cursor") cur = "crosshair";
        else if (inPlot(p.x)) {
          if (alertAt(p.y, 1)) cur = "ns-resize";
          else {
            const h = hitTest(L.drawings, coords(), p.x, p.y, chartRef.current!.timeScale().width());
            if (h) cur = h.handle === "body" ? "move" : h.handle === "tp" || h.handle === "sl" ? "ns-resize" : h.handle === "t2" ? "ew-resize" : "pointer";
          }
        }
        el.style.cursor = cur;
        return;
      }
      e.stopPropagation();
      const pt = coords().pt(p.x, p.y);
      if (!pt) return;
      if (st.drag.kind === "alert") { setAlertDrag({ id: st.drag.id, price: st.drag.orig + (pt.price - st.drag.start) }); return; }
      const { hit, start, orig } = st.drag;
      const dt = pt.time - start.time, dp = pt.price - start.price;
      const moved: Drawing = orig.kind === "position" ? dragPosition(orig, hit.handle as "tp" | "sl" | "t2" | "body", start, pt, live.current.tick)
        : orig.kind === "hline" ? { ...orig, price: orig.price + dp }
        : hit.handle === "a" ? { ...orig, a: pt } : hit.handle === "b" ? { ...orig, b: pt }
        : { ...orig, a: { time: orig.a.time + dt, price: orig.a.price + dp }, b: { time: orig.b.time + dt, price: orig.b.price + dp } };
      setDrawings((ds) => ds.map((d) => (d.id === moved.id ? moved : d)), false);
    };

    const onUp = (e: PointerEvent) => {
      window.clearTimeout(longPress);
      const d = ix.current.drag;
      if (!d) return;
      ix.current.drag = null;
      el.releasePointerCapture(e.pointerId);
      e.stopPropagation();
      if (d.kind === "alert") {
        setAlertDrag((cur) => {
          if (cur && Math.abs(cur.price - d.orig) > 1e-9) alUpdate.current(d.id, { price: Number(cur.price.toFixed(live.current.decimals)) });
          return null;
        });
      } else {
        const moved = drawingsRef.current.find((x) => x.id === d.orig.id);
        if (moved) syncRef.current(moved);
      }
    };
    const swallowEv = (e: Event) => { if (swallow) { e.stopPropagation(); if (e.type === "mouseup" || e.type === "touchend") swallow = false; } };
    const onLeave = () => { ix.current.mouse = null; bus.publish(config.id, null); };
    const onContext = (e: MouseEvent) => { e.preventDefault(); if (mainRef.current) { const p = local(e); openMenuAt(p.x, p.y, 1); } };

    const evs: [string, EventListener, boolean][] = [
      ["pointerdown", onDown as EventListener, true], ["pointermove", onMove as EventListener, true],
      ["pointerup", onUp as EventListener, true], ["pointercancel", onUp as EventListener, true],
      ["pointerleave", onLeave, false], ["contextmenu", onContext as EventListener, false],
      ["mousedown", swallowEv, true], ["mousemove", swallowEv, true], ["mouseup", swallowEv, true],
      ["touchstart", swallowEv, true], ["touchmove", swallowEv, true], ["touchend", swallowEv, true],
    ];
    evs.forEach(([n, f, cap]) => el.addEventListener(n, f, cap));
    return () => evs.forEach(([n, f, cap]) => el.removeEventListener(n, f, cap));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [setDrawings]);

  // ------------------------------------------------------------ keyboard (active pane only)
  useEffect(() => {
    if (!active) return;
    const onKey = (e: KeyboardEvent) => {
      if (isTyping(e.target) || document.querySelector(".modal-backdrop")) return;
      const mod = e.metaKey || e.ctrlKey, k = e.key.toLowerCase();
      if (mod && k === "z") { e.preventDefault(); if (e.shiftKey) redo(); else undo(); return; }
      if (mod && k === "y") { e.preventDefault(); redo(); return; }
      if (mod) return;
      if (e.key === "Escape") {
        ix.current.pending = null; ix.current.measure = null; setTool("cursor"); setMenu(null); setSelected(null);
      } else if ((e.key === "Delete" || e.key === "Backspace") && live.current.selected) {
        const id = live.current.selected;
        setDrawings((d) => d.filter((x) => x.id !== id)); setSelected(null);
      } else if (e.altKey && e.code === "KeyA") {
        e.preventDefault(); const p = mousePrice(); if (p) addPriceAlert(p);
      } else if (e.altKey && ["KeyH", "KeyT", "KeyR", "KeyB", "KeyM", "KeyL", "KeyS"].includes(e.code)) {
        e.preventDefault();
        setTool(({ KeyH: "hline", KeyT: "trend", KeyR: "ray", KeyB: "rect", KeyM: "measure", KeyL: "long", KeyS: "short" } as const)[e.code as "KeyH"]);
        ix.current.pending = null;
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [active, undo, redo, addPriceAlert, setDrawings]);

  useEffect(() => { if (!active) { ix.current.pending = null; setMenu(null); } }, [active]);

  const resetView = useCallback(() => {
    const chart = chartRef.current!;
    chart.priceScale("right").applyOptions({ autoScale: true });
    const n = bars.current.length;
    chart.timeScale().setVisibleLogicalRange({ from: n - 150, to: n + 8 });
  }, []);

  useImperativeHandle(ref, () => ({
    undo, redo,
    canUndo: () => hist.current.undo.length > 0, canRedo: () => hist.current.redo.length > 0,
    clearDrawings: () => { setDrawings([]); setSelected(null); ix.current.measure = null; },
    resetView,
    addAlertAtCursor: () => { const p = mousePrice(); if (p) addPriceAlert(p); },
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }), [undo, redo, resetView, setDrawings, addPriceAlert]);

  const sel = drawings.find((d) => d.id === selected) ?? null;
  const banner = streamState && streamState.state !== "connected" && streamState.state !== "stopped" && !(streamState.state === "connecting" && loading)
    ? streamState : null;

  return (
    <div className={`pane${active ? " active" : ""}`} onMouseDown={props.onActivate}>
      <div ref={box} className="chart" />
      <svg ref={svg} className="overlay" />
      <StudyTables tables={Object.values(tables).flat()} top={(legendRef.current?.offsetHeight ?? 60) + 10} />
      <Legend ref={legendRef} symbol={symbol} interval={interval} quote={quote} bar={hover ?? last} bars={bars.current}
        lastPx={lastPx} decimals={decimals} ind={ind} ta={ta} onBack={props.onBack} showSymbol={props.showSymbolInLegend}
        onSymbolClick={() => props.onOpenSearch("")}
        extra={(studies.length > 0 || allMarks.length > 0) && (
          <div className="row studies">
            {allMarks.length > 0 && (
              <span className={`study-chip${showTrades ? "" : " off"}`}
                title={t("Signals on this symbol and what MT5 did with them: ▲▼ signal, ○ fill, ■ exit (broker prices moved by the basis)")}>
                <span className="name">{t("Signals & MT5 ({n})", { n: allMarks.length })}</span>
                <button aria-label={showTrades ? t("Hide") : t("Show")} title={showTrades ? t("Hide") : t("Show")}
                  onClick={() => setShowTrades(!showTrades)}>{showTrades ? "◉" : "◌"}</button>
              </span>
            )}
            {studies.map((s) => {
              const info = studyInfo[s.uid];
              const name = info?.title || s.name;
              return (
                <span key={s.uid} className={`study-chip${s.hidden ? " off" : ""}`}
                  title={info?.error ?? (info?.unsupported?.length ? t("Not drawn yet: {x}", { x: info.unsupported.join(", ") }) : name)}>
                  {!s.hidden && info?.state === "loading" && <span className="spinner" />}
                  {!s.hidden && info?.state === "error" && <span className="dn">⚠</span>}
                  <span className="name">{name}</span>
                  {!s.hidden && info?.unsupported && info.unsupported.length > 0 && <span className="muted">*</span>}
                  {info?.spec && <>
                    <button aria-label={t("Alert on this indicator")} title={t("Alert on this indicator")}
                      onClick={() => setStudyTool({ kind: "alert", uid: s.uid })}>🔔</button>
                    <button aria-label={t("Repaint check")} title={t("Repaint check")}
                      onClick={() => setStudyTool({ kind: "repaint", uid: s.uid })}>⟲</button>
                    <button aria-label={t("Backtest")} title={t("Backtest (verified at the bar close)")}
                      onClick={() => setStudyTool({ kind: "backtest", uid: s.uid })}>📊</button>
                  </>}
                  <button aria-label={s.hidden ? t("Show") : t("Hide")} title={s.hidden ? t("Show") : t("Hide")}
                    onClick={() => props.onStudies(studies.map((x) => (x.uid === s.uid ? { ...x, hidden: !x.hidden } : x)))}>{s.hidden ? "◌" : "◉"}</button>
                  <button aria-label={t("Remove")} title={t("Remove")}
                    onClick={() => props.onStudies(studies.filter((x) => x.uid !== s.uid))}>✕</button>
                </span>
              );
            })}
          </div>
        )} />
      {studyTool && (() => {
        const s = studies.find((x) => x.uid === studyTool.uid), spec = studyInfo[studyTool.uid]?.spec;
        if (!s || !spec) return null;
        const close = () => setStudyTool(null);
        return studyTool.kind === "alert"
          ? <StudyAlertDialog symbol={symbol} interval={interval} study={s} spec={spec} onCreate={al.create} onClose={close} />
          : studyTool.kind === "backtest"
            ? <BacktestDialog symbol={symbol} interval={interval} study={s} spec={spec} onClose={close} />
            : <RepaintDialog symbol={symbol} interval={interval} study={s} name={spec.title || s.name} onClose={close} />;
      })()}
      {loading && !error && <div className="loading"><span className="spinner" />{t("Loading {sym}…", { sym: symbol })}</div>}
      {error && <div className="pane-banner bad">⚠ {error}</div>}
      {banner && (
        <div className={`pane-banner ${banner.state === "auth_error" ? "bad" : "warn"}`}>
          {banner.state === "auth_error"
            ? <>{t("TradingView session error — update TV_SESSIONID in .env")} <button className="chip" onClick={() => api.refreshSession().then(() => al.toast({ text: t("Logged in to TradingView again"), kind: "info" })).catch((e) => al.toast({ text: String(e.message ?? e), kind: "error" }))}>{t("Retry")}</button></>
            : <><span className="spinner" /> {t("TradingView connection lost, reconnecting…")} <span className="muted small">{banner.detail}</span></>}
        </div>
      )}
      {sel && active && (
        <SelectionBar sel={sel} hasAlert={symAlerts.some((a) => a.drawing_id === sel.id)}
          sizing={sizing} account={account} onAccount={setAccount} onContract={setContract}
          onPatch={(p) => { setDrawings((ds) => ds.map((d) => (d.id === sel.id ? ({ ...d, ...p } as Drawing) : d))); }}
          onAlert={() => addDrawingAlert(sel)}
          onClone={() => {
            const id = uid(), shift = (x: Pt): Pt => ({ time: x.time, price: x.price * 1.002 });
            const copy: Drawing = sel.kind === "hline" ? { ...sel, id, price: sel.price * 1.002 }
              : sel.kind === "position" ? { ...sel, id, a: { ...sel.a, time: sel.t2 }, t2: sel.t2 + (sel.t2 - sel.a.time) }
              : { ...sel, id, a: shift(sel.a), b: shift(sel.b) };
            setDrawings((d) => [...d, copy]); setSelected(id);
          }}
          onDelete={() => { setDrawings((d) => d.filter((x) => x.id !== sel.id)); setSelected(null); }} />
      )}
      {menu && (
        <ContextMenu menu={menu} decimals={decimals} width={box.current?.clientWidth ?? 800} height={box.current?.clientHeight ?? 600}
          drawing={menu.hit ? drawings.find((d) => d.id === menu.hit!.id) ?? null : null}
          canUndo={hist.current.undo.length > 0} isOption={isOption}
          onClose={() => setMenu(null)}
          onPriceAlert={(p) => addPriceAlert(p)}
          onHline={(p) => { const id = uid(); setDrawings((d) => [...d, { id, kind: "hline", price: p, color: PALETTE[0] }]); setSelected(id); }}
          onDrawingAlert={(d) => addDrawingAlert(d)}
          onDeleteDrawing={(id) => { setDrawings((d) => d.filter((x) => x.id !== id)); setSelected(null); }}
          onEditAlert={props.onOpenAlerts} onDeleteAlert={(id) => al.remove(id)}
          onUndo={undo} onClearAll={() => { setDrawings([]); setSelected(null); }} onReset={resetView} />
      )}
    </div>
  );
});
