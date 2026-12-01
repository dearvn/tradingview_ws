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
export type AlertKind = "price" | "range" | "trend" | "ema_cross" | "study";
/** Study alert condition: `col` = plot column in the spec (1-based). */
export type StudyCond = { col: number; op: "signal" | "cross" | "cross_up" | "cross_down"; ref?: "close" | "value"; value?: number; title?: string };
export type TrendLine = { t1: number; p1: number; t2: number; p2: number; extend: boolean };
export type Alert = {
  id: string; symbol: string; kind: AlertKind; price: number; price2?: number; op: AlertOp; note: string;
  repeat: boolean; active: boolean; created: number; triggered_at: number | null; trigger_count: number;
  line?: TrendLine; interval?: string; fast?: number; slow?: number; direction?: "up" | "down" | "any";
  drawing_id?: string | null;
  study?: { id: string; version: string; inputs: Record<string, unknown> }; cond?: StudyCond; name?: string;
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
/** Repaint check of a Pine study (server/studywatch.py). */
export type RepaintPlot = { col: number; title: string; kind: string; hidden: boolean; checked: number; changed: number;
  examples: [number, number | null, number | null][] };
export type RepaintCheck = {
  id: string; symbol: string; interval: string; name: string; study: { id: string; version: string; inputs: Record<string, unknown> };
  state: "running" | "done" | "error" | "stopped"; error: string | null; started: number; bars: number; target: number;
  watcher: string; comparing: boolean; verdict: "pending" | "clean" | "intrabar" | "repaints";
  signals_changed: number; values_changed: number; flicker: { col: number; title: string | null; count: number }[];
  compared_at: number | null; plots: RepaintPlot[];
};
/** A member of an invite-only script. expiration null = never expires. */
export type Member = { username: string; userpic: string | null; created: string | null; expiration: string | null };
export type NotifyPatch = { telegram_bot_token?: string; telegram_chat_id?: string; discord_webhook_url?: string };

// ---------------------------------------------------------------- the user's own TradingView content
/** A Pine study on a pane: private (USER;…), invite-only/published (PUB;…) or built-in (STD;…). */
export type StudyRef = { uid: string; id: string; version: string; name: string; inputs: Record<string, unknown>; hidden?: boolean };
export type StudyPlot = {
  id: string; col: number; title: string; hidden: boolean;
  kind: "line" | "histogram" | "area" | "step" | "circles" | "cross" | "columns" | "shape" | "char" | "arrow"
    | "colorer" | "bar_colorer" | "bg_colorer" | "alert" | "other";
  color?: string; width?: number; dashed?: boolean; base?: number;
  shape?: string; location?: string; text?: string; char?: string; textColor?: string;
  target?: string; colors?: Record<string, string>; type?: string;
};
export type StudySpec = { title: string; overlay: boolean; plots: StudyPlot[]; unsupported: string[]; graphics: string[]; rgb?: boolean };
/** Pine drawings (label/box/line/table), already mapped to time + CSS colors by the server. */
export type StudyLabel = { id: number; t: number; y: number; yl: string; text: string; style: string; size: string;
  color: string | null; textColor: string | null; align: string; tooltip: string };
export type StudyBox = { id: number; t1: number; t2: number; y1: number; y2: number; border: string | null; bg: string | null;
  width: number; style: string; extend: string; text: string; textColor: string | null; textSize: string; valign: string; halign: string };
export type StudyLine = { id: number; t1: number; y1: number; t2: number; y2: number; color: string | null; width: number; style: string; extend: string };
export type StudyTableCell = { row: number; col: number; text: string; color: string | null; bg: string | null; halign: string; valign: string;
  size: string; width: number | null; height: number | null; colspan: number; rowspan: number; tooltip: string };
export type StudyTable = { id: number; pos: string; rows: number; cols: number; bg: string | null; frame: string | null; frameWidth: number;
  border: string | null; borderWidth: number; cells: StudyTableCell[] };
export type StudyGraphics = { labels: StudyLabel[]; boxes: StudyBox[]; lines: StudyLine[]; tables: StudyTable[]; skipped: Record<string, number> };
export type StudyInput = { id: string; name: string; type: string; value: unknown; options?: unknown[]; min?: number; max?: number; step?: number };
/** [time, plot values in spec column order (null = na)] */
export type StudyRow = (number | null)[];
export type TvScript = { id: string; name: string; version: string; kind: string; access: string | null; source: "saved" | "published" };
export type TvLayoutItem = { id: number; url: string; name: string; symbol: string; interval: string; modified: number | null };
export type TvLayoutChart = { symbol: string; interval: string; style: number | null; chart_id: string | null;
  studies: { id: string; version: string; inputs: Record<string, unknown>; title: string; visible: boolean }[]; skipped: string[] };
export type TvLayout = { name: string; layout: string; charts: TvLayoutChart[] };

export type StreamState = "connecting" | "connected" | "reconnecting" | "auth_error" | "stopped";
export type Msg =
  | { type: "history" | "bar"; key: string; bars: Bar[] }
  | { type: "quote"; key: string; quote: Quote }
  | { type: "status"; key: string; state: StreamState; detail: string }
  | { type: "error"; key: string; message: string }
  | { type: "study_meta"; key: string; spec: StudySpec; inputs: StudyInput[] }
  | { type: "study_history" | "study_update"; key: string; rows: StudyRow[] }
  | { type: "study_graphics"; key: string; graphics: StudyGraphics };

/** Server-wide events (not tied to a subscription). */
export type ServerEvent =
  | { type: "alerts"; symbol: string; alerts: Alert[] }
  | { type: "alert_fired"; alert: Alert; price: number; text: string }
  | { type: "drawings"; symbol: string; drawings: unknown[]; client: string }
  | { type: "pro"; status: ProStatus }
  | { type: "repaint"; check: RepaintCheck };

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
  tvScripts: () => getJson<TvScript[]>("/api/tv/scripts"),
  tvLayouts: () => getJson<TvLayoutItem[]>("/api/tv/layouts"),
  members: (pineId: string) => getJson<Member[]>(`/api/tv/members?pine_id=${encodeURIComponent(pineId)}`),
  setMember: (pineId: string, username: string, expiration: string | null) =>
    send<Member>("PUT", `/api/tv/members?pine_id=${encodeURIComponent(pineId)}`, { username, expiration }),
  removeMember: (pineId: string, username: string) =>
    send<{ ok: boolean }>("DELETE", `/api/tv/members?pine_id=${encodeURIComponent(pineId)}&username=${encodeURIComponent(username)}`),
  repaintChecks: () => getJson<RepaintCheck[]>("/api/repaint"),
  startRepaint: (b: { symbol: string; interval: string; study: StudyRef | RepaintCheck["study"]; name: string; bars: number }) =>
    send<RepaintCheck>("POST", "/api/repaint", { ...b, study: { id: b.study.id, version: b.study.version, inputs: b.study.inputs } }),
  removeRepaint: (id: string) => send<{ ok: boolean }>("DELETE", `/api/repaint/${id}`),
  tvLayout: (url: string) => getJson<TvLayout>(`/api/tv/layouts/${encodeURIComponent(url)}`),
  chain: (symbol: string, expiration: number, price?: number, widthPct = 5) =>
    getJson<{ underlying: string; rows: ChainRow[] }>(
      `/api/options/chain?symbol=${encodeURIComponent(symbol)}&expiration=${expiration}` +
      (price ? `&price=${price}&width_pct=${widthPct}` : "")),
};

export const barsKey = (symbol: string, interval: string) => `bars|${symbol}|${interval}`;
export const quoteKey = (symbol: string) => `quote|${symbol}|`;
const stable = (o: Record<string, unknown>) => JSON.stringify(Object.keys(o).sort().map((k) => [k, o[k]]));
/** FNV-1a: short fingerprint of the inputs (keys must stay short - the server caps them at 300 chars). */
function fnv(s: string) {
  let h = 0x811c9dc5;
  for (let i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 0x01000193); }
  return (h >>> 0).toString(36);
}
/** Client-side name of a study subscription (the server maps it to its own hub). */
export const studyKey = (symbol: string, interval: string, s: StudyRef) =>
  `study|${s.uid}|${symbol}|${interval}|${s.id}|${s.version}|${fnv(stable(s.inputs))}`; // per pane: each pane gets its own replay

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
