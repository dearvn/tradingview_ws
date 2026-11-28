import { useCallback, useEffect, useState } from "react";
import { api, stream, type Alert, type AlertOp } from "./api";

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
    if ("Notification" in window && Notification.permission === "default") Notification.requestPermission();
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
          if ("Notification" in window && Notification.permission === "granted" && document.hidden)
            new Notification("TV Realtime alert", { body: e.text });
        } catch { /* ignore */ }
      }
    });
  }, [toast]);

  const create = useCallback(async (symbol: string, price: number, op: AlertOp = "cross") => {
    requestNotifyPermission();
    try {
      const a = await api.createAlert({ symbol, price, op });
      setAlerts((all) => (all.some((x) => x.id === a.id) ? all : [...all, a]));
      return a;
    } catch (e) {
      toast({ text: `Không tạo được cảnh báo: ${e}`, kind: "error" });
      return null;
    }
  }, [toast]);

  const update = useCallback(async (id: string, patch: Parameters<typeof api.updateAlert>[1]) => {
    setAlerts((all) => all.map((a) => (a.id === id ? { ...a, ...patch } : a)));
    try { await api.updateAlert(id, patch); } catch (e) { toast({ text: `Lỗi: ${e}`, kind: "error" }); }
  }, [toast]);

  const remove = useCallback(async (id: string) => {
    setAlerts((all) => all.filter((a) => a.id !== id));
    try { await api.deleteAlert(id); } catch (e) { toast({ text: `Lỗi: ${e}`, kind: "error" }); }
  }, [toast]);

  return { alerts, toasts, toast, dismiss, create, update, remove };
}

export type AlertsState = ReturnType<typeof useAlerts>;

const OP_LABEL: Record<AlertOp, string> = { cross: "Cắt qua", above: "Vượt lên ≥", below: "Xuống dưới ≤" };

export function AlertsPanel({ s, symbol, decimals, onSymbol, onClose }: {
  s: AlertsState; symbol: string; decimals: number; onSymbol: (sym: string) => void; onClose: () => void;
}) {
  const [channels, setChannels] = useState<{ telegram: boolean; discord: boolean } | null>(null);
  useEffect(() => { api.notify().then(setChannels).catch(() => {}); }, []);
  const sorted = [...s.alerts].sort((a, b) =>
    Number(b.symbol === symbol) - Number(a.symbol === symbol) || Number(b.active) - Number(a.active) || a.price - b.price);

  return (
    <div className="panel alerts-panel" onMouseDown={(e) => e.stopPropagation()}>
      <div className="panel-head">
        <b>Cảnh báo</b>
        <span className="muted">{s.alerts.filter((a) => a.active).length} đang chạy · chạy trên server</span>
        <button className="icon" onClick={onClose} title="Đóng">✕</button>
      </div>
      {!s.alerts.length && (
        <div className="empty">
          Chưa có cảnh báo. Nhấn <kbd>Alt</kbd>+<kbd>A</kbd> trên chart, hoặc chuột phải → <b>Đặt cảnh báo</b>.
        </div>
      )}
      <div className="alert-list">
        {sorted.map((a) => (
          <div key={a.id} className={`alert-row ${a.active ? "" : "off"}`}>
            <button className="sym-link" onClick={() => onSymbol(a.symbol)} title="Mở chart">{a.symbol}</button>
            <select value={a.op} onChange={(e) => s.update(a.id, { op: e.target.value as AlertOp })}>
              {(Object.keys(OP_LABEL) as AlertOp[]).map((o) => <option key={o} value={o}>{OP_LABEL[o]}</option>)}
            </select>
            <input className="num" type="number" step="any" defaultValue={a.price.toFixed(decimals)} key={a.price}
              onBlur={(e) => { const v = parseFloat(e.target.value); if (!isNaN(v) && v !== a.price) s.update(a.id, { price: v }); }}
              onKeyDown={(e) => e.key === "Enter" && (e.target as HTMLInputElement).blur()} />
            <input className="note" placeholder="Ghi chú" defaultValue={a.note} key={a.id + a.note}
              onBlur={(e) => e.target.value !== a.note && s.update(a.id, { note: e.target.value })}
              onKeyDown={(e) => e.key === "Enter" && (e.target as HTMLInputElement).blur()} />
            <label className="tiny" title="Lặp lại (tối đa 1 lần/phút)">
              <input type="checkbox" checked={a.repeat} onChange={() => s.update(a.id, { repeat: !a.repeat })} />↻
            </label>
            <button className={a.active ? "pill on" : "pill"} onClick={() => s.update(a.id, { active: !a.active })}
              title={a.active ? "Đang chạy — click để tắt" : a.triggered_at ? `Đã kích hoạt ${new Date(a.triggered_at * 1000).toLocaleTimeString()}` : "Đang tắt"}>
              {a.active ? "ON" : a.triggered_at ? "✓" : "OFF"}
            </button>
            <button className="icon" onClick={() => s.remove(a.id)} title="Xóa">✕</button>
          </div>
        ))}
      </div>
      <div className="panel-row small muted">
        Gửi tới: trình duyệt
        {channels?.telegram && " · Telegram"}{channels?.discord && " · Discord"}
        {channels && !channels.telegram && !channels.discord && " (thêm TELEGRAM_BOT_TOKEN/CHAT_ID hoặc DISCORD_WEBHOOK_URL vào .env)"}
        {channels && (channels.telegram || channels.discord) && (
          <button className="chip" onClick={() => api.notifyTest().then(() => s.toast({ text: "Đã gửi tin thử", kind: "info" }))}>Gửi thử</button>
        )}
      </div>
    </div>
  );
}

export function Toasts({ s, onSymbol }: { s: AlertsState; onSymbol: (sym: string) => void }) {
  return (
    <div className="toasts" aria-live="polite">
      {s.toasts.map((t) => (
        <div key={t.id} className={`toast ${t.kind}`}>
          <span className="toast-text">{t.text}</span>
          {t.symbol && <button className="chip" onClick={() => { onSymbol(t.symbol!); s.dismiss(t.id); }}>Mở</button>}
          {t.action && <button className="chip" onClick={() => { t.action!.run(); s.dismiss(t.id); }}>{t.action.label}</button>}
          <button className="icon" onClick={() => s.dismiss(t.id)}>✕</button>
        </div>
      ))}
    </div>
  );
}
