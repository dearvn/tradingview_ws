import { useEffect, useMemo, useState } from "react";
import { api, type TvLayout, type TvLayoutItem, type TvScript } from "./api";
import { ivLabel } from "./chart/types";
import { AllMembersView, MembersView } from "./Members";
import { t } from "./i18n";

export type LibraryTab = "layouts" | "scripts" | "members";

/** The user's own TradingView layouts and Pine scripts, loaded with their session. */
export function TvLibrary({ initialTab, symbol, onApplyLayout, onAddScript, onClose }: {
  initialTab: LibraryTab; symbol: string;
  onApplyLayout: (layout: TvLayout, names: Record<string, string>) => void;
  onAddScript: (s: TvScript) => void; onClose: () => void;
}) {
  const [tab, setTab] = useState<LibraryTab>(initialTab);
  const [q, setQ] = useState("");
  const [layouts, setLayouts] = useState<TvLayoutItem[] | null>(null);
  const [scripts, setScripts] = useState<TvScript[] | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [members, setMembers] = useState<TvScript | null>(null);

  useEffect(() => {
    api.tvScripts().then(setScripts).catch((e) => setError(String(e.message ?? e)));
    api.tvLayouts().then(setLayouts).catch((e) => setError(String(e.message ?? e)));
  }, []);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape" && !(e.target instanceof HTMLInputElement && e.target.value)) onClose(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const names = useMemo(() => Object.fromEntries((scripts ?? []).map((s) => [s.id, s.name])), [scripts]);
  const needle = q.trim().toLowerCase();
  const shownLayouts = (layouts ?? []).filter((l) => !needle || `${l.name} ${l.symbol}`.toLowerCase().includes(needle));
  const shownScripts = (scripts ?? []).filter((s) => !needle || s.name.toLowerCase().includes(needle));

  const openLayout = async (l: TvLayoutItem) => {
    setBusy(l.url); setError("");
    try {
      const lay = await api.tvLayout(l.url);
      if (!lay.charts.some((c) => c.symbol)) throw new Error(t("This layout has no chart to open"));
      onApplyLayout(lay, names);
      onClose();
    } catch (e) { setError(String((e as Error).message ?? e)); } finally { setBusy(null); }
  };

  const loading = tab === "layouts" ? layouts === null : scripts === null;
  return (
    <div className="modal-backdrop" onMouseDown={onClose}>
      <div className="modal tvlib" onMouseDown={(e) => e.stopPropagation()} role="dialog" aria-label={t("My TradingView")}>
        {members ? <MembersView script={members} onBack={() => setMembers(null)} /> : <>
        <div className="tvlib-head">
          <div className="tabs" role="tablist">
            <button role="tab" aria-selected={tab === "layouts"} className={tab === "layouts" ? "chip on" : "chip"} onClick={() => setTab("layouts")}>
              {t("Chart layouts")}{layouts ? ` · ${layouts.length}` : ""}</button>
            <button role="tab" aria-selected={tab === "scripts"} className={tab === "scripts" ? "chip on" : "chip"} onClick={() => setTab("scripts")}>
              {t("Indicators")}{scripts ? ` · ${scripts.length}` : ""}</button>
            <button role="tab" aria-selected={tab === "members"} className={tab === "members" ? "chip on" : "chip"} onClick={() => setTab("members")}
              title={t("Everyone who can use your invite-only scripts")}>{t("Members")}</button>
          </div>
          <button className="chip" onClick={onClose} aria-label={t("Close")}>✕</button>
        </div>
        {tab === "members" ? <AllMembersView scripts={scripts} /> : <>
        <input autoFocus className="tvlib-search" value={q} onChange={(e) => setQ(e.target.value)}
          placeholder={tab === "layouts" ? t("Search your layouts") : t("Search your indicators")} />
        <p className="muted small tvlib-hint">
          {tab === "layouts"
            ? t("Opens the layout's symbol, interval and your indicators with their saved settings.")
            : t("Adds the indicator to {sym}. It runs on TradingView with your account, the code stays private.", { sym: symbol })}
        </p>
        {error && <div className="pane-banner bad tvlib-error">⚠ {error}</div>}
        <div className="tvlib-list">
          {loading && !error && <div className="muted"><span className="spinner" /> {t("Loading…")}</div>}
          {tab === "layouts" && shownLayouts.map((l) => (
            <button key={l.url} className="tvlib-item" disabled={busy !== null} onClick={() => openLayout(l)}>
              <span className="name">{busy === l.url && <span className="spinner" />}{l.name}</span>
              <span className="muted small">{l.symbol} · {ivLabel(normInterval(l.interval))}</span>
            </button>
          ))}
          {tab === "scripts" && shownScripts.map((s) => (
            <div key={s.id} className="tvlib-item-row">
              <button className="tvlib-item" onClick={() => onAddScript(s)}>
                <span className="name">{s.name}</span>
                <span className="muted small">
                  {s.kind === "strategy" ? t("strategy") : ""} {s.source === "published" ? (s.access === "open_no_auth" ? t("published") : t("invite-only")) : t("private")}
                </span>
              </button>
              {s.source === "published" && s.access === "closed_needs_auth" &&
                <button className="chip" onClick={() => setMembers(s)} title={t("Who can use this script")}>{t("Members")}</button>}
            </div>
          ))}
          {!loading && tab === "layouts" && layouts && shownLayouts.length === 0 && <div className="muted">{t("Nothing found")}</div>}
          {!loading && tab === "scripts" && scripts && shownScripts.length === 0 && <div className="muted">{t("Nothing found")}</div>}
        </div>
        </>}
        </>}
      </div>
    </div>
  );
}

/** TradingView saves daily+ intervals as "D", "W", "M" (or "1D"); the app uses "1D", "1W", "1M". */
export function normInterval(i: string) {
  if (/^[DWM]$/.test(i)) return "1" + i;
  return i || "5";
}
