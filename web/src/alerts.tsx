import { useCallback, useEffect, useState } from "react";
import { api, stream, SIGNAL_ACTIONS, type Alert, type AlertCreate, type AlertOp, type Execution, type ExecStatus, type SignalAction, type SignalItem, type SignalStats, type SignalSummary, type StatsAgg } from "./api";
import { t } from "./i18n";
import { RiskEditor, levelsText } from "./RiskEditor";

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
export const ACTION_LABEL: Record<SignalAction, string> = {
  none: "Notify only", buy: "Buy", sell: "Sell", close_long: "Close long", close_short: "Close short", close_all: "Close all",
};
export const REASON_LABEL: Record<string, string> = {
  disabled: "signal out is off", delayed_data: "delayed data", unknown_data: "data not confirmed realtime yet",
  no_target: "no webhook or MT5 folder set", expired: "expired",
};

/** Recent trade signals (server/signals.py), live-updated. */
export function useSignals(limit = 30) {
  const [items, setItems] = useState<SignalItem[]>([]);
  useEffect(() => {
    api.signals(limit).then(setItems).catch(() => {});
    return stream.onEvent((e) => {
      if (e.type === "signal") setItems((all) => [e.item, ...all.filter((x) => x.signal.id !== e.item.signal.id)].slice(0, limit));
    });
  }, [limit]);
  return items;
}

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
    let before: Alert | undefined;
    setAlerts((all) => all.map((a) => { if (a.id !== id) return a; before = a; return { ...a, ...patch }; }));
    try { await api.updateAlert(id, patch); } catch (e) {
      if (before) { const b = before; setAlerts((all) => all.map((a) => (a.id === id ? b : a))); }  // refused: undo
      toast({ text: t("Error: {e}", { e: String((e as Error).message ?? e) }), kind: "error" });
    }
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
        {sorted.map((a) => (<div key={a.id}>
          <div className={`alert-row ${a.active ? "" : "off"}`}>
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
            </> : a.kind === "strategy" ? <>
              <span className="kind" title={JSON.stringify(a.params)}>🧪 {a.name}</span>
              <span className="muted small">{a.interval}{/^\d+$/.test(a.interval ?? "") ? "m" : ""}
                {a.position && <> · <span className={`pos-${a.position}`}>{t(a.position === "flat" ? "flat" : a.position)}</span></>}</span>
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
            {a.kind === "strategy" ? (
              <select className={`action ${a.action === "auto" ? "set" : ""}`} value={a.action === "auto" ? "auto" : "none"}
                title={t("Send the strategy's own buy / sell / close signals, with its stop and target (Settings → Signal out)")}
                onChange={(e) => s.update(a.id, { action: e.target.value as "auto" | "none" })}>
                <option value="none">{t(ACTION_LABEL.none)}</option><option value="auto">{t("Strategy signals")}</option>
              </select>
            ) : (
              <select className={`action ${(a.action ?? "none") !== "none" ? "set" : ""}`} value={a.action ?? "none"}
                title={t("Trade signal sent to your webhook when this alert fires (Settings → Signal out)")}
                onChange={(e) => s.update(a.id, { action: e.target.value as SignalAction })}>
                {SIGNAL_ACTIONS.map((x) => <option key={x} value={x}>{t(ACTION_LABEL[x])}</option>)}
              </select>
            )}
            <label className="tiny" title={t("Repeat (at most once per minute)")}>
              <input type="checkbox" checked={a.repeat} onChange={() => s.update(a.id, { repeat: !a.repeat })} />↻
            </label>
            <button className={a.active ? "pill on" : "pill"} onClick={() => s.update(a.id, { active: !a.active })}
              title={a.active ? t("Active — click to disable") : a.triggered_at ? t("Triggered {time}", { time: new Date(a.triggered_at * 1000).toLocaleTimeString() }) : t("Disabled")}>
              {a.active ? "ON" : a.triggered_at ? "✓" : "OFF"}
            </button>
            <button className="icon" onClick={() => s.remove(a.id)} title={t("Delete")}>✕</button>
          </div>
          {(a.action === "buy" || a.action === "sell") && (
            <div className={`alert-risk ${a.active ? "" : "off"}`}>
              <RiskEditor value={a.risk} onChange={(risk) => s.update(a.id, { risk })} />
            </div>
          )}
        </div>))}
      </div>
      <SignalLog />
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

