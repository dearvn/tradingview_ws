import { useEffect, useState } from "react";
import { api, stream, type Backtest, type BtJob, type BtScan, type BtScanSignal, type SignalGuess, type BtCond, type BtPlacebo, type BtRobustness, type BtRule, type BtTrial, type BtTrialLog, type BtStats, type BtWarning, type LintFinding, type PineLint, type Risk, type StudyRef, type StudySpec } from "./api";
import { ivLabel } from "./chart/types";
import { t } from "./i18n";
import { EMPTY_RISK, RiskEditor } from "./RiskEditor";
import { LINE, SIGNAL, plotLabel, useEscape } from "./StudyTools";

type Role = keyof BtRule;
const ROLES: [Role, string][] = [["long", "Buy when"], ["short", "Sell when"], ["exit_long", "Close long when"], ["exit_short", "Close short when"]];

const VERDICT: Record<Backtest["verdict"], [string, string, string]> = {
  promising: ["ok", "Promising", "Positive after costs with next-open fills, the 95% interval is above 0, both halves of the history agree and random entries with the same exits do clearly worse. Forward-test it before risking money."],
  unproven: ["warn", "Unproven", "Positive on average, but the interval includes 0 (widened for every variant you tried on this chart), the two halves disagree or random entries with the same exits do about as well: this could be luck or the market, not the signal."],
  no_edge: ["bad", "No edge", "Loses on average after costs with realistic fills."],
  insufficient: ["warn", "Too few trades", "Not enough trades to tell an edge from luck."],
  repaints: ["bad", "Repaints", "This indicator shows different signals in history than it did live, so this backtest is not what you would have traded."],
};

const pct = (x: number | null | undefined) => (x == null ? "–" : `${Math.round(x * 100)}%`);
const r2 = (x: number | null | undefined) => (x == null ? "–" : `${x > 0 ? "+" : ""}${x.toFixed(2)}R`);
const day = (s: number) => new Date(s * 1000).toLocaleDateString([], { year: "numeric", month: "short", day: "numeric" });
const when = (s: number) => new Date(s * 1000).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });

/** Option value for a condition: "col:op" (op on a line plot = price crosses it). */
const encode = (c: BtCond | null | undefined) => (c ? `${c.col}:${c.op}` : "");

function warningText(w: BtWarning): string {
  switch (w.code) {
    case "repaint_unchecked": return t("Repaint not checked: history may show signals the indicator never gave live. Run the repaint check (⟲) on this chart first.");
    case "repaints": return t("The repaint check found signals (or a line your rule or stop uses) that changed after the bar closed.");
    case "repaint_values": return t("The repaint check found lines that changed after the bar closed, but your rule and stop do not use them: the signals held.");
    case "intrabar": return t("Signals appear and vanish inside bars: TradingView alerts set to \"once per bar\" fire on them, this backtest does not.");
    case "live_mismatch": return t("Your live alerts on this indicator fired {a} signal(s) that history no longer shows, and history shows {b} that never fired live.", { a: String(w.live_only), b: String(w.history_only) });
    case "fill": return t("Filling at the signal bar's close (Pine's default) gives {a}; at the next bar's open, as a real order would, {b}.", { a: r2(w.close as number), b: r2(w.next_open as number) });
    case "cost": return t("Costs ({src}) eat {p} of the gross result.", { p: pct(w.share as number), src: String(w.src) });
    case "same_bar": return t("{n} trades hit the stop and the target in the same bar; they count as losses because the order inside a bar is unknown.", { n: String(w.count) });
    case "unstable": return t("The first half of the history gives {a}, the second {b}: the edge is not stable.", { a: r2(w.first as number), b: r2(w.second as number) });
    case "few_trades": return t("Only {n} trades (want {min}+).", { n: String(w.n), min: String(w.min) });
    case "pit_repaint": return t("Point in time: {a} signal(s) in history were NOT on the chart at their bar's close (made up later), {b} were there and are gone now. Over {n} checked bars.", { a: String(w.only_history), b: String(w.only_pit), n: String(w.checked) });
    case "pit_drift": return t("{n} of {m} checked bars show a different value now than at the close for a plot your rule or stop uses.", { n: String(w.count), m: String(w.checked) });
    case "placebo": return t("Random entries with the same side, stop, target and holding time average {b} vs your {a} (p = {p}): the result comes from the exits or the market's drift, not from when the signal fires.", { a: r2(w.real as number), b: r2(w.placebo as number), p: pv(w.p as number) });
    case "trials": return t("You have tried {k} variants of this indicator on this chart. Allowing for that many tries, the interval is {lo} … {hi}: this result is within what the best of {k} random tries would show.", { k: String(w.k), lo: r2(w.lo as number), hi: r2(w.hi as number) });
    case "fragile": return t(w.kind === "input"
      ? "Moving the indicator's inputs 20% gives {m} on average (median) vs {c} here, {s} of the variants positive: a lone peak, the edge is in this exact setting, not in the idea."
      : "Moving the stop / target 20% gives {m} on average (median) vs {c} here, {s} of the variants positive: a lone peak, the edge is in these exact exits, not in the signal.",
      { m: r2(w.median as number), c: r2(w.center as number), s: pct(w.share as number) });
    case "source_leak": return t("The script's source reads the future ({n} place(s), see the source check below): history shows what live trading never could, so this backtest is not real.", { n: String(w.count) });
    case "pit_blind": return t("The point-in-time check came out clean, but it cannot see request.security on a higher timeframe or timenow, which this script uses. Only the live repaint check (⟲) proves it.");
    case "blocked": return t("{n} of {of} entries were skipped because the stop / target landed on the wrong side of the price — live alerts block them the same way. Pick another stop.", { n: String(w.count), of: String(w.of) });
  }
  return w.code;
}

