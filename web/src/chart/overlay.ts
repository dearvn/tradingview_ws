/** Builds the SVG overlay markup (drawings, previews, options levels, EM bands, countdown). */
import type { Bar, EM, StudyGraphics } from "../api";
import { renderStudyGraphics } from "./graphics";
import type { OptionsState } from "../options";
import { countdown } from "../chartkit";
import { Coords, renderDrawings, renderMeasure, type Drawing, type Pt, type Tool } from "../drawings";
import { EM_COLORS } from "../options";
import { ALERT_COLOR, PALETTE } from "./types";
import { newPosition, renderPositions, type PositionDrawing, type Sizing } from "./position";
import { renderTrades, type TradeMark } from "./trades";

export type OverlayInput = {
  c: Coords; width: number; top: number; plotH: number; bars: Bar[];
  drawings: Drawing[]; selected: string | null; tool: Tool; decimals: number; interval: string;
  pending: Pt | null; mouse: { x: number; y: number } | null; measure: [Pt, Pt] | null;
  options: null | { opt: OptionsState; strikes: boolean; em: boolean; moves: EM[]; anchor: number | null };
  alertedDrawings: Set<string>;
  rangeAlerts: { lo: number; hi: number; note: string }[];
  studyGraphics: StudyGraphics[];
  sizing: Sizing | null;
  trades: TradeMark[];
};

