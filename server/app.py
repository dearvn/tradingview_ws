"""Local realtime chart server.

    ./scripts/run.sh                       # = python -m server: random port, per-launch token, opens browser
    python -m server open                  # open the running instance again
    ./scripts/install-service.sh           # macOS launchd: start at login, restart on crash

Browser protocol on /ws (JSON):
  -> {"op": "sub",   "type": "bars",  "symbol": "CME_MINI:ES1!", "interval": "5", "candles": 1000}
  -> {"op": "sub",   "type": "quote", "symbol": "CME_MINI:ES1!"}
  -> {"op": "sub",   "type": "study", "key": "<client key>", "symbol", "interval", "candles",
      "study": {"id": "USER;…" | "PUB;…" | "STD;…", "version": "7.0" | "last", "inputs": {"in_0": …}}}
  -> {"op": "unsub", "key": "<key>"}
  -> {"op": "more",  "key": "<bars key>", "count": 500}
  <- {"type": "history" | "bar", "key", "bars": [...]}
  <- {"type": "quote",   "key", "quote": {...}}
  <- {"type": "status",  "key", "state": connecting|connected|reconnecting|auth_error|stopped, "detail"}
  <- {"type": "error",   "key", "message"}
  <- {"type": "study_meta", "key", "spec", "inputs"}       (render spec, see tradingview_ws.pine.build_spec)
  <- {"type": "study_history" | "study_update", "key", "rows": [[time, p0|null, …], …]}
  <- {"type": "study_graphics", "key", "graphics": {labels, boxes, lines, tables, skipped}}  (pine.graphics_snapshot)
  <- server events without key: alerts, alert_fired, drawings, repaint, pro, signal

Security (see server/security.py): every /api and /ws call needs the per-launch token
(cookie from POST /api/login, or Bearer), Host must be loopback/ALLOWED_HOSTS, foreign Origins are refused.
Secrets (TradingView session, Telegram, Discord) live in the OS keychain - see server/config.py.
"""

import asyncio
import logging
import os
import re
import threading
import time
import uuid
from typing import Any, Optional

import requests
from fastapi import FastAPI, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import security
from .core import (DATA, LOOP, ROOT, SECRETS, JsonStore, broadcast, clear_session, clients, get_user,
                   session_cookies, session_error, set_session)
from .alerts import AlertEngine, notify_channels, send_external
from . import signals as sig_mod
from . import sigstats
from . import canary as canary_mod
from .monitor import Monitor
from .hubs import acquire, hub_key, hubs, release, study_hash
from .ivhistory import IVHistory
from . import members as tv_members
from .studywatch import RepaintChecks, fetch_history
from . import pinebt
from . import pinelint
from . import sigclass
from . import pit as pit_mod
from . import trials as trials_mod
from . import pro as pro_mod

from tradingview_ws import options as tv_options  # noqa: E402
from tradingview_ws import pine  # noqa: E402
from tradingview_ws.auth import TV_URL, USER_AGENT, TradingViewAuthError  # noqa: E402

log = logging.getLogger("server")
app = FastAPI(title="tradingview_ws chart server")

signal_bus = sig_mod.SignalBus(os.path.join(DATA, "signals.db"),
                               JsonStore(os.path.join(DATA, "signals.json"), {"enabled": False, "accepted_at": None}),
                               SECRETS, broadcast)
alert_engine = AlertEngine(os.path.join(DATA, "alerts.json"), lambda: get_user(), broadcast, signals=signal_bus)
drawing_store = JsonStore(os.path.join(DATA, "drawings.json"), {})
iv_history = IVHistory()
monitor = Monitor(JsonStore(os.path.join(DATA, "lab.json"), {}), sigstats.fetch_bars, canary_mod.run,
                  lambda: signal_bus.log.list(2000), send_external, broadcast,
                  journal=os.path.join(DATA, "lab_journal.jsonl"))
trial_log = trials_mod.TrialLog(JsonStore(os.path.join(DATA, "bt_trials.json"), {}))
repaint_checks = RepaintChecks(broadcast, os.path.join(DATA, "repaint_checks.json"), send_external)
alert_engine.repaint_gate = repaint_checks.gate  # no trade signals from an indicator that repaints


def save_state():
    """Called by server/__main__.py when the server stops: the periodic saves run every few seconds."""
    repaint_checks._save_quietly()
pit_store = pit_mod.PitStore(os.path.join(DATA, "pit.db"))
pro = pro_mod.Pro(SECRETS, on_change=lambda st: broadcast({"type": "pro", "status": st}))
STARTED = time.time()

# ------------------------------------------------------------------ auth
@app.middleware("http")
async def guard(request: Request, call_next):
    denied = security.check(request.url.path, request.headers, request.cookies)
    if denied:
        return JSONResponse({"detail": denied[1]}, status_code=denied[0])
    return await call_next(request)


@app.exception_handler(requests.RequestException)
async def upstream_error(request: Request, exc: requests.RequestException):
    """TradingView unreachable / reset the connection: say so instead of a bare 500."""
    log.warning("upstream error on %s: %s", request.url.path, exc)
    return JSONResponse({"detail": "Cannot reach TradingView right now - try again in a moment"}, status_code=502)


