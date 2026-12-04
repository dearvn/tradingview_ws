import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, authEvents, loginFromUrl, stream, type Health, type Session, type StudyRef, type TvLayout, type TvScript } from "./api";
import { TvLibrary, normInterval, type LibraryTab } from "./TvLibrary";
import { LabPanel } from "./Lab";
import { ChartPane, type PaneHandle } from "./chart/ChartPane";
import { createCrosshairBus } from "./chart/crosshair";
import { IND_DEFAULT, layoutCount, type Layout, type PaneConfig } from "./chart/types";
import { resolveTz } from "./chartkit";
import { uid, type Tool } from "./drawings";
import { AlertsPanel, Toasts, useAlerts } from "./alerts";
import { OptionsPanel, useExpectedMoves, useOptions } from "./options";
import { SymbolSearch } from "./SymbolSearch";
import { ProPanel, usePro } from "./pro";
import { TopBar } from "./TopBar";
import { Login } from "./Login";
import { SettingsDialog, planLabel } from "./Settings";
import { getLang, langEvents, t } from "./i18n";
import { load, save } from "./storage";

const DEFAULT_SYMBOLS = ["CME_MINI:ES1!", "CME_MINI:NQ1!", "COMEX:GC1!", "BINANCE:BTCUSDT"];
const isOptionSymbol = (s: string) => s.startsWith("OPRA:") || /\d{6}[CP][\d.]+$/.test(s);

function initialPanes(): PaneConfig[] {
  const saved = load<PaneConfig[] | null>("panes", null);
  if (saved?.length) return saved.map((p) => ({ ...p, ind: { ...IND_DEFAULT, ...p.ind } }));
  // migrate single-chart v1 settings
  const first: PaneConfig = { id: uid(), symbol: load("symbol", DEFAULT_SYMBOLS[0]), interval: load("interval", "5"),
    chartType: load("chartType", "candles"), ind: { ...IND_DEFAULT, ...load("ind", IND_DEFAULT) } };
  return [first];
}

export function App() {
  const [auth, setAuth] = useState<"checking" | "ok" | "login">("checking");
  const [, setLangTick] = useState(0);
  useEffect(() => {
    const on = () => setLangTick((n) => n + 1);
    langEvents.addEventListener("change", on);
    return () => langEvents.removeEventListener("change", on);
  }, []);
  useEffect(() => {
    loginFromUrl().then(() => api.auth())
      .then((a) => setAuth(a.required && !a.ok ? "login" : "ok"))
      .catch(() => setAuth("ok"));
    const on = () => setAuth("login");
    authEvents.addEventListener("unauthorized", on);
    return () => authEvents.removeEventListener("unauthorized", on);
  }, []);
  if (auth === "checking") return null;
  if (auth === "login") return <Login onDone={() => { setAuth("ok"); stream.restart(); }} />;
  return <Workspace key={getLang()} />;
}

