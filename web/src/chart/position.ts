/** Long / short position tool: entry, stop, target zones on the chart, with the position size for a % risk.
 *
 *  Money per 1.0 of price per 1 unit of quantity = TradingView's `pointvalue` (ES 50, MES 5, NQ 20, stocks 1)
 *  x the contract size for symbols traded in lots (forex 100 000, gold 100). Amounts are in the symbol's quote
 *  currency: no conversion to the account currency (shown as a warning when they differ). */
import type { Bar, Quote } from "../api";
import type { Coords, Pt } from "../drawings";
import { load, save } from "../storage";
import { t } from "../i18n";

export type PositionDrawing = {
  id: string; kind: "position"; side: "long" | "short";
  a: Pt;            // left edge time + entry price
  t2: number;       // right edge time
  sl: number; tp: number;
  color: string; width?: number; dash?: boolean;
};

export type Account = { balance: number; riskPct: number; currency: string };
export type Sizing = {
  pointValue: number;   // money per 1.0 price move per 1 unit (contract / lot / share)
  step: number;         // quantity step
  unit: string;         // contracts | lots | shares | units
  contract: number;     // contract size (lots), 1 otherwise
  lots: boolean;        // contract size is editable
  currency: string;     // quote currency
  account: Account;
};

export const ACCOUNT_DEFAULT: Account = { balance: 10000, riskPct: 1, currency: "USD" };
export const loadAccount = () => ({ ...ACCOUNT_DEFAULT, ...load<Partial<Account>>("pos:account", {}) });
export const saveAccount = (a: Account) => save("pos:account", a);
export const loadContract = (symbol: string) => load<number | null>(`pos:contract:${symbol}`, null);
export const saveContract = (symbol: string, v: number | null) => save(`pos:contract:${symbol}`, v);

/** Default contract size for symbols quoted per unit but traded in lots at a CFD / forex broker. */
export function defaultContract(symbol: string, type: string | undefined) {
  const s = symbol.split(":").pop()!.toUpperCase();
  if (type === "forex") return 100000;
  if (/^XAU/.test(s)) return 100;
  if (/^XAG/.test(s)) return 5000;
  if (/^(XPT|XPD)/.test(s)) return 100;
  return null;
}

export function sizingFor(symbol: string, q: Quote, account: Account, contractOverride: number | null): Sizing {
  const pv = q.pointvalue && q.pointvalue > 0 ? q.pointvalue : 1;
  const currency = q.currency_code || "USD";
  const type = q.type;
  if (type === "futures") return { pointValue: pv, step: 1, unit: "contracts", contract: 1, lots: false, currency, account };
  if (type === "stock" || type === "fund" || type === "dr") return { pointValue: pv, step: 1, unit: "shares", contract: 1, lots: false, currency, account };
  const def = defaultContract(symbol, type);
  if (type === "crypto" && !contractOverride) return { pointValue: pv, step: 0.0001, unit: "units", contract: 1, lots: true, currency, account };
  const contract = contractOverride ?? def ?? 1;
  return { pointValue: pv * contract, step: 0.01, unit: "lots", contract, lots: true, currency, account };
}

export type PositionStats = {
  risk: number; reward: number; rr: number | null; riskPct: number; rewardPct: number;
  qty: number; riskMoney: number; rewardMoney: number; budget: number; tooSmall: boolean;
};

const floorStep = (x: number, step: number) => {
  const n = Math.floor(x / step + 1e-9) * step;
  return Number(n.toFixed(Math.max(0, -Math.floor(Math.log10(step)))));
};

/** Quantity that loses at most riskPct of the balance at the stop. */
export function positionStats(d: Pick<PositionDrawing, "a" | "sl" | "tp">, s: Sizing): PositionStats {
  const entry = d.a.price;
  const risk = Math.abs(entry - d.sl), reward = Math.abs(d.tp - entry);
  const budget = s.account.balance * s.account.riskPct / 100;
  const perUnit = risk * s.pointValue;
  const raw = perUnit > 0 ? budget / perUnit : 0;
  const qty = floorStep(raw, s.step);
  return {
    risk, reward, rr: risk > 0 ? reward / risk : null,
    riskPct: entry ? (risk / entry) * 100 : 0, rewardPct: entry ? (reward / entry) * 100 : 0,
    qty, riskMoney: qty * perUnit, rewardMoney: qty * reward * s.pointValue, budget,
    tooSmall: raw > 0 && qty < s.step,
  };
}