class LoginIn(BaseModel):
    token: str


@app.get("/api/auth")
def auth_status(request: Request):
    return {"required": True, "ok": security.token_ok(security.token_from(request.headers, request.cookies))}


@app.post("/api/login")
def login(body: LoginIn, response: Response):
    if not security.token_ok(body.token):
        raise HTTPException(401, "invalid token")
    # session cookie: the token changes on every launch anyway
    response.set_cookie(security.COOKIE, body.token, httponly=True, samesite="strict")
    return {"ok": True}


@app.on_event("startup")
async def _startup():
    LOOP["loop"] = asyncio.get_running_loop()
    host = os.getenv("HOST", "127.0.0.1")
    if host not in security.LOOPBACK and not os.getenv("ALLOWED_HOSTS"):
        log.warning("HOST=%s but ALLOWED_HOSTS is empty: only loopback Host headers will be accepted", host)
    if security.TOKEN_GENERATED and not os.getenv("TVWS_LAUNCHER"):
        log.warning("APP_TOKEN not set - generated one for this run. Start with `python -m server` "
                    "(opens the browser logged in) or set APP_TOKEN.")
    await asyncio.to_thread(alert_engine.start)
    signal_bus.start_reports()
    iv_history.start()
    monitor.start()
    pro.start()
    await asyncio.to_thread(repaint_checks.load)  # running checks resume recording


# ------------------------------------------------------------------ websocket
@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket):
    denied = security.check("/ws", ws.headers, ws.cookies)
    if denied:
        await ws.close(code=4401 if denied[0] == 401 else 4403)
        return
    await ws.accept()
    q: asyncio.Queue = asyncio.Queue()
    mine = {}  # client key -> hub
    alias = {}  # study hub key -> {client keys}: the browser names its study subscriptions
    clients.add(q)

    def renamed(m):
        keys = alias.get(m.get("key")) if isinstance(m, dict) else None
        return [{**m, "key": k} for k in keys] if keys else [m]

    async def pump():
        while True:
            for m in renamed(await q.get()):
                await ws.send_json(m)

    sender = asyncio.create_task(pump())
    try:
        while True:
            msg = await ws.receive_json()
            op = msg.get("op")
            if op == "sub" and msg.get("type") == "study":
                ckey = str(msg.get("key") or "")
                if not ckey or ckey in mine:
                    continue
                if len(ckey) > 300:  # never truncate: the browser could not match the replies
                    await ws.send_json({"type": "error", "key": ckey, "message": "subscription key too long"})
                    continue
                try:
                    study = _study_ref(msg.get("study"))
                    symbol = str(msg["symbol"]).upper()
                    interval = str(msg.get("interval", "5"))
                    await asyncio.to_thread(get_user)
                    hub = acquire("study", symbol, interval, int(msg.get("candles", 1000)), study)
                except Exception as e:
                    await ws.send_json({"type": "error", "key": ckey, "message": str(e)})
                    continue
                alias.setdefault(hub.key, set()).add(ckey)
                mine[ckey] = hub
                for m in hub.replay():
                    q.put_nowait(m)
                hub.subscribers.add(q)
                continue
            if op == "sub":
                kind = "bars" if msg.get("type") == "bars" else "quote"
                symbol = str(msg["symbol"]).upper()
                interval = str(msg.get("interval", "5")) if kind == "bars" else None
                key = hub_key(kind, symbol, interval)
                if key in mine:
                    continue
                try:
                    await asyncio.to_thread(get_user)
                    hub = acquire(kind, symbol, interval, int(msg.get("candles", 1000)))
                except Exception as e:
                    await ws.send_json({"type": "error", "key": key, "message": str(e)})
                    continue
                hub.subscribers.add(q)
                mine[key] = hub
                q.put_nowait(hub.status)
                if hub.last:
                    q.put_nowait(hub.last)
            elif op == "more":
                hub = mine.get(msg.get("key"))
                if hub:
                    await asyncio.to_thread(hub.more, int(msg.get("count", 500)))
            elif op == "unsub":
                ckey = msg.get("key")
                hub = mine.pop(ckey, None)
                if hub:
                    keys = alias.get(hub.key)
                    if keys:
                        keys.discard(ckey)
                        if keys:
                            continue  # another pane of this browser still uses the same study
                        alias.pop(hub.key, None)
                    release(hub, q)
    except WebSocketDisconnect:
        pass
    finally:
        clients.discard(q)
        sender.cancel()
        for hub in set(mine.values()):
            release(hub, q)


# ------------------------------------------------------------------ health / session
def _user_info(force=False):
    try:
        u = get_user(force)
    except Exception as e:
        return {"logged_in": False, "error": f"sessionid error: {e}"}
    if not u:
        return {"logged_in": False, "error": "No TradingView session - add your sessionid in Settings (data may be delayed)"}
    return {"logged_in": True, "username": u["username"], "pro_plan": u["pro_plan"],
            "is_pro": u["is_pro"], "warning": session_error()}


@app.get("/api/session")
def session():
    return _user_info()


