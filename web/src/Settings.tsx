import { useEffect, useState } from "react";
import { api, type NotifyPatch, type ProStatus, type Session, type Settings } from "./api";
import { t } from "./i18n";

const PLAN: Record<string, string> = {
  "": "Free", free: "Free", pro: "Essential", pro_plus: "Plus", pro_premium: "Premium",
  pro_expert: "Expert", pro_elite: "Elite", pro_ultimate: "Ultimate", pro_realtime: "Pro",
};
export const planLabel = (p?: string) => PLAN[p ?? ""] ?? (p ?? "").replace(/^pro_/, "").replace(/^\w/, (c) => c.toUpperCase());

const STORAGE: Record<Settings["storage"], string> = {
  keychain: "macOS Keychain", credential_manager: "Windows Credential Manager",
  secret_service: "system keyring", file: "secrets.json",
};

type Toast = (text: string, kind: "info" | "error") => void;

export function SettingsDialog({ onClose, onSession, toast }: { onClose: () => void; onSession: (s: Session) => void; toast: Toast }) {
  const [s, setS] = useState<Settings | null>(null);
  const [loadErr, setLoadErr] = useState("");
  useEffect(() => { api.settings().then(setS).catch((e) => setLoadErr(String(e.message ?? e))); }, []);
  useEffect(() => {
    const k = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  }, [onClose]);
  const update = (n: Settings) => { setS(n); onSession(n.tradingview); };

  return (
    <div className="modal-backdrop" onMouseDown={onClose}>
      <div className="modal settings" role="dialog" aria-modal="true" aria-labelledby="settings-title" onMouseDown={(e) => e.stopPropagation()}>
        <div className="panel-head">
          <b id="settings-title">{t("Settings")}</b>
          <button className="icon" onClick={onClose} aria-label={t("Close")}>✕</button>
        </div>
        {loadErr && <div className="err">{loadErr}</div>}
        {!s && !loadErr && <div className="muted"><span className="spinner" /> {t("Loading…")}</div>}
        {s && <>
          <ProSection toast={toast} />
          <SessionSection s={s} update={update} toast={toast} />
          <NotifySection s={s} update={update} toast={toast} />
          <div className={s.storage === "file" ? "settings-foot warn-text" : "settings-foot muted"}>
            <span><LockIcon /> {s.storage === "file"
              ? t("No OS keyring found: secrets are in secrets.json (readable by your user only) in the data folder.")
              : t("Secrets are stored in {where}, never in plain .env files, and are never sent back to the browser.", { where: t(STORAGE[s.storage]) })}</span>
            <div className="small">{t("Data folder:")} <code>{s.data_dir}</code></div>
          </div>
        </>}
      </div>
    </div>
  );
}

function SessionSection({ s, update, toast }: { s: Settings; update: (n: Settings) => void; toast: Toast }) {
  const tv = s.tradingview;
  const [editing, setEditing] = useState(!tv.configured);
  const [sid, setSid] = useState("");
  const [sign, setSign] = useState("");
  const [show, setShow] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true); setErr("");
    try {
      const n = await api.saveSession(sid.trim(), sign.trim());
      update(n); setEditing(false); setSid(""); setSign("");
      toast(t("Logged in to TradingView as {u}", { u: n.tradingview.username ?? "?" }), "info");
    } catch (x) { setErr(String((x as Error).message ?? x)); } finally { setBusy(false); }
  };
  const [confirmRemove, setConfirmRemove] = useState(false);
  useEffect(() => {
    if (!confirmRemove) return;
    const tm = setTimeout(() => setConfirmRemove(false), 4000);
    return () => clearTimeout(tm);
  }, [confirmRemove]);
  // two-step button instead of window.confirm (not reliable inside the desktop webview)
  const remove = async () => {
    if (!confirmRemove) { setConfirmRemove(true); return; }
    setConfirmRemove(false);
    try { update(await api.removeSession()); setEditing(true); } catch (x) { toast(String((x as Error).message ?? x), "error"); }
  };

  return (
    <section className="settings-sec">
      <h3>TradingView</h3>
      {tv.configured && (
        <div className={tv.logged_in ? "account ok" : "account bad"}>
          {tv.logged_in ? <>
            <span className="avatar" aria-hidden="true">{(tv.username ?? "?").slice(0, 1).toUpperCase()}</span>
            <span><b>{tv.username}</b> <span className={tv.is_pro ? "badge ok" : "badge warn"}>{planLabel(tv.pro_plan)}</span>
              <div className="small muted">sessionid {tv.sessionid}{tv.has_sign ? " · sessionid_sign ✓" : ""}</div></span>
          </> : <span>⚠ {tv.error}</span>}
          <span className="account-actions">
            {!editing && <button className="chip" onClick={() => setEditing(true)}>{t("Replace")}</button>}
            <button className={confirmRemove ? "chip danger armed" : "chip danger"} onClick={remove}
              title={t("Remove the TradingView session from this computer?")}>{confirmRemove ? t("Click again to remove") : t("Remove")}</button>
          </span>
        </div>
      )}
      {tv.logged_in && !tv.is_pro && <div className="small warn-text">{t("Free plan: futures and some exchanges are delayed or unavailable in realtime.")}</div>}
      {editing && (
        <form className="settings-form" onSubmit={submit}>
          <label>
            <span>sessionid</span>
            <span className="pw">
              <input type={show ? "text" : "password"} value={sid} onChange={(e) => setSid(e.target.value)} autoFocus
                autoComplete="off" spellCheck={false} placeholder={t("Paste the sessionid cookie")} />
              <button type="button" className="icon" onClick={() => setShow(!show)} aria-label={show ? t("Hide") : t("Show")}>{show ? t("Hide") : t("Show")}</button>
            </span>
          </label>
          <label>
            <span>sessionid_sign <span className="muted small">{t("(optional, some accounts need it)")}</span></span>
            <input type={show ? "text" : "password"} value={sign} onChange={(e) => setSign(e.target.value)} autoComplete="off" spellCheck={false} />
          </label>
          {err && <div className="err">{err}</div>}
          <div className="settings-actions">
            <button className="primary" disabled={!sid.trim() || busy}>{busy ? t("Checking…") : t("Check & save")}</button>
            {tv.configured && <button type="button" className="chip" onClick={() => { setEditing(false); setErr(""); }}>{t("Cancel")}</button>}
          </div>
          <details className="help small">
            <summary>{t("Where do I find it?")}</summary>
            <ol>
              <li>{t("Open tradingview.com in Chrome/Edge/Firefox and log in.")}</li>
              <li>{t("Open DevTools (F12 or ⌥⌘I) → Application (Storage in Firefox) → Cookies → https://www.tradingview.com.")}</li>
              <li>{t("Copy the value of sessionid (and sessionid_sign) and paste it here.")}</li>
            </ol>
            <p className="warn-text">{t("The sessionid is a full login to your TradingView account. Never share it; logging out on tradingview.com invalidates it.")}</p>
          </details>
          <p className="small muted disclaimer">{t("Research tool, not affiliated with TradingView. It runs only on this computer with your own account; you are responsible for following TradingView's Terms of Use. Use at your own risk.")}</p>
        </form>
      )}
    </section>
  );
}

