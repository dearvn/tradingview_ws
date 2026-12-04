import { useState } from "react";
import { CHART_TYPES, TIMEZONES, type ChartType } from "./chartkit";
import { IND_LABEL, INTERVALS, ivLabel, type Ind, type Layout, type PaneConfig } from "./chart/types";
import { LANGS, getLang, setLang, t } from "./i18n";
import type { LibraryTab } from "./TvLibrary";

type Menu = "ind" | "type" | "tz" | "layout" | "lang" | null;

const LAYOUT_OPTS: [Layout, string][] = [
  ["1", "1 chart"], ["2h", "2 charts side by side"], ["2v", "2 charts stacked"], ["3", "3 charts"], ["4", "4 charts (2×2)"],
];

/** Cells of each layout in a 16×12 box: [x, y, w, h]. */
const LAYOUT_CELLS: Record<Layout, [number, number, number, number][]> = {
  "1": [[0, 0, 16, 12]],
  "2h": [[0, 0, 8, 12], [8, 0, 8, 12]],
  "2v": [[0, 0, 16, 6], [0, 6, 16, 6]],
  "3": [[0, 0, 9, 12], [9, 0, 7, 6], [9, 6, 7, 6]],
  "4": [[0, 0, 8, 6], [8, 0, 8, 6], [0, 6, 8, 6], [8, 6, 8, 6]],
};

export function LayoutIcon({ l, size = 18 }: { l: Layout; size?: number }) {
  return (
    <svg className="layout-icon" width={size} height={size * 0.75} viewBox="-1 -1 18 14" aria-hidden="true">
      {LAYOUT_CELLS[l].map(([x, y, w, h], i) => (
        <rect key={i} x={x + 0.75} y={y + 0.75} width={w - 1.5} height={h - 1.5} rx="1" fill="none" stroke="currentColor" strokeWidth="1.5" />
      ))}
    </svg>
  );
}

