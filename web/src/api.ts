export type Bar = { time: number; open: number; high: number; low: number; close: number; volume: number };

export type Quote = {
  lp?: number; lp_time?: number; ch?: number; chp?: number; bid?: number; ask?: number;
  volume?: number; update_mode?: string; current_session?: string; description?: string;
  exchange?: string; type?: string; pricescale?: number; minmov?: number;
  currency_code?: string; short_name?: string; symbol?: string; received_at?: number;
  prev_close_price?: number; has_settlement?: boolean; timezone?: string;
};

export type SearchItem = { id: string; description: string; type: string; exchange: string };

export type OptionSide = {
  symbol: string; bid: number | null; ask: number | null; theoPrice: number | null;
  iv: number | null; delta: number | null; gamma: number | null; theta: number | null;
  vega: number | null; rho: number | null;
};
export type ChainRow = { expiration: number; root: string; strike: number; call?: OptionSide; put?: OptionSide };

export type AlertOp = "cross" | "above" | "below" | "exit";
export type AlertKind = "price" | "range" | "trend" | "ema_cross";
export type TrendLine = { t1: number; p1: number; t2: number; p2: number; extend: boolean };
export type Alert = {
  id: string; symbol: string; kind: AlertKind; price: number; price2?: number; op: AlertOp; note: string;
  repeat: boolean; active: boolean; created: number; triggered_at: number | null; trigger_count: number;
  line?: TrendLine; interval?: string; fast?: number; slow?: number; direction?: "up" | "down" | "any";
  drawing_id?: string | null;
};
export type AlertCreate = Partial<Omit<Alert, "id" | "created" | "triggered_at" | "trigger_count" | "active">> & { symbol: string };
export type IVHistory = { points: { ts: number; price: number; iv: number; em: number; dte: number; label: string }[]; rank: number | null; percentile: number | null };
export type Health = {
  uptime: number; session: { ok: boolean; error: string | null };
  hubs: { key: string; state: string; detail: string; subscribers: number; last_data_age: number | null }[];
  iv_history: { tracked: string[]; last_run: number | null; error: string | null }; clients: number;
};
export type EM = { expiration: number; dte: number; atm_strike: number; atm_iv: number; em: number; label: string };

export type Session = { logged_in: boolean; username?: string; pro_plan?: string; is_pro?: boolean; error?: string; warning?: string | null };

/** Secrets are never sent back: only masked hints ("abcd…wxyz") and status. */
export type Settings = {
  tradingview: Session & { configured: boolean; sessionid: string | null; has_sign: boolean };
  notify: {
    telegram: { configured: boolean; bot_token: string | null; chat_id: string | null };
    discord: { configured: boolean; webhook: string | null };
  };
  storage: "keychain" | "credential_manager" | "secret_service" | "file";
  data_dir: string;
};
/** Pro membership (cloud account). The license itself never reaches the browser. */
export type ProStatus = {
  available: boolean; signed_in: boolean; active: boolean;
  name: string | null; plan: string | null; status: string | null; features: string[];
  license_expires: number | null; period_end: number | null;
  pending: { user_code: string; uri: string; expires_in: number } | null;
  error: string | null; account_url: string | null;
  module: { name: string | null; version: string | null; error: string | null; ui: string | null };
};
export type NotifyPatch = { telegram_bot_token?: string; telegram_chat_id?: string; discord_webhook_url?: string };

export type StreamState = "connecting" | "connected" | "reconnecting" | "auth_error" | "stopped";
export type Msg =
  | { type: "history" | "bar"; key: string; bars: Bar[] }
  | { type: "quote"; key: string; quote: Quote }
  | { type: "status"; key: string; state: StreamState; detail: string }
  | { type: "error"; key: string; message: string };

/** Server-wide events (not tied to a subscription). */
export type ServerEvent =
  | { type: "alerts"; symbol: string; alerts: Alert[] }
  | { type: "alert_fired"; alert: Alert; price: number; text: string }
  | { type: "drawings"; symbol: string; drawings: unknown[]; client: string }
  | { type: "pro"; status: ProStatus };

/** Fired when the server answers 401 (no/expired per-launch token cookie). */
export const authEvents = new EventTarget();

type Handler = (m: Msg) => void;