function NotifySection({ s, update, toast }: { s: Settings; update: (n: Settings) => void; toast: Toast }) {
  const n = s.notify;
  const [tgToken, setTgToken] = useState("");
  const [tgChat, setTgChat] = useState(n.telegram.chat_id ?? "");
  const [hook, setHook] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const dirty = !!tgToken.trim() || !!hook.trim() || tgChat.trim() !== (n.telegram.chat_id ?? "");

  const save = async (patch: NotifyPatch) => {
    setBusy(true); setErr("");
    try {
      const r = await api.saveNotify(patch);
      update(r); setTgToken(""); setHook(""); setTgChat(r.notify.telegram.chat_id ?? "");
      return true;
    } catch (x) { setErr(String((x as Error).message ?? x)); return false; } finally { setBusy(false); }
  };
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    const patch: NotifyPatch = {};
    if (tgToken.trim()) patch.telegram_bot_token = tgToken.trim();
    if (tgChat.trim() !== (n.telegram.chat_id ?? "")) patch.telegram_chat_id = tgChat.trim();
    if (hook.trim()) patch.discord_webhook_url = hook.trim();
    if (await save(patch)) toast(t("Notification settings saved"), "info");
  };
  const test = () => api.notifyTest().then(() => toast(t("Test message sent"), "info")).catch((e) => toast(String(e.message ?? e), "error"));

  return (
    <section className="settings-sec">
      <h3>{t("Alert notifications")}</h3>
      <p className="small muted">{t("Server-side alerts are always shown in the browser. Add Telegram or Discord to get them on your phone too.")}</p>
      <form className="settings-form" onSubmit={submit}>
        <label>
          <span>Telegram bot token {n.telegram.bot_token && <span className="badge ok">{n.telegram.bot_token}</span>}</span>
          <span className="pw">
            <input type="password" value={tgToken} onChange={(e) => setTgToken(e.target.value)} autoComplete="off" spellCheck={false}
              placeholder={n.telegram.bot_token ? t("Saved — type to replace") : "123456789:AA…"} />
            {n.telegram.bot_token && <button type="button" className="icon" onClick={() => save({ telegram_bot_token: "" })} aria-label={t("Remove")} title={t("Remove")}>✕</button>}
          </span>
        </label>
        <label>
          <span>Telegram chat id</span>
          <input value={tgChat} onChange={(e) => setTgChat(e.target.value)} autoComplete="off" spellCheck={false} placeholder="-1001234567890 / @channel" />
        </label>
        <label>
          <span>Discord webhook URL {n.discord.webhook && <span className="badge ok">{t("saved")}</span>}</span>
          <span className="pw">
            <input type="password" value={hook} onChange={(e) => setHook(e.target.value)} autoComplete="off" spellCheck={false}
              placeholder={n.discord.webhook ?? "https://discord.com/api/webhooks/…"} />
            {n.discord.webhook && <button type="button" className="icon" onClick={() => save({ discord_webhook_url: "" })} aria-label={t("Remove")} title={t("Remove")}>✕</button>}
          </span>
        </label>
        {err && <div className="err">{err}</div>}
        <div className="settings-actions">
          <button className="primary" disabled={!dirty || busy}>{busy ? t("Saving…") : t("Save")}</button>
          <button type="button" className="chip" disabled={!n.telegram.configured && !n.discord.configured} onClick={test}>{t("Send test")}</button>
          <span className="small muted">
            {n.telegram.configured ? "Telegram ✓" : ""}{n.telegram.configured && n.discord.configured ? " · " : ""}{n.discord.configured ? "Discord ✓" : ""}
          </span>
        </div>
      </form>
    </section>
  );
}