function lintText(f: LintFinding): string {
  switch (f.code) {
    case "future_leak": return t("Higher timeframe read with lookahead_on and no [1]: every historical bar sees the FINAL value of a bar that had not closed yet. Use expr[1] with lookahead_on.");
    case "htf_mismatch": return t("Higher timeframe read with lookahead_off: in history the value changes on the last chart bar of each higher-timeframe bar, live on the first. Use expr[1] with lookahead_on (open needs no [1]).");
    case "timenow": return t("Uses timenow (the wall clock): the same historical bar gives a different result depending on when the chart is loaded.");
    case "negative_offset": return t("Plotted with a negative offset: the mark is drawn bars before the moment it was known.");
    case "drawn_back": return t("A label / line is created at an earlier bar than the one that decides it: on the chart it looks earlier than it was.");
    case "deletes_drawings": return t("Deletes drawings it made earlier: a mark you saw live can vanish from history.");
    case "every_tick": return t("calc_on_every_tick: orders and alerts happen inside the bar live, at the close in the backtest.");
    case "varip": return t("varip keeps values across ticks: live and history can differ.");
    case "unconfirmed_alerts": return t("Alerts without barstate.isconfirmed: they can fire on a signal that is gone when the bar closes.");
    case "fixed_utc": return t("Fixed UTC/GMT offset for sessions: one hour off during daylight saving. Use a zone like America/New_York.");
    case "v6_margin": return t("Pine v6 strategy without margin_long / margin_short: the default 100% margin rejects index futures orders on a small account (0 trades).");
    case "v6_short_circuit": return t("A ta.* call after and / or: Pine v6 may skip it on some bars and corrupt its history. Assign it to a variable first.");
  }
  return f.code;
}

