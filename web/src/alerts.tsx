import { useCallback, useEffect, useState } from "react";
import { api, stream, type Alert, type AlertCreate, type AlertOp } from "./api";
import { t } from "./i18n";

type TauriInternals = { invoke: (cmd: string, args?: object) => Promise<unknown> };
const tauri = (window as unknown as { __TAURI_INTERNALS__?: TauriInternals }).__TAURI_INTERNALS__;
/** Running inside the desktop app (Tauri webview). */
export const isDesktop = !!tauri;

/** OS notification: native via the desktop shell, else the browser Notification API. */
function systemNotify(title: string, body: string) {
  if (tauri) { tauri.invoke("plugin:notification|notify", { options: { title, body } }).catch(() => {}); return; }
  if ("Notification" in window && Notification.permission === "granted") new Notification(title, { body });
}

export type Toast = { id: number; text: string; symbol?: string; kind: "alert" | "info" | "error"; action?: { label: string; run: () => void } };

let toastSeq = 0;

function beep() {
  try {
    const Ctx = window.AudioContext || (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
    const ctx = new Ctx();
    [880, 1175].forEach((f, i) => {
      const o = ctx.createOscillator(), g = ctx.createGain();
      o.frequency.value = f; o.type = "sine";
      g.gain.setValueAtTime(0.0001, ctx.currentTime + i * 0.18);
      g.gain.exponentialRampToValueAtTime(0.25, ctx.currentTime + i * 0.18 + 0.02);
      g.gain.exponentialRampToValueAtTime(0.0001, ctx.currentTime + i * 0.18 + 0.16);
      o.connect(g).connect(ctx.destination);
      o.start(ctx.currentTime + i * 0.18); o.stop(ctx.currentTime + i * 0.18 + 0.17);
    });
    setTimeout(() => ctx.close(), 800);
  } catch { /* no audio */ }
}

export function requestNotifyPermission() {
  try {
    if (!isDesktop && "Notification" in window && Notification.permission === "default") Notification.requestPermission();
  } catch { /* ignore */ }
}

/** All alerts (every symbol) + toasts; live-updated from server events. */
export function useAlerts() {
  const [alerts, setAlerts] = useState<Alert[]>([]);
  const [toasts, setToasts] = useState<Toast[]>([]);

  const toast = useCallback((t: Omit<Toast, "id">, ms = 6000) => {
    const id = ++toastSeq;
    setToasts((x) => [...x.slice(-4), { ...t, id }]);
    if (ms) setTimeout(() => setToasts((x) => x.filter((y) => y.id !== id)), ms);
  }, []);
  const dismiss = useCallback((id: number) => setToasts((x) => x.filter((y) => y.id !== id)), []);

  useEffect(() => {
    api.alerts().then(setAlerts).catch(() => {});
    return stream.onEvent((e) => {
      if (e.type === "alerts") {
        setAlerts((all) => [...all.filter((a) => a.symbol !== e.symbol), ...e.alerts]);
      } else if (e.type === "alert_fired") {
        beep();
        toast({ text: e.text, symbol: e.alert.symbol, kind: "alert" }, 15000);
        try {
          if (document.hidden || (isDesktop && !document.hasFocus())) systemNotify("TradingViewWS alert", e.text);
        } catch { /* ignore */ }
      }
    });
  }, [toast]);

  const create = useCallback(async (spec: AlertCreate) => {
    requestNotifyPermission();
    try {
      const a = await api.createAlert(spec);
      setAlerts((all) => (all.some((x) => x.id === a.id) ? all : [...all, a]));
      return a;
    } catch (e) {
      toast({ text: t("Could not create alert: {e}", { e: String(e) }), kind: "error" });
      return null;
    }
  }, [toast]);

  const update = useCallback(async (id: string, patch: Parameters<typeof api.updateAlert>[1]) => {
    setAlerts((all) => all.map((a) => (a.id === id ? { ...a, ...patch } : a)));
    try { await api.updateAlert(id, patch); } catch (e) { toast({ text: t("Error: {e}", { e: String(e) }), kind: "error" }); }
  }, [toast]);

  const remove = useCallback(async (id: string) => {
    setAlerts((all) => all.filter((a) => a.id !== id));
    try { await api.deleteAlert(id); } catch (e) { toast({ text: t("Error: {e}", { e: String(e) }), kind: "error" }); }
  }, [toast]);

  return { alerts, toasts, toast, dismiss, create, update, remove };
}

export type AlertsState = ReturnType<typeof useAlerts>;

const OP_LABEL: Partial<Record<AlertOp, string>> = { cross: "Crosses", above: "Rises above ≥", below: "Falls below ≤" };

export function AlertsPanel({ s, symbol, decimals, onSymbol, onClose, onSettings }: {
  s: AlertsState; symbol: string; decimals: number; onSymbol: (sym: string) => void; onClose: () => void; onSettings: () => void;
}) {
  const [channels, setChannels] = useState<{ telegram: boolean; discord: boolean } | null>(null);
  useEffect(() => { api.notify().then(setChannels).catch(() => {}); }, []);
  const sorted = [...s.alerts].sort((a, b) =>
    Number(b.symbol === symbol) - Number(a.symbol === symbol) || Number(b.active) - Number(a.active) || a.price - b.price);

  return (
    <div className="panel alerts-panel" onMouseDown={(e) => e.stopPropagation()}>
      <div className="panel-head">
        <b>{t("Alerts")}</b>
        <span className="muted">{t("{n} active · runs on the server", { n: s.alerts.filter((a) => a.active).length })}</span>
        <button className="icon" onClick={onClose} title={t("Close")}>✕</button>
      </div>
      {!s.alerts.length && (
        <div className="empty">
          {t("No alerts yet. Press")} <kbd>Alt</kbd>+<kbd>A</kbd> {t("on the chart, or right-click →")} <b>{t("Set alert")}</b>.
        </div>
      )}
      <div className="alert-list">
        {sorted.map((a) => (
          <div key={a.id} className={`alert-row ${a.active ? "" : "off"}`}>
            <button className="sym-link" onClick={() => onSymbol(a.symbol)} title={t("Open chart")}>{a.symbol}</button>
            {a.kind === "price" ? <>
              <select value={a.op} onChange={(e) => s.update(a.id, { op: e.target.value as AlertOp })}>
                {(Object.keys(OP_LABEL) as AlertOp[]).map((o) => <option key={o} value={o}>{t(OP_LABEL[o]!)}</option>)}
              </select>
              <input className="num" type="number" step="any" defaultValue={a.price.toFixed(decimals)} key={a.price}
                onBlur={(e) => { const v = parseFloat(e.target.value); if (!isNaN(v) && v !== a.price) s.update(a.id, { price: v }); }}
                onKeyDown={(e) => e.key === "Enter" && (e.target as HTMLInputElement).blur()} />
            </> : a.kind === "ema_cross" ? <>
              <select value={a.direction} onChange={(e) => s.update(a.id, { direction: e.target.value as "up" | "down" | "any" })}>
                <option value="any">{t("EMA cross (either way)")}</option><option value="up">{t("EMA cross up")}</option><option value="down">{t("EMA cross down")}</option>
              </select>
              <span className="muted small">{a.fast}×{a.slow} · {a.interval}{/^\d+$/.test(a.interval ?? "") ? "m" : ""}</span>
            </> : a.kind === "study" ? <>
              <span className="kind" title={a.name}>{a.name || t("Indicator")}</span>
              <span className="muted small">{studyCondLabel(a)} · {a.interval}{/^\d+$/.test(a.interval ?? "") ? "m" : ""}</span>
            </> : a.kind === "range" ? <>
              <span className="kind">{t("Exits range")}</span>
              <span className="muted small">{Math.min(a.price, a.price2!).toFixed(decimals)} – {Math.max(a.price, a.price2!).toFixed(decimals)}</span>
            </> : <>
              <span className="kind">{t("Crosses trend line")}</span>
              <span className="muted small">{a.line?.extend ? "ray" : t("segment")}</span>
            </>}
            <input className="note" placeholder={t("Note")} defaultValue={a.note} key={a.id + a.note}
              onBlur={(e) => e.target.value !== a.note && s.update(a.id, { note: e.target.value })}
              onKeyDown={(e) => e.key === "Enter" && (e.target as HTMLInputElement).blur()} />
            <label className="tiny" title={t("Repeat (at most once per minute)")}>
              <input type="checkbox" checked={a.repeat} onChange={() => s.update(a.id, { repeat: !a.repeat })} />↻
            </label>
            <button className={a.active ? "pill on" : "pill"} onClick={() => s.update(a.id, { active: !a.active })}
              title={a.active ? t("Active — click to disable") : a.triggered_at ? t("Triggered {time}", { time: new Date(a.triggered_at * 1000).toLocaleTimeString() }) : t("Disabled")}>
              {a.active ? "ON" : a.triggered_at ? "✓" : "OFF"}
            </button>
            <button className="icon" onClick={() => s.remove(a.id)} title={t("Delete")}>✕</button>
          </div>
        ))}
      </div>
      <div className="panel-row small muted">
        {t("Send to: browser")}
        {channels?.telegram && " · Telegram"}{channels?.discord && " · Discord"}
        {channels && !channels.telegram && !channels.discord && <button className="chip" onClick={onSettings}>{t("+ Telegram / Discord")}</button>}
        {channels && (channels.telegram || channels.discord) && (
          <button className="chip" onClick={() => api.notifyTest().then(() => s.toast({ text: t("Test message sent"), kind: "info" }))}>{t("Send test")}</button>
        )}
      </div>
    </div>
  );
}

function studyCondLabel(a: Alert) {
  const c = a.cond;
  if (!c) return "";
  const title = c.title || `#${c.col}`;
  if (c.op === "signal") return t("{x} signal", { x: title });
  const way = c.op === "cross_up" ? t("crosses above") : c.op === "cross_down" ? t("crosses below") : t("crosses");
  return c.ref === "value" ? `${title} ${way} ${c.value}` : `${t("price")} ${way} ${title}`;
}

export function Toasts({ s, onSymbol }: { s: AlertsState; onSymbol: (sym: string) => void }) {
  return (
    <div className="toasts" aria-live="polite">
      {s.toasts.map((ts) => (
        <div key={ts.id} className={`toast ${ts.kind}`}>
          <span className="toast-text">{ts.text}</span>
          {ts.symbol && <button className="chip" onClick={() => { onSymbol(ts.symbol!); s.dismiss(ts.id); }}>{t("Open")}</button>}
          {ts.action && <button className="chip" onClick={() => { ts.action!.run(); s.dismiss(ts.id); }}>{ts.action.label}</button>}
          <button className="icon" onClick={() => s.dismiss(ts.id)}>✕</button>
        </div>
      ))}
    </div>
  );
}
