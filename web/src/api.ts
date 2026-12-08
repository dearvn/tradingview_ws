export type Bar = { time: number; open: number; high: number; low: number; close: number; volume: number };

export type Quote = {
  lp?: number; lp_time?: number; ch?: number; chp?: number; bid?: number; ask?: number;
  volume?: number; update_mode?: string; current_session?: string; description?: string;
  exchange?: string; type?: string; pricescale?: number; minmov?: number;
  currency_code?: string; short_name?: string; symbol?: string; received_at?: number;
  prev_close_price?: number; has_settlement?: boolean; timezone?: string; pointvalue?: number;
};

export type SearchItem = { id: string; description: string; type: string; exchange: string };

export type OptionSide = {
  symbol: string; bid: number | null; ask: number | null; theoPrice: number | null;
  iv: number | null; delta: number | null; gamma: number | null; theta: number | null;
  vega: number | null; rho: number | null;
};
export type ChainRow = { expiration: number; root: string; strike: number; call?: OptionSide; put?: OptionSide };

export type AlertOp = "cross" | "above" | "below" | "exit";
export type AlertKind = "price" | "range" | "trend" | "ema_cross" | "study" | "strategy";
/** Study alert condition: `col` = plot column in the spec (1-based). */
export type StudyCond = { col: number; op: "signal" | "cross" | "cross_up" | "cross_down"; ref?: "close" | "value"; value?: number; title?: string };
export type TrendLine = { t1: number; p1: number; t2: number; p2: number; extend: boolean };
export type Alert = {
  id: string; symbol: string; kind: AlertKind; price: number; price2?: number; op: AlertOp; note: string;
  repeat: boolean; active: boolean; created: number; triggered_at: number | null; trigger_count: number;
  line?: TrendLine; interval?: string; fast?: number; slow?: number; direction?: "up" | "down" | "any";
  drawing_id?: string | null; action?: SignalAction | "auto"; expires_s?: number; risk?: Risk | null;
  study?: { id: string; version: string; inputs: Record<string, unknown> }; cond?: StudyCond; name?: string;
  /** kind "strategy" (server/lab.py): its rule set and the position it believes it holds */
  family?: string; params?: Record<string, number | null>; position?: "long" | "short" | "flat";
  /** kind "study": send trade signals although the indicator's repaint check failed (the user confirmed it) */
  allow_repaint?: boolean;
};
export type SlMode = "none" | "points" | "pct" | "plot";
export type TpMode = "none" | "points" | "pct" | "r" | "plot";
/** Stop / target of a buy or sell signal (server/signals.py clean_risk). plot: value = study plot column. */
export type Risk = { sl_mode: SlMode; sl?: number; sl_title?: string; tp_mode: TpMode; tp?: number; tp_title?: string };
/** What a fired alert asks the user's own receiver (EA / NinjaScript / bridge) to do. "none" = notify only. */
export type SignalAction = "none" | "buy" | "sell" | "close_long" | "close_short" | "close_all";
export const SIGNAL_ACTIONS: SignalAction[] = ["none", "buy", "sell", "close_long", "close_short", "close_all"];
/** Webhook body, schema v1 (server/signals.py). */
export type Signal = {
  v: number; id: string; test: boolean; symbol: string; root: string; interval: string | null; action: SignalAction;
  price: number; bar_time: number | null; created_at: number; expires_at: number; data_mode: "realtime" | "delayed" | "unknown";
  source: { alert_id: string | null; kind: string; name: string; desc: string }; plots: Record<string, number>; note: string;
  sl?: number | null; tp?: number | null; price_time?: number;
};
export type ExecStatus = "filled" | "closed" | "dry_run" | "skipped" | "failed" | "expired" | "test" | "nosym" | "no_quote";
/** What the receiver (MT5 EA) did with a signal, read back from tvws/outbox (server/signals.py). */
export type Execution = {
  id: string; status: ExecStatus; reason: string; symbol: string; account: string; dry_run: boolean;
  bid: number | null; ask: number | null; fill_price: number | null; fill_ms: number | null; received_at: number | null;
  volume: number | null; profit: number | null; point: number | null;
  sl?: number | null; tp?: number | null; basis_src?: string;
  metrics: { basis: number | null; spread: number | null; spread_pts: number | null; slippage: number | null;
    slippage_pts: number | null; slippage_money: number | null; receive_s: number | null; fill_s: number | null;
    risk_pts?: number | null; risk_money?: number | null };
};
/** A close of a position the EA opened (EA 1.30+, tvws/outbox/x_<deal>.json), attached to the opening signal. */
export type ExitDeal = {
  ref: string; deal: number; position: number | null; symbol: string; side: "long" | "short" | null; price: number;
  time_ms: number; volume: number | null; profit: number | null; reason: "sl" | "tp" | "so" | "ea" | "manual" | "other";
  comment: string; metrics: { pts: number | null; r: number | null; tv_price: number | null };
};
export type SignalItem = {
  signal: Signal; status: "queued" | "sent" | "partial" | "blocked" | "expired" | "failed"; reason: string | null;
  deliveries: { target: string; attempt: number; at: number; ok: boolean; http_code: number | null; error: string | null }[];
  execution?: Execution | null;
  exits?: ExitDeal[];
};
export type SignalSummary = {
  signals: number; blocked: number; delivered: number; no_report: number; by_status: Partial<Record<ExecStatus, number>>;
  filled: number; avg_slippage_pts: number | null; slippage_money: number; avg_spread_pts: number | null;
  avg_fill_s: number | null; avg_receive_s: number | null; realized_profit: number;
  basis: Record<string, { avg: number | null; min: number; max: number; n: number }>;
  exits?: number; exit_wins?: number; avg_exit_r?: number | null;
};
/** Signals replayed on TradingView bars (server/sigstats.py). */
export type StatsAgg = {
  trades: number; closed: number; open: number; no_data: number; wins: number; losses: number; win_rate: number | null;
  with_r: number; avg_r: number | null; sum_r: number | null; profit_factor: number | null; max_dd_r: number | null;
  avg_mfe_r: number | null; avg_mae_r: number | null; tp: number; sl: number; ambiguous: number; avg_bars: number | null;
};
export type StatsTrade = {
  id: string; symbol: string; side: "long" | "short"; alert_id: string | null; name: string; interval: string | null;
  entry: number; t0: number; sl: number | null; tp: number | null; exit: number | null; t1: number | null;
  reason: "tp" | "sl" | "reverse" | "close" | "open" | "no_data"; ambiguous: boolean; pts: number | null; r: number | null;
  mfe: number; mae: number; mfe_r: number | null; mae_r: number | null; bars: number; eval_interval: string;
};
export type SignalStats = {
  overall: StatsAgg; by_alert: (StatsAgg & { alert_id: string | null; symbol: string; name: string; sum_pts: number })[];
  by_symbol: Record<string, StatsAgg & { sum_pts: number; interval: string | null }>;
  trades: StatsTrade[]; skipped: number; errors: Record<string, string>; at: number; days: number;
};
/** Strategy lab + daily monitor (server/lab.py, server/monitor.py). */
export type LabStats = { n: number; avg_r: number | null; sum_r: number | null; win_rate: number | null;
  profit_factor: number | null; max_dd_r: number | null; ci: [number | null, number | null]; avg_bars: number | null };
