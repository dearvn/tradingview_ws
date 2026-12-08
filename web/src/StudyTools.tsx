import { useEffect, useMemo, useState } from "react";
import { api, stream, SIGNAL_ACTIONS, type AlertCreate, type Risk, type SignalAction, type RepaintCheck, type RepaintPlot, type StudyCond, type StudyPlot, type StudyRef, type StudySpec } from "./api";
import { ivLabel } from "./chart/types";
import { t } from "./i18n";
import { ACTION_LABEL } from "./alerts";
import { EMPTY_RISK, RiskEditor } from "./RiskEditor";

export const SIGNAL = new Set(["shape", "char", "arrow", "alert"]);
export const LINE = new Set(["line", "histogram", "area", "step", "circles", "cross", "columns"]);

export function useEscape(onClose: () => void) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
}

/** Plot name for menus. Shapes often share one title ("Shapes"), so add what the user sees on the chart:
 *  the label text and the direction (▲ below the bar / ▼ above it), and the column when still ambiguous. */
const plotName = (p: StudyPlot) => {
  let s = p.title || p.id;
  if (p.kind === "shape" || p.kind === "char" || p.kind === "arrow") {
    const txt = p.text || p.char;
    if (txt) s += ` "${txt}"`;
    const down = /down/i.test(p.shape ?? "") || p.location === "AboveBar";
    const up = /up/i.test(p.shape ?? "") || p.location === "BelowBar";
    if (down !== up) s += down ? " ▼" : " ▲";
  }
  return s;
};
export const plotLabel = (p: StudyPlot, all?: StudyPlot[]) => {
  const s = plotName(p);
  return all && all.filter((q) => q !== p && plotName(q) === s).length ? `${s} #${p.col}` : s;
};
const minutes = (iv: string) => (/^\d+$/.test(iv) ? +iv : iv.endsWith("H") ? +iv.slice(0, -1) * 60 : null);

// ------------------------------------------------------------------ alert on an indicator
type Op = "signal" | "px_up" | "px_down" | "px_any" | "v_up" | "v_down" | "v_any";
const OPS: Record<Exclude<Op, "signal">, [StudyCond["op"], "close" | "value", string]> = {
  px_up: ["cross_up", "close", "Price crosses above"],
  px_down: ["cross_down", "close", "Price crosses below"],
  px_any: ["cross", "close", "Price crosses"],
  v_up: ["cross_up", "value", "Crosses above value"],
  v_down: ["cross_down", "value", "Crosses below value"],
  v_any: ["cross", "value", "Crosses value"],
};