export const EXEC_LABEL: Record<ExecStatus, string> = {
  filled: "filled", closed: "closed", dry_run: "dry run", skipped: "skipped", failed: "failed", expired: "expired",
  test: "received", nosym: "no broker symbol", no_quote: "no quote",
};
const num = (x: number | null | undefined, d = 1) => (x == null ? "–" : (Math.round(x * 10 ** d) / 10 ** d).toString());
const signed = (x: number | null | undefined, d = 1) => (x == null ? "–" : `${x > 0 ? "+" : ""}${num(x, d)}`);

/** "Where the edge went": recent signals vs what the MT5 EA actually did (server/signals.py summarize). */
function useSignalSummary(items: SignalItem[]) {
  const [sum, setSum] = useState<SignalSummary | null>(null);
  const key = items.map((x) => `${x.signal.id}:${x.status}:${x.execution?.status ?? ""}`).join(",");
  useEffect(() => {
    const id = setTimeout(() => api.signalSummary().then(setSum).catch(() => {}), 300);
    return () => clearTimeout(id);
  }, [key]);
  return sum;
}

function ExecLine({ ex, action }: { ex: Execution; action: SignalAction }) {
  const m = ex.metrics;
  const bits: string[] = [];
  if (ex.symbol) bits.push(ex.symbol);
  if (ex.fill_price) bits.push(`@ ${ex.fill_price}`);
  const lv = levelsText(ex.sl, ex.tp);
  if (lv) bits.push(lv + (m.risk_money ? ` (${t("risk {x}", { x: num(m.risk_money, 2) })})` : ""));
  if (ex.status === "filled" && m.slippage_pts != null)
    bits.push(t("slip {x} pt", { x: signed(m.slippage_pts) }) + (m.slippage_money ? ` (${signed(-m.slippage_money, 2)})` : ""));
  if (m.spread_pts != null && (action === "buy" || action === "sell")) bits.push(t("spread {x} pt", { x: num(m.spread_pts) }));
  const lat = m.fill_s ?? m.receive_s;
  if (lat != null && ex.status !== "test") bits.push(`${num(lat, 2)} s`);
  if (ex.profit && (ex.status === "closed" || ex.status === "dry_run")) bits.push(t("P/L {x}", { x: signed(ex.profit, 2) }));
  if (ex.reason) bits.push(ex.reason);
  const tip = m.basis != null ? t("Broker vs TradingView price (basis): {x}", { x: signed(m.basis, 5) }) +
    (ex.basis_src === "tick" ? ` (${t("at the bar close")})` : ex.basis_src === "distance" ? ` (${t("levels kept at the same distance from the fill")})` : "") : undefined;
  return (
    <div className="exec-line" title={tip}>
      <span className="muted">MT5{ex.account === "demo" ? " demo" : ""}</span>
      <b className={`ex-${ex.status}`}>{t(EXEC_LABEL[ex.status] ?? ex.status)}</b>
      <span className="muted">{bits.join(" · ")}</span>
    </div>
  );
}

function SummaryLine({ s }: { s: SignalSummary }) {
  if (!s.signals) return null;
  const basis = Object.entries(s.basis)[0];
  return (
    <div className="signal-summary" title={t("Last 200 signals, test signals excluded")}>
      <span>{t("{n} signals", { n: s.signals })}</span>
      <span>{t("{n} filled", { n: s.filled })}</span>
      {s.blocked > 0 && <span className="warn">{t("{n} blocked", { n: s.blocked })}</span>}
      {s.no_report > 0 && <span className="warn" title={t("Delivered to the MT5 folder but the EA never answered: is MT5 / the EA running?")}>{t("{n} no answer from MT5", { n: s.no_report })}</span>}
      {s.avg_slippage_pts != null && <span>{t("slippage {x} pt avg", { x: signed(s.avg_slippage_pts) })}{s.slippage_money ? ` (${signed(-s.slippage_money, 2)})` : ""}</span>}
      {s.avg_spread_pts != null && <span>{t("spread {x} pt avg", { x: num(s.avg_spread_pts) })}</span>}
      {(s.avg_fill_s ?? s.avg_receive_s) != null && <span>{t("latency {x} s avg", { x: num(s.avg_fill_s ?? s.avg_receive_s, 2) })}</span>}
      {s.realized_profit !== 0 && <span>{t("P/L {x}", { x: signed(s.realized_profit, 2) })}</span>}
      {basis && basis[1].avg != null && <span title={t("Broker vs TradingView price (basis)")}>{basis[0]} {signed(basis[1].avg, 2)}</span>}
    </div>
  );
}