export type LabVerdict = "candidate" | "unproven" | "reject" | "insufficient";
export type LabFamily = { family: string; name: string; params: Record<string, number | null>; label: string;
  is: LabStats; oos: LabStats; oos_regime: Record<string, { n: number; avg_r: number | null; win_rate: number | null }>;
  verdict: LabVerdict; oos_all_avg_r: number | null; placebo?: BtPlacebo | null;
  /** gates it failed (empty for a candidate) */
  reasons?: { code: "few_trades" | "loses" | "ci_includes_0" | "in_sample_loses" | "placebo"; [k: string]: unknown }[];
  folds?: { start: number; label: string; n: number; avg_r: number | null }[]; stability?: number };
export type LabResult = { interval: string; bars: number; from: number; split: number; to: number; tick: number; cost: number;
  cost_src?: string; folds?: number;
  configs: number; families: LabFamily[]; at: number };
export type LabForward = { symbol: string; interval: string; family: string; label: string; params: Record<string, number | null>;
  cost: number; since: number; promoted_at: number; oos: LabStats; stats: LabStats | null; open: number;
  status: "testing" | "passed" | "failed"; decided_at?: number };
export type LabState = {
  enabled: boolean; hour: number; watch: { symbol: string; interval: string }[]; running: boolean; last_run: number | null;
  results: Record<string, LabResult>; forward: Record<string, LabForward>; errors?: Record<string, string>;
  health: { canary?: { ok: boolean; failed: string[] } | null; problems?: string[];
    signals_24h?: { signals: number; blocked: number; filled: number; no_report: number } };
  log: { at: number; text: string }[];
  /** forward trades after each past decision, pooled by verdict: do the gates separate anything? */
  scorecard?: { at: number; from: number; groups: Record<LabVerdict, LabStats & { decisions: number; open: number }> } | null;
  tested?: { at: number; families: number; by_verdict: Record<LabVerdict, number> };
};
export type SignalSettings = {
  enabled: boolean; accepted_at: number | null; webhook: string | null; has_secret: boolean; secret_hint: string | null;
  file_dir: string | null; suggested_file_dirs: string[]; modes: Record<string, string>; secret?: string;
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
  signal?: boolean;  // a buy / sell signal (shape, char, arrow, alertcondition, drawing), not a line value
  examples: [number, number | string | null, number | string | null][] };  // drawings (col < 0): text