export function renderOverlay(o: OverlayInput): string {
  const { c, width, top, plotH } = o;
  let html = "";
  let nTop = 0, nBot = 0;
  html += renderStudyGraphics(o.studyGraphics, c, width); // behind the user's own drawings
  const edge = (y: number, text: string, col: string) => {
    if (y < top) html += `<text x="${width - 8}" y="${top + 2 + 13 * nTop++}" text-anchor="end" fill="${col}" font-size="10">↑ ${text}</text>`;
    else if (y > plotH) html += `<text x="${width - 8}" y="${plotH - 4 - 13 * nBot++}" text-anchor="end" fill="${col}" font-size="10">↓ ${text}</text>`;
  };

  if (o.options) {
    const { opt, strikes, em, moves, anchor } = o.options;
    if (em && anchor) {
      moves.forEach((m, i) => {
        const col = EM_COLORS[i % EM_COLORS.length];
        const hi = anchor + m.em, lo = anchor - m.em;
        const y1 = c.y(hi), y2 = c.y(lo);
        if (y1 === null || y2 === null) return;
        edge(y1, `EM ${m.label} ${hi.toFixed(o.decimals)}`, col);
        edge(y2, `EM ${m.label} ${lo.toFixed(o.decimals)}`, col);
        html += `<rect x="0" y="${y1}" width="${width}" height="${y2 - y1}" fill="${col}" fill-opacity="${Math.max(0.012, 0.05 - i * 0.012)}"/>` +
          `<line x1="0" x2="${width}" y1="${y1}" y2="${y1}" stroke="${col}" stroke-opacity=".7" stroke-dasharray="8 4"/>` +
          `<line x1="0" x2="${width}" y1="${y2}" y2="${y2}" stroke="${col}" stroke-opacity=".7" stroke-dasharray="8 4"/>` +
          `<text x="${width - 8}" y="${y1 - 4}" text-anchor="end" fill="${col}" font-size="10">EM ${m.label} ±${m.em.toFixed(o.decimals)} (${((m.em / anchor) * 100).toFixed(2)}%) · IV ${(m.atm_iv * 100).toFixed(1)}%</text>` +
          `<text x="${width - 8}" y="${y2 + 12}" text-anchor="end" fill="${col}" font-size="10">EM ${m.label} −</text>`;
      });
    }
    if (strikes && opt.chain.length && opt.atm) {
      const atmIdx = opt.chain.findIndex((r) => r.strike === opt.atm!.strike);
      const near = opt.chain.slice(Math.max(0, atmIdx - 8), atmIdx + 9).sort((a, b) => b.strike - a.strike);
      let lastY = -1e9;
      for (const r of near) {
        const y = c.y(r.strike);
        if (y === null || y < top || Math.abs(y - lastY) < 15) continue;
        lastY = y;
        const atm = opt.atm.strike === r.strike;
        const mid = (s?: { bid: number | null; ask: number | null }) =>
          s && s.bid !== null && s.ask !== null ? ((s.bid + s.ask) / 2).toFixed(2) : "–";
        const iv = r.call?.iv ?? r.put?.iv;
        html += `<line x1="0" x2="${width}" y1="${y}" y2="${y}" stroke="${atm ? "#ff9800" : "#787b86"}" stroke-opacity="${atm ? 0.9 : 0.3}" stroke-dasharray="2 4"/>` +
          `<text x="6" y="${y - 3}" fill="${atm ? "#ff9800" : "#9598a1"}" font-size="10">${r.strike}  C ${mid(r.call)}  P ${mid(r.put)}  IV ${iv ? (iv * 100).toFixed(1) + "%" : "–"}</text>`;
      }
    }
  }

  // range alerts: shaded band edges
  for (const r of o.rangeAlerts) {
    const y1 = c.y(r.hi), y2 = c.y(r.lo);
    if (y1 === null || y2 === null) continue;
    html += `<rect x="0" y="${y1}" width="${width}" height="${y2 - y1}" fill="${ALERT_COLOR}" fill-opacity=".04" stroke="${ALERT_COLOR}" stroke-opacity=".6" stroke-dasharray="1 4"/>`;
    edge(y1, `🔔 ${r.hi.toFixed(o.decimals)}`, ALERT_COLOR);
    edge(y2, `🔔 ${r.lo.toFixed(o.decimals)}`, ALERT_COLOR);
  }

  if (o.trades.length) html += renderTrades(o.trades, c, width, o.bars.length ? o.bars[o.bars.length - 1].time : null, o.decimals);
  html += renderPositions(o.drawings.filter((d): d is PositionDrawing => d.kind === "position"), c, o.sizing, o.selected, o.decimals);
  html += renderDrawings(o.drawings, c, width, o.selected);

  // bell on drawings that have an alert attached
  for (const d of o.drawings) {
    if (!o.alertedDrawings.has(d.id) || d.kind === "hline") continue;
    if (d.kind === "position") {
      const x = c.x(d.a.time), y = c.y(d.a.price);
      if (x !== null && y !== null) html += `<text x="${x - 18}" y="${y + 4}" font-size="12">🔔</text>`;
      continue;
    }
    const x = c.x(d.b.time), y = c.y(d.b.price);
    if (x !== null && y !== null) html += `<text x="${x + 8}" y="${y - 6}" font-size="12">🔔</text>`;
  }

  if ((o.tool === "long" || o.tool === "short") && o.mouse) {
    const p = c.pt(o.mouse.x, o.mouse.y);
    if (p) html += `<g opacity=".6">${renderPositions([newPosition("_p", o.tool, p, o.bars, c.logicalToTime(c.timeToLogical(p.time) + 20), PALETTE[0])], c, o.sizing, null, o.decimals)}</g>`;
  }
  if (o.pending && o.mouse) {
    const b = c.pt(o.mouse.x, o.mouse.y);
    if (b) {
      if (o.tool === "measure") html += renderMeasure(o.pending, b, c, o.decimals);
      else {
        const preview: Drawing = o.tool === "rect"
          ? { id: "_p", kind: "rect", a: o.pending, b, color: PALETTE[0] }
          : { id: "_p", kind: "trend", a: o.pending, b, color: PALETTE[0], extend: o.tool === "ray" };
        html += renderDrawings([preview], c, width, "_p");
      }
    }
  } else if (o.measure) {
    html += renderMeasure(o.measure[0], o.measure[1], c, o.decimals);
  }

  const lb = o.bars[o.bars.length - 1];
  if (lb) {
    const cd = countdown(lb.time, o.interval);
    const y = c.y(lb.close);
    if (cd && y !== null) {
      html += `<rect x="${width + 1}" y="${y + 10}" width="62" height="16" rx="2" fill="${lb.close >= lb.open ? "#089981" : "#f23645"}"/>` +
        `<text x="${width + 32}" y="${y + 22}" text-anchor="middle" fill="#fff" font-size="11" class="mono">${cd}</text>`;
    }
  }
  return html;
}