const pct = (x: number | null | undefined) => (x == null ? "–" : `${Math.round(x * 100)}%`);
const REASON_SHORT: Record<string, string> = { tp: "target", sl: "stop", reverse: "reversed", close: "closed", open: "open", no_data: "no bars" };

function AggLine({ a }: { a: StatsAgg }) {
  return (
    <div className="signal-summary">
      <span>{t("{n} trades", { n: a.trades })}{a.open ? ` (${t("{n} open", { n: a.open })})` : ""}</span>
      <span>{t("win rate {x}", { x: pct(a.win_rate) })} ({a.wins}/{a.losses})</span>
      {a.avg_r != null && <span title={t("Average result per trade, in multiples of the initial risk (signals with a stop only)")}>{t("avg {x} R", { x: signed(a.avg_r, 2) })}</span>}
      {a.sum_r != null && <span>{t("total {x} R", { x: signed(a.sum_r, 2) })}</span>}
      {a.profit_factor != null && <span title={t("Sum of winning R / sum of losing R")}>PF {num(a.profit_factor, 2)}</span>}
      {a.max_dd_r != null && <span title={t("Largest drop from a peak of the cumulative R")}>{t("max DD {x} R", { x: num(a.max_dd_r, 2) })}</span>}
      {a.avg_mfe_r != null && <span title={t("Average best (MFE) / worst (MAE) excursion before the exit, in R")}>MFE {num(a.avg_mfe_r, 2)} / MAE {num(a.avg_mae_r, 2)} R</span>}
      {a.ambiguous > 0 && <span className="warn" title={t("The bar touched both the stop and the target: counted as the stop")}>{t("{n} unclear bars", { n: a.ambiguous })}</span>}
      {a.no_data > 0 && <span className="warn" title={t("TradingView has no bars that far back at this interval")}>{t("{n} without bars", { n: a.no_data })}</span>}
    </div>
  );
}

