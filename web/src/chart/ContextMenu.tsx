import type { Drawing, Hit } from "../drawings";
import { t } from "../i18n";

export type MenuState = { x: number; y: number; price: number | null; hit: Hit | null; alertId: string | null } | null;

export function ContextMenu({ menu, decimals, width, height, drawing, canUndo, onClose, onPriceAlert, onHline, onDrawingAlert,
  onDeleteDrawing, onEditAlert, onDeleteAlert, onUndo, onClearAll, onReset }: {
  menu: NonNullable<MenuState>; decimals: number; width: number; height: number; drawing: Drawing | null; canUndo: boolean; isOption: boolean;
  onClose: () => void; onPriceAlert: (p: number) => void; onHline: (p: number) => void; onDrawingAlert: (d: Drawing) => void;
  onDeleteDrawing: (id: string) => void; onEditAlert: () => void; onDeleteAlert: (id: string) => void;
  onUndo: () => void; onClearAll: () => void; onReset: () => void;
}) {
  const run = (f: () => void) => () => { f(); onClose(); };
  return (
    <div className="menu" role="menu" style={{ left: Math.max(4, Math.min(menu.x, width - 250)), top: Math.max(4, Math.min(menu.y, height - 280)) }}
      onMouseDown={(e) => e.stopPropagation()} onPointerDown={(e) => e.stopPropagation()}>
      {menu.alertId && <>
        <button onClick={run(onEditAlert)}>{t("Edit alert…")}</button>
        <button onClick={run(() => onDeleteAlert(menu.alertId!))}>{t("Delete alert")}</button>
        <hr />
      </>}
      {menu.price !== null && !menu.alertId && !drawing && <>
        <button onClick={run(() => onPriceAlert(menu.price!))}>{t("🔔 Alert at {price}", { price: menu.price.toFixed(decimals) })} <kbd>Alt A</kbd></button>
        <button onClick={run(() => onHline(menu.price!))}>{t("Horizontal line at {price}", { price: menu.price.toFixed(decimals) })} <kbd>Alt H</kbd></button>
      </>}
      {drawing && <>
        <button onClick={run(() => onDrawingAlert(drawing))}>
          🔔 {t(drawing.kind === "trend" ? "Alert when price crosses the trend line" : drawing.kind === "rect" ? "Alert when price leaves the range"
            : drawing.kind === "position" ? "Signal when price reaches the entry" : "Alert when price crosses this line")}
        </button>
        <button onClick={run(() => onDeleteDrawing(drawing.id))}>{t("Delete drawing")} <kbd>Del</kbd></button>
      </>}
      <hr />
      <button disabled={!canUndo} onClick={run(onUndo)}>{t("Undo")} <kbd>⌘Z</kbd></button>
      <button onClick={run(onClearAll)}>{t("Remove all drawings")}</button>
      <button onClick={run(onReset)}>Reset view</button>
    </div>
  );
}