@app.get("/api/health")
def health():
    try:
        user = get_user()
        sess = {"ok": bool(user), "error": session_error()}
    except Exception as e:
        sess = {"ok": False, "error": str(e)}
    return {
        "uptime": round(time.time() - STARTED),
        "session": sess,
        "hubs": [h.info() for h in list(hubs.values())],
        "alert_watchers": alert_engine.watchers_info(),
        "iv_history": {"tracked": iv_history.tracked.data, "last_run": iv_history.last_run,
                       "error": iv_history.last_error},
        "clients": len(clients),
    }


@app.post("/api/session/refresh")
def session_refresh():
    """Log in again with the stored sessionid (e.g. after TradingView expired the auth token)."""
    info = _user_info(force=True)
    if not info["logged_in"]:
        raise HTTPException(400, info["error"])
    return info


# ------------------------------------------------------------------ settings (secrets never leave the server)
def _mask(v):
    if not v:
        return None
    return v[:4] + "…" + v[-4:] if len(v) > 12 else "…" + v[-2:]


class SessionIn(BaseModel):
    sessionid: str
    sessionid_sign: str = ""


class NotifyIn(BaseModel):
    """None = keep, "" = remove."""
    telegram_bot_token: Optional[str] = None
    telegram_chat_id: Optional[str] = None
    discord_webhook_url: Optional[str] = None


TELEGRAM_TOKEN_RE = re.compile(r"^\d{5,}:[A-Za-z0-9_-]{30,}$")
TELEGRAM_CHAT_RE = re.compile(r"^(-?\d{3,}|@[A-Za-z0-9_]{5,})$")
DISCORD_HOOK_RE = re.compile(r"^https://(discord|discordapp|canary\.discord|ptb\.discord)\.com/api/webhooks/\d+/[\w-]+$")


@app.get("/api/settings")
def get_settings():
    sid, sign = session_cookies()
    tv = {"configured": bool(sid), "sessionid": _mask(sid), "has_sign": bool(sign)}
    if sid:
        tv.update(_user_info())
    hook = SECRETS.get("discord_webhook_url")
    ch = notify_channels()
    return {
        "tradingview": tv,
        "notify": {
            "telegram": {"configured": ch["telegram"], "bot_token": _mask(SECRETS.get("telegram_bot_token")),
                         "chat_id": SECRETS.get("telegram_chat_id")},
            "discord": {"configured": ch["discord"],
                        "webhook": hook and hook.split("/api/webhooks/")[0] + "/api/webhooks/…" + hook[-4:]},
        },
        "storage": SECRETS.store.name,
        "data_dir": DATA,
    }


@app.put("/api/settings/session")
def put_session(body: SessionIn):
    sid = body.sessionid.strip()
    if not re.fullmatch(r"[A-Za-z0-9]{20,64}", sid):
        raise HTTPException(400, "sessionid looks wrong: copy the value of the `sessionid` cookie (letters and digits only)")
    try:
        set_session(sid, body.sessionid_sign.strip() or None)
    except TradingViewAuthError as e:
        raise HTTPException(400, str(e))
    except requests.RequestException as e:
        raise HTTPException(502, f"cannot reach TradingView: {e}")
    return get_settings()


@app.delete("/api/settings/session")
def delete_session():
    clear_session()
    return get_settings()


@app.put("/api/settings/notify")
def put_notify(body: NotifyIn):
    vals = {k: v.strip() for k, v in body.model_dump().items() if v is not None}
    checks = {"telegram_bot_token": (TELEGRAM_TOKEN_RE, "Telegram bot token looks wrong (expected 123456:ABC…)"),
              "telegram_chat_id": (TELEGRAM_CHAT_RE, "Telegram chat id must be a number or @channel"),
              "discord_webhook_url": (DISCORD_HOOK_RE, "Discord webhook URL must be https://discord.com/api/webhooks/…")}
    for k, v in vals.items():
        rx, msg = checks[k]
        if v and not rx.match(v):
            raise HTTPException(400, msg)
    SECRETS.update(**vals)
    return get_settings()


# ------------------------------------------------------------------ search / TA
@app.get("/api/search")
def search(q: str, type: str = ""):
    params = {"text": q}
    if type:
        params["type"] = type
    r = requests.get("https://symbol-search.tradingview.com/symbol_search/", params=params,
                     headers={"Origin": TV_URL, "Referer": TV_URL + "/", "User-Agent": USER_AGENT}, timeout=10)
    if r.status_code != 200:
        raise HTTPException(r.status_code, r.text[:200])
    out = []
    clean = lambda s: s.replace("<em>", "").replace("</em>", "")  # noqa: E731
    for d in r.json()[:30]:
        prefix = d.get("prefix") or d.get("source_id") or d.get("exchange", "")
        name = d["symbol"]
        if d.get("type") == "futures" and d.get("contracts"):
            prefix = d["contracts"][0].get("prefix") or prefix
            name = d["contracts"][0]["symbol"]
        out.append({"id": f"{prefix.upper()}:{clean(name).upper()}", "description": clean(d.get("description", "")),
                    "type": d.get("type"), "exchange": d.get("exchange")})
    return out


TA_PERIODS = ["1", "5", "15", "60", "240", "1D", "1W", "1M"]
TA_KINDS = ["Recommend.All", "Recommend.MA", "Recommend.Other"]


