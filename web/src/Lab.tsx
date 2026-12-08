import { useEffect, useState } from "react";
import { api, stream, type Alert, type LabFamily, type LabState, type LabStats, type LabVerdict } from "./api";
import { t } from "./i18n";

const VERDICT: Record<string, string> = {
  candidate: "candidate", unproven: "unproven", reject: "reject", insufficient: "too few trades",
  testing: "forward testing", passed: "passed", failed: "failed",
};
const VERDICT_TIP: Record<string, string> = {
  candidate: "Out-of-sample average R is above 0 with 95% confidence and random entries with the same exits do clearly worse: now forward-tested on new bars",
  unproven: "Positive out-of-sample, but the 95% interval includes 0 or random entries with the same exits do about as well: could be luck",
  reject: "Lost money out of sample after costs",
  insufficient: "Fewer than 20 out-of-sample trades: no conclusion",
  testing: "Frozen parameters, counting only trades on bars after it became a candidate",
  passed: "20+ forward trades with the 95% interval above 0",
  failed: "Lost money on new bars",
};
const IVS = ["15", "60", "240", "1D", "1W"];
const f2 = (x: number | null | undefined) => (x == null ? "–" : `${x > 0 ? "+" : ""}${x.toFixed(2)}`);
const day = (s: number) => new Date(s * 1000).toLocaleDateString(undefined, { year: "numeric", month: "2-digit", day: "2-digit" });
const ivName = (iv: string) => (iv === "60" ? "1h" : iv === "240" ? "4h" : /^\d+$/.test(iv) ? `${iv}m` : iv);
const short = (sym: string) => sym.split(":").pop();

function Stat({ s }: { s: LabStats }) {
  if (!s.n || s.avg_r == null) return <>{s.n ?? 0}</>;
  return <>{s.n} · <b className={s.avg_r > 0 ? "pos" : "neg"}>{f2(s.avg_r)}R</b></>;
}

function Badge({ v, why }: { v: string; why?: string[] }) {
  const tip = [t(VERDICT_TIP[v] ?? ""), ...(why ?? []).map((x) => "✗ " + x)].join("\n");
  return <span className={`verdict v-${v}`} title={tip}>{t(VERDICT[v] ?? v)}</span>;
}

type Reason = NonNullable<LabFamily["reasons"]>[number];
const num = (x: unknown) => (typeof x === "number" ? x : null);

/** Why a family is not a candidate, one line per failed gate. */
function reasonText(r: Reason): string {
  switch (r.code) {
    case "few_trades": return t("{n} out-of-sample trades, {min} needed", { n: String(r.n), min: String(r.min) });
    case "loses": return t("Out-of-sample average {x}R after costs", { x: f2(num(r.avg_r)) });
    case "ci_includes_0": return t("95% interval {a} … {b} includes 0", { a: f2(num(r.lo)), b: f2(num(r.hi)) });
    case "in_sample_loses": return t("Loses even in sample");
    case "placebo": return t("Random entries with the same exits: {b}R vs {a}R (p = {p})", { a: f2(num(r.real)), b: f2(num(r.placebo)), p: (num(r.p) ?? 0).toFixed(3) });
  }
  return r.code;
}

const SCORE_ORDER: LabVerdict[] = ["candidate", "unproven", "reject", "insufficient"];

function Scorecard({ sc }: { sc: NonNullable<LabState["scorecard"]> }) {
  const rows = SCORE_ORDER.filter((g) => sc.groups[g]?.decisions);
  if (!rows.length) return null;
  return (
    <>
      <h4 title={t("Every verdict is logged (data/lab_journal.jsonl). Here: what each group did on bars AFTER the decision. If rejected strategies do as well as candidates, the gates are not separating anything.")}>
        {t("Scorecard of the gates")}</h4>
      <table className="lab-table">
        <thead><tr><th>{t("Verdict then")}</th><th>{t("Decisions")}</th><th>{t("Forward trades")}</th><th>{t("Win")}</th><th>95%</th></tr></thead>
        <tbody>{rows.map((g) => {
          const s = sc.groups[g];
          return (
            <tr key={g}>
              <td><Badge v={g} /></td><td>{s.decisions}</td>
              <td><Stat s={s} />{s.open ? <span className="muted"> +{s.open} {t("open")}</span> : null}</td>
              <td>{s.win_rate == null ? "–" : `${Math.round(s.win_rate * 100)}%`}</td>
              <td className="muted">{s.n ? `${f2(s.ci[0])} … ${f2(s.ci[1])}` : "–"}</td>
            </tr>);
        })}</tbody>
      </table>
      <div className="muted small">{t("Since {d}. Young decisions have few trades: judge after weeks, not days.", { d: day(sc.from) })}</div>
    </>
  );
}