export function StudyAlertDialog({ symbol, interval, study, spec, onCreate, onClose }: {
  symbol: string; interval: string; study: StudyRef; spec: StudySpec;
  onCreate: (a: AlertCreate) => Promise<unknown>; onClose: () => void;
}) {
  useEscape(onClose);
  const signals = spec.plots.filter((p) => SIGNAL.has(p.kind));
  const lines = spec.plots.filter((p) => LINE.has(p.kind) && !p.hidden);
  const first = signals[0] ?? lines[0];
  const [col, setCol] = useState<number | null>(first?.col ?? null);
  const plot = spec.plots.find((p) => p.col === col);
  const isSignal = !!plot && SIGNAL.has(plot.kind);
  const [op, setOp] = useState<Op>("px_up");
  const [value, setValue] = useState("0");
  const [repeat, setRepeat] = useState(true);
  const [note, setNote] = useState("");
  const [action, setAction] = useState<SignalAction>("none");
  const [risk, setRisk] = useState<Risk>(EMPTY_RISK);
  const [busy, setBusy] = useState(false);
  const [allowRepaint, setAllowRepaint] = useState(false);
  const name = spec.title || study.name;

  // the newest repaint check of exactly this indicator: does it refuse trade signals? (the server checks again)
  const [checks, setChecks] = useState<RepaintCheck[]>([]);
  useEffect(() => { api.repaintChecks().then(setChecks).catch(() => {}); }, []);
  const check = useMemo(() => checks.filter((c) => sameStudy(c, symbol, interval, study) && c.verdict !== "pending")
    .sort((a, b) => b.started - a.started)[0], [checks, symbol, interval, study]);
  const sends = action !== "none";
  const usedCols = [plot?.col, risk.sl_mode === "plot" ? risk.sl : undefined, risk.tp_mode === "plot" ? risk.tp : undefined]
    .filter((c): c is number => c != null);
  const repaintHit = !check ? [] : check.verdict === "repaints" ? check.plots.filter((p) => p.signal && p.changed && !p.hidden)
    : check.verdict === "values" ? check.plots.filter((p) => usedCols.includes(p.col) && p.changed && !p.hidden) : [];
  const blocked = sends && repaintHit.length > 0;

  const submit = async () => {
    if (!plot) return;
    let cond: StudyCond = { col: plot.col, op: "signal", title: plotLabel(plot, spec.plots) };
    if (!isSignal) {
      const [o, ref] = OPS[op === "signal" ? "px_up" : op];
      cond = { ...cond, op: o, ref };
      if (ref === "value") {
        const v = parseFloat(value);
        if (isNaN(v)) return;
        cond.value = v;
      }
    }
    setBusy(true);
    const a = await onCreate({ symbol, kind: "study", interval, study: { id: study.id, version: study.version, inputs: study.inputs },
      name, cond, repeat, note, action, risk: action === "buy" || action === "sell" ? risk : undefined,
      allow_repaint: blocked && allowRepaint });
    setBusy(false);
    if (a) onClose();
  };

  return (
    <div className="modal-backdrop" onMouseDown={onClose}>
      <div className="modal study-tool" onMouseDown={(e) => e.stopPropagation()} role="dialog" aria-label={t("Alert on indicator")}>
        <div className="tvlib-head">
          <b>{t("Alert on {name}", { name })}</b>
          <button className="chip" onClick={onClose} aria-label={t("Close")}>✕</button>
        </div>
        <p className="muted small">{symbol} · {ivLabel(interval)}</p>
        {!first ? <p>{t("This indicator has no plots or signals to alert on.")}</p> : <>
          <label className="field">
            <span>{t("When")}</span>
            <select value={col ?? ""} onChange={(e) => setCol(+e.target.value)}>
              {signals.length > 0 && <optgroup label={t("Signals")}>
                {signals.map((p) => <option key={p.col} value={p.col}>{plotLabel(p, spec.plots)}{p.kind === "alert" ? " (alertcondition)" : ""}</option>)}
              </optgroup>}
              {lines.length > 0 && <optgroup label={t("Plots")}>
                {lines.map((p) => <option key={p.col} value={p.col}>{plotLabel(p, spec.plots)}</option>)}
              </optgroup>}
            </select>
          </label>
          {isSignal
            ? <p className="muted small">{t("Fires when this signal is on at the close of a bar.")}</p>
            : <div className="field-row">
                <select value={op} onChange={(e) => setOp(e.target.value as Op)}>
                  {(Object.keys(OPS) as (keyof typeof OPS)[]).map((k) => <option key={k} value={k}>{t(OPS[k][2])}</option>)}
                </select>
                {OPS[op === "signal" ? "px_up" : op][1] === "value" &&
                  <input className="num" type="number" step="any" value={value} onChange={(e) => setValue(e.target.value)} />}
              </div>}
          <label className="field">
            <span>{t("Note")}</span>
            <input value={note} onChange={(e) => setNote(e.target.value)} placeholder={t("Optional, sent with the alert")} />
          </label>
          <label className="check">
            <input type="checkbox" checked={repeat} onChange={() => setRepeat(!repeat)} />
            {t("Every time (at most once per bar)")}
          </label>
          <label className="field">
            <span>{t("Trade signal")}</span>
            <select value={action} onChange={(e) => setAction(e.target.value as SignalAction)}>
              {SIGNAL_ACTIONS.map((x) => <option key={x} value={x}>{t(ACTION_LABEL[x])}</option>)}
            </select>
          </label>
          {(action === "buy" || action === "sell") && <label className="field">
            <span>{t("Stop / target")}</span>
            <RiskEditor value={risk} onChange={setRisk} plots={lines.map((p) => ({ col: p.col, title: plotLabel(p, spec.plots) }))} />
          </label>}
          {action !== "none" && <p className="muted small">{t("Also sent to your webhook as a {a} signal (Settings → Signal out). Your own EA / strategy decides whether to trade.", { a: t(ACTION_LABEL[action]) })}</p>}
          {blocked && <div className="pane-banner bad tvlib-error repaint-block">
            <b>⛔ {t("This indicator repaints")}</b>{" "}
            {check!.verdict === "repaints"
              ? t("Its repaint check ({n} bars) found buy / sell signals that changed after the bar closed: {list}.", { n: check!.bars, list: repaintHit.map((p) => p.title).join(", ") })
              : t("Its repaint check ({n} bars) found that {list}, used by this alert, changed after the bar closed.", { n: check!.bars, list: repaintHit.map((p) => p.title).join(", ") })}
            {" "}{t("Trade signals from it would not match its backtest. Use notify only, or confirm below.")}
            <label className="check" style={{ marginTop: 6 }}>
              <input type="checkbox" checked={allowRepaint} onChange={() => setAllowRepaint(!allowRepaint)} />
              {t("Send trade signals anyway: I accept that this indicator repaints")}
            </label>
          </div>}
          {sends && !check && <p className="muted small">{t("Not checked for repainting yet: run ⟲ Repaint check on this indicator before you trade its signals.")}</p>}
          <p className="muted small">
            {t("Checked on the server at every closed {iv} bar, also when this window is closed. A signal that appears and disappears inside a bar does not fire.",
              { iv: ivLabel(interval) })}
          </p>
          <div className="actions">
            <button className="chip" onClick={onClose}>{t("Cancel")}</button>
            <button className="chip on" disabled={busy || !plot || (blocked && !allowRepaint)} onClick={submit}>{busy && <span className="spinner" />}{t("Create alert")}</button>
          </div>
        </>}
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ repaint check
const stable = (o: Record<string, unknown>) => JSON.stringify(Object.keys(o).sort().map((k) => [k, o[k]]));
const sameStudy = (c: RepaintCheck, symbol: string, interval: string, s: StudyRef) =>
  c.symbol === symbol.toUpperCase() && c.interval === interval && c.study.id === s.id &&
  String(c.study.version) === String(s.version) && stable(c.study.inputs) === stable(s.inputs);

const VERDICT: Record<RepaintCheck["verdict"], [string, string]> = {
  pending: ["", "Waiting for the first comparison…"],
  clean: ["ok", "No repainting seen"],
  intrabar: ["warn", "Signals flicker inside the bar"],
  values: ["warn", "Signals hold · some lines repaint"],
  repaints: ["bad", "Signals repaint"],
};

export function RepaintDialog({ symbol, interval, study, name, onClose }: {
  symbol: string; interval: string; study: StudyRef; name: string; onClose: () => void;
}) {
  useEscape(onClose);
  const [check, setCheck] = useState<RepaintCheck | null | undefined>(undefined);
  const [bars, setBars] = useState(20);
  const [error, setError] = useState("");
  const [min, setMin] = useState(false);

  useEffect(() => {
    api.repaintChecks()
      .then((all) => setCheck(all.find((c) => sameStudy(c, symbol, interval, study)) ?? null))
      .catch((e) => { setError(String(e.message ?? e)); setCheck(null); });
    return stream.onEvent((e) => {
      if (e.type === "repaint" && sameStudy(e.check, symbol, interval, study))
        setCheck((cur) => (!cur || cur.id === e.check.id || e.check.started > cur.started ? e.check : cur));
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const start = async () => {
    setError("");
    try { setCheck(await api.startRepaint({ symbol, interval, study, name, bars })); }
    catch (e) { setError(String((e as Error).message ?? e)); }
  };
  const stop = async () => { if (check) { await api.removeRepaint(check.id).catch(() => {}); setCheck(null); } };

  const mins = minutes(interval);
  const changed = useMemo(() => (check?.plots ?? []).filter((p) => p.changed > 0 && !p.hidden), [check]);
  const fmt = (v: number | string | null, draw = false) => (v == null ? (draw ? "—" : "na") : typeof v === "string" ? v : Math.abs(v) >= 1000 ? v.toFixed(2) : String(+v.toPrecision(6)));

  if (min) {
    const v = check && check.verdict !== "pending" ? VERDICT[check.verdict] : null;
    return (
      <button className="repaint-pill" onClick={() => setMin(false)} title={t("Repaint check · {name}", { name })}>
        {check?.state === "running" && !v ? <span className="spinner" /> : "⟲"}
        <span className="repaint-pill-name">{name}</span>
        {check && <span className="muted">{check.bars}/{check.target}</span>}
        {v && <span className={`badge ${v[0]}`}>{t(v[1])}</span>}
      </button>
    );
  }

  return (
    <div className="repaint-dock">
      <div className="modal study-tool" role="dialog" aria-label={t("Repaint check")}>
        <div className="tvlib-head">
          <b>{t("Repaint check · {name}", { name })}</b>
          <span>
            <button className="chip" onClick={() => setMin(true)} aria-label={t("Minimize")} title={t("Minimize")}>▁</button>{" "}
            <button className="chip" onClick={onClose} aria-label={t("Close")}>✕</button>
          </span>
        </div>
        <p className="muted small">{symbol} · {ivLabel(interval)}</p>
        {error && <div className="pane-banner bad tvlib-error">⚠ {error}</div>}
        {check === undefined && <div className="muted"><span className="spinner" /> {t("Loading…")}</div>}

        {check === null && <>
          <p className="small">
            {t("The server records what the indicator shows at the close of every bar, then asks TradingView to compute the same bars again from history and compares. A script that repaints shows different values or signals in history than it did live.")}{" "}
            {t("Labels, lines and boxes the script draws are compared too: a label that appears or disappears on a closed bar is a repainted signal.")}
          </p>
          <div className="field-row">
            <span>{t("Watch")}</span>
            <select value={bars} onChange={(e) => setBars(+e.target.value)}>
              {[10, 20, 50, 100, 400, 1000].map((n) => <option key={n} value={n}>{t("{n} bars", { n })}</option>)}
            </select>
            {mins != null && <span className="muted small">≈ {fmtDuration(bars * mins)}</span>}
          </div>
          <p className="muted small">{t("Keeps running when this window is closed and after a restart. Long checks (over 15 min) tell Telegram / Discord when they finish.")}</p>
          <div className="actions"><button className="chip on" onClick={start}>{t("Start check")}</button></div>
        </>}

        {check && <>
          <div className="repaint-status">
            {check.verdict !== "pending" && <span className={`badge ${VERDICT[check.verdict][0]}`}>{t(VERDICT[check.verdict][1])}</span>}
            {check.verdict === "pending" && <span className="muted">{t(VERDICT.pending[1])}</span>}
            <span className="muted small">
              {t("{n} / {total} bars", { n: check.bars, total: check.target })}
              {check.state === "running" && <> · {check.comparing ? <><span className="spinner" />{t("comparing with history")}</> : check.watcher}</>}
              {check.state !== "running" && <> · {t(check.state === "done" ? "finished" : check.state)}</>}
            </span>
          </div>
          {check.state === "running" && <progress max={check.target} value={check.bars} />}
          {check.error && <div className="pane-banner bad tvlib-error">⚠ {check.error}</div>}
          {check.verdict === "clean" && <p className="small">
            {t("Over {n} closed bars, history matched what was shown live.", { n: check.bars })}
            {check.state === "running" && " " + t("Longer runs give a stronger answer.")}
          </p>}
          {check.verdict === "repaints" && <p className="small">
            {t("Buy / sell signals shown at the bar close are different in history. A backtest of these signals shows trades you could not have taken live.")}
          </p>}
          {check.verdict === "values" && <p className="small">
            {t("Every buy / sell signal matched. Some lines changed after the bar closed: do not trade or set stops off those lines; the signals themselves are fine.")}
          </p>}
          <ChangedTable title={t("Signals that changed after the bar closed")} rows={changed.filter((p) => p.signal)} fmt={fmt} />
          <ChangedTable title={t("Lines / values that changed after the bar closed")} rows={changed.filter((p) => !p.signal)} fmt={fmt} />
          {check.flicker.length > 0 && <p className="small">
            {t("Signals that showed during a bar and were gone at its close:")}{" "}
            {check.flicker.map((f) => `${f.title ?? f.col} ×${f.count}`).join(", ")}.{" "}
            <span className="muted">{t("TradingView alerts set to \"once per bar\" would fire on these. Alerts in this app use closed bars only.")}</span>
          </p>}
          <div className="actions">
            {check.state === "running"
              ? <button className="chip" onClick={stop}>{t("Stop")}</button>
              : <button className="chip" onClick={() => setCheck(null)}>{t("Run again")}</button>}
          </div>
        </>}
      </div>
    </div>
  );
}

function ChangedTable({ title, rows, fmt }: {
  title: string; rows: RepaintPlot[]; fmt: (v: number | string | null, draw?: boolean) => string;
}) {
  if (!rows.length) return null;
  const tm = (s: number) => new Date(s * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  return <>
    <p className="small">{title}:</p>
    <table className="repaint-table">
      <thead><tr><th>{t("Plot")}</th><th>{t("Changed")}</th><th>{t("Example (live → history)")}</th></tr></thead>
      <tbody>{rows.map((p) => (
        <tr key={p.col}>
          <td>{p.col < 0 ? t(p.title) : p.title}</td>
          <td className="dn">{p.changed} / {p.checked}</td>
          <td className="muted small">{p.examples.slice(0, 2).map(([s, a, b]) =>
            `${tm(s)}: ${fmt(a, p.col < 0)} → ${fmt(b, p.col < 0)}`).join(" · ")}</td>
        </tr>))}
      </tbody>
    </table>
  </>;
}

function fmtDuration(min: number) {
  if (min < 60) return `${min} min`;
  if (min < 60 * 48) return `${Math.round(min / 6) / 10} h`;
  return `${Math.round(min / 144) / 10} d`;
}