/** Keep sl / tp on the right side of the entry for the side: long = sl below, tp above. */
export function normalize(d: PositionDrawing): PositionDrawing {
  const e = d.a.price, long = d.side === "long";
  const sl = long ? Math.min(d.sl, e) : Math.max(d.sl, e);
  const tp = long ? Math.max(d.tp, e) : Math.min(d.tp, e);
  return { ...d, sl, tp };
}

/** Average true range of the last n bars (fallback 0.5% of price): default stop distance for a new position. */
export function atr(bars: Bar[], n = 14) {
  if (bars.length < 2) return bars.length ? bars[0].close * 0.005 : 0;
  let sum = 0, k = 0;
  for (let i = Math.max(1, bars.length - n); i < bars.length; i++, k++) {
    const b = bars[i], pc = bars[i - 1].close;
    sum += Math.max(b.high - b.low, Math.abs(b.high - pc), Math.abs(b.low - pc));
  }
  return k ? sum / k : bars[bars.length - 1].close * 0.005;
}

/** Round to the symbol's price step (ES 0.25), 0 = leave as is. */
export const roundTick = (p: number, tick: number) => (tick > 0 ? Number((Math.round(p / tick) * tick).toFixed(10)) : p);

/** New position at pt: stop 1.5 ATR away, target 2R, right edge at t2 (20 bars later). */
export function newPosition(id: string, side: "long" | "short", pt: Pt, bars: Bar[], t2: number, color: string, tick = 0): PositionDrawing {
  let dist = atr(bars) * 1.5 || pt.price * 0.005;
  if (tick > 0) dist = Math.max(tick, Math.round(dist / tick) * tick);
  const dir = side === "long" ? 1 : -1;
  pt = { time: pt.time, price: roundTick(pt.price, tick) };
  return { id, kind: "position", side, a: pt, t2: Math.max(t2, pt.time + 1), sl: pt.price - dir * dist, tp: pt.price + dir * 2 * dist, color };
}

export type PosHandle = "tp" | "sl" | "t2" | "body";

export function hitPosition(d: PositionDrawing, c: Coords, px: number, py: number, tol: number): PosHandle | null {
  const x1 = c.x(d.a.time), x2 = c.x(d.t2), ye = c.y(d.a.price), ys = c.y(d.sl), yt = c.y(d.tp);
  if (x1 === null || x2 === null || ye === null || ys === null || yt === null) return null;
  const l = Math.min(x1, x2), r = Math.max(x1, x2);
  const inX = px >= l - 4 * tol && px <= r + 4 * tol;
  if (Math.hypot(px - l, py - yt) < 7 * tol || (inX && Math.abs(py - yt) < 4 * tol)) return "tp";
  if (Math.hypot(px - l, py - ys) < 7 * tol || (inX && Math.abs(py - ys) < 4 * tol)) return "sl";
  if (Math.hypot(px - r, py - ye) < 7 * tol) return "t2";
  if (inX && py >= Math.min(ys, yt) - 2 && py <= Math.max(ys, yt) + 2) return "body";
  return null;
}

/** Drag a handle: prices and times move, the side's rules are kept. */
export function dragPosition(orig: PositionDrawing, h: PosHandle, start: Pt, pt: Pt, tick = 0): PositionDrawing {
  const dp = roundTick(pt.price - start.price, tick), dt = pt.time - start.time;
  if (h === "tp") return normalize({ ...orig, tp: roundTick(pt.price, tick) });
  if (h === "sl") return normalize({ ...orig, sl: roundTick(pt.price, tick) });
  if (h === "t2") return { ...orig, t2: Math.max(orig.a.time + 1, pt.time) };
  return { ...orig, a: { time: orig.a.time + dt, price: orig.a.price + dp }, t2: orig.t2 + dt, sl: orig.sl + dp, tp: orig.tp + dp };
}

