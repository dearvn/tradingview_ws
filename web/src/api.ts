export type Bar = { time: number; open: number; high: number; low: number; close: number; volume: number };

export type Quote = {
  lp?: number; lp_time?: number; ch?: number; chp?: number; bid?: number; ask?: number;
  volume?: number; update_mode?: string; current_session?: string; description?: string;
  exchange?: string; type?: string; pricescale?: number; minmov?: number;
  currency_code?: string; short_name?: string; symbol?: string; received_at?: number;
  prev_close_price?: number; has_settlement?: boolean;
};

export type SearchItem = { id: string; description: string; type: string; exchange: string };

export type OptionSide = {
  symbol: string; bid: number | null; ask: number | null; theoPrice: number | null;
  iv: number | null; delta: number | null; gamma: number | null; theta: number | null;
  vega: number | null; rho: number | null;
};
export type ChainRow = { expiration: number; root: string; strike: number; call?: OptionSide; put?: OptionSide };

export type Session = { logged_in: boolean; username?: string; pro_plan?: string; error?: string };

type Msg =
  | { type: "history" | "bar"; key: string; bars: Bar[] }
  | { type: "quote"; key: string; quote: Quote }
  | { type: "error"; key: string; message: string };

type Handler = (m: Msg) => void;

async function getJson<T>(url: string): Promise<T> {
  const r = await fetch(url);
  if (!r.ok) throw new Error(`${r.status} ${await r.text()}`);
  return r.json();
}

export const api = {
  session: () => getJson<Session>("/api/session"),
  search: (q: string, type = "") =>
    getJson<SearchItem[]>(`/api/search?q=${encodeURIComponent(q)}&type=${type}`),
  expirations: (symbol: string) =>
    getJson<{ underlying: string; expirations: { expiration: number; count: number }[] }>(
      `/api/options/expirations?symbol=${encodeURIComponent(symbol)}`),
  ta: (symbol: string) =>
    getJson<Record<string, { All: number | null; MA: number | null; Other: number | null }>>(
      `/api/ta?symbol=${encodeURIComponent(symbol)}`),
  chain: (symbol: string, expiration: number, price?: number, widthPct = 5) =>
    getJson<{ underlying: string; rows: ChainRow[] }>(
      `/api/options/chain?symbol=${encodeURIComponent(symbol)}&expiration=${expiration}` +
      (price ? `&price=${price}&width_pct=${widthPct}` : "")),
};

export const barsKey = (symbol: string, interval: string) => `bars|${symbol}|${interval}`;
export const quoteKey = (symbol: string) => `quote|${symbol}|`;

/** One browser websocket, auto-reconnect, re-subscribes everything on reconnect. */
class Stream {
  private ws: WebSocket | null = null;
  private subs = new Map<string, { payload: object; handlers: Set<Handler> }>();
  private statusHandlers = new Set<(s: boolean) => void>();
  connected = false;

  private connect() {
    const proto = location.protocol === "https:" ? "wss" : "ws";
    const ws = new WebSocket(`${proto}://${location.host}/ws`);
    this.ws = ws;
    ws.onopen = () => {
      this.setStatus(true);
      for (const s of this.subs.values()) ws.send(JSON.stringify(s.payload));
    };
    ws.onmessage = (e) => {
      const m = JSON.parse(e.data) as Msg;
      this.subs.get(m.key)?.handlers.forEach((h) => h(m));
    };
    ws.onclose = () => {
      this.setStatus(false);
      this.ws = null;
      setTimeout(() => this.connect(), 1500);
    };
  }

  private setStatus(s: boolean) {
    this.connected = s;
    this.statusHandlers.forEach((h) => h(s));
  }

  onStatus(h: (s: boolean) => void) {
    this.statusHandlers.add(h);
    return () => { this.statusHandlers.delete(h); };
  }

  private send(o: object) {
    if (this.ws?.readyState === WebSocket.OPEN) this.ws.send(JSON.stringify(o));
  }

  /** Ask the server for `count` older bars of a bars subscription. */
  more(key: string, count = 500) {
    this.send({ op: "more", key, count });
  }

  subscribe(key: string, payload: object, h: Handler) {
    if (!this.ws) this.connect();
    let s = this.subs.get(key);
    if (!s) {
      s = { payload: { op: "sub", ...payload }, handlers: new Set() };
      this.subs.set(key, s);
      this.send(s.payload);
    }
    s.handlers.add(h);
    return () => {
      const cur = this.subs.get(key);
      if (!cur) return;
      cur.handlers.delete(h);
      if (cur.handlers.size === 0) {
        this.subs.delete(key);
        this.send({ op: "unsub", key });
      }
    };
  }
}

export const stream = new Stream();