function Workspace() {
  const [panes, setPanes] = useState<PaneConfig[]>(initialPanes);
  const [layout, setLayoutRaw] = useState<Layout>(() => load("layout", "1"));
  const [activeIdx, setActiveIdx] = useState(0);
  const [backStack, setBackStack] = useState<Record<string, string[]>>({});
  const [tool, setTool] = useState<Tool>("cursor");
  const [tzSel, setTzSel] = useState<string>(() => load("tz", "exchange"));
  const [optOn, setOptOn] = useState<boolean>(() => load("optOn", false));
  const [emOn, setEmOn] = useState<boolean>(() => load("emOn", true));
  const [strikesOn, setStrikesOn] = useState<boolean>(() => load("optLines", true));
  const [syncCrosshair, setSyncCrosshair] = useState<boolean>(() => load("syncCrosshair", true));
  const [alertsOpen, setAlertsOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [search, setSearch] = useState<string | null>(null);
  const [library, setLibrary] = useState<LibraryTab | null>(null);
  const [labOpen, setLabOpen] = useState(false);
  const [ivInput, setIvInput] = useState<string | null>(null);
  const [prices, setPrices] = useState<Record<string, number | undefined>>({});
  const [session, setSession] = useState<Session | null>(null);
  const [health, setHealth] = useState<Health | null>(null);
  const [connected, setConnected] = useState(false);
  const [, bump] = useState(0);

  const al = useAlerts();
  const bus = useMemo(createCrosshairBus, []);
  bus.enabled = syncCrosshair;
  const paneRefs = useRef<Record<string, PaneHandle | null>>({});

  const count = layoutCount(layout);
  // ensure enough panes for the layout
  useEffect(() => {
    if (panes.length >= count) return;
    setPanes((ps) => {
      const out = [...ps];
      while (out.length < count) {
        const used = new Set(out.map((p) => p.symbol));
        const sym = DEFAULT_SYMBOLS.find((s) => !used.has(s)) ?? out[0].symbol;
        out.push({ ...out[0], id: uid(), symbol: sym });
      }
      return out;
    });
  }, [count, panes.length]);
  const visible = panes.slice(0, count);
  const active = visible[Math.min(activeIdx, visible.length - 1)] ?? panes[0];
  const activeIsOption = isOptionSymbol(active.symbol);

  useEffect(() => { save("panes", panes); }, [panes]);
  useEffect(() => { save("layout", layout); }, [layout]);
  useEffect(() => { save("tz", tzSel); save("optOn", optOn); save("emOn", emOn); save("optLines", strikesOn); save("syncCrosshair", syncCrosshair); },
    [tzSel, optOn, emOn, strikesOn, syncCrosshair]);
  useEffect(() => { document.title = `${active.symbol} · TV Realtime`; }, [active.symbol]);
  useEffect(() => {
    save("recentSymbols", [active.symbol, ...load<string[]>("recentSymbols", []).filter((s) => s !== active.symbol)].slice(0, 8));
  }, [active.symbol]);

  const setLayout = (l: Layout) => { setLayoutRaw(l); setActiveIdx((i) => Math.min(i, layoutCount(l) - 1)); };
  const patchActive = useCallback((p: Partial<PaneConfig>) => {
    setPanes((ps) => ps.map((x) => (x.id === active.id ? { ...x, ...p } : x)));
  }, [active.id]);
  const pickSymbol = useCallback((sym: string) => {
    if (sym === active.symbol) return;
    setBackStack((b) => ({ ...b, [active.id]: [...(b[active.id] ?? []), active.symbol].slice(-20) }));
    patchActive({ symbol: sym });
  }, [active.id, active.symbol, patchActive]);
  const back = (backStack[active.id]?.length ?? 0) > 0 ? () => {
    const stack = backStack[active.id];
    patchActive({ symbol: stack[stack.length - 1] });
    setBackStack((b) => ({ ...b, [active.id]: stack.slice(0, -1) }));
  } : null;

  // ---------------------------------------------------------------- the user's TradingView layouts / scripts
  const setPaneStudies = useCallback((id: string, studies: StudyRef[]) => {
    setPanes((ps) => ps.map((x) => (x.id === id ? { ...x, studies } : x)));
  }, []);
  const addScript = useCallback((s: TvScript) => {
    const ref: StudyRef = { uid: uid(), id: s.id, version: s.version, name: s.name, inputs: {} };
    setPanes((ps) => ps.map((x) => (x.id === active.id ? { ...x, studies: [...(x.studies ?? []), ref] } : x)));
    al.toast({ text: t("Added {name} to {sym}", { name: s.name, sym: active.symbol }), kind: "info" });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [active.id, active.symbol]);
  const applyLayout = useCallback((lay: TvLayout, names: Record<string, string>) => {
    const charts = lay.charts.filter((c) => c.symbol).slice(0, 4);
    const n = charts.length;
    setLayoutRaw(n >= 4 ? "4" : n === 3 ? "3" : n === 2 ? "2h" : "1");
    setPanes((ps) => {
      const out = [...ps];
      charts.forEach((c, i) => {
        const base = out[i] ?? { ...out[0], id: uid() };
        out[i] = {
          ...base, symbol: c.symbol.toUpperCase(), interval: normInterval(c.interval),
          ind: { ema20: false, ema50: false, vwap: false, bb: false, rsi: false, volume: true },
          studies: c.studies.map((st) => ({ uid: uid(), id: st.id, version: st.version, inputs: st.inputs, hidden: !st.visible,
            name: names[st.id] || st.title || (st.id.startsWith("STD;") ? st.id.slice(4) : t("Indicator")) })),
        };
      });
      return out;
    });
    setActiveIdx(0);
    const skipped = lay.charts.length - n;
    al.toast({ text: t("Opened {name}", { name: lay.name }) + (skipped > 0 ? " · " + t("{n} more charts not shown (max 4)", { n: skipped }) : ""), kind: "info" });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // ---------------------------------------------------------------- options (active pane)
  const activePrice = prices[active.id];
  const opt = useOptions(active.symbol, optOn && !activeIsOption, activePrice);
  const ems = useExpectedMoves(active.symbol, optOn && emOn && !activeIsOption, activePrice);
  const paneOptions = optOn && !activeIsOption ? { opt, strikes: strikesOn, em: emOn, moves: ems.moves, anchor: ems.anchor } : null;
  const onPrice = useCallback((id: string, p: number | undefined) => setPrices((x) => (x[id] === p ? x : { ...x, [id]: p })), []);

  // ---------------------------------------------------------------- health / connection
  useEffect(() => stream.onStatus(setConnected), []);
  const firstSession = useRef(true);
  useEffect(() => {
    const run = () => {
      api.session().then((s) => {
        setSession(s);
        // first run: nothing configured yet -> go straight to Settings
        if (firstSession.current && !s.logged_in && !load("settingsSeen", false)) setSettingsOpen(true);
        firstSession.current = false;
      }).catch((e) => setSession({ logged_in: false, error: String(e.message ?? e) }));
      api.health().then(setHealth).catch(() => setHealth(null));
    };
    run();
    const t = setInterval(run, 30000);
    return () => clearInterval(t);
  }, []);
  const sessionBad = session && !session.logged_in;

  // ---------------------------------------------------------------- global keyboard
  const ivRef = useRef<string | null>(null);
  ivRef.current = ivInput;
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement;
      if (t.tagName === "INPUT" || t.tagName === "SELECT" || t.tagName === "TEXTAREA" || search !== null) return;
      if (e.metaKey || e.ctrlKey) return;
      if (e.key === "Escape") setIvInput(null);
      else if (e.altKey && e.code === "KeyO") { e.preventDefault(); setOptOn((v) => !v); }
      else if (!e.altKey && /^[0-9]$/.test(e.key)) setIvInput((v) => ((v ?? "") + e.key).replace(/^0+/, "").slice(0, 4) || null);
      else if (e.key === "Enter" && ivRef.current) {
        const n = parseInt(ivRef.current, 10);
        if (n >= 1 && n <= 1440) patchActive({ interval: String(n) });
        setIvInput(null);
      } else if (!e.altKey && /^[a-z]$/i.test(e.key)) setSearch(e.key.toUpperCase());
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [search, patchActive]);
  useEffect(() => {
    if (ivInput === null) return;
    const t = setTimeout(() => setIvInput(null), 4000);
    return () => clearTimeout(t);
  }, [ivInput]);

  const pro = usePro();
  const [proOpen, setProOpen] = useState(false);
  const activeRef = () => paneRefs.current[active.id];
  const tz = resolveTz(tzSel, undefined);

  return (
    <div className={`workspace${optOn && !activeIsOption ? " with-side" : ""}`}>
      <TopBar pane={active} onSymbol={() => setSearch("")} onInterval={(i) => patchActive({ interval: i })} onPatch={patchActive}
        layout={layout} setLayout={setLayout} tzSel={tzSel} setTzSel={setTzSel}
        optOn={optOn} setOptOn={setOptOn} emOn={emOn} setEmOn={setEmOn} strikesOn={strikesOn} setStrikesOn={setStrikesOn}
        isOption={activeIsOption} alertsCount={al.alerts.filter((a) => a.active).length} alertsOpen={alertsOpen} setAlertsOpen={setAlertsOpen}
        syncCrosshair={syncCrosshair} setSyncCrosshair={setSyncCrosshair} onBack={back} onSettings={() => setSettingsOpen(true)}
        sessionBad={!!sessionBad} onLibrary={setLibrary} onLab={() => setLabOpen(true)}
        onEmaAlert={() => al.create({ symbol: active.symbol, kind: "ema_cross", interval: active.interval, fast: 20, slow: 50, direction: "any" })
          .then((a) => a && al.toast({ text: t("🔔 EMA20 × EMA50 alert on {sym} {iv} (on bar close)", { sym: active.symbol, iv: active.interval }), kind: "info" }))} />

      <div className="tools" onMouseDown={(e) => e.stopPropagation()}>
        {([
          ["cursor", "↖", t("Cursor (Esc)")], ["hline", "—", t("Horizontal line (Alt+H)")], ["trend", "╱", "Trend line (Alt+T)"],
          ["ray", "↗", "Ray (Alt+R)"], ["rect", "▭", t("Price range (Alt+B)")], ["measure", "⇕", t("Measure (Alt+M / Shift+click)")],
          ["long", "⬆", t("Long position: size from your risk % (Alt+L)")], ["short", "⬇", t("Short position (Alt+S)")],
        ] as [Tool, string, string][]).map(([tl, icon, title]) => (
          <button key={tl} className={tool === tl ? "tool on" : "tool"} title={title} aria-label={title} onClick={() => setTool(tl)}>{icon}</button>
        ))}
        <button className="tool" title={t("Alert at current price (Alt+A)")} aria-label={t("Set alert")}
          onClick={() => activePrice && al.create({ symbol: active.symbol, kind: "price", price: activePrice, op: "cross" })
            .then((a) => a && al.toast({ text: t("🔔 Alert set: {sym} crosses {price}", { sym: active.symbol, price: a.price }), kind: "info", action: { label: t("Customize"), run: () => setAlertsOpen(true) } }))}>🔔</button>
        <div className="sep" />
        <button className="tool" title={t("Undo (⌘Z)")} aria-label={t("Undo")} disabled={!activeRef()?.canUndo()} onClick={() => activeRef()?.undo()}>↶</button>
        <button className="tool" title={t("Redo (⇧⌘Z)")} aria-label={t("Redo")} disabled={!activeRef()?.canRedo()} onClick={() => activeRef()?.redo()}>↷</button>
        <div className="sep" />
        <button className="tool" title={t("Remove all drawings")} aria-label={t("Remove all drawings")} onClick={() => activeRef()?.clearDrawings()}>🗑</button>
        <button className="tool" title={t("Reset view")} aria-label={t("Reset view")} onClick={() => activeRef()?.resetView()}>⟲</button>
        {pro.panels.length > 0 && <><div className="sep" />
          <button className={proOpen ? "tool on" : "tool"} title="Pro" aria-label="Pro" onClick={() => setProOpen(!proOpen)}>★</button></>}
      </div>

      <div className={`grid layout-${layout}`}>
        {visible.map((p, i) => (
          <ChartPane key={p.id} ref={(h) => { paneRefs.current[p.id] = h; }} config={p} active={p.id === active.id}
            onActivate={() => setActiveIdx(i)} tool={p.id === active.id ? tool : "cursor"} setTool={setTool}
            tz={tz} tzSel={tzSel}
            options={p.id === active.id ? paneOptions : null} alerts={al} bus={bus}
            onOpenSearch={(s) => { setActiveIdx(i); setSearch(s); }} onOpenAlerts={() => setAlertsOpen(true)}
            onPrice={onPrice} onBack={p.id === active.id ? back : null} onHistoryChange={() => bump((n) => n + 1)}
            showSymbolInLegend={count > 1} onStudies={(s) => setPaneStudies(p.id, s)} />
        ))}
      </div>

      {(sessionBad || !connected) && (
        <div className="global-banner">
          {!connected ? <><span className="spinner" /> {t("Lost connection to the chart server, retrying…")}</>
            : <>⚠ {session?.error} <button className="chip" onClick={() => api.refreshSession().then(setSession).catch((e) => al.toast({ text: String(e.message ?? e), kind: "error" }))}>{t("Log in again")}</button>
              <button className="chip" onClick={() => setSettingsOpen(true)}>{t("Settings")}</button></>}
        </div>
      )}
      <div className="status">
        <span className={connected ? "dot ok" : "dot bad"} />
        {connected ? "Server" : t("Disconnected")}
        {session?.logged_in && <span className="muted"> · {session.username} ({planLabel(session.pro_plan)})</span>}
        {health && health.hubs.some((h) => h.state === "reconnecting") && <span className="warn-text"> · {t("{n} streams reconnecting", { n: health.hubs.filter((h) => h.state === "reconnecting").length })}</span>}
      </div>

      {ivInput !== null && <div className="iv-input">{t("Interval:")} <b>{ivInput}</b><span className="muted">{t(" min · Enter")}</span></div>}
      {optOn && !activeIsOption && (
        <OptionsPanel o={opt} price={activePrice} symbol={active.symbol} moves={ems.moves} anchor={ems.anchor}
          onPickContract={pickSymbol} onClose={() => setOptOn(false)}
          onCreateAlert={(a) => al.create(a).then((x) => x && al.toast({ text: `🔔 ${x.note || t("Alert set")}`, kind: "info" }))} />
      )}
      {alertsOpen && <AlertsPanel s={al} symbol={active.symbol} decimals={2} onSymbol={pickSymbol} onClose={() => setAlertsOpen(false)}
        onSettings={() => setSettingsOpen(true)} />}
      {settingsOpen && <SettingsDialog onSession={setSession} toast={(text, kind) => al.toast({ text, kind })}
        onClose={() => { setSettingsOpen(false); save("settingsSeen", true); }} />}
      {proOpen && pro.panels.length > 0 && (
        <ProPanel panels={pro.panels} error={pro.error} onClose={() => setProOpen(false)}
          ctx={{ symbol: active.symbol, price: () => activePrice ?? null, pickSymbol,
            toast: (text, kind = "info") => al.toast({ text, kind }) }} />
      )}
      <Toasts s={al} onSymbol={pickSymbol} />
      {labOpen && <LabPanel onClose={() => setLabOpen(false)} onSymbol={(s) => { pickSymbol(s); setLabOpen(false); }} />}
      {library && <TvLibrary initialTab={library} symbol={active.symbol} onApplyLayout={applyLayout} onAddScript={addScript}
        onClose={() => setLibrary(null)} />}
      {search !== null && <SymbolSearch initial={search} onPick={pickSymbol} onClose={() => setSearch(null)} />}
    </div>
  );
}
