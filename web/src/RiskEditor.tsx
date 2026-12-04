import { useEffect, useState } from "react";
import type { Risk, SlMode, TpMode } from "./api";
import { t } from "./i18n";

/** A study plot a stop / target can follow (column in the study row, 1-based). */
export type PlotOpt = { col: number; title: string };

const SL_LABEL: Record<SlMode, string> = { none: "No stop", points: "points", pct: "%", plot: "plot" };
const TP_LABEL: Record<TpMode, string> = { none: "No target", points: "points", pct: "%", r: "R (× stop)", plot: "plot" };

export const EMPTY_RISK: Risk = { sl_mode: "none", tp_mode: "none" };

/** Stop loss / take profit of a buy or sell signal, computed on the TradingView symbol at the signal's bar close.
 *  The receiver (MT5 EA) moves both levels by the basis to its own symbol. `plots` empty = no plot mode. */
export function RiskEditor({ value, onChange, plots = [] }: {
  value: Risk | null | undefined; onChange: (r: Risk) => void; plots?: PlotOpt[];
}) {
  const r = value ?? EMPTY_RISK;
  const slModes = (Object.keys(SL_LABEL) as SlMode[]).filter((m) => m !== "plot" || plots.length || r.sl_mode === "plot");
  const tpModes = (Object.keys(TP_LABEL) as TpMode[]).filter((m) => (m !== "plot" || plots.length || r.tp_mode === "plot") && (m !== "r" || r.sl_mode !== "none"));
  const set = (patch: Partial<Risk>) => {
    const next = { ...r, ...patch };
    if (next.sl_mode === "none" && next.tp_mode === "r") next.tp_mode = "none";
    onChange(next);
  };
  const side = (which: "sl" | "tp") => {
    const mode = which === "sl" ? r.sl_mode : r.tp_mode;
    const modes = which === "sl" ? slModes : tpModes;
    const labels: Record<string, string> = which === "sl" ? SL_LABEL : TP_LABEL;
    const pick = (m: string) => {
      const def = m === "plot" ? plots[0]?.col : m === "r" ? 2 : m === "pct" ? 0.5 : (r[which] && mode !== "plot" ? r[which] : 10);
      const title = m === "plot" ? plots.find((p) => p.col === def)?.title ?? "" : undefined;
      set({ [`${which}_mode`]: m, [which]: def, [`${which}_title`]: title } as Partial<Risk>);
    };
    return (
      <span className="risk-side">
        <b>{which === "sl" ? "SL" : "TP"}</b>
        {mode !== "none" && mode !== "plot" && <NumField value={r[which]} onCommit={(v) => set({ [which]: v } as Partial<Risk>)} />}
        {mode === "plot" && (plots.length
          ? <select value={r[which] ?? ""} onChange={(e) => {
              const col = +e.target.value;
              set({ [which]: col, [`${which}_title`]: plots.find((p) => p.col === col)?.title ?? "" } as Partial<Risk>);
            }}>
              {plots.map((p) => <option key={p.col} value={p.col}>{p.title}</option>)}
            </select>
          : <span className="muted">{r[`${which}_title`] || `#${r[which]}`}</span>)}
        <select value={mode} onChange={(e) => pick(e.target.value)}>
          {modes.map((m) => <option key={m} value={m}>{t(labels[m])}</option>)}
        </select>
      </span>
    );
  };
  return (
    <span className="risk-editor" title={t("Levels on the TradingView price at the bar close. The MT5 EA moves them to your broker's symbol by the basis (e.g. ES → US500) and can size the lot from the stop.")}>
      {side("sl")}{side("tp")}
    </span>
  );
}

function NumField({ value, onCommit }: { value: number | undefined; onCommit: (v: number) => void }) {
  const [s, setS] = useState(value != null ? String(value) : "");
  useEffect(() => setS(value != null ? String(value) : ""), [value]);
  const commit = () => { const v = parseFloat(s); if (!isNaN(v) && v > 0 && v !== value) onCommit(v); else setS(value != null ? String(value) : ""); };
  return <input className="num" type="number" step="any" min="0" value={s} onChange={(e) => setS(e.target.value)}
    onBlur={commit} onKeyDown={(e) => e.key === "Enter" && (e.target as HTMLInputElement).blur()} />;
}

/** Short text of a signal's levels for the log: "SL 4990 · TP 5015". */
export function levelsText(sl: number | null | undefined, tp: number | null | undefined) {
  return [sl ? `SL ${sl}` : "", tp ? `TP ${tp}` : ""].filter(Boolean).join(" · ");
}