const norm = (p: object) => JSON.stringify(Object.entries(p).filter(([, v]) => v != null).sort());
const sameParams = (a: object, b: object) => norm(a) === norm(b);

type Live = { has: (sym: string, iv: string, fam: string, params: object) => boolean;
  add: (sym: string, iv: string, fam: string, params: Record<string, number | null>) => void };

function LiveButton({ live, sym, iv, fam, params }: { live: Live; sym: string; iv: string; fam: string; params: Record<string, number | null> }) {
  if (live.has(sym, iv, fam, params)) return <span className="pos small" title={t("A live alert runs these rules: see Alerts")}>✓ {t("live")}</span>;
  return <button className="chip" onClick={() => live.add(sym, iv, fam, params)}
    title={t("Create an alert that runs these exact rules on every closed bar and sends its signals (stop and target included) through Signal out — to the MT5 demo. Off by default in Signal out until you enable it.")}>🔔 {t("Run live")}</button>;
}

function FamilyRow({ f, sym, iv, live }: { f: LabFamily; sym: string; iv: string; live: Live }) {
  const reg = (g: string) => f.oos_regime[g] ? `${f2(f.oos_regime[g].avg_r)} (${f.oos_regime[g].n})` : "–";
  return (
    <tr>
      <td title={JSON.stringify(f.params)}>{f.label}</td>
      <td><Stat s={f.is} /></td>
      <td><Stat s={f.oos} /></td>
      <td className="muted">{f2(f.oos.ci[0])} … {f2(f.oos.ci[1])}</td>
      <td>{f.oos.profit_factor?.toFixed(2) ?? "–"}</td>
      <td title={(f.folds ?? []).map((x) => `${day(x.start)}: ${x.label} → ${x.n} · ${f2(x.avg_r)}R`).join("\n")}
        className={f.stability === 1 ? "pos" : f.folds && f.stability === f.folds.length ? "warn" : ""}>
        {f.stability != null ? `${f.stability}/${f.folds?.length}` : "–"}</td>
      <td title={t("Out-of-sample average R of ALL parameter sets of this family: if only the chosen one is good, it was probably luck")}>{f2(f.oos_all_avg_r)}</td>
      <td>{reg("trend")}</td><td>{reg("range")}</td>
      <td title={f.placebo ? t("Random entries with the same exits: {b}R vs {a}R (p = {p})", { a: f2(f.placebo.real), b: f2(f.placebo.avg_r), p: f.placebo.p.toFixed(3) })
        : t("Only measured when out of sample is positive with enough trades")}
        className={!f.placebo ? "muted" : f.placebo.p <= 0.05 ? "pos" : "neg"}>{f.placebo ? f2(f.placebo.avg_r) : "–"}</td>
      <td><Badge v={f.verdict} why={(f.reasons ?? []).map(reasonText)} /></td>
      <td>{f.verdict === "candidate" ? <LiveButton live={live} sym={sym} iv={iv} fam={f.family} params={f.params} /> : null}</td>
    </tr>
  );
}

