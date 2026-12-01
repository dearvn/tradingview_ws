/** Draws a TradingView Pine study (spec + rows from the server) with lightweight-charts. */
import {
  AreaSeries, HistogramSeries, LineSeries, LineStyle, LineType, createSeriesMarkers,
  type IChartApi, type ISeriesApi, type ISeriesMarkersPluginApi, type SeriesMarker, type SeriesType, type Time, type UTCTimestamp,
} from "lightweight-charts";
import type { StudyPlot, StudyRow, StudySpec } from "../api";

const tvTime = (t: number) => t as UTCTimestamp;
/** Plot kinds drawn as their own series / as markers on the main series; the rest are not drawn yet. */
const SERIES_KINDS = new Set(["line", "step", "circles", "cross", "histogram", "columns", "area"]);
const MARKER_KINDS = new Set(["shape", "char", "arrow"]);

export function unsupportedKinds(spec: StudySpec): string[] {
  const out = new Set(spec.unsupported);
  for (const p of spec.plots) if (p.kind === "bar_colorer" || p.kind === "bg_colorer") out.add(p.kind.replace("_colorer", "color"));
  return [...out];
}

function markerShape(p: StudyPlot, v: number): SeriesMarker<Time>["shape"] {
  if (p.kind === "arrow") return v > 0 ? "arrowUp" : "arrowDown";
  const s = p.shape ?? "";
  if (/(up)$/.test(s) || s.includes("arrowup")) return "arrowUp";
  if (/(down)$/.test(s) || s.includes("arrowdown")) return "arrowDown";
  if (s.includes("circle")) return "circle";
  return "square";
}

function markerPosition(p: StudyPlot, v: number): { position: SeriesMarker<Time>["position"]; price?: number } {
  if (p.kind === "arrow") return { position: v > 0 ? "belowBar" : "aboveBar" };
  switch (p.location) {
    case "BelowBar": case "Bottom": return { position: "belowBar" };
    case "Absolute": return { position: "atPriceMiddle", price: v };
    default: return { position: "aboveBar" };
  }
}

export class StudyLayer {
  private series: { plot: StudyPlot; s: ISeriesApi<SeriesType> }[] = [];
  private markers: ISeriesMarkersPluginApi<Time> | null = null;
  private colorOf = new Map<string, (r: StudyRow) => string | undefined>();
  private rows: StudyRow[] = [];

  constructor(private chart: IChartApi, private main: ISeriesApi<SeriesType>, readonly spec: StudySpec, paneIndex: number) {
    for (const c of spec.plots) {
      if (c.kind !== "colorer" || !c.target || !c.colors) continue;
      const colors = c.colors, col = c.col;
      this.colorOf.set(c.target, spec.rgb
        ? (r) => (r[col] == null ? undefined : rgbaFromInt(r[col]!)) // isRGB scripts send packed colors, not palette indexes
        : (r) => (r[col] == null ? undefined : colors[String(r[col])]));
    }
    const pane = spec.overlay ? 0 : paneIndex;
    for (const p of spec.plots) {
      if (p.hidden || !SERIES_KINDS.has(p.kind)) continue;
      // Overlay scripts often also plot non-price values (RSI, ratios) on the price scale; letting those
      // autoscale squashes the candles into a flat line, so on the main pane only the candles set the range.
      const common = { priceLineVisible: false, lastValueVisible: !spec.overlay, crosshairMarkerVisible: false, title: "",
        ...(spec.overlay ? { autoscaleInfoProvider: () => null } : {}) };
      let s: ISeriesApi<SeriesType>;
      if (p.kind === "histogram" || p.kind === "columns") {
        s = chart.addSeries(HistogramSeries, { ...common, color: p.color, base: p.base ?? 0 }, pane);
      } else if (p.kind === "area") {
        s = chart.addSeries(AreaSeries, { ...common, lineColor: p.color, topColor: withAlpha(p.color, 0.35), bottomColor: withAlpha(p.color, 0), lineWidth: lw(p.width) }, pane);
      } else {
        const dots = p.kind === "circles" || p.kind === "cross";
        s = chart.addSeries(LineSeries, {
          ...common, color: p.color, lineWidth: lw(p.width), lineStyle: p.dashed ? LineStyle.Dashed : LineStyle.Solid,
          lineType: p.kind === "step" ? LineType.WithSteps : LineType.Simple, lineVisible: !dots, pointMarkersVisible: dots,
        }, pane);
      }
      this.series.push({ plot: p, s });
    }
    if (!spec.overlay && this.series.length) {
      const panes = chart.panes();
      panes[panes.length - 1]?.setHeight(110);
    }
    this.attachMarkers();
  }