export type RepaintCheck = {
  id: string; symbol: string; interval: string; name: string; study: { id: string; version: string; inputs: Record<string, unknown> };
  state: "running" | "done" | "error" | "stopped"; error: string | null; started: number; bars: number; target: number;
  watcher: string; comparing: boolean; verdict: "pending" | "clean" | "intrabar" | "values" | "repaints";
  signals_changed: number; values_changed: number; changed_cols?: number[]; flicker: { col: number; title: string | null; count: number }[];
  compared_at: number | null; plots: RepaintPlot[];
};
/** Backtest of a Pine indicator on TradingView history (server/pinebt.py). */
export type BtStats = { n: number; avg_r: number | null; avg_r_gross: number | null; sum_r: number | null; win_rate: number | null;
  profit_factor: number | null; max_dd_r: number | null; ci: [number | null, number | null]; avg_bars: number | null; ambiguous: number };
export type BtWarning = { code: "repaint_unchecked" | "repaints" | "repaint_values" | "intrabar" | "live_mismatch" | "fill" | "cost" | "same_bar" | "unstable" | "few_trades" | "blocked" | "pit_repaint" | "pit_drift" | "placebo" | "trials" | "fragile" | "source_leak" | "pit_blind";
  [k: string]: unknown };
/** Static check of the script's source (server/pinelint.py); null when TradingView does not share the source. */
export type LintFinding = { code: "future_leak" | "htf_mismatch" | "timenow" | "negative_offset" | "drawn_back" | "deletes_drawings" |
  "every_tick" | "varip" | "unconfirmed_alerts" | "fixed_utc" | "v6_margin" | "v6_short_circuit";
  severity: "error" | "warn" | "info"; line: number; text: string; [k: string]: unknown };
export type PineLint = { version: number | null; kind: string; findings: LintFinding[]; counts: { error: number; warn: number; info: number }; pit_blind: boolean };
/** The same trades entered at random bars (server/pinebt.placebo): p = chance random entries do as well. */
export type BtPlacebo = { runs: number; avg_r: number; win_rate: number; p95: number; real: number; p: number };
/** Variants of one indicator backtested on one chart (server/trials.py). */
export type BtTrialLog = { variants: number; runs: number; since: number | null };
export type BtTrial = { first: number; last: number; runs: number; kind: "backtest" | "signal"; label: string;
  verdict: string | null; n: number | null; avg_r: number | null };
/** Neighbours of the tested variant (server/pinebt.robustness): stop / target ±20%, numeric inputs ±20%. */
export type BtRobustGroup = { tested: number; share_positive: number; median_avg_r: number; fragile: boolean };
export type BtRobustness = { neighbours: { kind: "exit" | "input"; label: string; n: number; avg_r: number | null; error?: string }[];
  groups: Partial<Record<"exit" | "input", BtRobustGroup>>; tested: number; fragile: boolean; worst: "exit" | "input" | null };
export type BtCond = { col: number; op: "signal" | "cross" | "cross_up" | "cross_down"; ref?: "close" | "value"; value?: number; title?: string };
export type BtRule = { long?: BtCond | null; short?: BtCond | null; exit_long?: BtCond | null; exit_short?: BtCond | null };
export type Backtest = {
  mode?: "backtest";
  symbol: string; name: string; interval: string; bars: number; from: number; to: number; indicator_from: number;
  tick: number; cost: number; cost_src: string; fills: { close: BtStats; next_open: BtStats }; halves: BtStats[];
  regimes: Record<string, { n: number; avg_r: number | null; win_rate: number | null }>; signals: number; blocked: number;
  repaint: "unchecked" | "pending" | "clean" | "intrabar" | "values" | "repaints"; repaint_check: string | null; live_alerts: number;
  reconcile: { from: number; to: number; live: number; history: number; matched: number; n_live_only: number; n_history_only: number;
    live_only: [number, string][]; history_only: [number, string][] } | null;
  verdict: "promising" | "unproven" | "no_edge" | "insufficient" | "repaints"; warnings: BtWarning[]; placebo: BtPlacebo | null; lint?: PineLint | null;
  /** k = distinct variants tried on this chart (this one included); ci = interval at alpha = 0.05 / k */
  trials: { k: number; alpha: number; ci: [number | null, number | null] | null }; trial_log?: BtTrialLog;
  robustness: BtRobustness | null;
  trades: { side: string; entry: number; exit: number | null; t0: number; t1: number | null; reason: string; r: number | null; sl: number | null; tp: number | null }[];
  equity: [number, number][];
  /** history vs what the chart showed at each checked bar's close (server/pit.py) */
  verified: { checked: number; missing: number; confirmed: number; only_history: number; only_pit: number; drift: number;
    examples: { t: number; action: string; history: boolean; at_close: boolean }[];
    window: { from: number; to: number; bars: number; at_close: BtStats; history: BtStats } | null } | null;
  pit: { fetched: number; cached: number; asked: number; capped: number } | null;
};
export type BtScanSignal = { col: number; title: string; text: string; kind: string; side: "buy" | "sell"; why: string[];
  stats: BtStats & { ci_adj: [number | null, number | null] }; halves: (number | null)[]; blocked: number; placebo: BtPlacebo | null;
  verified: { checked: number; confirmed: number; only_history: number; only_pit: number } | null;
  verdict: "promising" | "unproven" | "no_edge" | "insufficient" | "repaints" | "silent" };