/** Logged signals replayed on TradingView bars the way the MT5 EA trades them (server/sigstats.py). */
function StatsPanel() {
  const [days, setDays] = useState(30);
  const [st, setSt] = useState<SignalStats | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const run = (d = days) => {
    setBusy(true); setErr("");
    api.signalStats(d).then(setSt).catch((e) => setErr(String(e?.message ?? e))).finally(() => setBusy(false));
  };
  const errs = st ? Object.entries(st.errors) : [];
  return (
    <div className="sig-stats">
      <div className="sig-stats-head">
        <b>{t("Statistics")}</b>
        <select value={days} onChange={(e) => { const d = +e.target.value; setDays(d); if (st) run(d); }} aria-label={t("Period")}>
          {[7, 30, 90, 365].map((d) => <option key={d} value={d}>{t("{n} days", { n: d })}</option>)}
        </select>
        <button className="chip" disabled={busy} onClick={() => run()}
          title={t("Replays every buy / sell / close signal on TradingView bars like the MT5 EA (opposite signal closes, one position per side, stop / target per bar). Blocked signals count too; test signals do not.")}>
          {busy ? t("Replaying…") : st ? t("Refresh") : t("Replay on TradingView bars")}
        </button>
        {st && st.skipped > 0 && <span className="muted" title={t("Same-direction signals while a position was open (the EA skips them)")}>{t("{n} skipped", { n: st.skipped })}</span>}
      </div>
      {err && <div className="warn">{err}</div>}
      {errs.map(([sym, e]) => <div key={sym} className="warn">{sym}: {e}</div>)}
      {st && (st.overall.trades === 0 ? <div className="muted">{t("No buy / sell signals in this period")}</div> : <>
        <AggLine a={st.overall} />
        <table className="stats-table">
          <thead><tr>
            <th>{t("Alert")}</th><th>{t("Trades")}</th><th>{t("Win")}</th><th>{t("Avg R")}</th><th>{t("Total R")}</th>
            <th>PF</th><th title={t("Max drawdown in R")}>DD</th><th title={t("Sum of points (TradingView prices)")}>{t("Points")}</th>
          </tr></thead>
          <tbody>
            {st.by_alert.map((a) => (
              <tr key={`${a.alert_id}|${a.symbol}`}>
                <td title={a.symbol}>{a.name || t("Price alert")} <span className="muted">{a.symbol.split(":").pop()}</span></td>
                <td>{a.closed}{a.open ? `+${a.open}` : ""}</td><td>{pct(a.win_rate)}</td>
                <td className={(a.avg_r ?? 0) >= 0 ? "pos" : "neg"}>{signed(a.avg_r, 2)}</td>
                <td className={(a.sum_r ?? 0) >= 0 ? "pos" : "neg"}>{signed(a.sum_r, 2)}</td>
                <td>{num(a.profit_factor, 2)}</td><td>{num(a.max_dd_r, 2)}</td>
                <td className={a.sum_pts >= 0 ? "pos" : "neg"}>{signed(a.sum_pts, 4)}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <details className="stats-trades">
          <summary>{t("Trades ({n})", { n: st.trades.length })}</summary>
          {st.trades.map((x) => (
            <div key={x.id} className="trade-row" title={`MFE ${num(x.mfe, 5)} · MAE ${num(x.mae, 5)} · ${t("{n} bars", { n: x.bars })} (${x.eval_interval})`}>
              <span className="muted">{new Date(x.t0 * 1000).toLocaleString(undefined, { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" })}</span>
              <span>{x.symbol.split(":").pop()}</span>
              <b className={x.side === "long" ? "pos" : "neg"}>{x.side === "long" ? "Long" : "Short"}</b>
              <span className="muted">{x.entry} → {x.exit ?? "–"}</span>
              <span>{t(REASON_SHORT[x.reason])}{x.ambiguous ? " ?" : ""}</span>
              <span className={(x.pts ?? 0) >= 0 ? "pos" : "neg"}>{x.r != null ? `${signed(x.r, 2)} R` : `${signed(x.pts, 4)} pt`}</span>
            </div>
          ))}
        </details>
      </>)}
    </div>
  );
}

function SignalLog() {
  const items = useSignals();
  const sum = useSignalSummary(items);
  if (!items.length) return null;
  return (
    <details className="signal-log">
      <summary>{t("Recent signals ({n})", { n: items.length })}</summary>
      {sum && <SummaryLine s={sum} />}
      <StatsPanel />
      <div className="signal-list">
        {items.map(({ signal: g, status, reason, deliveries, execution }) => {
          const last = deliveries[deliveries.length - 1];
          const why = reason ? t(REASON_LABEL[reason] ?? reason) : last && !last.ok ? (last.http_code ? `HTTP ${last.http_code}` : last.error ?? "") : "";
          return (
            <div key={g.id} className="signal-item">
              <div className="signal-row" title={g.source.desc}>
                <span className="muted">{new Date(g.created_at * 1000).toLocaleTimeString()}</span>
                <span>{g.test ? t("Test") : g.symbol}</span>
                <b>{t(ACTION_LABEL[g.action])}</b>
                <span className="muted">{g.price ? g.price : ""}{g.interval ? ` · ${g.interval}` : ""}{levelsText(g.sl, g.tp) ? ` · ${levelsText(g.sl, g.tp)}` : ""}</span>
                <span className={`st-${status}`}>{t(status)}{why ? ` · ${why}` : ""}</span>
              </div>
              {execution && <ExecLine ex={execution} action={g.action} />}
            </div>
          );
        })}
      </div>
    </details>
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
