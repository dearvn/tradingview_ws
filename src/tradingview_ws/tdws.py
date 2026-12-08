"""TradingView websocket client: realtime quotes and OHLCV bars."""

import bisect
import json
import logging
import os
import random
import re
import string
import threading
import time

import requests
from websocket import WebSocketException, create_connection

from .auth import (
    TV_URL,
    UNAUTHORIZED_TOKEN,
    USER_AGENT,
    TradingViewAuthError,
    get_auth_token_from_credentials,
    get_user_from_session,
)

log = logging.getLogger("tradingview_ws")

_API_URL_ = "https://symbol-search.tradingview.com/symbol_search/"
_WS_URL_ = "wss://data.tradingview.com/socket.io/websocket?type=chart"
_WS_PRO_URL_ = "wss://prodata.tradingview.com/socket.io/websocket?type=chart"

_FRAME_RE = re.compile(r"~m~(\d+)~m~")

QUOTE_FIELDS = [
    "lp", "lp_time", "ch", "chp", "volume", "bid", "ask", "bid_size", "ask_size",
    "open_price", "high_price", "low_price", "prev_close_price",
    "update_mode", "current_session", "description", "exchange", "type",
    "pricescale", "minmov", "currency_code", "pro_name", "short_name", "original_name",
    "has_settlement", "timezone", "pointvalue",
]


def split_frames(raw):
    """Split a raw websocket message into ``~m~<len>~m~<payload>`` payloads."""
    out, i = [], 0
    while True:
        m = _FRAME_RE.match(raw, i)
        if not m:
            break
        start = m.end()
        end = start + int(m.group(1))
        out.append(raw[start:end])
        i = end
    return out


def prepend_header(st):
    return "~m~" + str(len(st)) + "~m~" + st


def construct_message(func, param_list):
    return json.dumps({"m": func, "p": param_list}, separators=(",", ":"))


def generate_session(prefix):
    return prefix + "".join(random.choice(string.ascii_lowercase) for _ in range(12))


class StudyError(Exception):
    """TradingView refused to run a study (bad script, no access, plan limit)."""