@app.get("/api/ta")
def technical_analysis(symbol: str):
    cols = [k if p == "1D" else f"{k}|{p}" for p in TA_PERIODS for k in TA_KINDS]
    r = requests.post("https://scanner.tradingview.com/global/scan",
                      json={"symbols": {"tickers": [symbol.upper()]}, "columns": cols},
                      headers={"Origin": TV_URL, "User-Agent": USER_AGENT}, timeout=10)
    data = (r.json().get("data") or [{}])[0].get("d") if r.ok else None
    if not data:
        return {}
    out = {}
    for col, val in zip(cols, data):
        name, _, period = col.partition("|")
        out.setdefault(period or "1D", {})[name.split(".")[-1]] = val
    return out


# ------------------------------------------------------------------ the user's own TradingView content
_PINE_ID = re.compile(r"^(USER|PUB|STD|INDIC);[A-Za-z0-9_%.\-]{1,80}$")


def _study_ref(raw):
    """Validate a study reference from the browser: {id, version, inputs (scalars only)}."""
    if not isinstance(raw, dict) or not _PINE_ID.match(str(raw.get("id", ""))):
        raise ValueError("bad study id")
    version = str(raw.get("version") or "last")
    if not re.fullmatch(r"last|\d+(\.\d+)?", version):
        raise ValueError("bad study version")
    inputs = raw.get("inputs") or {}
    if not isinstance(inputs, dict) or len(inputs) > 200:
        raise ValueError("bad study inputs")
    clean = {}
    for k, v in inputs.items():
        if not re.fullmatch(r"in_\d{1,3}", str(k)):
            continue
        if not (v is None or isinstance(v, (bool, int, float)) or (isinstance(v, str) and len(v) <= 500)):
            raise ValueError(f"bad value for {k}")
        clean[k] = v
    return {"id": raw["id"], "version": version, "inputs": clean}


def _tv_session():
    sid, sign = session_cookies()
    if not sid:
        raise HTTPException(400, "Add your TradingView session in Settings first")
    return sid, sign


@app.get("/api/tv/scripts")
def tv_scripts():
    return pine.list_scripts(*_tv_session())


@app.get("/api/tv/layouts")
def tv_layouts():
    return pine.list_layouts(*_tv_session())


class MemberIn(BaseModel):
    username: str
    expiration: Optional[str] = None  # YYYY-MM-DD, None = never expires


def _members_call(fn, *a):
    try:
        return fn(*a, *_tv_session())
    except ValueError as e:
        raise HTTPException(400, str(e))
    except tv_members.MemberError as e:
        raise HTTPException(502, str(e))


@app.get("/api/tv/members")
def tv_members_list(pine_id: str):
    return _members_call(tv_members.list_members, pine_id)


@app.put("/api/tv/members")
def tv_members_set(pine_id: str, body: MemberIn):
    return _members_call(tv_members.set_member, pine_id, body.username.strip(), body.expiration)


@app.delete("/api/tv/members")
def tv_members_remove(pine_id: str, username: str):
    _members_call(tv_members.remove_member, pine_id, username.strip())
    return {"ok": True}


# ------------------------------------------------------------------ repaint check (server/studywatch.py)
class RepaintIn(BaseModel):
    symbol: str
    interval: str
    study: dict[str, Any]
    name: str = ""
    bars: int = 20


@app.get("/api/repaint")
def repaint_list():
    return repaint_checks.list()


@app.post("/api/repaint")
def repaint_start(body: RepaintIn):
    _tv_session()
    try:
        study = _study_ref(body.study)
        if not re.fullmatch(r"\d{1,4}[SHDWM]?|[DWM]|1[DWM]", body.interval):
            raise ValueError("bad interval")
        return repaint_checks.start(body.symbol.upper(), body.interval, study, body.name[:120],
                                    max(3, min(int(body.bars), 1000)))
    except ValueError as e:
        raise HTTPException(400, str(e))


class PineBacktestIn(BaseModel):
    symbol: str
    interval: str
    study: dict[str, Any]
    rule: dict[str, Any] = {}
    risk: Optional[dict[str, Any]] = None
    bars: int = 5000
    verify_window: int = 100     # last N closed bars checked point in time (both kinds of repaint)
    verify_older: int = 50       # + up to N older history signals (signals made up afterwards)
    mode: str = "backtest"       # backtest: the rule | scan: every buy / sell signal plot alone, ranked
    robust: bool = False         # also recompute the indicator with each numeric input 20% lower / higher


_bt_jobs = {}
_bt_lock = threading.Lock()


def _bt_update(job, **kw):
    job.update(kw)
    broadcast({"type": "pinebt", "job": {k: v for k, v in job.items() if k != "cancel"}})


def _rule_label(rule, risk):
    parts = [f"{role} #{c['col']} {c['op']}" + (f" {c.get('ref')}" if c.get("op") != "signal" else "")
             for role, c in (rule or {}).items() if c]
    if risk and risk.get("sl_mode", "none") != "none":
        parts.append(f"sl {risk['sl_mode']} {risk.get('sl')} tp {risk.get('tp_mode')} {risk.get('tp')}")
    return ", ".join(parts)


