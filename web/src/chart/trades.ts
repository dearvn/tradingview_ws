import type { SignalAction, SignalItem } from "../api";
import type { Coords } from "../drawings";
import { t } from "../i18n";

/** A signal and what the MT5 EA did with it, in TradingView prices (broker prices minus the basis). */
export type TradeMark = {
  id: string; action: SignalAction; side: 1 | -1 | 0;
  sig: { t: number; p: number };
  status: string;                 // blocked, sent, filled, dry_run, skipped, failed …
  broker: string;                 // broker symbol, e.g. US500
  fill: { t: number; p: number; raw: number } | null;
  exits: { t: number; p: number; raw: number; reason: string; profit: number | null; r: number | null }[];
  open: boolean;                  // filled, no exit reported yet
};

const SIDE: Partial<Record<SignalAction, 1 | -1>> = { buy: 1, sell: -1 };
const TRADED = new Set(["filled", "dry_run"]);

export function tradeMarks(items: SignalItem[]): TradeMark[] {
  const out: TradeMark[] = [];
  for (const it of items) {
    const g = it.signal;
    if (g.test || g.action === "none") continue;
    const ex = it.execution ?? null;
    const basis = ex?.metrics?.basis ?? null;
    const toTv = (raw: number) => (basis != null ? raw - basis : g.price);
    let fill: TradeMark["fill"] = null;
    if (ex && ex.status === "filled" && ex.fill_price) {
      const tm = ex.fill_ms ? ex.fill_ms / 1000 : ex.received_at ?? g.created_at;
      fill = { t: tm, p: toTv(ex.fill_price), raw: ex.fill_price };
    }
    const exits = (it.exits ?? []).map((e) => ({
      t: e.time_ms / 1000, p: e.metrics?.tv_price ?? toTv(e.price), raw: e.price, reason: e.reason,
      profit: e.profit, r: e.metrics?.r ?? null,
    }));
    out.push({
      id: g.id, action: g.action, side: SIDE[g.action] ?? 0,
      sig: { t: g.price_time ?? g.created_at, p: g.price },
      status: ex ? ex.status : it.status, broker: ex?.symbol ?? "",
      fill, exits, open: !!fill && exits.length === 0,
    });
  }
  return out.sort((a, b) => a.sig.t - b.sig.t);
}

const GREEN = "#26a69a", RED = "#ef5350", GREY = "#787b86", CLOSE = "#f7a600";
const STATUS: Record<string, string> = { nosym: "no broker symbol", no_quote: "no quote", dry_run: "dry run" };
const REASON: Record<string, string> = { sl: "SL", tp: "TP", so: "stop out", ea: "signal", manual: "manual", other: "" };

function money(x: number) {
  return `${x > 0 ? "+" : ""}${x.toFixed(2)}`;
}

/** SVG for the overlay. Pointer events are off on the overlay, so everything is written as labels. */
export function renderTrades(marks: TradeMark[], c: Coords, width: number, lastTime: number | null, decimals: number): string {
  let html = "";
  const fx = (p: number) => p.toFixed(decimals);
  const inView = (x: number | null): x is number => x !== null && x > -50 && x < width + 50;
  for (const m of marks) {
    const sx = c.x(m.sig.t), sy = c.y(m.sig.p);
    if (sy === null) continue;
    const live = TRADED.has(m.status) || m.status === "closed";
    const col = !live ? GREY : m.side > 0 ? GREEN : m.side < 0 ? RED : CLOSE;
    // the signal: ▲ buy below its price, ▼ sell above, ✕ close
    if (inView(sx)) {
      if (m.side > 0) html += `<path d="M${sx} ${sy + 3} l-5 9 h10 z" fill="${col}" />`;
      else if (m.side < 0) html += `<path d="M${sx} ${sy - 3} l-5 -9 h10 z" fill="${col}" />`;
      else html += `<path d="M${sx - 4} ${sy - 4} l8 8 M${sx + 4} ${sy - 4} l-8 8" stroke="${col}" stroke-width="2" />`;
      if (!live) {
        const ly = m.side < 0 ? sy - 16 : sy + 22;
        html += `<text x="${sx}" y="${ly}" text-anchor="middle" fill="${GREY}" font-size="9">${t(STATUS[m.status] ?? m.status)}</text>`;
      } else if (m.status === "dry_run") {
        html += `<text x="${sx}" y="${m.side < 0 ? sy - 16 : sy + 22}" text-anchor="middle" fill="${GREY}" font-size="9">${t("dry run")}</text>`;
      }
    }
    if (!m.fill) continue;
    const x0 = c.x(m.fill.t), y0 = c.y(m.fill.p);
    if (x0 === null || y0 === null) continue;
    if (inView(sx) || inView(x0)) {
      html += `<line x1="${sx}" y1="${sy}" x2="${x0}" y2="${y0}" stroke="${col}" stroke-width="1" stroke-dasharray="1 2" />`;
    }
    for (const e of m.exits) {
      const x1 = c.x(e.t), y1 = c.y(e.p);
      if (x1 === null || y1 === null) continue;
      const win = (e.profit ?? (e.r ?? 0)) > 0, ec = win ? GREEN : RED;
      html += `<line x1="${x0}" y1="${y0}" x2="${x1}" y2="${y1}" stroke="${ec}" stroke-width="1.5" stroke-dasharray="5 3" />`;
      html += `<rect x="${x1 - 3.5}" y="${y1 - 3.5}" width="7" height="7" fill="${ec}" stroke="#131722" />`;
      if (inView(x1)) {
        const bits = [REASON[e.reason] ?? e.reason, e.r != null ? `${e.r > 0 ? "+" : ""}${e.r.toFixed(2)}R` : "", e.profit != null ? money(e.profit) : ""].filter(Boolean);
        html += `<text x="${x1 + 7}" y="${y1 + 3}" fill="${ec}" font-size="10" paint-order="stroke" stroke="#131722" stroke-width="3">${bits.join(" · ")}</text>`;
      }
    }
    if (m.open && lastTime !== null) {
      const x1 = c.x(lastTime);
      if (x1 !== null) {
        html += `<line x1="${x0}" y1="${y0}" x2="${x1}" y2="${y0}" stroke="${col}" stroke-width="1" stroke-dasharray="5 3" opacity=".7" />`;
        if (inView(x1)) html += `<text x="${x1 + 4}" y="${y0 - 4}" fill="${col}" font-size="10">${t("open")} ${m.broker}</text>`;
      }
    }
    if (inView(x0)) {
      html += `<circle cx="${x0}" cy="${y0}" r="4" fill="#131722" stroke="${col}" stroke-width="2" />`;
      html += `<text x="${x0 + 10}" y="${y0 + (m.side < 0 ? -8 : 16)}" fill="${col}" font-size="10" paint-order="stroke" stroke="#131722" stroke-width="3">${m.broker} ${m.fill.raw}${m.fill.p !== m.fill.raw ? ` (≈${fx(m.fill.p)})` : ""}</text>`;
    }
  }
  return html;
}