/** What the source shows that replaying history cannot (server/pinelint.py). */
function SourceCheck({ lint }: { lint: PineLint | null | undefined }) {
  if (lint === undefined) return null;
  if (lint === null) return <p className="muted small">{t("Source check: TradingView does not share this script's source (invite-only or protected).")}</p>;
  const shown = lint.findings.filter((f) => f.severity !== "info").concat(lint.findings.filter((f) => f.severity === "info"));
  return (
    <>
      <b className="small">{t("Source check")}</b>{" "}
      <span className="muted small">{lint.findings.length ? t("{e} error(s), {w} warning(s), {i} note(s)", { e: String(lint.counts.error), w: String(lint.counts.warn), i: String(lint.counts.info) }) : t("nothing found")}</span>
      {shown.length > 0 && <ul className="bt-warn small">{shown.slice(0, 12).map((f, i) => (
        <li key={i}><span className={f.severity === "error" ? "dn" : f.severity === "warn" ? "warn-text" : "muted"}>{t("line {n}", { n: String(f.line) })}</span>{" "}{lintText(f)}{f.text && <code className="muted"> {f.text}</code>}</li>))}
        {shown.length > 12 && <li className="muted">{t("+{n} more", { n: String(shown.length - 12) })}</li>}
      </ul>}
    </>
  );
}

const pv = (p: number) => (p < 0.001 ? "<0.001" : p.toFixed(3));

function Placebo({ p, alpha }: { p: BtPlacebo; alpha: number }) {
  const ok = p.p <= alpha;
  return (
    <p className="small">
      <span className={ok ? "up" : "dn"}>{ok ? "✓" : "✗"}</span>{" "}
      {t("Random entries, same exits ({n} runs): win {w}, avg {b} (95% of runs below {hi}) vs yours {a}. p = {p}", {
        n: String(p.runs), w: pct(p.win_rate), b: r2(p.avg_r), hi: r2(p.p95), a: r2(p.real), p: pv(p.p) })}
    </p>
  );
}

/** "Variant k of this indicator on this chart" + the list of earlier tries on demand. */
function Tries({ log, symbol, interval, id }: { log?: BtTrialLog; symbol: string; interval: string; id: string }) {
  const [list, setList] = useState<BtTrial[] | null>(null);
  if (!log || !log.variants) return null;
  const open = () => { if (list) setList(null); else api.pineTrials(symbol, interval, id).then((x) => setList(x.recent)).catch(() => setList([])); };
  return (
    <div className="small">
      <span className={log.variants > 1 ? "warn" : "muted"}>
        {t("{n} variants of this indicator tried on this chart since {d} ({r} runs). Each one makes a lucky result more likely, so the bar is raised for all of them.",
          { n: String(log.variants), d: log.since ? day(log.since) : "–", r: String(log.runs) })}</span>
      {" "}<button className="link" onClick={open}>{list ? t("Hide") : t("Show tries")}</button>
      {list && <table className="repaint-table bt-table">
        <thead><tr><th>{t("Last run")}</th><th>{t("Variant")}</th><th>{t("Runs")}</th><th>{t("Trades")}</th><th>{t("Avg")}</th><th /></tr></thead>
        <tbody>{list.map((x, i) => (
          <tr key={i}><td className="muted">{when(x.last)}</td><td>{x.label || "–"}</td><td>{x.runs}</td><td>{x.n ?? "–"}</td>
            <td className={(x.avg_r ?? 0) > 0 ? "up" : "dn"}>{r2(x.avg_r)}</td><td className="muted">{x.verdict ? t(x.verdict) : ""}</td></tr>))}</tbody>
      </table>}
    </div>
  );
}

function Robust({ rob, center }: { rob: BtRobustness; center: number | null }) {
  const head = (k: "exit" | "input") => {
    const g = rob.groups[k];
    if (!g) return null;
    return (
      <span className={g.fragile ? "dn" : "up"}>{g.fragile ? "✗ " : "✓ "}
        {t(k === "exit" ? "Stop / target ±20%" : "Inputs ±20%")}: {t("{s} positive, median {m} vs {c}", { s: pct(g.share_positive), m: r2(g.median_avg_r), c: r2(center) })}
      </span>
    );
  };
  return (
    <details className="small">
      <summary>{t("Neighbours")}: {head("exit")}{rob.groups.input && <> · {head("input")}</>}</summary>
      <table className="repaint-table bt-table">
        <thead><tr><th>{t("Variant")}</th><th>{t("Trades")}</th><th>{t("Avg")}</th></tr></thead>
        <tbody>{rob.neighbours.map((x, i) => (
          <tr key={i}><td>{x.label}</td><td>{x.error ? <span className="muted" title={x.error}>{t("failed")}</span> : x.n}</td>
            <td className={(x.avg_r ?? 0) > 0 ? "up" : "dn"}>{r2(x.avg_r)}</td></tr>))}</tbody>
      </table>
    </details>
  );
}

