import { useEffect, useRef, useState } from "react";
import { api, type SearchItem } from "./api";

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

  const onKey = (e: React.KeyboardEvent) => {
    if (e.key === "Escape") onClose();
    else if (e.key === "ArrowDown") { e.preventDefault(); setActive((a) => Math.min(a + 1, items.length - 1)); }
    else if (e.key === "ArrowUp") { e.preventDefault(); setActive((a) => Math.max(a - 1, 0)); }
    else if (e.key === "Enter") {
      if (items[active]) pick(items[active].id);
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
        <ul>
          {items.map((it, i) => (
            <li key={it.id + i} className={i === active ? "active" : ""} onMouseEnter={() => setActive(i)}
              onClick={() => pick(it.id)}>
              <b>{it.id}</b><span>{it.description}</span><em>{it.type} · {it.exchange}</em>
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}