export type BtScan = { mode: "scan"; symbol: string; name: string; interval: string; bars: number; from: number; to: number;
  cost: number; cost_src: string; tested: number; candidates: number; alpha: number; hold: number; k_atr: number; tp_r: number;
  own_risk: boolean; signals: BtScanSignal[]; pit: Backtest["pit"]; trials: number; trial_log?: BtTrialLog; lint?: PineLint | null };
export type SignalGuess = { col: number; side: "buy" | "sell" | "exit" | null; score: number; why: string[] };
export type BtJob = { id: string; symbol: string; interval: string; state: "running" | "done" | "error"; stage: "history" | "verify" | "robust" | null;
  done: number; total: number; started: number; result: Backtest | BtScan | null; error: string | null; name?: string };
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
  | { type: "repaint"; check: RepaintCheck }
  | { type: "pinebt"; job: BtJob }
  | { type: "signal"; item: SignalItem }
  | { type: "lab"; state: LabState };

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
  updateAlert: (id: string, patch: Partial<Pick<Alert, "price" | "price2" | "op" | "note" | "repeat" | "active" | "line" | "direction" | "action" | "expires_s" | "allow_repaint">> & { risk?: Risk }) =>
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
  signals: (limit = 50, symbol = "") => getJson<SignalItem[]>(`/api/signals?limit=${limit}${symbol ? `&symbol=${encodeURIComponent(symbol)}` : ""}`),
  lab: () => getJson<LabState>("/api/lab"),
  labConfigure: (p: { enabled?: boolean; hour?: number; watch?: { symbol: string; interval: string }[] }) => send<LabState>("PUT", "/api/lab", p),
  labRun: () => send<{ started: boolean }>("POST", "/api/lab/run"),
  signalStats: (days = 30) => getJson<SignalStats>(`/api/signals/stats?days=${days}`),
  signalSummary: (limit = 200) => getJson<SignalSummary>(`/api/signals/summary?limit=${limit}`),
  signalSettings: () => getJson<SignalSettings>("/api/settings/signals"),
  saveSignalSettings: (p: { enabled?: boolean; accept_disclaimer?: boolean; webhook_url?: string; file_dir?: string; regenerate_secret?: boolean }) =>
    send<SignalSettings>("PUT", "/api/settings/signals", p),
  signalTest: () => send<Signal>("POST", "/api/signals/test"),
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
  pineBacktest: (b: { symbol: string; interval: string; study: StudyRef; rule: BtRule; risk?: Risk | null; bars?: number;
    verify_window?: number; verify_older?: number; mode?: "backtest" | "scan"; robust?: boolean }) =>
    send<BtJob>("POST", "/api/pinebt", { ...b, study: { id: b.study.id, version: b.study.version, inputs: b.study.inputs } }),
  classifyPlots: (plots: StudyPlot[]) =>
    send<{ plots: SignalGuess[]; suggest: { long: number | null; short: number | null } }>("POST", "/api/pinebt/classify", { plots }),
  pineTrials: (symbol: string, interval: string, id: string) =>
    getJson<BtTrialLog & { family: string; recent: BtTrial[] }>(`/api/pinebt/trials?${new URLSearchParams({ symbol, interval, id })}`),
  pineBacktestJob: (id: string) => getJson<BtJob>(`/api/pinebt/${id}`),
  cancelPineBacktest: (id: string) => send<{ ok: boolean }>("DELETE", `/api/pinebt/${id}`),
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
