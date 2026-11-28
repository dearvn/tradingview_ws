import { useEffect, useRef, useState } from "react";
import { api, type SearchItem } from "./api";
import { load } from "./storage";
import { t } from "./i18n";

const it = (id: string, description: string, type: string, exchange: string): SearchItem => ({ id, description, type, exchange });
const POPULAR: SearchItem[] = [
  it("CME_MINI:ES1!", "E-mini S&P 500 Futures", "futures", "CME"),
  it("CME_MINI:NQ1!", "E-mini Nasdaq-100 Futures", "futures", "CME"),
  it("CBOT_MINI:YM1!", "E-mini Dow Futures", "futures", "CBOT"),
  it("CME_MINI:RTY1!", "E-mini Russell 2000 Futures", "futures", "CME"),
  it("COMEX:GC1!", "Gold Futures", "futures", "COMEX"),
  it("NYMEX:CL1!", "Crude Oil Futures", "futures", "NYMEX"),
  it("CME:6E1!", "Euro FX Futures", "futures", "CME"),
  it("CBOT:ZN1!", "10-Year T-Note Futures", "futures", "CBOT"),
  it("AMEX:SPY", "SPDR S&P 500 ETF", "stock", "NYSE Arca"),
  it("NASDAQ:QQQ", "Invesco QQQ Trust", "stock", "NASDAQ"),
  it("NASDAQ:NVDA", "NVIDIA", "stock", "NASDAQ"),
  it("NASDAQ:AAPL", "Apple", "stock", "NASDAQ"),
  it("NASDAQ:TSLA", "Tesla", "stock", "NASDAQ"),
  it("NASDAQ:MSFT", "Microsoft", "stock", "NASDAQ"),
  it("NASDAQ:AMZN", "Amazon", "stock", "NASDAQ"),
  it("NASDAQ:META", "Meta Platforms", "stock", "NASDAQ"),
  it("BINANCE:BTCUSDT", "Bitcoin / TetherUS", "crypto", "Binance"),
  it("BINANCE:ETHUSDT", "Ethereum / TetherUS", "crypto", "Binance"),
  it("BINANCE:SOLUSDT", "Solana / TetherUS", "crypto", "Binance"),
  it("BINANCE:XRPUSDT", "XRP / TetherUS", "crypto", "Binance"),
  it("FX:EURUSD", "Euro / US Dollar", "forex", "FXCM"),
  it("FX:GBPUSD", "British Pound / US Dollar", "forex", "FXCM"),
  it("FX:USDJPY", "US Dollar / Japanese Yen", "forex", "FXCM"),
  it("OANDA:XAUUSD", "Gold Spot / US Dollar", "forex", "OANDA"),
  it("SP:SPX", "S&P 500 Index", "index", "S&P"),
  it("NASDAQ:NDX", "Nasdaq 100 Index", "index", "NASDAQ"),
  it("DJ:DJI", "Dow Jones Industrial Average", "index", "DJ"),
  it("CBOE:VIX", "CBOE Volatility Index", "index", "CBOE"),
  it("TVC:DXY", "US Dollar Index", "index", "TVC"),
  it("CAPITALCOM:US500", "US 500", "cfd", "Capital.com"),
  it("CAPITALCOM:US100", "US Tech 100", "cfd", "Capital.com"),
  it("CAPITALCOM:GOLD", "Gold", "cfd", "Capital.com"),
];

const TYPES = [
  ["", "All"], ["futures", "Futures"], ["stock", "Stock"], ["crypto", "Crypto"],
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
    ? (type
      ? POPULAR.filter((p) => p.type === type)
      : [...recent.map((id) => POPULAR.find((p) => p.id === id) ?? it(id, "", "", "")),
         ...POPULAR.filter((p) => !recent.includes(p.id) && ["CME_MINI:ES1!", "CME_MINI:NQ1!", "COMEX:GC1!", "NYMEX:CL1!", "AMEX:SPY", "NASDAQ:QQQ", "NASDAQ:NVDA", "BINANCE:BTCUSDT", "CBOE:VIX"].includes(p.id))])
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
          placeholder={t('Search: ES, NQ, AAPL, BTCUSDT or an id like "CME_MINI:ES1!"')} />
        <div className="chips">
          {TYPES.map(([v, label]) => (
            <button key={v} className={type === v ? "chip on" : "chip"}
              onClick={() => { setType(v); setActive(0); input.current?.focus(); }}>{label}</button>
          ))}
        </div>
        {err && <div className="err">{err}</div>}
        {empty && <div className="section">{type ? t("Popular · {type} — type to search more", { type: t(TYPES.find((x) => x[0] === type)?.[1] ?? "") }) : recent.length ? t("Recent · Popular") : t("Popular")}</div>}
        {!empty && !items.length && !err && <div className="section">{t("No results for “{q}”", { q })}</div>}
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
