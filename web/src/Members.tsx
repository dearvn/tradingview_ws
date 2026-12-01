import { useEffect, useMemo, useState } from "react";
import { api, type Member, type TvScript } from "./api";
import { t } from "./i18n";

const DAY = 86400000;
const isoDay = (d: Date) => d.toISOString().slice(0, 10);
const addDays = (n: number) => isoDay(new Date(Date.now() + n * DAY));
/** Expiration as a YYYY-MM-DD in local time (TradingView stores end of day UTC). */
const expDay = (e: string | null) => (e ? e.slice(0, 10) : "");
const daysLeft = (e: string | null) => (e ? Math.ceil((new Date(e).getTime() - Date.now()) / DAY) : null);

type Filter = "all" | "never" | "expiring" | "expired";

/** Who can use one invite-only script: list, add, change expiration, remove. */
export function MembersView({ script, onBack }: { script: TvScript; onBack: () => void }) {
  const [members, setMembers] = useState<Member[] | null>(null);
  const [error, setError] = useState("");
  const [q, setQ] = useState("");
  const [filter, setFilter] = useState<Filter>("all");
  const [busy, setBusy] = useState<string | null>(null);
  const [editing, setEditing] = useState<string | null>(null);
  const [confirmRemove, setConfirmRemove] = useState<string | null>(null);
  // add form
  const [name, setName] = useState("");
  const [never, setNever] = useState(true);
  const [until, setUntil] = useState(addDays(30));

  const load = () => {
    setError("");
    api.members(script.id).then(setMembers).catch((e) => { setError(String(e.message ?? e)); setMembers([]); });
  };
  useEffect(load, [script.id]);

  const counts = useMemo(() => {
    const c = { all: 0, never: 0, expiring: 0, expired: 0 };
    for (const m of members ?? []) {
      c.all++;
      const d = daysLeft(m.expiration);
      if (d === null) c.never++;
      else if (d < 0) c.expired++;
      else if (d <= 7) c.expiring++;
    }
    return c;
  }, [members]);

  const needle = q.trim().toLowerCase();
  const shown = (members ?? []).filter((m) => {
    if (needle && !m.username.toLowerCase().includes(needle)) return false;
    const d = daysLeft(m.expiration);
    if (filter === "never") return d === null;
    if (filter === "expiring") return d !== null && d >= 0 && d <= 7;
    if (filter === "expired") return d !== null && d < 0;
    return true;
  });

  const save = async (username: string, expiration: string | null) => {
    setBusy(username); setError("");
    try {
      const m = await api.setMember(script.id, username, expiration);
      setMembers((all) => {
        const rest = (all ?? []).filter((x) => x.username.toLowerCase() !== m.username.toLowerCase());
        return [m, ...rest];
      });
      setEditing(null);
      return true;
    } catch (e) { setError(String((e as Error).message ?? e)); return false; } finally { setBusy(null); }
  };

  const add = async () => {
    const u = name.trim();
    if (!u) { setError(t("Type a TradingView username first")); return; }
    if (await save(u, never ? null : until)) setName("");
  };

  const remove = async (username: string) => {
    setBusy(username); setError("");
    try {
      await api.removeMember(script.id, username);
      setMembers((all) => (all ?? []).filter((x) => x.username !== username));
    } catch (e) { setError(String((e as Error).message ?? e)); } finally { setBusy(null); setConfirmRemove(null); }
  };

  return (
    <div className="members">
      <div className="members-head">
        <button className="chip" onClick={onBack}>← {t("Indicators")}</button>
        <b className="name">{script.name}</b>
        <button className="chip" onClick={load} title={t("Reload")}>↻</button>
      </div>

      <div className="members-add">
        <input className="user-input" value={name} onChange={(e) => setName(e.target.value)} placeholder={t("TradingView username")}
          onKeyDown={(e) => e.key === "Enter" && add()} />
        <label className="check"><input type="checkbox" checked={never} onChange={() => setNever(!never)} />{t("Never expires")}</label>
        {!never && <>
          <input type="date" value={until} min={isoDay(new Date())} onChange={(e) => setUntil(e.target.value)} />
          {[30, 90, 365].map((n) => <button key={n} className="chip" onClick={() => setUntil(addDays(n))}>+{n}d</button>)}
        </>}
        <button className="chip on" disabled={busy !== null} onClick={add}>
          {busy === name.trim() && <span className="spinner" />}{t("Add")}</button>
      </div>

      <div className="members-filter">
        <input value={q} onChange={(e) => setQ(e.target.value)} placeholder={t("Search members")} />
        {(["all", "never", "expiring", "expired"] as Filter[]).map((f) => (
          <button key={f} className={filter === f ? "chip on" : "chip"} onClick={() => setFilter(f)}>
            {t({ all: "All", never: "Never expires", expiring: "Expires in 7 days", expired: "Expired" }[f])} · {counts[f]}
          </button>
        ))}
      </div>

      {error && <div className="pane-banner bad tvlib-error">⚠ {error}</div>}
      <div className="tvlib-list members-list">
        {members === null && <div className="muted"><span className="spinner" /> {t("Loading…")}</div>}
        {members !== null && shown.length === 0 && !error && <div className="muted">{members.length ? t("Nothing found") : t("No members yet")}</div>}
        {shown.map((m) => {
          const d = daysLeft(m.expiration);
          const cls = d === null ? "ok" : d < 0 ? "bad" : d <= 7 ? "warn" : "";
          return (
            <div key={m.username} className="member-row">
              {m.userpic ? <img className="avatar" src={m.userpic} alt="" referrerPolicy="no-referrer" /> : <span className="avatar" />}
              <span className="name" title={m.created ? t("Added {d}", { d: m.created.slice(0, 10) }) : undefined}>{m.username}</span>
              {editing === m.username
                ? <ExpiryEditor initial={m.expiration} busy={busy === m.username} onCancel={() => setEditing(null)}
                    onSave={(exp) => save(m.username, exp)} />
                : <button className={`badge ${cls}`} onClick={() => setEditing(m.username)} title={t("Change expiration")}>
                    {d === null ? t("Never") : d < 0 ? t("Expired {d}", { d: expDay(m.expiration) }) : t("Until {d}", { d: expDay(m.expiration) })}
                    {d !== null && d >= 0 && <span className="muted"> · {t("{n}d left", { n: d })}</span>}
                  </button>}
              {confirmRemove === m.username
                ? <span className="confirm">
                    <button className="chip bad" disabled={busy !== null} onClick={() => remove(m.username)}>
                      {busy === m.username && <span className="spinner" />}{t("Remove access")}</button>
                    <button className="chip" onClick={() => setConfirmRemove(null)}>{t("Cancel")}</button>
                  </span>
                : <button className="icon" title={t("Remove")} onClick={() => setConfirmRemove(m.username)}>✕</button>}
            </div>
          );
        })}
      </div>
      <p className="muted small">{t("Changes go straight to TradingView, the same as its \"Manage access\" dialog.")}</p>
    </div>
  );
}