class TradingViewWs:
    """
    ticker:  "ES", "BTCUSDT", ... or a full symbol id "CME_MINI:ES1!" (skips search)
    market:  'stock' | 'futures' | 'forex' | 'cfd' | 'crypto' | 'index' | 'economic'
    session_id / session_sign: TradingView ``sessionid`` / ``sessionid_sign`` cookies.
        Falls back to env vars TV_SESSIONID / TV_SESSIONID_SIGN.
    username / password: legacy login (used only when no sessionid).
    ws_url:  override websocket server (default: prodata for Pro accounts, data otherwise).
    user:    pre-fetched result of get_user_from_session() - skips the login request
             (useful when opening many streams, e.g. the web server).
    """

    def __init__(self, ticker, market, username=None, password=None,
                 session_id=None, session_sign=None, ws_url=None, reconnect=True,
                 user=None):
        self.ticker = ticker.upper()
        self.market = market
        self.username = username
        self.password = password
        self.session_id = session_id or os.getenv("TV_SESSIONID")
        self.session_sign = session_sign or os.getenv("TV_SESSIONID_SIGN")
        self.reconnect = reconnect
        self._api_url = _API_URL_
        self._ws_url_override = ws_url
        self.user = user
        self.token = user["auth_token"] if user else self.refresh_token()
        self.datas = []
        self.quote = {}
        self.symbol_id = None
        self._stopped = False
        self._ws = None
        self._stop_evt = threading.Event()
        # on_status(state, detail): "connecting" | "connected" | "reconnecting" | "auth_error" | "stopped"
        self.on_status = None
        self.status = "idle"

    def _set_status(self, state, detail=""):
        self.status = state
        if self.on_status:
            try:
                self.on_status(state, detail)
            except Exception:
                log.exception("on_status callback failed")

    def stop(self):
        """Stop a running realtime_* loop (safe to call from another thread)."""
        self._stopped = True
        self._stop_evt.set()
        if self._ws is not None:
            try:
                self._ws.close()
            except Exception:
                pass

    # ------------------------------------------------------------------ auth
    def reauth(self, session_id=None, session_sign=None, user=None):
        """Swap credentials on a running stream (thread-safe enough: the reconnect loop picks them up)."""
        self.session_id, self.session_sign, self.user = session_id, session_sign, user
        self.token = user["auth_token"] if user else UNAUTHORIZED_TOKEN
        ws = self._ws
        if ws is not None:  # drop the socket -> _run reconnects with the new token
            try:
                ws.close()
            except Exception:
                pass

    def refresh_token(self):
        if self.session_id:
            self.user = get_user_from_session(self.session_id, self.session_sign)
            log.info("Logged in as %s (pro=%s %s)", self.user["username"],
                     self.user["is_pro"], self.user["pro_plan"])
            self.token = self.user["auth_token"]
        elif self.username and self.password:
            self.token = get_auth_token_from_credentials(self.username, self.password)
        else:
            log.warning("No TradingView login - data will be delayed")
            self.token = UNAUTHORIZED_TOKEN
        return self.token

    # Backwards compatible name
    def get_auth_token(self, username, password):
        if not username or not password:
            return ""
        return get_auth_token_from_credentials(username, password)

    @property
    def ws_url(self):
        if self._ws_url_override:
            return self._ws_url_override
        if self.user and self.user.get("is_pro"):
            return _WS_PRO_URL_
        return _WS_URL_

    # --------------------------------------------------------------- symbols
    def search(self, query, type):
        res = requests.get(
            self._api_url,
            params={"text": query, "type": type},
            headers={"Origin": TV_URL, "Referer": TV_URL + "/", "User-Agent": USER_AGENT},
            timeout=10,
        )
        res.raise_for_status()
        res = res.json()
        assert len(res) != 0, "Nothing Found."
        return res[0]

    def get_symbol_id(self, pair, market):
        if ":" in pair:
            return pair
        data = self.search(pair, market)
        symbol_name = data["symbol"]
        broker = data.get("prefix") or data.get("source_id") or data["exchange"]
        if data["type"] == "futures" and data.get("contracts"):
            contract = data["contracts"][0]
            symbol_name = contract["symbol"]
            broker = contract.get("prefix") or broker
        return f"{broker.upper()}:{symbol_name.upper()}"

    # ------------------------------------------------------------- transport
    def send_message(self, ws, func, args):
        ws.send(prepend_header(construct_message(func, args)))

    def _connect(self):
        ws = create_connection(
            self.ws_url,
            header=[f"Origin: {TV_URL}", f"User-Agent: {USER_AGENT}"],
            timeout=15,  # a stuck handshake should retry quickly, not after a minute
        )
        ws.settimeout(60)  # reads: TradingView sends a heartbeat every few seconds
        self.send_message(ws, "set_auth_token", [self.token])
        return ws

    def _run(self, setup, handle, callback):
        """Connect, subscribe, dispatch messages; reconnect with backoff on drop."""
        backoff = 1
        self._stopped = False
        self._stop_evt.clear()
        self._set_status("connecting")
        while not self._stopped:
            ws = None
            try:
                ws = self._connect()
                self._ws = ws
                setup(ws)
                backoff = 1
                self._set_status("connected")
                while True:
                    raw = ws.recv()
                    if not raw:
                        continue
                    for payload in split_frames(raw):
                        if payload.startswith("~h~"):  # heartbeat: echo it back
                            ws.send(prepend_header(payload))
                            continue
                        try:
                            msg = json.loads(payload)
                        except ValueError:
                            continue
                        if "m" not in msg:  # server hello {"session_id": ...}
                            continue
                        if msg["m"] in ("critical_error", "protocol_error"):
                            raise TradingViewAuthError(f"{msg['m']}: {msg.get('p')}")
                        handle(msg, callback)
            except KeyboardInterrupt:
                break
            except (WebSocketException, OSError, TradingViewAuthError) as e:
                if self._stopped:
                    break
                if not self.reconnect:
                    raise
                log.warning("Connection lost (%s), reconnecting in %ss", e, backoff)
                self._set_status("reconnecting", f"{e} - thử lại sau {backoff}s")
                if self._stop_evt.wait(backoff):
                    break
                backoff = min(backoff * 2, 60)
                try:
                    self.refresh_token()  # auth_token is a short-lived JWT
                except Exception as err:  # keep old token, retry next round
                    log.warning("Token refresh failed: %s", err)
                    self._set_status("auth_error", str(err))
            finally:
                self._ws = None
                if ws is not None:
                    try:
                        ws.close()
                    except Exception:
                        pass
        self._set_status("stopped")

    # ----------------------------------------------------------------- quote
    def realtime_quote(self, callback, fields=None):
        """callback(dict) on every quote update.

        The dict holds all merged quote fields plus:
          symbol, price (=lp), changed (fields in this update), received_at.
        ``update_mode`` == "streaming" means realtime; "delayed_streaming_*" means delayed.
        """
        self.symbol_id = self.get_symbol_id(self.ticker, self.market)
        session = generate_session("qs_")

        def setup(ws):
            self.send_message(ws, "quote_create_session", [session])
            self.send_message(ws, "quote_set_fields", [session] + (fields or QUOTE_FIELDS))
            self.send_message(ws, "quote_add_symbols", [session, self.symbol_id])
            self.send_message(ws, "quote_fast_symbols", [session, self.symbol_id])

        def handle(msg, cb):
            if msg["m"] != "qsd":
                return
            data = msg["p"][1]
            if data.get("s") != "ok":
                log.warning("Quote error for %s: %s", data.get("n"), data)
                return
            values = data.get("v", {})
            self.quote.update(values)
            out = dict(self.quote)
            out.update(symbol=data["n"], price=self.quote.get("lp"),
                       changed=list(values.keys()), received_at=time.time())
            cb(out)

        self._run(setup, handle, callback)

    # ------------------------------------------------------------------ bars
    def _merge_bars(self, bars):
        for b in bars:
            v = b["v"]
            bar = {"datetime": float(v[0]), "open": float(v[1]), "high": float(v[2]),
                   "low": float(v[3]), "close": float(v[4]),
                   "volume": float(v[5]) if len(v) > 5 else 0.0}
            if self.datas and self.datas[-1]["datetime"] == bar["datetime"]:
                self.datas[-1] = bar
            elif not self.datas or self.datas[-1]["datetime"] < bar["datetime"]:
                self.datas.append(bar)
            else:  # older history (request_more_data) or out of order
                times = [d["datetime"] for d in self.datas]
                i = bisect.bisect_left(times, bar["datetime"])
                if i < len(times) and times[i] == bar["datetime"]:
                    self.datas[i] = bar
                else:
                    self.datas.insert(i, bar)

    def fetch_more(self, count=500):
        """Load ``count`` older bars into the running bar chart (thread-safe enough:
        a single ws.send). The result arrives through the normal callback."""
        ws, cs = self._ws, getattr(self, "_chart_session", None)
        if ws is not None and cs:
            self.send_message(ws, "request_more_data", [cs, "s1", int(count)])

    def realtime_bar_chart(self, interval, total_candle, callback):
        """callback(list_of_bars) on history load and on every bar update.

        interval: 1, 5, 15, 60, "1D", "1W" ... ; the last bar in the list is the forming bar.
        """
        self.symbol_id = self.get_symbol_id(self.ticker, self.market)

        def setup(ws):
            self._open_series(ws, interval, total_candle)

        def handle(msg, cb):
            if msg["m"] in ("timescale_update", "du"):
                series = msg["p"][1].get("s1") or {}
                bars = series.get("s") or []
                if bars:
                    self._merge_bars(bars)
                    cb(self.datas)
            elif msg["m"] == "symbol_error":
                raise ValueError(f"symbol_error (bad symbol, not retried): {msg['p']}")
            elif msg["m"] == "series_error":
                log.error("series_error: %s", msg["p"])

        self._run(setup, handle, callback)

    def _open_series(self, ws, interval, total_candle):
        chart_session = generate_session("cs_")
        self._chart_session = chart_session
        self.datas = []  # resync full history after reconnect
        self.send_message(ws, "chart_create_session", [chart_session, ""])
        self.send_message(ws, "switch_timezone", [chart_session, "Etc/UTC"])
        symbol = json.dumps({"symbol": self.symbol_id, "adjustment": "splits",
                             "session": "extended"}, separators=(",", ":"))
        self.send_message(ws, "resolve_symbol", [chart_session, "symbol_1", "=" + symbol])
        # self.series_to: point-in-time series that ends at that bar time (what the chart showed then)
        to = getattr(self, "series_to", None)
        rng = ["bar_count", int(to), int(total_candle)] if to else total_candle
        self.send_message(ws, "create_series",
                          [chart_session, "s1", "s1", "symbol_1", str(interval), rng])
        return chart_session

    # ----------------------------------------------------------------- study
    def realtime_study(self, interval, total_candle, params, callback):
        """Run a Pine script (private, invite-only or built-in) on the bar series.

        params: ``pine.study_params(...)`` (compiled IL + inputs).
        callback(rows, changed, bars, graphics_changed): ``rows`` = every study row ``{time: [time, p0, p1, …]}``
        (raw values, 1e100 = na), ``changed`` = the times in this update, ``bars`` = merged OHLCV,
        ``graphics_changed`` = the script's drawings (``self.study_graphics``) changed.
        ``self.bar_times`` / ``self.bar_hl`` map series bar indexes to time / (high, low) for those drawings.
        Raises StudyError (not retried) when TradingView rejects the script.
        """
        from .pine import Graphics
        self.symbol_id = self.get_symbol_id(self.ticker, self.market)
        self.study_rows = {}
        self.study_graphics = Graphics()
        self.bar_times, self.bar_hl = {}, {}

        def setup(ws):
            cs = self._open_series(ws, interval, total_candle)
            self.study_rows = {}
            self.study_graphics = Graphics()
            self.bar_times, self.bar_hl = {}, {}
            self.send_message(ws, "create_study", [cs, "st1", "st1", "s1", "Script@tv-scripting-101!", params])

        def handle(msg, cb):
            m = msg["m"]
            if m in ("timescale_update", "du"):
                data = msg["p"][1] if len(msg["p"]) > 1 and isinstance(msg["p"][1], dict) else {}
                bars = (data.get("s1") or {}).get("s") or []
                if bars:
                    self._merge_bars(bars)
                    for b in bars:
                        v = b.get("v") or []
                        if "i" in b and len(v) >= 4:
                            self.bar_times[b["i"]] = int(v[0])
                            self.bar_hl[b["i"]] = (v[2], v[3])
                st = data.get("st1") or {}
                changed = []
                for r in st.get("st") or []:
                    v = r.get("v") or []
                    if v:
                        t = int(v[0])
                        self.study_rows[t] = v
                        changed.append(t)
                g_changed = self.study_graphics.apply(st.get("ns"))
                if changed or g_changed:
                    cb(self.study_rows, changed, self.datas, g_changed)
            elif m == "study_error":
                raise StudyError(f"study_error: {msg['p'][3] if len(msg['p']) > 3 else msg['p']}")
            elif m == "symbol_error":
                raise ValueError(f"symbol_error (bad symbol, not retried): {msg['p']}")
            elif m == "series_error":
                log.error("series_error: %s", msg["p"])

        self._run(setup, handle, callback)
