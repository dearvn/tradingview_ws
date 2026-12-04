import type { IChartApi, ISeriesApi, Logical, SeriesType } from "lightweight-charts";
import type { Bar } from "./api";
import { hitPosition, type PosHandle, type PositionDrawing } from "./chart/position";

export type Pt = { time: number; price: number };
type Style = { color: string; width?: number; dash?: boolean };
export type Drawing =
  | ({ id: string; kind: "hline"; price: number } & Style)
  | ({ id: string; kind: "trend"; a: Pt; b: Pt; extend?: boolean } & Style)
  | ({ id: string; kind: "rect"; a: Pt; b: Pt } & Style)
  | PositionDrawing;

export type Tool = "cursor" | "hline" | "trend" | "ray" | "rect" | "measure" | "long" | "short";

export const uid = () => Math.random().toString(36).slice(2, 10);

/** Maps between (time, price) and pixels, including the empty area right of the last bar. */
export class Coords {
  constructor(private chart: IChartApi, private series: ISeriesApi<SeriesType>, private bars: Bar[]) {}

  get step() {
    const b = this.bars;
    if (b.length < 2) return 60;
    const diffs: number[] = [];
    for (let i = Math.max(1, b.length - 50); i < b.length; i++) diffs.push(b[i].time - b[i - 1].time);
    diffs.sort((x, y) => x - y);
    return diffs[Math.floor(diffs.length / 2)] || 60;
  }

  timeToLogical(t: number): number {
    const b = this.bars;
    if (!b.length) return 0;
    const last = b.length - 1;
    if (t >= b[last].time) return last + (t - b[last].time) / this.step;
    if (t <= b[0].time) return (t - b[0].time) / this.step;
    let lo = 0, hi = last;
    while (hi - lo > 1) {
      const mid = (lo + hi) >> 1;
      if (b[mid].time <= t) lo = mid; else hi = mid;
    }
    return lo + (t - b[lo].time) / (b[hi].time - b[lo].time);
  }

  logicalToTime(l: number): number {
    const b = this.bars;
    if (!b.length) return 0;
    const last = b.length - 1;
    const i = Math.round(l);
    if (i > last) return b[last].time + (i - last) * this.step;
    if (i < 0) return b[0].time + i * this.step;
    return b[i].time;
  }

  x(t: number): number | null {
    // lightweight-charts maps only whole logical indexes (a fractional one gives 0): interpolate between bars,
    // e.g. a time inside a session break
    const ts = this.chart.timeScale(), l = this.timeToLogical(t), f = Math.floor(l);
    if (l === f) return ts.logicalToCoordinate(l as Logical);
    const x0 = ts.logicalToCoordinate(f as Logical), x1 = ts.logicalToCoordinate((f + 1) as Logical);
    return x0 === null || x1 === null ? null : x0 + (x1 - x0) * (l - f);
  }
  y(p: number): number | null {
    return this.series.priceToCoordinate(p);
  }
  pt(x: number, y: number): Pt | null {
    const l = this.chart.timeScale().coordinateToLogical(x);
    const price = this.series.coordinateToPrice(y);
    if (l === null || price === null) return null;
    return { time: this.logicalToTime(l), price };
  }
}

function distToSegment(px: number, py: number, x1: number, y1: number, x2: number, y2: number) {
  const dx = x2 - x1, dy = y2 - y1;
  const len = dx * dx + dy * dy;
  const t = len ? Math.max(0, Math.min(1, ((px - x1) * dx + (py - y1) * dy) / len)) : 0;
  return Math.hypot(px - (x1 + t * dx), py - (y1 + t * dy));
}

export type Hit = { id: string; handle: "a" | "b" | "body" | PosHandle };