function ExpiryEditor({ initial, busy, onSave, onCancel }: {
  initial: string | null; busy: boolean; onSave: (exp: string | null) => void; onCancel: () => void;
}) {
  const [never, setNever] = useState(initial === null);
  const [until, setUntil] = useState(expDay(initial) || addDays(30));
  return (
    <span className="expiry-edit">
      <label className="check"><input type="checkbox" checked={never} onChange={() => setNever(!never)} />{t("Never")}</label>
      {!never && <input type="date" value={until} min={isoDay(new Date())} onChange={(e) => setUntil(e.target.value)} />}
      <button className="chip on" disabled={busy} onClick={() => onSave(never ? null : until)}>{busy && <span className="spinner" />}{t("Save")}</button>
      <button className="chip" onClick={onCancel}>{t("Cancel")}</button>
    </span>
  );
}

type Row = { script: TvScript; m: Member };
const isInviteOnly = (s: TvScript) => s.source === "published" && s.access === "closed_needs_auth";
const rowKey = (r: Row) => `${r.script.id}|${r.m.username.toLowerCase()}`;

/** Every member of every invite-only script in one list, each row tagged with its script. */
export function AllMembersView({ scripts }: { scripts: TvScript[] | null }) {
  const own = useMemo(() => (scripts ?? []).filter(isInviteOnly).sort((a, b) => a.name.localeCompare(b.name)), [scripts]);
  const [rows, setRows] = useState<Row[] | null>(null);
  const [errors, setErrors] = useState<string[]>([]);
  const [error, setError] = useState("");
  const [q, setQ] = useState("");
  const [only, setOnly] = useState("");          // script id filter, "" = all
  const [filter, setFilter] = useState<Filter>("all");
  const [busy, setBusy] = useState<string | null>(null);
  const [editing, setEditing] = useState<string | null>(null);
  const [confirmRemove, setConfirmRemove] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [target, setTarget] = useState("");      // script id for "add", "*" = all scripts
  const [notice, setNotice] = useState("");
  const [never, setNever] = useState(true);
  const [until, setUntil] = useState(addDays(30));

  const load = () => {
    if (!scripts) return;
    setRows(null); setErrors([]); setError("");
    // two at a time, one retry: TradingView resets connections when all scripts are asked at once
    const fetchOne = (s: TvScript) => api.members(s.id).catch(() => new Promise<Member[]>((r) => setTimeout(r, 1500)).then(() => api.members(s.id)));
    const queue = [...own], out: Row[] = [];
    const worker = async () => {
      for (let s = queue.shift(); s; s = queue.shift()) {
        const script = s;
        try { out.push(...(await fetchOne(script)).map((m) => ({ script, m }))); }
        catch (e) { setErrors((x) => [...x, `${script.name}: ${String((e as Error).message ?? e)}`]); }
      }
    };
    Promise.all([worker(), worker()]).then(() => setRows(out));
  };
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(load, [scripts, own]);
  useEffect(() => { if (!target && own.length) setTarget(own[0].id); }, [own, target]);

  const status = (m: Member): Filter => {
    const d = daysLeft(m.expiration);
    return d === null ? "never" : d < 0 ? "expired" : d <= 7 ? "expiring" : "all";
  };
  const needle = q.trim().toLowerCase();
  const scoped = (rows ?? []).filter((r) => (!only || r.script.id === only)
    && (!needle || r.m.username.toLowerCase().includes(needle) || r.script.name.toLowerCase().includes(needle)));
  const counts = { all: scoped.length, never: 0, expiring: 0, expired: 0 };
  for (const r of scoped) { const s = status(r.m); if (s !== "all") counts[s]++; }
  const shown = scoped.filter((r) => filter === "all" || status(r.m) === filter)
    .sort((a, b) => a.m.username.localeCompare(b.m.username, undefined, { sensitivity: "base" }) || a.script.name.localeCompare(b.script.name));
  const users = new Set(scoped.map((r) => r.m.username.toLowerCase())).size;

  const upsert = (script: TvScript, m: Member) => setRows((all) => [{ script, m },
    ...(all ?? []).filter((x) => !(x.script.id === script.id && x.m.username.toLowerCase() === m.username.toLowerCase()))]);

  const save = async (script: TvScript, username: string, expiration: string | null) => {
    const key = `${script.id}|${username.toLowerCase()}`;
    setBusy(key); setError("");
    try { upsert(script, await api.setMember(script.id, username, expiration)); setEditing(null); return true; }
    catch (e) { setError(`${script.name}: ${String((e as Error).message ?? e)}`); return false; }
    finally { setBusy(null); }
  };

  const add = async () => {
    const u = name.trim();
    setNotice("");
    if (!u) { setError(t("Type a TradingView username first")); return; }
    const targets = target === "*" ? own : own.filter((s) => s.id === target);
    let ok = true;
    for (const s of targets) ok = (await save(s, u, never ? null : until)) && ok;
    if (ok) {
      setName("");
      setNotice(t("{u} can now use {s}", { u, s: targets.length > 1 ? t("all invite-only scripts") : targets[0]?.name ?? "" }));
    }
  };

  const remove = async (r: Row) => {
    const key = rowKey(r);
    setBusy(key); setError("");
    try {
      await api.removeMember(r.script.id, r.m.username);
      setRows((all) => (all ?? []).filter((x) => rowKey(x) !== key));
    } catch (e) { setError(`${r.script.name}: ${String((e as Error).message ?? e)}`); }
    finally { setBusy(null); setConfirmRemove(null); }
  };

  if (scripts && !own.length) return <div className="muted">{t("You have no invite-only scripts")}</div>;
  return (
    <div className="members">
      <div className="members-add">
        <input className="user-input" value={name} onChange={(e) => setName(e.target.value)} placeholder={t("TradingView username")}
          onKeyDown={(e) => e.key === "Enter" && add()} />
        <select value={target} onChange={(e) => setTarget(e.target.value)} title={t("Script")}>
          {own.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
          {own.length > 1 && <option value="*">{t("All invite-only scripts")}</option>}
        </select>
        <label className="check"><input type="checkbox" checked={never} onChange={() => setNever(!never)} />{t("Never expires")}</label>
        {!never && <>
          <input type="date" value={until} min={isoDay(new Date())} onChange={(e) => setUntil(e.target.value)} />
          {[30, 90, 365].map((n) => <button key={n} className="chip" onClick={() => setUntil(addDays(n))}>+{n}d</button>)}
        </>}
        <button className="chip on" disabled={busy !== null || !target} onClick={add}>
          {busy?.endsWith(`|${name.trim().toLowerCase()}`) && <span className="spinner" />}{t("Add")}</button>
      </div>

      <div className="members-filter">
        <input value={q} onChange={(e) => setQ(e.target.value)} placeholder={t("Search user or script")} />
        <select value={only} onChange={(e) => setOnly(e.target.value)}>
          <option value="">{t("All scripts")}</option>
          {own.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
        </select>
        <button className="chip" onClick={load} title={t("Reload")}>↻</button>
      </div>
      <div className="members-filter">
        {(["all", "never", "expiring", "expired"] as Filter[]).map((f) => (
          <button key={f} className={filter === f ? "chip on" : "chip"} onClick={() => setFilter(f)}>
            {t({ all: "All", never: "Never expires", expiring: "Expires in 7 days", expired: "Expired" }[f])} · {counts[f]}
          </button>
        ))}
        {rows && <span className="muted small">{t("{n} people", { n: users })}</span>}
      </div>

      {notice && <div className="notice small">✓ {notice}</div>}
      {error && <div className="pane-banner bad tvlib-error">⚠ {error}</div>}
      {errors.map((x) => <div key={x} className="pane-banner bad tvlib-error">⚠ {x}</div>)}
      <div className="tvlib-list members-list">
        {rows === null && <div className="muted"><span className="spinner" /> {t("Loading…")}</div>}
        {rows !== null && shown.length === 0 && <div className="muted">{rows.length ? t("Nothing found") : t("No members yet")}</div>}
        {shown.map((r) => {
          const { m, script } = r, key = rowKey(r), d = daysLeft(m.expiration);
          const cls = d === null ? "ok" : d < 0 ? "bad" : d <= 7 ? "warn" : "";
          return (
            <div key={key} className="member-row">
              {m.userpic ? <img className="avatar" src={m.userpic} alt="" referrerPolicy="no-referrer" /> : <span className="avatar" />}
              <span className="name" title={m.created ? t("Added {d}", { d: m.created.slice(0, 10) }) : undefined}>{m.username}</span>
              <button className="script-tag" title={t("Show only this script")} onClick={() => setOnly(script.id)}>{script.name}</button>
              {editing === key
                ? <ExpiryEditor initial={m.expiration} busy={busy === key} onCancel={() => setEditing(null)}
                    onSave={(exp) => save(script, m.username, exp)} />
                : <button className={`badge ${cls}`} onClick={() => setEditing(key)} title={t("Change expiration")}>
                    {d === null ? t("Never") : d < 0 ? t("Expired {d}", { d: expDay(m.expiration) }) : t("Until {d}", { d: expDay(m.expiration) })}
                    {d !== null && d >= 0 && <span className="muted"> · {t("{n}d left", { n: d })}</span>}
                  </button>}
              {confirmRemove === key
                ? <span className="confirm">
                    <button className="chip bad" disabled={busy !== null} onClick={() => remove(r)}>
                      {busy === key && <span className="spinner" />}{t("Remove access")}</button>
                    <button className="chip" onClick={() => setConfirmRemove(null)}>{t("Cancel")}</button>
                  </span>
                : <button className="icon" title={t("Remove")} onClick={() => setConfirmRemove(key)}>✕</button>}
            </div>
          );
        })}
      </div>
      <p className="muted small">{t("Changes go straight to TradingView, the same as its \"Manage access\" dialog.")}</p>
    </div>
  );
}