const esc = (s: string) => s.replace(/[&<>]/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;" })[ch]!);
const money = (x: number, cur: string) => `${cur === "USD" ? "$" : ""}${x.toLocaleString(undefined, { maximumFractionDigits: x >= 100 ? 0 : 2 })}${cur === "USD" ? "" : " " + cur}`;
const qtyText = (q: number) => q.toLocaleString(undefined, { maximumFractionDigits: 4 });

export const UP = "#089981", DN = "#f23645";

/** "1 contracts risks $687 > $100": the smallest size already risks more than the budget. */
export function tooSmallText(st: PositionStats, s: Sizing) {
  return t("{step} {unit} risks {x} > {budget}", { step: s.step, unit: t(s.unit),
    x: money(st.risk * s.pointValue * s.step, s.currency), budget: money(st.budget, s.currency) });
}

function tag(x: number, y: number, text: string, fill: string) {
  const w = text.length * 6.4 + 14;
  return `<rect x="${x - w / 2}" y="${y - 10}" width="${w}" height="18" rx="3" fill="${fill}"/>` +
    `<text x="${x}" y="${y + 3}" fill="#fff" font-size="11" text-anchor="middle">${esc(text)}</text>`;
}

/** SVG for position drawings; sizes need `s` (from the quote + account settings). */
export function renderPositions(ds: PositionDrawing[], c: Coords, s: Sizing | null, selected: string | null, decimals: number) {
  const lang = t;
  let out = "";
  for (const d of ds) {
    const x1 = c.x(d.a.time), x2 = c.x(d.t2), ye = c.y(d.a.price), ys = c.y(d.sl), yt = c.y(d.tp);
    if (x1 === null || x2 === null || ye === null || ys === null || yt === null) continue;
    const l = Math.min(x1, x2), w = Math.max(Math.abs(x2 - x1), 2), mid = l + w / 2;
    const sel = d.id === selected;
    out += `<rect x="${l}" y="${Math.min(ye, yt)}" width="${w}" height="${Math.abs(yt - ye)}" fill="${UP}" fill-opacity=".18"/>`;
    out += `<rect x="${l}" y="${Math.min(ye, ys)}" width="${w}" height="${Math.abs(ys - ye)}" fill="${DN}" fill-opacity=".18"/>`;
    out += `<line x1="${l}" x2="${l + w}" y1="${ye}" y2="${ye}" stroke="#787b86" stroke-width="${sel ? 2 : 1}"/>`;
    const st = s ? positionStats(d, s) : null;
    const f = (x: number) => x.toFixed(decimals);
    const pct = (x: number) => `${x.toFixed(2)}%`;
    const tpText = lang("Target {p}: {d} ({pct})", { p: f(d.tp), d: f(st?.reward ?? Math.abs(d.tp - d.a.price)), pct: pct(st?.rewardPct ?? 0) }) +
      (st && st.qty ? ` · ${money(st.rewardMoney, s!.currency)}` : "");
    const slText = lang("Stop {p}: {d} ({pct})", { p: f(d.sl), d: f(st?.risk ?? Math.abs(d.a.price - d.sl)), pct: pct(st?.riskPct ?? 0) }) +
      (st && st.qty ? ` · ${money(st.riskMoney, s!.currency)}` : "");
    const up = yt < ys; // target above stop on screen (long)
    if (sel || w > 60) {
      out += tag(mid, up ? yt - 12 : yt + 12, tpText, UP);
      out += tag(mid, up ? ys + 12 : ys - 12, slText, DN);
    }
    let center = `${d.side === "long" ? "Long" : "Short"} ${f(d.a.price)}`;
    if (st) {
      center += st.rr !== null ? ` · R:R ${st.rr.toFixed(2)}` : "";
      center += st.tooSmall ? ` · ${tooSmallText(st, s!)}`
        : st.qty ? ` · ${qtyText(st.qty)} ${lang(s!.unit)}` : "";
    }
    out += tag(mid, ye + (up ? 14 : -14), center, "#2a2e39");
    if (sel) {
      for (const [x, y, col] of [[l, yt, UP], [l, ys, DN], [l + w, ye, "#787b86"]] as [number, number, string][])
        out += `<circle cx="${x}" cy="${y}" r="5" fill="var(--bg)" stroke="${col}" stroke-width="2"/>`;
    }
  }
  return out;
}