function Equity({ pts }: { pts: [number, number][] }) {
  if (pts.length < 2) return null;
  const W = 480, H = 90, ys = pts.map((p) => p[1]), lo = Math.min(0, ...ys), hi = Math.max(0, ...ys), span = hi - lo || 1;
  const x = (i: number) => (i / (pts.length - 1)) * W, y = (v: number) => H - ((v - lo) / span) * H;
  const d = pts.map((p, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(p[1]).toFixed(1)}`).join("");
  return (
    <svg className="bt-equity" viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" role="img" aria-label={t("Equity in R")}>
      <line x1="0" x2={W} y1={y(0)} y2={y(0)} className="zero" />
      <path d={d} className={ys[ys.length - 1] >= 0 ? "up" : "dn"} />
    </svg>
  );
}

function Verified({ res }: { res: Backtest }) {
  const v = res.verified!;
  const bad = v.only_history + v.only_pit > 0;
  const w = v.window;
  return (
    <div className={`bt-verified ${bad ? "bad" : "ok"}`}>
      <b>{bad ? "✗ " + t("Repaints at the bar close") : "✓ " + t("Verified at the bar close")}</b>
      <span className="small">
        {" "}{t("{n} bars checked, {c} signals confirmed, {a} made up later, {b} erased later.",
          { n: String(v.checked), c: String(v.confirmed), a: String(v.only_history), b: String(v.only_pit) })}
        {res.pit && res.pit.capped > 0 && <span className="muted"> {t("({n} more next run)", { n: String(res.pit.capped) })}</span>}
      </span>
      {v.examples.length > 0 && <div className="muted small">
        {v.examples.slice(0, 6).map((e) => `${when(e.t)} ${t(e.action)}: ${e.history ? t("in history, not at close") : t("at close, gone from history")}`).join(" · ")}
      </div>}
      {w && <table className="repaint-table bt-table">
        <thead><tr><th>{t("Last {n} bars", { n: w.bars })}</th><th>{t("Trades")}</th><th>{t("Win")}</th><th>{t("Avg")}</th><th>{t("95% interval")}</th><th>PF</th><th>{t("Max DD")}</th></tr></thead>
        <tbody>
          <Row label={t("As shown at the close (real)")} s={w.at_close} />
          <Row label={t("History replay")} s={w.history} />
        </tbody>
      </table>}
      {!bad && v.checked > 0 && <p className="muted small">{t("History matched the bar close on every checked bar, so the full history replay below is what you could have traded (before intrabar effects; see the live repaint check ⟲).")}</p>}
    </div>
  );
}

const SCAN_VERDICT: Record<BtScanSignal["verdict"], [string, string]> = {
  promising: ["ok", "Promising"], unproven: ["warn", "Unproven"], no_edge: ["bad", "No edge"],
  insufficient: ["", "Too few trades"], repaints: ["bad", "Repaints"], silent: ["", "Never fired"],
};

function ScanResult({ r, onUse, symbol, studyId }: { r: BtScan; onUse: (x: BtScanSignal) => void; symbol: string; studyId: string }) {
  const [all, setAll] = useState(false);
  const fired = r.signals.filter((x) => x.verdict !== "silent"), silent = r.signals.length - fired.length;
  const shown = all ? r.signals : fired;
  return (
    <div className="bt-result">
      <span className="muted small">
        {day(r.from)} → {day(r.to)} · {t("{n} bars", { n: r.bars })} · {t("cost {c} per trade ({src})", { c: String(+r.cost.toPrecision(4)), src: r.cost_src })}
        {" · "}{t("{n} signals traded, interval {p}% each", { n: String(r.tested), p: String(+(100 - r.alpha * 100).toFixed(3)) })}
      </span>
      <Tries log={r.trial_log} symbol={symbol} interval={r.interval} id={studyId} />
      <SourceCheck lint={r.lint} />
      <table className="repaint-table bt-table bt-scan">
        <thead><tr><th></th><th>{t("Signal")}</th><th>{t("Trades")}</th><th>{t("Win")}</th><th>{t("Avg")}</th><th>{t("Interval")}</th><th>{t("Halves")}</th><th title={t("Average R of random entries with the same exits; p = chance they do as well")}>{t("Random")}</th><th>{t("At close")}</th><th></th></tr></thead>
        <tbody>{shown.map((x) => {
          const [cls, label] = SCAN_VERDICT[x.verdict], s = x.stats, ci = s.ci_adj;
          const vf = x.verified;
          return (
            <tr key={x.col}>
              <td><span className={`badge ${cls}`}>{t(label)}</span></td>
              <td title={x.why.join(", ")}><span className={x.side === "buy" ? "up" : "dn"}>{x.side === "buy" ? "▲" : "▼"}</span> {x.title}{x.text && x.text !== x.title ? ` "${x.text}"` : ""} <span className="muted">#{x.col}</span></td>
              <td>{s.n}</td><td>{pct(s.win_rate)}</td>
              <td className={(s.avg_r ?? 0) > 0 ? "up" : "dn"}>{r2(s.avg_r)}</td>
              <td className="muted">{ci[0] == null ? "–" : `${r2(ci[0])} … ${r2(ci[1])}`}</td>
              <td className="muted">{x.halves.map(r2).join(" / ")}</td>
              <td className={!x.placebo ? "muted" : x.placebo.p <= r.alpha ? "up" : "dn"}
                title={x.placebo ? `p = ${pv(x.placebo.p)}` : t("Only measured when the signal is positive with enough trades")}>
                {x.placebo ? r2(x.placebo.avg_r) : "–"}</td>
              <td>{!vf || !vf.checked ? <span className="muted">–</span>
                : vf.only_history + vf.only_pit ? <span className="dn" title={t("{a} made up later, {b} erased later", { a: String(vf.only_history), b: String(vf.only_pit) })}>✗ {vf.only_history + vf.only_pit}</span>
                : <span className="up" title={t("{c} signals confirmed at the close", { c: String(vf.confirmed) })}>✓ {vf.confirmed}</span>}</td>
              <td>{x.verdict !== "silent" && <button className="chip" onClick={() => onUse(x)}>{t("Use")}</button>}</td>
            </tr>
          );
        })}</tbody>
      </table>
      {silent > 0 && <button className="chip bt-more" onClick={() => setAll(!all)}>
        {all ? t("Hide signals that never fired") : t("{n} signals never fired on this chart (inputs may turn them off)", { n: String(silent) })}</button>}
      <p className="muted small">{t("“Use” puts the signal into the rule for a full backtest with your own exits. History only: past results do not promise future ones. Nothing here is advice.")}</p>
    </div>
  );
}

function Row({ label, s }: { label: string; s: BtStats }) {
  return (
    <tr>
      <td>{label}</td><td>{s.n}</td><td>{pct(s.win_rate)}</td>
      <td className={(s.avg_r ?? 0) > 0 ? "up" : "dn"}>{r2(s.avg_r)}</td>
      <td className="muted">{s.ci[0] == null ? "–" : `${r2(s.ci[0])} … ${r2(s.ci[1])}`}</td>
      <td>{s.profit_factor ?? "–"}</td><td>{s.max_dd_r == null ? "–" : `${s.max_dd_r}R`}</td>
    </tr>
  );
}

export function BacktestDialog({ symbol, interval, study, spec, onClose }: {
  symbol: string; interval: string; study: StudyRef; spec: StudySpec; onClose: () => void;
}) {
  useEscape(onClose);
  const signals = spec.plots.filter((p) => SIGNAL.has(p.kind));
  const lines = spec.plots.filter((p) => LINE.has(p.kind) && !p.hidden);
  const up = signals.find((p) => /up/i.test(p.shape ?? "") || p.location === "BelowBar") ?? signals[0];
  const dn = signals.find((p) => p !== up && (/down/i.test(p.shape ?? "") || p.location === "AboveBar"));
  const [rule, setRule] = useState<BtRule>({
    long: up ? { col: up.col, op: "signal" } : null, short: dn ? { col: dn.col, op: "signal" } : null, exit_long: null, exit_short: null,
  });
  const [risk, setRisk] = useState<Risk>(EMPTY_RISK);
  const [bars, setBars] = useState(5000);
  const [win, setWin] = useState(100);
  const [job, setJob] = useState<BtJob | null>(null);
  const [error, setError] = useState("");
  const [mode, setMode] = useState<"backtest" | "scan">("backtest");
  const [robust, setRobust] = useState(false);
  const [guess, setGuess] = useState<Record<number, SignalGuess>>({});
  const busy = job?.state === "running";
  const out = job?.result ?? null;
  const res: Backtest | null = out && out.mode !== "scan" ? out : null;
  const scanRes: BtScan | null = out && out.mode === "scan" ? out : null;

  // the server reads each signal's words / shape / place / color: pre-fill the clearest buy + sell pair
  useEffect(() => {
    api.classifyPlots(spec.plots).then((g) => {
      setGuess(Object.fromEntries(g.plots.map((x) => [x.col, x])));
      const { long, short } = g.suggest;
      if (long != null || short != null)
        setRule((r) => ({ ...r, long: long != null ? { col: long, op: "signal" } : r.long, short: short != null ? { col: short, op: "signal" } : r.short }));
    }).catch(() => {});
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const sideTag = (col: number) => {
    const s = guess[col]?.side;
    return s === "buy" ? " · ▲" + t("buy") : s === "sell" ? " · ▼" + t("sell") : s === "exit" ? " · " + t("exit") : "";
  };
  const useSignal = (x: BtScanSignal) => {
    setRule((r) => ({ ...r, [x.side === "buy" ? "long" : "short"]: { col: x.col, op: "signal" } }));
    setMode("backtest"); setJob(null);
  };

  useEffect(() => stream.onEvent((e) => {
    if (e.type === "pinebt") setJob((cur) => (cur && cur.id === e.job.id ? e.job : cur));
  }), []);
  useEffect(() => { if (job?.state === "error") setError(job.error ?? "error"); }, [job?.state, job?.error]);
  // the stream can drop events while the page reconnects: poll slowly as a fallback
  useEffect(() => {
    if (!busy || !job) return;
    const h = setInterval(() => api.pineBacktestJob(job.id).then(setJob).catch(() => {}), 5000);
    return () => clearInterval(h);
  }, [busy, job?.id]);
  const name = spec.title || study.name;

  const options = (
    <>
      <option value="">—</option>
      {signals.length > 0 && <optgroup label={t("Signals")}>
        {signals.map((p) => <option key={p.col} value={`${p.col}:signal`}>{plotLabel(p, spec.plots)}{sideTag(p.col)}</option>)}
      </optgroup>}
      {lines.length > 0 && <optgroup label={t("Price crosses above")}>
        {lines.map((p) => <option key={p.col} value={`${p.col}:cross_up`}>{plotLabel(p, spec.plots)}</option>)}
      </optgroup>}
      {lines.length > 0 && <optgroup label={t("Price crosses below")}>
        {lines.map((p) => <option key={p.col} value={`${p.col}:cross_down`}>{plotLabel(p, spec.plots)}</option>)}
      </optgroup>}
    </>
  );
  const pick = (role: Role, v: string) => {
    if (!v) return setRule({ ...rule, [role]: null });
    const [col, op] = v.split(":");
    const p = spec.plots.find((x) => x.col === +col);
    setRule({ ...rule, [role]: { col: +col, op: op as BtCond["op"], ref: op === "signal" ? undefined : "close", title: p ? plotLabel(p, spec.plots) : "" } });
  };

  const run = async () => {
    setError("");
    try { setJob(await api.pineBacktest({ symbol, interval, study, rule, risk, bars, mode, robust: mode === "backtest" && robust, verify_window: win, verify_older: win ? (mode === "scan" ? 10 : 50) : 0 })); }
    catch (e) { setError(String((e as Error).message ?? e)); }
  };

  const v = res ? VERDICT[res.verdict] : null;
  return (
    <div className="modal-backdrop" onMouseDown={onClose}>
      <div className="modal study-tool bt" onMouseDown={(e) => e.stopPropagation()} role="dialog" aria-label={t("Backtest")}>
        <div className="tvlib-head">
          <b>{t("Backtest · {name}", { name })}</b>
          <button className="chip" onClick={onClose} aria-label={t("Close")}>✕</button>
        </div>
        <p className="muted small">{symbol} · {ivLabel(interval)}</p>
        {!signals.length && !lines.length ? <p>{t("This indicator has no plots or signals to alert on.")}</p> : <>
          <div className="field-row bt-mode">
            <button className={`chip ${mode === "backtest" ? "on" : ""}`} onClick={() => { setMode("backtest"); setJob(null); }}>{t("Backtest a rule")}</button>
            <button className={`chip ${mode === "scan" ? "on" : ""}`} onClick={() => { setMode("scan"); setJob(null); }}>{t("Scan all signals")}</button>
          </div>
          {mode === "scan" && <p className="muted small">{t("Every buy / sell signal of the script is tested alone: enter at the next bar's open, stop {k} ATR, target {r}R (or your stop / target below), out after {h} bars. Intervals are widened for the number of signals tested, so one lucky signal among many does not look like an edge.", { k: "1.5", r: "2", h: "20" })}</p>}
          {mode === "backtest" && ROLES.map(([role, label]) => (
            <label key={role} className="field-row">
              <span className="bt-role">{t(label)}</span>
              <select value={encode(rule[role])} onChange={(e) => pick(role, e.target.value)}>{options}</select>
            </label>
          ))}
          <label className="field">
            <span>{t("Stop / target")}</span>
            <RiskEditor value={risk} onChange={setRisk} plots={lines.map((p) => ({ col: p.col, title: plotLabel(p, spec.plots) }))} />
          </label>
          <div className="field-row">
            <span>{t("History")}</span>
            <select value={bars} onChange={(e) => setBars(+e.target.value)}>
              {[1000, 2000, 5000].map((n) => <option key={n} value={n}>{t("{n} bars", { n })}</option>)}
            </select>
            <span className="muted small">{t("Buy / sell reverses an open position, like the MT5 EA.")}</span>
          </div>
          <div className="field-row">
            <span>{t("Verify")}</span>
            <select value={win} onChange={(e) => setWin(+e.target.value)}>
              <option value={0}>{t("Off (history only)")}</option>
              {[50, 100, 200, 300].map((n) => <option key={n} value={n}>{t("last {n} bars at their close", { n })}</option>)}
            </select>
          </div>
          {mode === "backtest" && <label className="field-row">
            <input type="checkbox" checked={robust} onChange={(e) => setRobust(e.target.checked)} />
            <span>{t("Check inputs ±20% (up to 8 more TradingView runs, about 10 s each)")}</span>
          </label>}
          <p className="muted small">{t("Verify asks TradingView for the indicator as it was at each bar's close (data cut at that bar, nothing after it) and compares with history. About 0.5 s per bar the first time; results are kept, so later runs only check new bars.")}</p>
          <div className="actions">
            <button className="chip on" disabled={busy || (mode === "backtest" && !rule.long && !rule.short)} onClick={run}>
              {busy && <span className="spinner" />}{busy ? t("Running…") : out ? t("Run again") : mode === "scan" ? t("Scan signals") : t("Run backtest")}
            </button>
            {busy && job && <button className="chip" onClick={() => api.cancelPineBacktest(job.id)}>{t("Stop")}</button>}
          </div>
        </>}
        {error && <div className="pane-banner bad tvlib-error">⚠ {error}</div>}
        {busy && job && <div className="small">
          {job.stage === "verify"
            ? <>{t("Checking bars at their close: {d} / {n}", { d: job.done, n: job.total })}<progress max={job.total || 1} value={job.done} /></>
            : job.stage === "robust"
            ? <>{t("Recomputing the indicator with nearby inputs: {d} / {n}", { d: job.done, n: job.total })}<progress max={job.total || 1} value={job.done} /></>
            : <><span className="spinner" />{t("Loading history from TradingView…")}</>}
        </div>}

        {scanRes && <ScanResult r={scanRes} onUse={useSignal} symbol={symbol} studyId={study.id} />}

        {res && v && <div className="bt-result">
          <div className="repaint-status">
            <span className={`badge ${v[0]}`}>{t(v[1])}</span>
            <span className="muted small">{day(res.from)} → {day(res.to)} · {t("{n} bars", { n: res.bars })} · {t("cost {c} per trade ({src})", { c: String(+res.cost.toPrecision(4)), src: res.cost_src })}</span>
          </div>
          <p className="small">{t(v[2])}</p>
          <Tries log={res.trial_log} symbol={symbol} interval={res.interval} id={study.id} />
          {res.verified && <Verified res={res} />}
          <b className="small">{t("History replay ({from} → {to})", { from: day(res.from), to: day(res.to) })}</b>
          <Equity pts={res.equity} />
          <table className="repaint-table bt-table">
            <thead><tr><th>{t("Fill")}</th><th>{t("Trades")}</th><th>{t("Win")}</th><th>{t("Avg")}</th><th>{t("95% interval")}</th><th>PF</th><th>{t("Max DD")}</th></tr></thead>
            <tbody>
              <Row label={t("Next bar open (real)")} s={res.fills.next_open} />
              <Row label={t("Signal bar close (Pine default)")} s={res.fills.close} />
              {res.halves.map((h, i) => <Row key={i} label={i ? t("2nd half") : t("1st half")} s={h} />)}
            </tbody>
          </table>
          {res.placebo && <Placebo p={res.placebo} alpha={0.05} />}
          {res.robustness && res.robustness.tested > 0 && <Robust rob={res.robustness} center={res.fills.next_open.avg_r} />}
          {Object.keys(res.regimes).length > 0 && <p className="muted small">
            {Object.entries(res.regimes).map(([g, s]) => `${t(g === "trend" ? "Trending" : "Ranging")}: ${s.n} · ${r2(s.avg_r)} · ${pct(s.win_rate)}`).join("   ")}
          </p>}
          {res.warnings.length > 0 && <>
            <b className="small">{t("Why live trading may differ")}</b>
            <ul className="bt-warn small">{res.warnings.map((w, i) => <li key={i}>{warningText(w)}</li>)}</ul>
          </>}
          <SourceCheck lint={res.lint} />
          {res.reconcile && <p className="small">
            {t("Live alerts vs history since {d}: {m} matched, {a} only live, {b} only in history.",
              { d: day(res.reconcile.from), m: String(res.reconcile.matched), a: String(res.reconcile.n_live_only), b: String(res.reconcile.n_history_only) })}
            {res.reconcile.live_only.length > 0 && <span className="muted"> {res.reconcile.live_only.slice(0, 4).map(([tm, a]) => `${when(tm)} ${a}`).join(", ")}</span>}
          </p>}
          {res.trades.length > 0 && <details>
            <summary className="small">{t("Last trades")}</summary>
            <table className="repaint-table bt-table">
              <thead><tr><th>{t("Entry")}</th><th></th><th>{t("Price")}</th><th>{t("Exit")}</th><th>R</th></tr></thead>
              <tbody>{res.trades.slice(0, 30).map((x, i) => (
                <tr key={i}>
                  <td>{when(x.t0)}</td><td className={x.side === "long" ? "up" : "dn"}>{x.side === "long" ? "▲" : "▼"}</td>
                  <td>{+x.entry.toPrecision(7)}</td><td className="muted">{t(x.reason)}</td>
                  <td className={(x.r ?? 0) > 0 ? "up" : "dn"}>{r2(x.r)}</td>
                </tr>))}
              </tbody>
            </table>
          </details>}
          <p className="muted small">{t("History only: past results do not promise future ones. Nothing here is advice.")}</p>
        </div>}
      </div>
    </div>
  );
}