ROBUST_INPUTS = 4      # numeric inputs moved -> up to 8 extra TradingView runs


def _input_neighbours(job, symbol, iv, study, body):
    """The indicator recomputed with each numeric input 20% lower / higher (pinebt.input_neighbours)."""
    sid, sign = session_cookies()
    meta = pine.script_meta(study["id"], study.get("version"), sid, sign)
    nbs = pinebt.input_neighbours(pine.inputs_list(meta), study.get("inputs") or {}, ROBUST_INPUTS)
    out = []
    _bt_update(job, stage="robust", done=0, total=len(nbs))
    for i, nb in enumerate(nbs):
        if job["cancel"]:
            break
        try:
            rows, bars, _ = fetch_history(symbol, iv, {**study, "inputs": nb["inputs"]}, meta=meta,
                                          candles=max(300, min(int(body.bars), 5000)), timeout=120, settle=4.0)
            out.append({"label": nb["label"], "id": nb["id"], "rows": rows, "bars": bars})
        except Exception as e:
            out.append({"label": nb["label"], "id": nb["id"], "error": str(e)[:200]})
        _bt_update(job, done=i + 1, total=len(nbs))
    return out


def _source_lint(study):
    """pinelint of the script's source, or None when TradingView does not give the source (invite-only / protected)."""
    try:
        src = pine.script_source(study["id"], study.get("version"), *session_cookies())
    except Exception as e:
        log.info("no source for %s: %s", study.get("id"), e)
        return None
    return pinelint.lint(src) if src else None


def _bt_run(job, body, study, rule, risk):
    symbol, iv, h = job["symbol"], body.interval, study_hash(study)
    fam = trials_mod.family_key(study, symbol, iv)
    try:
        _bt_update(job, stage="history")
        rows, bars, spec = fetch_history(symbol, iv, study, candles=max(300, min(int(body.bars), 5000)),
                                         timeout=120, settle=4.0)
        _bt_update(job, name=spec.get("title") or "")
        lint = _source_lint(study)
        recs, window, pit_info = None, None, None
        n_win, n_old = max(0, min(body.verify_window, 300)), max(0, min(body.verify_older, 100))
        cost = sig_mod.cost_by_root(signal_bus.log.list(2000)).get(sig_mod.root_of(symbol))
        cost_kw = dict(cost=cost["cost"] if cost else None,
                       cost_src=f"measured on MT5 ({cost['n']} reports)" if cost else None)
        if body.mode == "scan":
            if n_win or n_old:
                cols = [p["col"] for p in spec["plots"] if sigclass.classify(p)["side"] in ("buy", "sell")]
                window, older = pinebt.scan_pit_times(bars, rows, cols, n_win, min(n_old, 10))
                _bt_update(job, stage="verify", done=0, total=len(window) + len(older))
                recs, pit_info = pit_mod.point_in_time(
                    pit_store, symbol, iv, study, window + older,
                    progress=lambda d, n: _bt_update(job, done=d, total=n), cancel=lambda: job["cancel"])
            var = {}

            def count(traded):
                var.update({(c, sd): trials_mod.signal_variant(study, c, sd, risk) for c, sd in traded})
                return trial_log.count(fam, var.values())

            out = pinebt.scan(bars, rows, iv, spec["plots"], risk=risk, pit=recs, trials=count, **cost_kw)
            for x in out["signals"]:
                if (x["col"], x["side"]) in var:
                    trial_log.record(fam, var[(x["col"], x["side"])], "signal", f"{x['side']} #{x['col']} {x['title']}",
                                     x["verdict"], x["stats"]["n"], x["stats"]["avg_r"])
            out.update(mode="scan", symbol=symbol, name=spec.get("title") or "", pit=pit_info,
                       trial_log=_trial_brief(fam), lint=lint)
            _bt_update(job, state="done", stage=None, result=out)
            return
        if n_win or n_old:
            window, older = pinebt.pit_times(bars, rows, rule, n_win, n_old)
            _bt_update(job, stage="verify", done=0, total=len(window) + len(older))
            recs, pit_info = pit_mod.point_in_time(
                pit_store, symbol, iv, study, window + older,
                progress=lambda d, n: _bt_update(job, done=d, total=n), cancel=lambda: job["cancel"])
        # the newest finished live repaint check of exactly this indicator (inputs included) on this chart
        checks = [c for c in repaint_checks.list() if c["symbol"] == symbol and c["interval"] == iv
                  and study_hash(c["study"]) == h and c["verdict"] != "pending"]
        # what the user's live alerts on this indicator actually fired (blocked signals included)
        ids = {a["id"] for a in alert_engine.list(symbol) if a.get("kind") == "study" and a.get("interval") == iv
               and a.get("study") and study_hash(a["study"]) == h}
        live = []
        for it in (signal_bus.log.list(2000, symbol=symbol) if ids else []):
            sg = it["signal"]
            if (sg.get("source") or {}).get("alert_id") in ids and sg.get("bar_time") and not sg.get("test"):
                live.append((int(sg["bar_time"]), sg["action"]))
        input_runs = _input_neighbours(job, symbol, iv, study, body) if body.robust else None
        variant = trials_mod.backtest_variant(study, rule, risk)
        out = pinebt.run(bars, rows, iv, rule, risk, **cost_kw,
                         repaint=pinebt.repaint_for_rule(checks[0] if checks else None, rule, risk),
                         live=live, pit=recs, window=window, trials=trial_log.count(fam, [variant]),
                         input_runs=input_runs, lint=lint)
        main = out["fills"]["next_open"]
        trial_log.record(fam, variant, "backtest", _rule_label(rule, risk), out["verdict"], main["n"], main["avg_r"])
        out.update(mode="backtest", symbol=symbol, name=spec.get("title") or "", rule=rule, risk=risk, pit=pit_info,
                   repaint_check=checks[0]["id"] if checks else None, live_alerts=len(ids), trial_log=_trial_brief(fam))
        _bt_update(job, state="done", stage=None, result=out)
    except Exception as e:
        log.warning("pine backtest %s failed: %s", job["id"], e)
        _bt_update(job, state="error", stage=None, error=str(e)[:300])