  /** The main series is recreated when the chart type changes; markers live on it. */
  setMain(main: ISeriesApi<SeriesType>) {
    if (main === this.main) return;
    this.markers?.detach();
    this.markers = null;
    this.main = main;
    this.attachMarkers();
    this.renderMarkers();
  }

  setRows(rows: StudyRow[]) {
    this.rows = rows;
    for (const { plot, s } of this.series) s.setData(rows.map((r) => this.point(plot, r)) as never);
    this.renderMarkers();
  }

  update(rows: StudyRow[]) {
    const all = this.rows;
    let markersDirty = false;
    for (const r of rows) {
      const last = all[all.length - 1];
      if (!last || r[0]! > last[0]!) all.push(r);
      else if (r[0] === last[0]) all[all.length - 1] = r;
      else continue; // older row: a full history follows when that matters
      for (const { plot, s } of this.series) s.update(this.point(plot, r) as never);
      markersDirty = true;
    }
    if (markersDirty) this.renderMarkers();
  }

  /** Values of every drawn plot at a time (for the legend / analysis). */
  valuesAt(time: number): { title: string; color?: string; value: number | null }[] {
    const r = this.rows.find((x) => x[0] === time) ?? this.rows[this.rows.length - 1];
    if (!r) return [];
    return this.series.map(({ plot }) => ({ title: plot.title, color: this.colorOf.get(plot.id)?.(r) ?? plot.color, value: r[plot.col] ?? null }));
  }

  destroy() {
    this.markers?.detach();
    this.markers = null;
    for (const { s } of this.series) { try { this.chart.removeSeries(s); } catch { /* chart already gone */ } }
    this.series = [];
  }

  private point(plot: StudyPlot, r: StudyRow) {
    const v = r[plot.col];
    if (v == null) return { time: tvTime(r[0]!) };
    const color = this.colorOf.get(plot.id)?.(r);
    return color ? { time: tvTime(r[0]!), value: v, color } : { time: tvTime(r[0]!), value: v };
  }

  private attachMarkers() {
    if (this.spec.plots.some((p) => MARKER_KINDS.has(p.kind) && !p.hidden)) this.markers = createSeriesMarkers(this.main, []);
  }

  private renderMarkers() {
    if (!this.markers) return;
    const out: SeriesMarker<Time>[] = [];
    const plots = this.spec.plots.filter((p) => MARKER_KINDS.has(p.kind) && !p.hidden);
    for (const r of this.rows) {
      for (const p of plots) {
        const v = r[p.col];
        if (v == null || v === 0) continue;
        const color = this.colorOf.get(p.id)?.(r) ?? p.color ?? "#2962ff";
        const text = [p.kind === "char" ? p.char : "", p.text].filter(Boolean).join(" ");
        out.push({ time: tvTime(r[0]!), shape: markerShape(p, v), color: opaque(color), text, ...markerPosition(p, v) } as SeriesMarker<Time>);
      }
    }
    this.markers.setMarkers(out);
  }
}

/** r + 256·g + 65536·b + 16777216·alpha(0..255), as TradingView packs colors. */
export function rgbaFromInt(v: number) {
  let n = Math.round(v);
  const r = n % 256; n = (n - r) / 256;
  const g = n % 256; n = (n - g) / 256;
  const b = n % 256; n = (n - b) / 256;
  return `rgba(${r},${g},${b},${+(n / 255).toFixed(3)})`;
}

const lw = (w?: number) => Math.min(4, Math.max(1, Math.round(w ?? 1))) as 1 | 2 | 3 | 4;

/** Marker colors from translucent palettes are hard to see on dark charts. */
function opaque(c: string) {
  const m = /^rgba\((\d+),\s*(\d+),\s*(\d+),\s*[\d.]+\)$/.exec(c);
  return m ? `rgb(${m[1]},${m[2]},${m[3]})` : c;
}

function withAlpha(c: string | undefined, a: number) {
  if (!c) return `rgba(41,98,255,${a})`;
  const hex = /^#([0-9a-f]{6})/i.exec(c);
  if (hex) {
    const n = parseInt(hex[1], 16);
    return `rgba(${(n >> 16) & 255},${(n >> 8) & 255},${n & 255},${a})`;
  }
  const m = /^rgba?\((\d+),\s*(\d+),\s*(\d+)/.exec(c);
  return m ? `rgba(${m[1]},${m[2]},${m[3]},${a})` : c;
}