function ProSection({ toast }: { toast: Toast }) {
  const [p, setP] = useState<ProStatus | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [confirmOut, setConfirmOut] = useState(false);
  const run = async (fn: () => Promise<ProStatus>) => {
    setBusy(true); setErr("");
    try { setP(await fn()); } catch (x) { setErr(String((x as Error).message ?? x)); } finally { setBusy(false); }
  };
  useEffect(() => { api.pro().then(setP).catch((x) => setErr(String(x.message ?? x))); }, []);
  // while a sign-in code is pending, poll until the server-side poller finishes
  const pending = !!p?.pending;
  useEffect(() => {
    if (!pending) return;
    const iv = setInterval(() => api.pro().then((n) => {
      setP(n);
      if (!n.pending && n.signed_in) toast(t("Signed in to Pro as {u}", { u: n.name ?? "?" }), "info");
    }).catch(() => {}), 2000);
    return () => clearInterval(iv);
  }, [pending, toast]);
  useEffect(() => {
    if (!confirmOut) return;
    const tm = setTimeout(() => setConfirmOut(false), 4000);
    return () => clearTimeout(tm);
  }, [confirmOut]);
  const logout = () => {
    if (!confirmOut) { setConfirmOut(true); return; }
    setConfirmOut(false); run(api.proLogout);
  };
  const openPage = (page: "account" | "activate") => api.proOpen(page).catch((x) => setErr(String(x.message ?? x)));
  if (!p) return null;
  const date = (ts: number | null) => ts ? new Date(ts * 1000).toLocaleDateString() : "";

  return (
    <section className="settings-sec">
      <h3>Pro</h3>
      {!p.available && <p className="small muted">{t("Pro sign-in is not available in this build yet.")}</p>}
      {p.available && !p.signed_in && !p.pending && <>
        <p className="small muted">{t("Pro features (GEX levels, setup scanner, IV term structure, alert templates), the private Discord channel and invite-only indicators.")}</p>
        <div className="settings-actions">
          <button className="primary" disabled={busy} onClick={() => run(api.proLogin)}>{busy ? t("Opening…") : t("Sign in with your Pro account")}</button>
        </div>
      </>}
      {p.pending && (
        <div className="account">
          <span>{t("Approve this code in your browser:")} <b className="mono">{p.pending.user_code}</b>
            <div className="small muted"><span className="spinner" /> {t("Waiting for approval…")} · <button type="button" className="link" onClick={() => openPage("activate")}>{t("Open the page again")}</button></div></span>
          <span className="account-actions"><button className="chip" onClick={() => run(api.proCancel)}>{t("Cancel")}</button></span>
        </div>
      )}
      {p.signed_in && (
        <div className={p.active ? "account ok" : "account"}>
          <span className="avatar" aria-hidden="true">{(p.name ?? "?").slice(0, 1).toUpperCase()}</span>
          <span><b>{p.name}</b> <span className={p.active ? "badge ok" : "badge warn"}>{p.active ? t("Pro active") : t("Not subscribed")}</span>
            {p.active && p.period_end && <div className="small muted">{t("renews {d}", { d: date(p.period_end) })}</div>}</span>
          <span className="account-actions">
            <button className="chip" disabled={busy} onClick={() => run(api.proRefresh)}>{t("Refresh")}</button>
            <button className={confirmOut ? "chip danger armed" : "chip danger"} onClick={logout}>{confirmOut ? t("Click again to sign out") : t("Sign out")}</button>
          </span>
        </div>
      )}
      {p.signed_in && p.account_url && (
        <div className="small"><button type="button" className="link" onClick={() => openPage("account")}>{p.active ? t("Account") : t("Subscribe / manage billing")} ↗</button></div>
      )}
      {p.active && <div className="small muted">{p.module.name
        ? (p.module.error ? <span className="warn-text">{p.module.error}</span> : t("Pro module {v} loaded", { v: p.module.version ?? "" }))
        : t("Pro module not installed yet — it will be offered as a download.")}</div>}
      {(err || p.error) && <div className="err">{err || p.error}</div>}
    </section>
  );
}

function LockIcon() {
  return (
    <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true" style={{ verticalAlign: "-1px" }}>
      <rect x="4" y="11" width="16" height="10" rx="2" /><path d="M8 11V7a4 4 0 0 1 8 0v4" />
    </svg>
  );
}