def _trial_brief(fam):
    s = trial_log.summary(fam)
    return {"variants": s["variants"], "runs": s["runs"], "since": s["since"]}


@app.get("/api/pinebt/trials")
def pine_trials(symbol: str, interval: str, id: str):
    """Every variant of one indicator backtested on one chart (server/trials.py), newest first."""
    return trial_log.summary(trials_mod.family_key({"id": id}, symbol.upper(), interval))


@app.post("/api/pinebt")
def pine_backtest(body: PineBacktestIn):
    """Start a backtest of the user's indicator: history replay + point-in-time verification (server/pinebt.py,
    server/pit.py). Progress and the result arrive as {"type": "pinebt", "job"} events and via GET."""
    _tv_session()
    try:
        study = _study_ref(body.study)
        if not re.fullmatch(r"\d{1,4}[SHDWM]?|[DWM]|1[DWM]", body.interval):
            raise ValueError("bad interval")
        if body.mode not in ("backtest", "scan"):
            raise ValueError("mode must be backtest or scan")
        rule = pinebt.clean_rule(body.rule) if body.mode == "backtest" else None
        risk = sig_mod.clean_risk(body.risk)
    except ValueError as e:
        raise HTTPException(400, str(e))
    with _bt_lock:
        if sum(j["state"] == "running" for j in _bt_jobs.values()) >= 2:
            raise HTTPException(429, "two backtests are already running")
        for old in sorted(_bt_jobs.values(), key=lambda j: j["started"])[:-10]:
            _bt_jobs.pop(old["id"], None)
        job = {"id": uuid.uuid4().hex[:10], "symbol": body.symbol.upper(), "interval": body.interval,
               "study": study, "state": "running", "stage": "history", "done": 0, "total": 0,
               "started": time.time(), "result": None, "error": None, "cancel": False}
        _bt_jobs[job["id"]] = job
    threading.Thread(target=_bt_run, args=(job, body, study, rule, risk), daemon=True, name=f"pinebt:{job['id']}").start()
    return {k: v for k, v in job.items() if k != "cancel"}


class LintIn(BaseModel):
    source: Optional[str] = None      # pasted Pine code (no TradingView call), or
    id: Optional[str] = None          # one of the user's scripts: its source is read from TradingView
    version: Optional[str] = None


@app.post("/api/pine/lint")
def pine_lint(body: LintIn):
    """Static repaint / realism check of a Pine source (server/pinelint.py): what replaying history cannot see."""
    if body.source is not None:
        if len(body.source) > 500_000:
            raise HTTPException(413, "source too large")
        return pinelint.lint(body.source)
    if not body.id:
        raise HTTPException(400, "source or id required")
    _tv_session()
    src = pine.script_source(body.id, body.version, *session_cookies())
    if not src:
        raise HTTPException(404, "TradingView does not share the source of this script (invite-only or protected)")
    return pinelint.lint(src)


class ClassifyIn(BaseModel):
    plots: list[dict[str, Any]]


@app.post("/api/pinebt/classify")
def pine_classify(body: ClassifyIn):
    """Buy / sell / exit guess for each signal plot + the default pair (server/sigclass.py). No TradingView call."""
    plots = [p for p in body.plots[:500] if isinstance(p, dict) and isinstance(p.get("col"), int)]
    return {"plots": sigclass.classify_all(plots), "suggest": sigclass.suggest(plots)}


@app.get("/api/pinebt/{job_id}")
def pine_backtest_get(job_id: str):
    job = _bt_jobs.get(job_id)
    if not job:
        raise HTTPException(404, "no such backtest")
    return {k: v for k, v in job.items() if k != "cancel"}


@app.delete("/api/pinebt/{job_id}")
def pine_backtest_cancel(job_id: str):
    job = _bt_jobs.get(job_id)
    if job:
        job["cancel"] = True     # point-in-time requests already cached are kept
    return {"ok": True}


@app.delete("/api/repaint/{check_id}")
def repaint_remove(check_id: str):
    repaint_checks.remove(check_id)
    return {"ok": True}


@app.get("/api/tv/layouts/{url_id}")
def tv_layout(url_id: str):
    try:
        return pine.get_layout(url_id, *_tv_session())
    except ValueError as e:
        raise HTTPException(404, str(e))


