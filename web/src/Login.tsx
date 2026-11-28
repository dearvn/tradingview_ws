import { useState } from "react";
import { api } from "./api";
import { t } from "./i18n";

export function Login({ onDone }: { onDone: () => void }) {
  const [token, setToken] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true); setErr("");
    try { await api.login(token.trim()); onDone(); } catch (x) { setErr(String((x as Error).message ?? x)); } finally { setBusy(false); }
  };
  return (
    <div className="login">
      <form className="modal" onSubmit={submit}>
        <h2>TV Realtime</h2>
        <p className="muted">{t("This page needs the access token of the running app. Open it with ./scripts/run.sh open (logs you in automatically), or paste the token from launch.json.")}</p>
        <input type="password" autoFocus value={token} onChange={(e) => setToken(e.target.value)} placeholder={t("Access token")} aria-label={t("Access token")} />
        {err && <div className="err">{err}</div>}
        <button className="primary" disabled={!token || busy}>{busy ? t("Checking…") : t("Enter")}</button>
      </form>
    </div>
  );
}
