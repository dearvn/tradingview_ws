import { useEffect, useState } from "react";
import type { Drawing } from "../drawings";
import { PALETTE } from "./types";
import { t } from "../i18n";
import { normalize, positionStats, tooSmallText, type Account, type PositionDrawing, type Sizing } from "./position";

export function SelectionBar({ sel, hasAlert, sizing, account, onAccount, onContract, onPatch, onAlert, onClone, onDelete }: {
  sel: Drawing; hasAlert: boolean; sizing: Sizing | null; account: Account;
  onAccount: (a: Account) => void; onContract: (v: number | null) => void;
  onPatch: (p: Partial<Drawing>) => void; onAlert: () => void; onClone: () => void; onDelete: () => void;
}) {
  if (sel.kind === "position")
    return <PositionBar sel={sel} hasAlert={hasAlert} sizing={sizing} account={account} onAccount={onAccount} onContract={onContract}
      onPatch={onPatch} onAlert={onAlert} onClone={onClone} onDelete={onDelete} />;
  const alertTitle = t(sel.kind === "hline" ? "Alert when price crosses this line"
    : sel.kind === "trend" ? "Alert when price crosses the trend line" : "Alert when price leaves the range");
  return (
    <div className="selbar" onMouseDown={(e) => e.stopPropagation()} onPointerDown={(e) => e.stopPropagation()}>
      {PALETTE.map((c) => (
        <button key={c} className={sel.color === c ? "swatch on" : "swatch"} style={{ background: c }} onClick={() => onPatch({ color: c })} aria-label={t("Color {c}", { c })} />
      ))}
      <span className="vsep" />
      {[1, 2, 3].map((w) => (
        <button key={w} className={(sel.width ?? (sel.kind === "trend" ? 1.5 : 1)) === w ? "chip on" : "chip"} onClick={() => onPatch({ width: w })} title={t("Width {w}", { w })}>
          <span className="wline" style={{ height: w }} />
        </button>
      ))}
      <button className={sel.dash ? "chip on" : "chip"} onClick={() => onPatch({ dash: !sel.dash })} title={t("Dashed")}>┄</button>
      {sel.kind === "trend" && <button className={sel.extend ? "chip on" : "chip"} onClick={() => onPatch({ extend: !sel.extend } as Partial<Drawing>)} title={t("Extend (ray)")}>↗</button>}
      <span className="vsep" />
      <button className={hasAlert ? "chip on" : "chip"} onClick={onAlert} title={alertTitle}>🔔</button>
      <button className="chip" title={t("Clone")} onClick={onClone}>⧉</button>
      <button className="chip danger" title={t("Delete (Del)")} onClick={onDelete}>🗑</button>
    </div>
  );
}

/** Number input that commits on blur / Enter; empty commits null when `allowEmpty`. */
function Num({ value, onCommit, title, width = 64, allowEmpty = false, placeholder }: {
  value: number | null; onCommit: (v: number | null) => void; title: string; width?: number; allowEmpty?: boolean; placeholder?: string;
}) {
  const [s, setS] = useState(value == null ? "" : String(value));
  useEffect(() => setS(value == null ? "" : String(value)), [value]);
  const commit = () => {
    if (allowEmpty && s.trim() === "") { if (value != null) onCommit(null); return; }
    const v = parseFloat(s);
    if (!isNaN(v) && v > 0 && v !== value) onCommit(v); else setS(value == null ? "" : String(value));
  };
  return <input className="num" type="number" step="any" min="0" style={{ width }} title={title} aria-label={title} placeholder={placeholder}
    value={s} onChange={(e) => setS(e.target.value)} onBlur={commit} onKeyDown={(e) => e.key === "Enter" && (e.target as HTMLInputElement).blur()} />;
}

function PositionBar({ sel, hasAlert, sizing, account, onAccount, onContract, onPatch, onAlert, onClone, onDelete }: {
  sel: PositionDrawing; hasAlert: boolean; sizing: Sizing | null; account: Account;
  onAccount: (a: Account) => void; onContract: (v: number | null) => void;
  onPatch: (p: Partial<Drawing>) => void; onAlert: () => void; onClone: () => void; onDelete: () => void;
}) {
  const st = sizing ? positionStats(sel, sizing) : null;
  const flip = () => {
    const e = sel.a.price;
    onPatch(normalize({ ...sel, side: sel.side === "long" ? "short" : "long", sl: 2 * e - sel.sl, tp: 2 * e - sel.tp }) as Partial<Drawing>);
  };
  const cur = sizing?.currency ?? account.currency;
  return (
    <div className="selbar posbar" onMouseDown={(e) => e.stopPropagation()} onPointerDown={(e) => e.stopPropagation()}>
      <button className={`chip side ${sel.side}`} onClick={flip} title={t("Switch long / short")}>{sel.side === "long" ? "Long ▲" : "Short ▼"}</button>
      <span className="vsep" />
      <label className="pos-field" title={t("Account balance, in {cur}", { cur })}>
        <span>{t("Account")}</span>
        <Num value={account.balance} width={80} title={t("Account balance")} onCommit={(v) => onAccount({ ...account, balance: v! })} />
      </label>
      <label className="pos-field">
        <span>{t("Risk %")}</span>
        <Num value={account.riskPct} width={50} title={t("Risk per trade, % of the balance")} onCommit={(v) => v! <= 100 && onAccount({ ...account, riskPct: v! })} />
      </label>
      {sizing?.lots && (
        <label className="pos-field" title={t("Units in 1 lot at your broker (forex 100000, gold 100). Check the symbol's contract specification in MT5.")}>
          <span>{t("1 lot =")}</span>
          <Num value={sizing.contract} width={72} allowEmpty title={t("Contract size")} onCommit={onContract} />
        </label>
      )}
      {st && sizing && (
        <span className="pos-sum" title={t("{v} {cur} per 1.0 price move per {unit}", { v: sizing.pointValue, cur, unit: t(sizing.unit) })}>
          {st.tooSmall ? <span className="warn" title={t("Raise the risk %, move the stop closer, or trade a smaller contract (MES instead of ES)")}>{tooSmallText(st, sizing)}</span>
            : <b>{st.qty.toLocaleString(undefined, { maximumFractionDigits: 4 })} {t(sizing.unit)}</b>}
          {st.qty > 0 && <span className="muted">{t("risk {x}", { x: `${st.riskMoney.toFixed(2)} ${cur}` })}</span>}
          {st.rr !== null && <span className="muted">R:R {st.rr.toFixed(2)}</span>}
          {sizing.currency !== account.currency && <span className="warn" title={t("Amounts are in the symbol's currency, not converted")}>{cur}</span>}
        </span>
      )}
      <span className="vsep" />
      <button className={hasAlert ? "chip on" : "chip"} onClick={onAlert}
        title={t("Alert when price reaches the entry; with Signal out on, it sends a {a} signal with this stop and target to MT5", { a: sel.side === "long" ? "buy" : "sell" })}>🔔 {t("Signal")}</button>
      <button className="chip" title={t("Clone")} onClick={onClone}>⧉</button>
      <button className="chip danger" title={t("Delete (Del)")} onClick={onDelete}>🗑</button>
    </div>
  );
}
