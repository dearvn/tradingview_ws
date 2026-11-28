import { useEffect, useMemo, useRef, useState } from "react";
import { api, type ChainRow } from "./api";
import { expectedMove } from "./indicators";

export const expDate = (e: number) => {
  const s = String(e);
  return new Date(Date.UTC(+s.slice(0, 4), +s.slice(4, 6) - 1, +s.slice(6, 8), 21));
};
export const dte = (e: number) => (expDate(e).getTime() - Date.now()) / 86400000;
const fmtExp = (e: number) => {
  const d = expDate(e);
  return `${d.getUTCDate().toString().padStart(2, "0")}/${(d.getUTCMonth() + 1).toString().padStart(2, "0")}/${d.getUTCFullYear() % 100}`;
};

export type OptionsState = ReturnType<typeof useOptions>;

/** Loads expirations + chain for the chart symbol; refreshes chain every 30s. */
export function useOptions(symbol: string, enabled: boolean, price: number | undefined) {
  const [underlying, setUnderlying] = useState("");
  const [exps, setExps] = useState<{ expiration: number; count: number }[]>([]);
  const [exp, setExp] = useState<number | null>(null);
  const [rows, setRows] = useState<ChainRow[]>([]);
  const [root, setRoot] = useState<string>("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [width, setWidth] = useState(4);
  const roundedPrice = price ? Number(price.toPrecision(3)) : undefined; // avoid refetch every tick

  useEffect(() => {
    setExps([]); setExp(null); setRows([]); setError(""); setUnderlying("");
    if (!enabled) return;
    let alive = true;
    api.expirations(symbol).then((r) => {
      if (!alive) return;
      setUnderlying(r.underlying);
      const future = r.expirations.filter((e) => dte(e.expiration) > 0);
      setExps(future);
      if (!future.length) setError("Không có options cho mã này");
      else setExp(future[0].expiration);
    }).catch((e) => alive && setError(String(e)));
    return () => { alive = false; };
  }, [symbol, enabled]);

  useEffect(() => {
    if (!enabled || !exp) return;
    let alive = true;
    const run = () => {
      setLoading(true);
      api.chain(symbol, exp, roundedPrice, width).then((r) => {
        if (!alive) return;
        setRows(r.rows); setError("");
      }).catch((e) => alive && setError(String(e))).finally(() => alive && setLoading(false));
    };
    run();
    const t = setInterval(run, 30000);
    return () => { alive = false; clearInterval(t); };
  }, [symbol, enabled, exp, roundedPrice, width]);

  const roots = useMemo(() => {
    const m = new Map<string, number>();
    rows.forEach((r) => m.set(r.root, (m.get(r.root) ?? 0) + 1));
    return [...m.entries()].sort((a, b) => b[1] - a[1]).map(([r]) => r);
  }, [rows]);
  const activeRoot = roots.includes(root) ? root : roots[0] ?? "";
  const chain = useMemo(() => rows.filter((r) => r.root === activeRoot), [rows, activeRoot]);

  const atm = useMemo(() => {
    if (!price || !chain.length) return null;
    return chain.reduce((best, r) => (Math.abs(r.strike - price) < Math.abs(best.strike - price) ? r : best));
  }, [chain, price]);

  const atmIv = atm ? avg(atm.call?.iv, atm.put?.iv) : null;
  const em = price && atmIv && exp ? expectedMove(price, atmIv, dte(exp)) : null;

  return { underlying, exps, exp, setExp, chain, roots, root: activeRoot, setRoot, atm, atmIv, em,
    error, loading, width, setWidth };
}

function avg(a?: number | null, b?: number | null) {
  const v = [a, b].filter((x): x is number => typeof x === "number" && x > 0);
  return v.length ? v.reduce((s, x) => s + x, 0) / v.length : null;
}

const n = (v: number | null | undefined, d = 2) => (v === null || v === undefined ? "–" : v.toFixed(d));
const pct = (v: number | null | undefined) => (v === null || v === undefined ? "–" : (v * 100).toFixed(1) + "%");

export function OptionsPanel({ o, price, onPickContract, onClose }: {
  o: OptionsState; price?: number; onPickContract: (symbol: string) => void; onClose: () => void;
}) {
  const atmRow = useRef<HTMLTableRowElement>(null);
  const atmStrike = o.atm?.strike;
  useEffect(() => { atmRow.current?.scrollIntoView({ block: "center" }); }, [o.exp, o.root, atmStrike]);
  return (
    <div className="panel options-panel" onMouseDown={(e) => e.stopPropagation()}>
      <div className="panel-head">
        <b>Options</b>
        <span className="muted">{o.underlying}</span>
        <button className="icon" onClick={onClose} title="Đóng (O)">✕</button>
      </div>
      <div className="panel-row">
        <select value={o.exp ?? ""} onChange={(e) => o.setExp(Number(e.target.value))}>
          {o.exps.map((e) => (
            <option key={e.expiration} value={e.expiration}>
              {fmtExp(e.expiration)} · {Math.max(0, dte(e.expiration)).toFixed(1)}d
            </option>
          ))}
        </select>
        {o.roots.length > 1 && (
          <select value={o.root} onChange={(e) => o.setRoot(e.target.value)} title="Series">
            {o.roots.map((r) => <option key={r} value={r}>{r}</option>)}
          </select>
        )}
        <select value={o.width} onChange={(e) => o.setWidth(Number(e.target.value))} title="Khoảng strike quanh giá">
          {[1, 2, 4, 8, 15].map((w) => <option key={w} value={w}>±{w}%</option>)}
        </select>
        {o.loading && <span className="muted">…</span>}
      </div>
      {o.atmIv && o.em && price ? (
        <div className="panel-row stats">
          <span>ATM IV <b>{pct(o.atmIv)}</b></span>
          <span>Expected move <b>±{o.em.toFixed(2)}</b> ({((o.em / price) * 100).toFixed(2)}%)</span>
        </div>
      ) : null}
      {o.error && <div className="err">{o.error}</div>}
      <div className="chain">
        <table>
          <thead>
            <tr><th>Δ</th><th>IV</th><th>Bid</th><th>Ask</th><th className="k">Strike</th><th>Bid</th><th>Ask</th><th>IV</th><th>Δ</th></tr>
            <tr className="sub"><th colSpan={4}>CALL</th><th /><th colSpan={4}>PUT</th></tr>
          </thead>
          <tbody>
            {[...o.chain].reverse().map((r) => {
              const itmCall = price !== undefined && r.strike < price;
              const isAtm = o.atm?.strike === r.strike;
              return (
                <tr key={r.strike} ref={isAtm ? atmRow : undefined} className={isAtm ? "atm" : ""}>
                  <Side s={r.call} itm={itmCall} onPick={onPickContract} />
                  <td className="k">{r.strike}</td>
                  <Side s={r.put} itm={!itmCall} onPick={onPickContract} reverse />
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <div className="muted small">Click vào giá để mở chart hợp đồng. Δ/IV từ TradingView scanner.</div>
    </div>
  );
}

function Side({ s, itm, onPick, reverse }: {
  s?: ChainRow["call"]; itm: boolean; onPick: (sym: string) => void; reverse?: boolean;
}) {
  const cls = itm ? "itm" : "";
  const open = () => s && onPick(s.symbol);
  const cells = [
    <td key="d" className={cls}>{n(s?.delta)}</td>,
    <td key="iv" className={cls}>{pct(s?.iv)}</td>,
    <td key="b" className={`px ${cls}`} onClick={open}>{n(s?.bid)}</td>,
    <td key="a" className={`px ${cls}`} onClick={open}>{n(s?.ask)}</td>,
  ];
  return <>{reverse ? cells.reverse() : cells}</>;
}
