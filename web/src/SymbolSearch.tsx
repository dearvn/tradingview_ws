import { useEffect, useRef, useState } from "react";
import { api, type SearchItem } from "./api";
import { load } from "./storage";

const POPULAR: SearchItem[] = [
  { id: "CME_MINI:ES1!", description: "E-mini S&P 500 Futures", type: "futures", exchange: "CME" },
  { id: "CME_MINI:NQ1!", description: "E-mini Nasdaq-100 Futures", type: "futures", exchange: "CME" },
  { id: "CBOT_MINI:YM1!", description: "E-mini Dow Futures", type: "futures", exchange: "CBOT" },
  { id: "CME_MINI:RTY1!", description: "E-mini Russell 2000 Futures", type: "futures", exchange: "CME" },
  { id: "COMEX:GC1!", description: "Gold Futures", type: "futures", exchange: "COMEX" },
  { id: "NYMEX:CL1!", description: "Crude Oil Futures", type: "futures", exchange: "NYMEX" },
  { id: "AMEX:SPY", description: "SPDR S&P 500 ETF", type: "fund", exchange: "NYSE Arca" },
  { id: "NASDAQ:QQQ", description: "Invesco QQQ Trust", type: "fund", exchange: "NASDAQ" },
  { id: "BINANCE:BTCUSDT", description: "Bitcoin / TetherUS", type: "spot", exchange: "Binance" },
];

const TYPES = [
  ["", "Tất cả"], ["futures", "Futures"], ["stock", "Stock"], ["crypto", "Crypto"],
  ["forex", "Forex"], ["index", "Index"], ["cfd", "CFD"],
] as const;

export function SymbolSearch({ initial, onPick, onClose }: {
  initial: string; onPick: (id: string) => void; onClose: () => void;
}) {
  const [q, setQ] = useState(initial);
  const [type, setType] = useState("");
  const [items, setItems] = useState<SearchItem[]>([]);
  const [active, setActive] = useState(0);
  const [err, setErr] = useState("");
  const input = useRef<HTMLInputElement>(null);

  useEffect(() => { input.current?.focus(); }, []);

  useEffect(() => {
    if (!q.trim()) { setItems([]); return; }
    const t = setTimeout(() => {
      api.search(q.trim(), type).then((r) => { setItems(r); setActive(0); setErr(""); })
        .catch((e) => setErr(String(e)));
    }, 200);
    return () => clearTimeout(t);
  }, [q, type]);

  const pick = (id: string) => { onPick(id); onClose(); };
  const recent = load<string[]>("recentSymbols", []);
  const empty = !q.trim();
  const shown: SearchItem[] = empty
    ? [...recent.map((id) => POPULAR.find((p) => p.id === id) ?? { id, description: "", type: "", exchange: "" }),
       ...POPULAR.filter((p) => !recent.includes(p.id))]
    : items;

  const onKey = (e: React.KeyboardEvent) => {
    if (e.key === "Escape") onClose();
    else if (e.key === "ArrowDown") { e.preventDefault(); setActive((a) => Math.min(a + 1, shown.length - 1)); }
    else if (e.key === "ArrowUp") { e.preventDefault(); setActive((a) => Math.max(a - 1, 0)); }
    else if (e.key === "Enter") {
      if (shown[active]) pick(shown[active].id);
      else if (q.includes(":")) pick(q.trim().toUpperCase());
    }
  };

  return (
    <div className="modal-backdrop" onMouseDown={onClose}>
      <div className="modal search" onMouseDown={(e) => e.stopPropagation()}>
        <input ref={input} value={q} onChange={(e) => setQ(e.target.value)} onKeyDown={onKey}
          placeholder='Tìm mã: ES, NQ, AAPL, BTCUSDT hoặc nhập id "CME_MINI:ES1!"' />
        <div className="chips">
          {TYPES.map(([v, label]) => (
            <button key={v} className={type === v ? "chip on" : "chip"} onClick={() => setType(v)}>{label}</button>
          ))}
        </div>
        {err && <div className="err">{err}</div>}
        {empty && <div className="section">{recent.length ? "Gần đây · Phổ biến" : "Phổ biến"}</div>}
        <ul>
          {shown.map((it, i) => (
            <li key={it.id + i} className={i === active ? "active" : ""} onMouseEnter={() => setActive(i)}
              onClick={() => pick(it.id)}>
              <b>{it.id}</b><span>{it.description}</span><em>{[it.type, it.exchange].filter(Boolean).join(" · ")}</em>
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}