/** Strategy lab + the daily monitor: what works on which market, measured honestly. */
export function LabPanel({ onClose, onSymbol }: { onClose: () => void; onSymbol: (sym: string) => void }) {
  const [st, setSt] = useState<LabState | null>(null);
  const [err, setErr] = useState("");
  const [sym, setSym] = useState("");
  const [iv, setIv] = useState("1D");
  const [alerts, setAlerts] = useState<Alert[]>([]);
  const [note, setNote] = useState("");
  useEffect(() => { api.alerts().then(setAlerts).catch(() => {}); }, []);
  const live: Live = {
    has: (s, i, fam, p) => alerts.some((a) => a.kind === "strategy" && a.symbol === s && a.interval === i && a.family === fam
      && sameParams(a.params ?? {}, p)),
    add: (s, i, fam, p) => {
      setErr(""); setNote("");
      api.createAlert({ symbol: s, kind: "strategy", interval: i, family: fam, params: p, action: "auto", repeat: true })
        .then((a) => { setAlerts((x) => [...x, a]); setNote(t("Live alert created: {x}. It fires on bar closes from now on; signals go to MT5 only while Signal out is enabled.", { x: a.name ?? "" })); })
        .catch((e) => setErr(String(e.message ?? e)));
    },
  };
  useEffect(() => {
    api.lab().then(setSt).catch((e) => setErr(String(e.message ?? e)));
    return stream.onEvent((e) => { if (e.type === "lab") setSt(e.state); });
  }, []);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape" && !(e.target instanceof HTMLInputElement)) onClose(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  const conf = (p: Parameters<typeof api.labConfigure>[0]) => api.labConfigure(p).then(setSt).catch((e) => setErr(String(e.message ?? e)));
  const run = () => { setErr(""); api.labRun().then(() => setSt((s) => s && { ...s, running: true })).catch((e) => setErr(String(e.message ?? e))); };
  if (!st) return null;
  const forward = Object.values(st.forward).sort((a, b) => b.promoted_at - a.promoted_at);
  const problems = st.health.problems ?? [];

  return (
    <div className="modal-backdrop" onMouseDown={onClose}>
      <div className="modal lab" onMouseDown={(e) => e.stopPropagation()}>
        <div className="tvlib-head">
          <b>🧪 {t("Research lab")}</b>
          <label className="lab-sched" title={t("Runs once a day while the app is open, and sends the summary to Telegram / Discord if set up")}>
            <input type="checkbox" checked={st.enabled} onChange={(e) => conf({ enabled: e.target.checked })} />
            {t("Daily at")}
            <select value={st.hour} onChange={(e) => conf({ hour: +e.target.value })}>
              {Array.from({ length: 24 }, (_, h) => <option key={h} value={h}>{String(h).padStart(2, "0")}:00</option>)}
            </select>
          </label>
          <span className="muted">{st.last_run ? t("last run {x}", { x: new Date(st.last_run * 1000).toLocaleString() }) : t("never run")}</span>
          <button className="chip" disabled={st.running} onClick={run}>{st.running ? <><span className="spinner" /> {t("Running…")}</> : t("Run now")}</button>
          <button className="icon" onClick={onClose} title={t("Close")}>✕</button>
        </div>
        <div className="muted small">{t("Textbook strategies replayed like the MT5 EA, with costs. Walk-forward: the last half of the bars is split into 5 windows and each is traded with the parameters that were best before it, so every out-of-sample trade was chosen blind. A candidate is then followed on new bars with frozen parameters. Research only: nothing is traded, not advice.")}</div>
        {err && <div className="warn">{err}</div>}
        {note && <div className="pos small">✓ {note}</div>}

        <h4>{t("Forward tests")}</h4>
        {forward.length === 0 ? <div className="muted small">{t("None yet: a strategy gets here when it passes out of sample.")}</div> : (
          <table className="lab-table">
            <thead><tr><th>{t("Status")}</th><th>{t("Market")}</th><th>{t("Strategy")}</th><th>{t("Since")}</th>
              <th title={t("When it became a candidate (out of sample)")}>OOS</th><th>{t("Forward")}</th><th>95%</th></tr></thead>
            <tbody>{forward.map((fw) => (
              <tr key={`${fw.symbol}|${fw.interval}|${fw.family}`}>
                <td><Badge v={fw.status} /> {fw.status !== "failed" && <LiveButton live={live} sym={fw.symbol} iv={fw.interval} fam={fw.family} params={fw.params} />}</td>
                <td><button className="link" onClick={() => onSymbol(fw.symbol)}>{short(fw.symbol)}</button> {ivName(fw.interval)}</td>
                <td>{fw.label}</td><td>{day(fw.since)}</td><td><Stat s={fw.oos} /></td>
                <td>{fw.stats ? <Stat s={fw.stats} /> : "0"}{fw.open ? <span className="muted"> +{fw.open} {t("open")}</span> : null}</td>
                <td className="muted">{fw.stats ? `${f2(fw.stats.ci[0])} … ${f2(fw.stats.ci[1])}` : "–"}</td>
              </tr>))}
            </tbody>
          </table>
        )}

        {st.scorecard && <Scorecard sc={st.scorecard} />}

        <h4>{t("Health")}</h4>
        {problems.length === 0 ? <div className="small pos">{st.last_run ? t("All checks OK") : "–"}</div>
          : problems.map((p, i) => <div key={i} className="warn small">⚠ {p}</div>)}
        {Object.entries(st.errors ?? {}).map(([k, e]) => <div key={k} className="warn small">{k}: {e}</div>)}

        <h4>{t("Results")}</h4>
        {st.watch.map((w) => {
          const k = `${w.symbol}|${w.interval}`, r = st.results[k];
          return (
            <div key={k} className="lab-block">
              <div className="lab-block-head">
                <button className="link" onClick={() => onSymbol(w.symbol)}><b>{short(w.symbol)}</b></button> {ivName(w.interval)}
                {r && <span className="muted">{t("{n} bars {a} – {b}, walk-forward from {c} · {m} parameter sets", { n: r.bars, a: day(r.from), b: day(r.to), c: day(r.split), m: r.configs })}
                  {" · "}<span className={r.cost_src?.startsWith("measured") ? "pos" : ""} title={t("Round-trip cost per trade in price units: spread + 2 × slippage measured from your MT5 reports (5+ needed), else 2 ticks")}>
                    {t("cost {x}", { x: +r.cost.toFixed(6) })} ({r.cost_src ?? "2 ticks"})</span></span>}
                <button className="icon" title={t("Remove")} onClick={() => conf({ watch: st.watch.filter((x) => x !== w) })}>✕</button>
              </div>
              {!r ? <div className="muted small">{t("Not run yet")}</div> : (
                <table className="lab-table">
                  <thead><tr><th>{t("Parameters for live use")}</th><th title={t("trades · average R of the final parameters on all bars (fitted, optimistic)")}>{t("In sample")}</th>
                    <th title={t("trades · average R of the walk-forward windows: each window traded with parameters chosen before it")}>{t("Out of sample")}</th><th>95%</th><th>PF</th>
                    <th title={t("Different parameter sets the walk-forward windows picked (hover a row for each window). 1 = stable; one per window = the choice is noise")}>{t("Stable")}</th>
                    <th>{t("All sets")}</th><th>{t("Trend")}</th><th>{t("Range")}</th>
                    <th title={t("Average R of the same out-of-sample trades entered at random bars: the signal must beat it")}>{t("Random")}</th><th /><th /></tr></thead>
                  <tbody>{r.families.map((f) => <FamilyRow key={f.family} f={f} sym={w.symbol} iv={w.interval} live={live} />)}</tbody>
                </table>
              )}
            </div>
          );
        })}
        <form className="lab-add" onSubmit={(e) => { e.preventDefault(); if (sym.trim()) { conf({ watch: [...st.watch, { symbol: sym.trim(), interval: iv }] }); setSym(""); } }}>
          <input value={sym} onChange={(e) => setSym(e.target.value)} placeholder={t("Symbol, e.g. CME_MINI:ES1! or OANDA:XAUUSD")} />
          <select value={iv} onChange={(e) => setIv(e.target.value)}>{IVS.map((x) => <option key={x} value={x}>{ivName(x)}</option>)}</select>
          <button className="chip" type="submit">{t("Add")}</button>
        </form>

        {st.log.length > 0 && (
          <details>
            <summary className="muted small">{t("Daily summaries ({n})", { n: st.log.length })}</summary>
            {st.log.map((l) => <pre key={l.at} className="lab-log">{l.text}</pre>)}
          </details>
        )}
      </div>
    </div>
  );
}