export function hitTest(ds: Drawing[], c: Coords, px: number, py: number, width: number, tol = 1): Hit | null {
  for (let i = ds.length - 1; i >= 0; i--) {
    const d = ds[i];
    if (d.kind === "hline") {
      const y = c.y(d.price);
      if (y !== null && Math.abs(y - py) < 6 * tol) return { id: d.id, handle: "body" };
      continue;
    }
    if (d.kind === "position") {
      const h = hitPosition(d, c, px, py, tol);
      if (h) return { id: d.id, handle: h };
      continue;
    }
    const ax = c.x(d.a.time), ay = c.y(d.a.price), bx = c.x(d.b.time), by = c.y(d.b.price);
    if (ax === null || ay === null || bx === null || by === null) continue;
    if (Math.hypot(px - ax, py - ay) < 7 * tol) return { id: d.id, handle: "a" };
    if (Math.hypot(px - bx, py - by) < 7 * tol) return { id: d.id, handle: "b" };
    if (d.kind === "trend") {
      let ex = bx, ey = by;
      if (d.extend && bx !== ax) {
        ex = width; ey = ay + ((by - ay) * (width - ax)) / (bx - ax);
      }
      if (distToSegment(px, py, ax, ay, ex, ey) < 6 * tol) return { id: d.id, handle: "body" };
    } else {
      const inX = px >= Math.min(ax, bx) - 4 * tol && px <= Math.max(ax, bx) + 4 * tol;
      const inY = py >= Math.min(ay, by) - 4 * tol && py <= Math.max(ay, by) + 4 * tol;
      if (inX && inY) return { id: d.id, handle: "body" };
    }
  }
  return null;
}

const esc = (s: string) => s.replace(/[&<>]/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;" })[ch]!);

/** SVG markup for trend/rect drawings (hlines are native price lines). */
export function renderDrawings(ds: Drawing[], c: Coords, width: number, selected: string | null) {
  let out = "";
  for (const d of ds) {
    if (d.kind === "hline" || d.kind === "position") continue;
    const ax = c.x(d.a.time), ay = c.y(d.a.price), bx = c.x(d.b.time), by = c.y(d.b.price);
    if (ax === null || ay === null || bx === null || by === null) continue;
    const sel = d.id === selected;
    if (d.kind === "trend") {
      let ex = bx, ey = by;
      if (d.extend && bx !== ax) {
        ex = bx > ax ? width : 0;
        ey = ay + ((by - ay) * (ex - ax)) / (bx - ax);
      }
      const w = (d.width ?? 1.5) + (sel ? 1 : 0);
      out += `<line x1="${ax}" y1="${ay}" x2="${ex}" y2="${ey}" stroke="${d.color}" stroke-width="${w}"${d.dash ? ' stroke-dasharray="6 4"' : ""}/>`;
    } else {
      out += `<rect x="${Math.min(ax, bx)}" y="${Math.min(ay, by)}" width="${Math.abs(bx - ax)}" height="${Math.abs(by - ay)}" fill="${d.color}22" stroke="${d.color}" stroke-width="${(d.width ?? 1) + (sel ? 1 : 0)}"${d.dash ? ' stroke-dasharray="6 4"' : ""}/>`;
    }
    if (sel) {
      for (const [x, y] of [[ax, ay], [bx, by]])
        out += `<circle cx="${x}" cy="${y}" r="5" fill="var(--bg)" stroke="${d.color}" stroke-width="2"/>`;
    }
  }
  return out;
}

/** Measure box: Δprice, %, bars, duration. */
export function renderMeasure(a: Pt, b: Pt, c: Coords, decimals: number) {
  const ax = c.x(a.time), ay = c.y(a.price), bx = c.x(b.time), by = c.y(b.price);
  if (ax === null || ay === null || bx === null || by === null) return "";
  const up = b.price >= a.price;
  const color = up ? "#2962ff" : "#f23645";
  const dp = b.price - a.price;
  const pct = (dp / a.price) * 100;
  const bars = Math.round(c.timeToLogical(b.time) - c.timeToLogical(a.time));
  const secs = Math.abs(b.time - a.time);
  const dur = secs >= 86400 ? `${(secs / 86400).toFixed(1)}d` : secs >= 3600 ? `${(secs / 3600).toFixed(1)}h` : `${Math.round(secs / 60)}m`;
  const label = esc(`${dp >= 0 ? "+" : ""}${dp.toFixed(decimals)} (${pct >= 0 ? "+" : ""}${pct.toFixed(2)}%)  ${bars} bars, ${dur}`);
  const lx = (ax + bx) / 2, ly = up ? Math.min(ay, by) - 10 : Math.max(ay, by) + 20;
  return `<rect x="${Math.min(ax, bx)}" y="${Math.min(ay, by)}" width="${Math.abs(bx - ax)}" height="${Math.abs(by - ay)}" fill="${color}26" stroke="${color}" stroke-dasharray="3 3"/>` +
    `<line x1="${ax}" y1="${ay}" x2="${bx}" y2="${by}" stroke="${color}" stroke-width="1"/>` +
    `<rect x="${lx - 110}" y="${ly - 14}" width="220" height="20" rx="4" fill="${color}"/>` +
    `<text x="${lx}" y="${ly}" fill="#fff" font-size="12" text-anchor="middle">${label}</text>`;
}