# ------------------------------------------------------------------ options
@app.get("/api/options/expirations")
def option_expirations(symbol: str):
    underlying = tv_options.resolve_underlying(symbol.upper())
    return {"underlying": underlying, "expirations": tv_options.expirations(underlying)}


@app.get("/api/options/chain")
def option_chain(symbol: str, expiration: int, price: float = None, width_pct: float = 5.0):
    underlying = tv_options.resolve_underlying(symbol.upper())
    lo = hi = None
    if price:
        lo, hi = price * (1 - width_pct / 100), price * (1 + width_pct / 100)
    return {"underlying": underlying, "rows": tv_options.chain(underlying, expiration, lo, hi)}


_em_cache: dict = {}


@app.get("/api/options/em")
def option_expected_moves(symbol: str, price: float):
    """Expected move bands for ~1d / ~1w / ~1m expirations (cached 2 min). Also starts IV tracking."""
    iv_history.track(symbol)
    key = (symbol.upper(), round(price, -1 if price > 1000 else 0))
    hit = _em_cache.get(key)
    if hit and time.time() - hit[0] < 120:
        return hit[1]
    underlying = tv_options.resolve_underlying(symbol.upper())
    res = {"underlying": underlying, "price": price, "moves": tv_options.expected_moves(underlying, price)}
    _em_cache[key] = (time.time(), res)
    return res


@app.get("/api/options/iv_history")
def option_iv_history(symbol: str, days: int = 30):
    iv_history.track(symbol)
    return iv_history.history(symbol, days)


# ------------------------------------------------------------------ drawings (synced across devices/tabs)
class DrawingsIn(BaseModel):
    drawings: list[dict[str, Any]]
    client: str = ""


@app.get("/api/drawings")
def get_drawings(symbol: str):
    return drawing_store.data.get(symbol.upper(), {"drawings": [], "updated": None})


@app.put("/api/drawings")
def put_drawings(symbol: str, body: DrawingsIn):
    sym = symbol.upper()
    if len(body.drawings) > 500:
        raise HTTPException(400, "too many drawings")
    with drawing_store.lock:
        drawing_store.data[sym] = {"drawings": body.drawings, "updated": time.time()}
        drawing_store.save()
    broadcast({"type": "drawings", "symbol": sym, "drawings": body.drawings, "client": body.client})
    return {"ok": True}


# ------------------------------------------------------------------ alerts
class AlertIn(BaseModel):
    symbol: str
    kind: str = "price"
    price: Optional[float] = None
    price2: Optional[float] = None
    op: str = "cross"
    line: Optional[dict[str, Any]] = None
    interval: Optional[str] = None
    fast: Optional[int] = None
    slow: Optional[int] = None
    direction: Optional[str] = None
    drawing_id: Optional[str] = None
    study: Optional[dict[str, Any]] = None
    cond: Optional[dict[str, Any]] = None
    name: Optional[str] = None
    note: str = ""
    repeat: bool = False
    action: str = "none"
    expires_s: Optional[int] = None
    risk: Optional[dict[str, Any]] = None
    family: Optional[str] = None
    params: Optional[dict[str, Any]] = None
    allow_repaint: bool = False  # send trade signals even though the indicator's repaint check failed


class AlertPatch(BaseModel):
    price: Optional[float] = None
    price2: Optional[float] = None
    op: Optional[str] = None
    note: Optional[str] = None
    repeat: Optional[bool] = None
    active: Optional[bool] = None
    line: Optional[dict[str, Any]] = None
    direction: Optional[str] = None
    action: Optional[str] = None
    expires_s: Optional[int] = None
    risk: Optional[dict[str, Any]] = None
    allow_repaint: Optional[bool] = None


@app.get("/api/alerts")
def list_alerts(symbol: str = ""):
    return alert_engine.list(symbol.upper() or None)


@app.post("/api/alerts")
def create_alert(a: AlertIn):
    try:
        f = a.model_dump()
        if f["kind"] == "study":
            _tv_session()
            f["study"] = _study_ref(f.get("study"))
            if not re.fullmatch(r"\d{1,4}[SHDWM]?|[DWM]|1[DWM]", str(f.get("interval") or "")):
                raise ValueError("bad interval")
        return alert_engine.create(f.pop("symbol"), f.pop("kind"), **f)
    except (ValueError, KeyError, TypeError) as e:
        raise HTTPException(400, f"invalid alert: {e}")


@app.patch("/api/alerts/{alert_id}")
def update_alert(alert_id: str, a: AlertPatch):
    try:
        return alert_engine.update(alert_id, **a.model_dump())
    except KeyError:
        raise HTTPException(404, "alert not found")
    except ValueError as e:
        raise HTTPException(400, f"invalid alert: {e}")


@app.delete("/api/alerts/{alert_id}")
def delete_alert(alert_id: str):
    alert_engine.delete(alert_id)
    return {"ok": True}


@app.get("/api/notify")
def notify_status():
    return notify_channels()


@app.post("/api/notify/test")
def notify_test():
    send_external("✅ tradingview_ws: notification channel works")
    return notify_channels()