export function TopBar({ pane, onSymbol, onInterval, onPatch, layout, setLayout, tzSel, setTzSel, exchangeTz,
  optOn, setOptOn, emOn, setEmOn, strikesOn, setStrikesOn, isOption, alertsCount, alertsOpen, setAlertsOpen,
  syncCrosshair, setSyncCrosshair, onEmaAlert, onBack, onSettings, sessionBad, onLibrary, onLab }: {
  pane: PaneConfig; onSymbol: () => void; onInterval: (i: string) => void; onPatch: (p: Partial<PaneConfig>) => void;
  layout: Layout; setLayout: (l: Layout) => void; tzSel: string; setTzSel: (t: string) => void; exchangeTz?: string;
  optOn: boolean; setOptOn: (v: boolean) => void; emOn: boolean; setEmOn: (v: boolean) => void;
  strikesOn: boolean; setStrikesOn: (v: boolean) => void; isOption: boolean;
  alertsCount: number; alertsOpen: boolean; setAlertsOpen: (v: boolean) => void;
  syncCrosshair: boolean; setSyncCrosshair: (v: boolean) => void; onEmaAlert: () => void; onBack: (() => void) | null;
  onSettings: () => void; sessionBad: boolean; onLibrary: (tab: LibraryTab) => void; onLab: () => void;
}) {
  const [menu, setMenu] = useState<Menu>(null);
  const toggle = (m: Menu) => setMenu(menu === m ? null : m);
  const close = () => setMenu(null);
  const type = CHART_TYPES.find((t) => t[0] === pane.chartType)!;

  return (
    <div className="topbar" onMouseDown={(e) => e.stopPropagation()}>
      {onBack && <button className="chip" onClick={onBack} title={t("Previous symbol")}>←</button>}
      <button className="sym" onClick={onSymbol} title={t("Change symbol (just start typing)")}>{pane.symbol}</button>
      <span className="intervals" role="group" aria-label={t("Interval")}>
        {INTERVALS.map((i) => (
          <button key={i} className={i === pane.interval ? "iv on" : "iv"} onClick={() => onInterval(i)}>{ivLabel(i)}</button>
        ))}
        {!INTERVALS.includes(pane.interval) && <button className="iv on">{ivLabel(pane.interval)}</button>}
      </span>
      <span className="tb-sep" />
      <span className="dd">
        <button className="chip" onClick={() => toggle("type")} title={t("Chart type")}>{type[2]} {t(type[1])}</button>
        {menu === "type" && (
          <div className="dropdown">
            {CHART_TYPES.map(([ct, label, icon]) => (
              <button key={ct} className={ct === pane.chartType ? "on" : ""} onClick={() => { onPatch({ chartType: ct as ChartType }); close(); }}>{icon} {t(label)}</button>
            ))}
          </div>
        )}
      </span>
      <span className="dd">
        <button className="chip" onClick={() => toggle("ind")}>ƒx {t("Indicators")}</button>
        {menu === "ind" && (
          <div className="dropdown">
            {(Object.keys(IND_LABEL) as (keyof Ind)[]).map((k) => (
              <label key={k}><input type="checkbox" checked={pane.ind[k]} onChange={() => onPatch({ ind: { ...pane.ind, [k]: !pane.ind[k] } })} />{IND_LABEL[k]}</label>
            ))}
            <hr />
            <button onClick={() => { onLibrary("scripts"); close(); }} title={t("Private, invite-only and built-in indicators from your account")}>{t("＋ My TradingView indicators…")}</button>
            <hr />
            <button onClick={() => { onEmaAlert(); close(); }} title={t("Runs on the server, checked on bar close")}>{t("🔔 EMA20 × EMA50 alert")}</button>
          </div>
        )}
      </span>
      <button className="chip" onClick={() => onLibrary("layouts")} title={t("Open a chart layout saved on TradingView")}>{t("My TradingView")}</button>
      <button className="chip" onClick={() => onLibrary("members")} title={t("Everyone who can use your invite-only scripts")}>👥 {t("Members")}</button>
      <button className="chip" onClick={onLab} title={t("Which strategies work on which market, tested out of sample and followed daily")}>🧪 {t("Lab")}</button>
      {!isOption && <>
        <button className={optOn ? "chip on" : "chip"} onClick={() => setOptOn(!optOn)} title="Options (Alt+O)">Options</button>
        {optOn && <>
          <button className={emOn ? "chip on" : "chip"} onClick={() => setEmOn(!emOn)} title={t("Multi-expiry expected move")}>EM</button>
          <button className={strikesOn ? "chip on" : "chip"} onClick={() => setStrikesOn(!strikesOn)} title={t("Strikes around ATM")}>Strikes</button>
        </>}
      </>}
      <span className="tb-fill" />
      <span className="dd">
        <button className="chip icon-chip" onClick={() => toggle("layout")} title={t("Chart layout")} aria-label={t("Chart layout")}>
          <LayoutIcon l={layout} />
        </button>
        {menu === "layout" && (
          <div className="dropdown right layout-menu">
            <div className="layout-grid" role="group" aria-label={t("Chart layout")}>
              {LAYOUT_OPTS.map(([l, label]) => (
                <button key={l} className={l === layout ? "on" : ""} title={t(label)} aria-label={t(label)} aria-pressed={l === layout}
                  onClick={() => { setLayout(l); close(); }}>
                  <LayoutIcon l={l} size={26} />
                </button>
              ))}
            </div>
            <hr />
            <label><input type="checkbox" checked={syncCrosshair} onChange={() => setSyncCrosshair(!syncCrosshair)} />{t("Sync crosshair")}</label>
          </div>
        )}
      </span>
      <span className="dd">
        <button className="chip" onClick={() => toggle("tz")} title={t("Timezone")}>🕑 {t(TIMEZONES.find((x) => x[0] === tzSel)?.[1] ?? "")}</button>
        {menu === "tz" && (
          <div className="dropdown right">
            {TIMEZONES.map(([z, label]) => (
              <button key={z} className={z === tzSel ? "on" : ""} onClick={() => { setTzSel(z); close(); }}>
                {t(label)} <span className="muted small">{z === "exchange" ? exchangeTz ?? "" : z === "local" ? "" : z}</span>
              </button>
            ))}
          </div>
        )}
      </span>
      <span className="dd">
        <button className="chip" onClick={() => toggle("lang")} title={t("Language")} aria-label={t("Language")}>{getLang().toUpperCase()}</button>
        {menu === "lang" && (
          <div className="dropdown right">
            {LANGS.map(([code, name]) => (
              <button key={code} className={code === getLang() ? "on" : ""} onClick={() => { close(); setLang(code); }}>
                {name} <span className="muted small">{code.toUpperCase()}</span>
              </button>
            ))}
          </div>
        )}
      </span>
      <button className={alertsOpen ? "chip on" : "chip"} onClick={() => setAlertsOpen(!alertsOpen)} title={t("Alerts (Alt+A to add quickly)")}>🔔 {alertsCount || ""}</button>
      <button className={sessionBad ? "chip icon-chip attention" : "chip icon-chip"} onClick={onSettings}
        title={sessionBad ? t("Settings — TradingView session needs attention") : t("Settings")} aria-label={t("Settings")}>
        <GearIcon />
      </button>
      {menu && <div className="click-away" onMouseDown={close} />}
    </div>
  );
}

function GearIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <circle cx="12" cy="12" r="3" />
      <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06A1.65 1.65 0 0 0 4.68 15a1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06A1.65 1.65 0 0 0 9 4.68a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06A1.65 1.65 0 0 0 19.4 9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z" />
    </svg>
  );
}
