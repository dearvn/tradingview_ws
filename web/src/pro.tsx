/**
 * Host for the private Pro module's UI.
 *
 * When the membership is active and the installed module declares a UI, its ES module is imported
 * from the local server (/api/pro/x/...) and `mount(host)` is called once per module version.
 * The module adds panels with `host.addPanel({ id, title, render })`; `render(el, ctx)` draws into
 * a plain DOM element (any framework, or none) and may return a cleanup function. It is called
 * again whenever the active symbol changes. Keep this interface small and stable (HOST_API).
 */
import { useEffect, useRef, useState } from "react";
import { api, stream, type ProStatus } from "./api";
import { t } from "./i18n";

export const HOST_API = 1;

export type ProCtx = {
  symbol: string;
  price: () => number | null;
  /** fetch JSON from the module's own routes: path is relative to /api/pro/x */
  fetch: <T = unknown>(path: string, init?: RequestInit) => Promise<T>;
  toast: (text: string, kind?: "info" | "error") => void;
  pickSymbol: (symbol: string) => void;
};
export type ProPanelDef = { id: string; title: string; render: (el: HTMLElement, ctx: ProCtx) => void | (() => void) };
export type ProHost = { apiVersion: number; addPanel: (p: ProPanelDef) => void; t: typeof t };
type ProUiModule = { mount: (host: ProHost) => void | (() => void) };

async function proFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const r = await fetch("/api/pro/x/" + path.replace(/^\//, ""), { credentials: "same-origin", ...init });
  if (!r.ok) {
    let msg = await r.text();
    try { msg = JSON.parse(msg).detail ?? msg; } catch { /* plain text */ }
    throw new Error(msg);
  }
  return r.json();
}

/** Pro status (live via the "pro" server event) + the panels the module registered. */
export function usePro() {
  const [status, setStatus] = useState<ProStatus | null>(null);
  const [panels, setPanels] = useState<ProPanelDef[]>([]);
  const [error, setError] = useState("");
  useEffect(() => {
    api.pro().then(setStatus).catch(() => {});
    return stream.onEvent((e) => { if (e.type === "pro") setStatus(e.status); });
  }, []);

  const ui = status?.active && !status.module?.error ? status.module?.ui : null;
  const version = status?.module?.version ?? "";
  useEffect(() => {
    if (!ui) { setPanels([]); return; }
    let cancelled = false;
    let unmount: void | (() => void);
    const found: ProPanelDef[] = [];
    import(/* @vite-ignore */ `${ui}?v=${encodeURIComponent(version)}`)
      .then((m: ProUiModule) => {
        if (cancelled) return;
        unmount = m.mount({ apiVersion: HOST_API, t, addPanel: (p) => { found.push(p); setPanels([...found]); } });
      })
      .catch((e) => { if (!cancelled) setError(String(e?.message ?? e)); });
    return () => { cancelled = true; if (typeof unmount === "function") unmount(); setPanels([]); };
  }, [ui, version]);

  return { status, panels, error };
}

export function ProPanel({ panels, error, ctx, onClose }: {
  panels: ProPanelDef[]; error: string; ctx: Omit<ProCtx, "fetch">; onClose: () => void;
}) {
  const [tab, setTab] = useState(panels[0]?.id ?? "");
  const cur = panels.find((p) => p.id === tab) ?? panels[0];
  const el = useRef<HTMLDivElement>(null);
  const ctxRef = useRef(ctx);
  ctxRef.current = ctx;
  useEffect(() => {
    if (!cur || !el.current) return;
    const node = el.current;
    node.replaceChildren();
    let cleanup: void | (() => void);
    try {
      cleanup = cur.render(node, { ...ctxRef.current, price: () => ctxRef.current.price(), fetch: proFetch });
    } catch (e) {
      node.textContent = String((e as Error).message ?? e);
    }
    return () => { if (typeof cleanup === "function") cleanup(); node.replaceChildren(); };
  }, [cur, ctx.symbol]);

  return (
    <div className="panel pro-panel" onMouseDown={(e) => e.stopPropagation()}>
      <div className="panel-head">
        <b>Pro</b>
        {panels.map((p) => (
          <button key={p.id} className={p.id === cur?.id ? "chip on" : "chip"} onClick={() => setTab(p.id)}>{p.title}</button>
        ))}
        <button className="icon" onClick={onClose} aria-label={t("Close")}>✕</button>
      </div>
      {error && <div className="err">{error}</div>}
      <div className="pro-body" ref={el} />
    </div>
  );
}