# ------------------------------------------------------------------ signal out
class SignalSettingsIn(BaseModel):
    """None = keep. webhook_url / file_dir "" = remove."""
    enabled: Optional[bool] = None
    accept_disclaimer: bool = False
    webhook_url: Optional[str] = None
    file_dir: Optional[str] = None
    regenerate_secret: bool = False


@app.get("/api/signals")
def list_signals(limit: int = 50, symbol: str = ""):
    return signal_bus.log.list(max(1, min(500, limit)), symbol.upper() or None)


@app.get("/api/signals/summary")
def signals_summary(limit: int = 200):
    return signal_bus.summary(max(1, min(1000, limit)))


@app.get("/api/signals/stats")
def signals_stats(days: int = 30):
    """Replay the logged signals on TradingView bars: win rate, R, MFE / MAE (server/sigstats.py)."""
    _tv_session()
    now = time.time()
    since = now - max(1, min(365, days)) * 86400
    sigs = [it["signal"] for it in signal_bus.log.list(2000) if it["signal"]["created_at"] >= since]
    out = sigstats.build_stats(sigs, sigstats.fetch_bars, now)
    out["trades"] = out["trades"][:300]
    out["days"] = days
    return out


# ------------------------------------------------------------------ strategy lab + daily monitor
class LabIn(BaseModel):
    enabled: Optional[bool] = None
    hour: Optional[int] = None
    watch: Optional[list[dict[str, Any]]] = None


@app.get("/api/lab")
def lab_state():
    return monitor.state()


@app.put("/api/lab")
def lab_configure(body: LabIn):
    try:
        return monitor.configure(body.enabled, body.hour, body.watch)
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e))


@app.post("/api/lab/run")
def lab_run():
    _tv_session()
    return {"started": monitor.run_async()}


@app.get("/api/settings/signals")
def get_signal_settings():
    return signal_bus.status()


@app.put("/api/settings/signals")
def put_signal_settings(body: SignalSettingsIn):
    """The full secret is returned only in the answer that creates it."""
    out = {}
    if body.webhook_url is not None:
        url = body.webhook_url.strip()
        if url:
            try:
                sig_mod.check_webhook_url(url)
            except ValueError as e:
                raise HTTPException(400, str(e))
        SECRETS.update(signal_webhook_url=url)
    if body.file_dir is not None:
        d = body.file_dir.strip()
        if d:
            try:
                d = sig_mod.check_file_dir(d)
            except ValueError as e:
                raise HTTPException(400, str(e))
        signal_bus.settings.data["file_dir"] = d or None
        signal_bus.settings.save()
    if body.enabled is not None:
        st = signal_bus.settings
        if body.enabled and not st.data.get("accepted_at"):
            if not body.accept_disclaimer:
                raise HTTPException(400, "accept the disclaimer to enable signal out")
            st.data["accepted_at"] = time.time()
        st.data["enabled"] = bool(body.enabled)
        st.save()
    if body.regenerate_secret or ((body.enabled or body.webhook_url) and not SECRETS.get("signal_secret")):
        secret = sig_mod.new_secret()
        SECRETS.update(signal_secret=secret)
        out["secret"] = secret
    return {**signal_bus.status(), **out}


@app.post("/api/signals/test")
def signal_test():
    try:
        return signal_bus.test()
    except ValueError as e:
        raise HTTPException(400, str(e))


# ------------------------------------------------------------------ Pro membership (see server/pro.py)
def _pro_call(fn):
    try:
        return fn()
    except pro_mod.CloudError as e:
        raise HTTPException(503 if e.code in ("network", "unavailable") else 502, str(e))


@app.get("/api/pro")
def pro_status():
    return pro.status()


@app.post("/api/pro/login")
def pro_login():
    return _pro_call(pro.start_login)


@app.delete("/api/pro/login")
def pro_cancel_login():
    pro.cancel_login()
    return pro.status()


class ProOpenIn(BaseModel):
    page: str  # "account" | "activate"


@app.post("/api/pro/open")
def pro_open(body: ProOpenIn):
    if body.page not in ("account", "activate"):
        raise HTTPException(400, "unknown page")
    try:
        return {"url": pro.open_page(body.page)}
    except pro_mod.CloudError as e:
        raise HTTPException(409, str(e))


@app.post("/api/pro/refresh")
def pro_refresh():
    return _pro_call(pro.refresh)


@app.post("/api/pro/logout")
def pro_logout():
    return pro.logout()


@app.post("/api/pro/module/update")
def pro_module_update():
    if not pro.has("pro"):
        raise HTTPException(402, "Pro membership required")
    try:
        pro_modules.sync()
    except (pro_mod.CloudError, requests.RequestException) as e:
        raise HTTPException(502, str(e))
    return pro.status()


# private Pro module: own sub-app at /api/pro/x, mounted before the catch-all static mount below
pro_modules = pro_mod.ModuleManager(pro, pro_mod.Context(
    pro, DATA, get_user, broadcast, services={"iv_history": iv_history, "options": tv_options, "alerts": alert_engine}))
app.mount(pro_mod.Context.PREFIX, pro_modules)
pro_modules.load()

DIST = os.path.join(ROOT, "web", "dist")
if os.path.isdir(DIST):
    app.mount("/", StaticFiles(directory=DIST, html=True), name="web")
