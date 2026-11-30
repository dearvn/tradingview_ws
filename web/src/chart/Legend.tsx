import { forwardRef, useMemo, type ReactNode } from "react";
import type { Bar, Quote } from "../api";
import { IND_COLORS, ivLabel, type Ind } from "./types";
import { t } from "../i18n";

type TA = Record<string, { All: number | null; MA: number | null; Other: number | null }>;

export const Legend = forwardRef<HTMLDivElement, {
  symbol: string; interval: string; quote: Quote; bar: Bar | null; bars: Bar[]; lastPx?: number; decimals: number;
  ind: Ind; ta: TA | null; onBack: (() => void) | null; showSymbol: boolean; onSymbolClick: () => void; extra?: ReactNode;
}>(function Legend({ symbol, interval, quote, bar, bars, lastPx, decimals, ind, ta, onBack, showSymbol, onSymbolClick, extra }, ref) {
  const prevClose = useMemo(() => {
    if (!bar) return undefined;
    const i = bars.findIndex((x) => x.time === bar.time);
    return i > 0 ? bars[i - 1].close : undefined;
  }, [bar, bars]);
  const f = (v?: number | null) => (v == null ? "–" : v.toFixed(decimals));
  const barUp = bar ? bar.close >= bar.open : true;
  const chg = bar && prevClose ? bar.close - prevClose : undefined;
  const ref0 = quote.prev_close_price ?? (quote.lp != null && quote.ch != null ? quote.lp - quote.ch : undefined);
  const dayChg = lastPx != null && ref0 ? lastPx - ref0 : undefined;
  const up = (dayChg ?? 0) >= 0;
  const closed = quote.current_session === "out_of_session";
  const showSettle = closed && quote.has_settlement && quote.lp != null && lastPx != null && Math.abs(quote.lp - lastPx) > 1e-9;
  const mode = quote.update_mode;
  const realtime = mode === "streaming";
  const delayMin = mode?.startsWith("delayed_streaming_") ? Math.round(+mode.split("_").pop()! / 60) : null;
  const taVal = ta?.[taKey(interval)]?.All ?? null;
  const inds: [string, string][] = [];
  if (ind.ema20) inds.push(["EMA 20", IND_COLORS.ema20]);
  if (ind.ema50) inds.push(["EMA 50", IND_COLORS.ema50]);
  if (ind.vwap) inds.push(["VWAP", IND_COLORS.vwap]);
  if (ind.bb) inds.push(["BB 20,2", IND_COLORS.bb]);

  return (
    <div ref={ref} className="legend">
      {showSymbol && (
        <div className="row">
          {onBack && <button className="chip" onClick={onBack} title={t("Previous symbol")}>←</button>}
          <button className="sym small-sym" onClick={onSymbolClick}>{symbol}</button>
          <span className="muted">{ivLabel(interval)}</span>
          <span className="desc">{quote.description}</span>
        </div>
      )}
      <div className="row ohlc">
        <span>O <b className={barUp ? "upc" : "dn"}>{f(bar?.open)}</b></span>
        <span>H <b className={barUp ? "upc" : "dn"}>{f(bar?.high)}</b></span>
        <span>L <b className={barUp ? "upc" : "dn"}>{f(bar?.low)}</b></span>
        <span>C <b className={barUp ? "upc" : "dn"}>{f(bar?.close)}</b></span>
        {chg !== undefined && prevClose && <span className={chg < 0 ? "dn" : "upc"}>{chg >= 0 ? "+" : ""}{chg.toFixed(decimals)} ({((chg / prevClose) * 100).toFixed(2)}%)</span>}
        <span className="muted">Vol {fmtVol(bar?.volume)}</span>
      </div>
      <div className="row">
        <span className={up ? "big upc" : "big dn"} title={t("Last trade")}>{f(lastPx)}</span>
        {dayChg !== undefined && ref0 && (
          <span className={up ? "upc" : "dn"} title={t("vs previous close {p}", { p: ref0.toFixed(decimals) })}>
            {dayChg >= 0 ? "+" : ""}{dayChg.toFixed(decimals)} ({((dayChg / ref0) * 100).toFixed(2)}%)
            <span className="muted small"> vs {ref0.toFixed(decimals)}</span>
          </span>
        )}
        {showSettle && <span className="muted" title={t("Settlement / session close")}>Settle {f(quote.lp)}</span>}
        {quote.bid != null && quote.ask != null && <span className="muted">bid {f(quote.bid)} · ask {f(quote.ask)}</span>}
        {mode && <span className={realtime ? "badge ok" : "badge warn"}>{realtime ? "Realtime" : delayMin ? t("Delayed {m}m", { m: delayMin }) : mode}</span>}
        {quote.current_session && quote.current_session !== "market" && <span className="badge">{sessionLabel(quote.current_session)}</span>}
        {taVal !== null && <span className={`badge ${taVal > 0.1 ? "ok" : taVal < -0.1 ? "bad" : ""}`} title="TradingView technical rating">TA {t(taLabel(taVal))}</span>}
      </div>
      {inds.length > 0 && <div className="row inds">{inds.map(([l, c]) => <span key={l} style={{ color: c }}>{l}</span>)}</div>}
      {extra}
    </div>
  );
});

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
  return ({ out_of_session: t("Closed"), pre_market: "Pre-market", post_market: "After-hours" } as Record<string, string>)[s] ?? s;
}
