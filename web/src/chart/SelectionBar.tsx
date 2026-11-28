import type { Drawing } from "../drawings";
import { PALETTE } from "./types";
import { t } from "../i18n";

export function SelectionBar({ sel, hasAlert, onPatch, onAlert, onClone, onDelete }: {
  sel: Drawing; hasAlert: boolean; onPatch: (p: Partial<Drawing>) => void; onAlert: () => void; onClone: () => void; onDelete: () => void;
}) {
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