async function getJson<T>(url: string, init?: RequestInit): Promise<T> {
  const r = await fetch(url, { credentials: "same-origin", ...init });
  if (r.status === 401) authEvents.dispatchEvent(new Event("unauthorized"));
  if (!r.ok) {
    let msg = await r.text();
    try { msg = JSON.parse(msg).detail ?? msg; } catch { /* plain text */ }
    throw new Error(msg);
  }
  return r.json();
}
const send = <T,>(method: string, url: string, body?: unknown) =>
  getJson<T>(url, { method, headers: { "Content-Type": "application/json" }, body: body === undefined ? undefined : JSON.stringify(body) });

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
  em: (symbol: string, price: number) =>
    getJson<{ underlying: string; price: number; moves: EM[] }>(
      `/api/options/em?symbol=${encodeURIComponent(symbol)}&price=${price}`),
  alerts: (symbol = "") => getJson<Alert[]>(`/api/alerts?symbol=${encodeURIComponent(symbol)}`),
  createAlert: (a: AlertCreate) => send<Alert>("POST", "/api/alerts", a),
  updateAlert: (id: string, patch: Partial<Pick<Alert, "price" | "price2" | "op" | "note" | "repeat" | "active" | "line" | "direction">>) =>
    send<Alert>("PATCH", `/api/alerts/${id}`, patch),
  deleteAlert: (id: string) => send<{ ok: boolean }>("DELETE", `/api/alerts/${id}`),
  auth: () => getJson<{ required: boolean; ok: boolean }>("/api/auth"),
  login: (token: string) => send<{ ok: boolean }>("POST", "/api/login", { token }),
  health: () => getJson<Health>("/api/health"),
  refreshSession: () => send<Session>("POST", "/api/session/refresh"),
  settings: () => getJson<Settings>("/api/settings"),
  saveSession: (sessionid: string, sessionid_sign: string) => send<Settings>("PUT", "/api/settings/session", { sessionid, sessionid_sign }),
  removeSession: () => send<Settings>("DELETE", "/api/settings/session"),
  saveNotify: (p: NotifyPatch) => send<Settings>("PUT", "/api/settings/notify", p),
  drawings: (symbol: string) => getJson<{ drawings: unknown[]; updated: number | null }>(`/api/drawings?symbol=${encodeURIComponent(symbol)}`),
  saveDrawings: (symbol: string, drawings: unknown[], client: string) =>
    send<{ ok: boolean }>("PUT", `/api/drawings?symbol=${encodeURIComponent(symbol)}`, { drawings, client }),
  ivHistory: (symbol: string, days = 30) => getJson<IVHistory>(`/api/options/iv_history?symbol=${encodeURIComponent(symbol)}&days=${days}`),
  notify: () => getJson<{ telegram: boolean; discord: boolean }>("/api/notify"),
  notifyTest: () => send<{ telegram: boolean; discord: boolean }>("POST", "/api/notify/test"),
  pro: () => getJson<ProStatus>("/api/pro"),
  proLogin: () => send<ProStatus>("POST", "/api/pro/login"),
  proCancel: () => send<ProStatus>("DELETE", "/api/pro/login"),
  proOpen: (page: "account" | "activate") => send<{ url: string }>("POST", "/api/pro/open", { page }),
  proRefresh: () => send<ProStatus>("POST", "/api/pro/refresh"),
  proLogout: () => send<ProStatus>("POST", "/api/pro/logout"),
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
  private eventHandlers = new Set<(e: ServerEvent) => void>();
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
      const m = JSON.parse(e.data);
      if (m.key) this.subs.get(m.key)?.handlers.forEach((h) => h(m as Msg));
      else this.eventHandlers.forEach((h) => h(m as ServerEvent));
    };
    ws.onclose = (e) => {
      this.setStatus(false);
      this.ws = null;
      if (e.code === 4401 || e.code === 4403) { authEvents.dispatchEvent(new Event("unauthorized")); return; }
      setTimeout(() => this.connect(), 1500);
    };
  }

  private setStatus(s: boolean) {
    this.connected = s;
    this.statusHandlers.forEach((h) => h(s));
  }

  onEvent(h: (e: ServerEvent) => void) {
    if (!this.ws) this.connect();
    this.eventHandlers.add(h);
    return () => { this.eventHandlers.delete(h); };
  }

  /** Calls `h` now with the current state (a remounted UI must not assume "disconnected"), then on every change. */
  onStatus(h: (s: boolean) => void) {
    this.statusHandlers.add(h);
    h(this.connected);
    return () => { this.statusHandlers.delete(h); };
  }

  private send(o: object) {
    if (this.ws?.readyState === WebSocket.OPEN) this.ws.send(JSON.stringify(o));
  }

  /** Ask the server for `count` older bars of a bars subscription. */
  more(key: string, count = 500) {
    this.send({ op: "more", key, count });
  }

  /** Reconnect after login. */
  restart() {
    if (this.ws) this.ws.close(); else this.connect();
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

/** The launcher opens `/#t=<token>`: exchange it for the HttpOnly cookie and scrub it from the URL/history. */
export async function loginFromUrl(): Promise<boolean> {
  const m = /(?:^#|&)t=([^&]+)/.exec(location.hash);
  if (!m) return false;
  history.replaceState(null, "", location.pathname + location.search);
  try { await api.login(decodeURIComponent(m[1])); return true; } catch { return false; }
}
