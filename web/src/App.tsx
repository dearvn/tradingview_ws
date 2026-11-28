import { useEffect, useState } from "react";
import { api, stream, type Session } from "./api";
import { ChartView } from "./ChartView";
import { load, save } from "./storage";

export function App() {
  const [symbol, setSymbol] = useState<string>(() => load("symbol", "CME_MINI:ES1!"));
  const [interval, setInterval_] = useState<string>(() => load("interval", "5"));
  const [history, setHistory] = useState<string[]>([]);
  const [session, setSession] = useState<Session | null>(null);
  const [connected, setConnected] = useState(false);

  useEffect(() => {
    save("symbol", symbol);
    save("recentSymbols", [symbol, ...load<string[]>("recentSymbols", []).filter((s) => s !== symbol)].slice(0, 8));
    document.title = `${symbol} · TV Realtime`;
  }, [symbol]);
  useEffect(() => { save("interval", interval); }, [interval]);
  useEffect(() => stream.onStatus(setConnected), []);
  useEffect(() => {
    const run = () => api.session().then(setSession).catch((e) => setSession({ logged_in: false, error: String(e) }));
    run();
    const t = setInterval(run, 5 * 60000);
    return () => clearInterval(t);
  }, []);

  const pick = (s: string) => {
    if (s === symbol) return;
    setHistory((h) => [...h, symbol].slice(-20));
    setSymbol(s);
  };
  const back = history.length
    ? () => { setSymbol(history[history.length - 1]); setHistory((h) => h.slice(0, -1)); }
    : null;

  return (
    <ChartView symbol={symbol} interval={interval} onSymbol={pick} onInterval={setInterval_}
      onBack={back} session={session} connected={connected} />
  );
}
