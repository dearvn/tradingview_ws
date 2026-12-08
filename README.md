# TradingViewWS

Realtime charts, options expected move and 24/7 alerts on **your own computer**, using **your own** TradingView account.
Python library + local chart app for macOS and Windows. Free and open source.

**[⬇ Download the desktop app](https://github.com/dearvn/tradingview_ws/releases/latest)** (macOS Apple Silicon · Windows) ·
[Chart app](#realtime-chart-ui-react--lightweight-charts) · [Python library](#installation) · [Disclaimer](#disclaimer)

![Four realtime charts: ES, NQ, Gold and Bitcoin](docs/screenshots/multi-chart.png)

| Options: expected move, IV smile, chain | Server-side alerts on your levels |
|---|---|
| ![ES chart with expected-move bands, strike levels and option chain](docs/screenshots/options-expected-move.png) | ![ES chart with price and EMA-cross alerts](docs/screenshots/alerts-drawings.png) |

## Information

These days anyone can build trading tools with AI coding assistants — the strategy, the indicators, the bot logic. What most people are missing is **data**.

This package fills that gap: it streams **realtime data from the TradingView websocket** (quote prices and OHLCV candles) across stocks, futures, forex, CFD, crypto, indices and economic data, so you can feed it straight into your own research, indicators or bot prototypes.

## Disclaimer

**For research and educational purposes only.** This is an unofficial, independent project and is **not affiliated with,
endorsed by, or supported by TradingView, Inc.** or any exchange or data provider. "TradingView" is a trademark of its owner.

- It talks to TradingView's internal (undocumented) websocket, which may change or stop working at any time.
- It runs only on your own computer and uses **your own** TradingView session; it does not collect, store remotely, or
  redistribute market data. You are responsible for complying with TradingView's Terms of Use and the data licenses of
  your plan (e.g. exchange rules on personal vs. professional use and redistribution). Do not share your session or the data.
- Using it may lead TradingView to limit or suspend your account. **Use at your own risk.** The software is provided "as is",
  without warranty of any kind (see LICENSE); the authors accept no liability for any loss, including account loss or trading losses.
- Nothing here is financial advice.

**Features**
* Desktop app (macOS / Windows): up to 4 realtime charts, drawings, EMA/VWAP/Bollinger/RSI, options chain with
  multi-expiry expected move, IV rank/percentile, server-side alerts to browser / Telegram / Discord that keep running in the tray
* Your session stays in the macOS Keychain / Windows Credential Manager; the local server is locked to your machine
* Realtime quote price
* Realtime OHLCV bars (with history for calculating indicators like EMA, WMA)
* Login with your TradingView account to get non-delayed data (data is delayed ~10 minutes without a premium account)

> ⚠️ **Disclaimer:** This project is for **personal research and educational purposes only**. It is not affiliated with or endorsed by TradingView. Respect [TradingView's Terms of Use](https://www.tradingview.com/policies/) and the data licensing of each exchange — do not redistribute or resell the data. Nothing here is financial advice.

## Installation

# Create an isolated Python virtual environment
pip3 install virtualenv
virtualenv ./virtualenv --python=$(which python3)

# Activate the virtualenv
# IMPORTANT: it needs to be activated every time before you run
. virtualenv/bin/activate

# Install Python requirements
pip install -r requirements.txt

# Install
pip install -e .

# run test
python -m test

# Using:

* define a callback function get receive result

```
def callbackFunc(s):
    print(s)
```

* call websocket to get quote price or ohlcv to write a trading bot, data will be delayed 10m if don't use account premium

```
pair = "ES"

market = "futures" # 'stock' | 'futures' | 'forex' | 'cfd' | 'crypto' | 'index' | 'economic'
username = None
password = None
trading = td.TradingViewWs(pair, market, username, password)
# get quote price
trading.realtime_quote(callbackFunc)

# get ohlcv
interval = 5
total_candle = 240 # total candle to calculate indicator ex: EMA, WMA
trading.realtime_bar_chart(interval, total_candle, callbackFunc)
```

![Alt text](https://github.com/dearvn/tradingview_ws/raw/main/console.png?raw=true "result")


# Realtime data with your TradingView `sessionid` (recommended)

Logging in with username/password is often blocked by captcha / 2FA. Instead, reuse the browser session cookie (same approach as the `ultimate-membership-tdv` plugin):

1. Log in to tradingview.com → DevTools → Application → Cookies → `https://www.tradingview.com` → copy `sessionid` (and `sessionid_sign` if present).
2. Chart UI: open **Settings (⚙)** and paste them — the app checks them right away, shows your username and plan, and stores them in the macOS Keychain / Windows Credential Manager. Library/CLI only: `cp .env.example .env` and paste the values there. **Never commit `.env`** — the sessionid is a full login to your account.
3. Check it: `python examples/check_session.py` (shows username, plan and which data server is used — `prodata` for paid plans).

The library loads the homepage with the cookie, extracts the short-lived `auth_token`, sends it via `set_auth_token`, and refreshes it automatically on reconnect.

```python
import tradingview_ws as td
trading = td.TradingViewWs("ES", "futures", session_id="...")   # or env TV_SESSIONID
trading.realtime_quote(print)          # quote dict: lp, bid, ask, volume, update_mode, lp_time ...
trading.realtime_bar_chart(5, 300, print)
```

`update_mode == "streaming"` means realtime; `delayed_streaming_*` means your plan has no realtime data for that exchange.

## Research tools

```bash
# record ticks (price/bid/ask) to data/ticks_*.csv, print spread + feed delay
python examples/stream_quotes.py ES --market futures
# record closed bars to data/bars_*.csv, print EMA/RSI/ATR/VWAP on each bar close
python examples/stream_bars.py ES --market futures --interval 5
# offline study: return distribution, volatility by hour, EMA-cross & RSI forward returns,
# spread stats, tick rate, realtime-vs-delayed check
python examples/analyze.py data/bars_CME_MINI_ES1_5.csv data/ticks_CME_MINI_ES1_*.csv
```

Indicators live in `tradingview_ws.research` (`ema`, `rsi`, `atr`, `vwap`, `bollinger`, `add_indicators`, `snapshot`) for use in your own scripts.

# Realtime chart UI (React + Lightweight Charts)

```bash
./scripts/setup.sh                 # .venv + deps + web build
./scripts/run.sh                   # = python -m server: random port, fresh token, opens the browser logged in
./scripts/run.sh open              # open the running instance again (also when it runs as a service)
./scripts/install-service.sh       # macOS launchd: start at login, restart on crash (alerts run 24/7)
./scripts/uninstall-service.sh
# dev mode with hot reload: PORT=8000 ./scripts/run.sh, then (cd web && npm run dev) -> http://localhost:5173/#t=<token from launch.json>
```

## Desktop app (macOS / Windows)

Download the installer from [Releases](https://github.com/dearvn/tradingview_ws/releases): `.dmg` for macOS (Apple Silicon),
`-setup.exe` / `.msi` for Windows. No Python needed — the app bundles the chart server.

- The window shows the same chart UI; closing it keeps the app in the menu bar / system tray so server-side alerts keep
  running. *Quit* in the tray menu stops everything.
- Tray menu → **Start at login** (replaces `install-service.sh`, works on Windows too; starts hidden in the tray).
  If you already installed the launchd service, the app simply attaches to it — run `./scripts/uninstall-service.sh`
  to let the app manage the server instead.
- Alerts show as native notifications when the window is hidden.
- Builds are **not code-signed** yet. macOS: if it "cannot be opened", go to System Settings → Privacy & Security →
  *Open Anyway* (once). Windows SmartScreen: *More info* → *Run anyway*.

Build it yourself (needs Python 3.12, Node, Rust):

```bash
pip install -r requirements-desktop.txt
python desktop/build.py --app     # -> desktop/src-tauri/target/release/bundle/{dmg,macos,nsis,msi}
```

Releases are built by GitHub Actions (`.github/workflows/desktop.yml`) when a tag is pushed:
`git tag v0.2.0 && git push origin v0.2.0` → a draft release with the installers appears; review it and publish.

First start: **Settings (⚙)** opens automatically — paste `sessionid` / `sessionid_sign` and, optionally,
a Telegram bot token + chat id or a Discord webhook for alert notifications.

<img src="docs/screenshots/settings.png" alt="Settings: TradingView account check and alert notification channels" width="520">
 Existing `.env` values are imported
into the secret store once on first start; you can then delete them from `.env`.

Server health: `GET /api/health` (session, every TradingView stream and its state, alert watchers, IV sampler).

**Where things are stored**

| What | Where |
|---|---|
| sessionid, sessionid_sign, Telegram, Discord | macOS Keychain / Windows Credential Manager / Secret Service (item `tradingview_ws`). Without an OS keyring: `secrets.json` (0600) in the data folder |
| alerts, drawings, IV history, logs, `launch.json` | macOS `~/Library/Application Support/TradingViewWS`, Windows `%APPDATA%\TradingViewWS`, Linux `~/.local/share/TradingViewWS` (override: `TVWS_DATA_DIR`). An old `data/` folder in the repo is copied over once |

**Security** — the server uses *your* TradingView session, so any web page you visit must not be able to use it:

- every `/api` and `/ws` call needs a token generated on each launch (set `APP_TOKEN` to pin one). The launcher passes it
  to the page in the URL fragment (`#t=…`, never sent to servers); the page swaps it for an HttpOnly SameSite=Strict cookie;
- random free port on each launch (`PORT=` to fix one); URL + token in `<data folder>/launch.json` (0600);
- `Host` must be `127.0.0.1` / `localhost` / `::1` (blocks DNS rebinding); any foreign `Origin` is refused (blocks other sites and
  websocket hijacking);
- secrets are write-only from the UI: the API only returns masked hints (`abcd…wxyz`).

Other devices: `HOST=0.0.0.0 ALLOWED_HOSTS=mymac.local ./scripts/run.sh` (token still required).

One TradingView connection per symbol/interval is shared by all browser tabs (`server/app.py`). Everything is done on the chart:

| Action | How |
|---|---|
| Multi-chart | top-right layout: 1, 2 side-by-side, 2 stacked, 3, 4 (2×2). Click a chart to make it active (top bar + options sidebar follow it). Crosshair synced across charts (toggle in the layout menu) |
| Change symbol | click the symbol, or just start typing a letter |
| Interval | buttons in the legend (1m … 1M), or type minutes (e.g. `15`) + Enter |
| Older history | drag the chart left — loads 500 more bars (`request_more_data`) |
| Indicators | `ƒx` menu: EMA 20/50, VWAP, Bollinger, Volume, RSI pane |
| Drawings | left toolbar or Alt+H (horizontal), Alt+T (trend), Alt+R (ray), Alt+B (box), Alt+M / Shift+click (measure). Drag handles to edit, Del to delete, right-click for menu. Saved per symbol in the browser |
| Position size | Alt+L (long) / Alt+S (short), or ⬆ ⬇ in the toolbar: click to place entry, stop (1.5 ATR) and target (2R); drag the stop, the target, the right edge or the whole box. Shows R:R and the size that risks your *Risk %* of *Account* at the stop: futures in contracts from TradingView's point value (ES $50, MES $5, NQ $20…), stocks in shares, forex / CFD in lots (*1 lot =* 100000 for forex, 100 for gold, editable per symbol). Prices snap to the symbol's tick. Amounts are in the symbol's currency (not converted). *🔔 Signal* adds a price alert at the entry that sends a buy / sell signal with this stop and target (see Signal out) |
| Options | `Alt+O`: option chain (bid/ask, IV, Δ), ATM IV, expected-move band, strike levels on the chart; click a price to open that contract's chart, `←` to go back |
| Status | Realtime / delayed badge from `update_mode`, TradingView TA rating, session user |
| Edit drawings | select → floating bar: color, width, dashed, ray, clone, delete. ⌘Z / ⇧⌘Z undo/redo |
| Chart type / timezone | top-right: Candles, Heikin Ashi, Bars, Line · exchange / New York / Chicago / Vietnam / UTC |
| Bar countdown | under the last price label |
| Connection status | per-chart banner when the TradingView stream is reconnecting or the session is rejected (with *Log in again* / *Settings*); global banner when the chart server is unreachable |
| Drawings | saved on the server (`drawings.json` in the data folder), synced live between tabs/devices; old browser-only drawings are migrated automatically |
| Touch | tap-tap to draw, drag handles, long-press for the context menu |
| Alerts (server-side) | Alt+A at the cursor, right-click → *🔔 Alert at …*, or 🔔 on a horizontal line. Drag the 🔔 line to move it. Cross / above / below, repeat, note. Runs on the server even with the browser closed; notifies browser (sound + toast + system notification), Telegram and Discord (configured in Settings). Stored in `alerts.json` in the data folder |
| Alert kinds | price (cross/above/below), **trend line** (🔔 on a selected trend/ray — follows the line when you move it), **range exit** (🔔 on a box or on an EM row in the options sidebar), **EMA20 × EMA50** on bar close (ƒx menu), **your own Pine indicator** (🔔 on its chip in the legend) |
| Alerts on your indicators | 🔔 on an indicator chip: fire on a `plotshape` / `plotchar` / `plotarrow` / `alertcondition` signal, or when price or a level crosses one of its plots. The script runs headless on the server with your account and is checked on **closed bars only**, so a signal that flickers inside a bar never fires |
| Repaint check | ⟲ on an indicator chip: the server records the indicator's values, signals and drawings (labels, lines, boxes) at every bar close, then has TradingView recompute the same bars from history, from the same first bar, and compares. Verdict: **signals repaint** (a buy / sell signal changed afterwards), **signals hold · some lines repaint**, or clean, with the changed signals and lines listed apart; it also reports signals that appeared and vanished inside a bar. 10 to 1000 bars (400 ≈ one US session on 1 min); keeps running with the window closed and across restarts, and a check longer than 15 min tells Telegram / Discord when it finishes. An alert that sends trade signals is refused while the indicator's latest check shows repainting signals (or a repainting line the alert fires on or takes its stop / target from), unless you confirm it; a check that finds repainting later stops its signals from being sent |
| Backtest (verified) | 📊 on an indicator chip: pick the buy / sell / exit signals and a stop / target, and the server replays up to 5000 bars of TradingView history like the MT5 EA trades (fills at the next bar's open and at the signal close side by side, measured or 2-tick costs, same-bar stop/target counted as a loss, 95% bootstrap interval, both halves of the history, trend / range split). **Verify** asks TradingView for the indicator as it was at each recent bar's close (a series cut at that bar, nothing after it) and compares with history: signals made up later or erased later mark the script as repainting, and the last N bars are backtested on the at-the-close signals. Results are cached in `pit.db`, so later runs only check new bars. Also compares with what your live alerts on the indicator actually fired. The buy / sell signals are pre-filled: the server reads each signal's words, shape, place and color (and prefers the script's own alertconditions). **Scan all signals** tests every buy / sell signal of the script alone (next-open entry, 1.5 ATR stop, 2R target, out after 20 bars, or your own stop / target), checks each at the bar close and ranks them, with intervals widened for the number of signals tested |
| Members of invite-only scripts | *My TradingView → Indicators → Members* on a script you published invite-only: list who has access with expiry date (or never), filter expiring/expired, add a username with or without an expiry, change it, remove access. Same calls as TradingView's *Manage access* |
| IV history | the server samples ATM IV + EM every 5 min for ES, NQ, SPY and any symbol whose options you open; the sidebar shows the ATM IV curve, IV rank and IV percentile |
| Expected move | `EM` chip: bands for ~1d / ~1w / ~1m expirations from ATM IV, off-screen levels shown as ↑/↓ at the edge; IV smile in the options sidebar |

Options data comes from the TradingView options scanner (US equity/ETF options via OPRA, CME/COMEX futures options). With a Premium session, CME futures options stream realtime; OPRA options are delayed 15 min unless your plan includes OPRA realtime.

## Signal out (beta)

Give an alert a **trade action** (Buy, Sell, Close long, Close short, Close all: the select in the Alerts panel or in the indicator-alert dialog) and, when it fires, the app delivers a JSON signal to **your own** receiver:

- **webhook**: signed HTTP POST to any URL (a NinjaScript strategy, a bridge service, a script on your VPS)
- **MT5 file bridge**: one file per signal in MetaTrader 5's `Common\Files\tvws\inbox\`, read by the sample EA [`mql5/TvwsSignalReceiver.mq5`](mql5/TvwsSignalReceiver.mq5). No network, no WebRequest URL whitelist, nothing lost while MT5 is closed. The app and MT5 must run on the same machine (e.g. one Windows VPS; on macOS, MT5 under Wine works too)

**The app never places orders.** The receiver decides whether and how to trade; you are responsible for it. Signals can be late, duplicated or missing (network, TradingView, the computer running the app being off). Test on a demo account first.

Turn it on in *Settings → Signal out* (off by default; accepting the disclaimer is required once). Set a webhook URL, an MT5 folder (found automatically when MT5 is installed), or both. The webhook signing secret is shown once when it is created.

Safety rules:

- a signal is sent only when the symbol's quotes are **realtime** (TradingView `update_mode == "streaming"`). Delayed data (e.g. CME without a data subscription) or not-yet-confirmed data -> the signal is **blocked**, logged, and the Telegram/Discord message says so
- indicator alerts are evaluated on **closed bars only**; one alert gives at most one signal per bar
- every signal has a unique `id` (de-duplicate on it) and `expires_at` (default 120 s after creation, per alert 10-3600 s). Retries (after 2 s, 10 s, 30 s) stop at `expires_at`; a 4xx answer (except 408/429) is final. **Receivers must drop signals past `expires_at`**
- webhooks must be `https://`, or plain `http://` to `localhost` / `127.0.0.1` (a bridge on the same machine). Redirects are not followed

Every signal (sent or blocked) is stored in `signals.db` (SQLite) in the data folder, with each delivery attempt. *Alerts → Recent signals* shows the latest ones.

Request:

```
POST <your webhook>
Content-Type: application/json
X-TVWS-Signal-Id: 3f2a…
X-TVWS-Signature: sha256=<hex HMAC-SHA256(secret, raw body)>

{"v": 1, "id": "3f2a…", "test": false,
 "symbol": "CME_MINI:ES1!", "root": "ES", "interval": "5", "action": "buy",
 "price": 5321.25, "bar_time": 1733130000, "created_at": 1733130301.2, "expires_at": 1733130421.2,
 "data_mode": "realtime",
 "source": {"alert_id": "ab12cd34ef", "kind": "study", "name": "My Script", "desc": "My Script: Long signal (5)"},
 "plots": {"1": 5318.5, "3": 1.0}, "note": "",
 "sl": 5311.25, "tp": 5341.25, "price_time": 1733130300}
```

| Field | Meaning |
|---|---|
| `action` | `buy`, `sell`, `close_long`, `close_short`, `close_all` |
| `root` | symbol without exchange / contract month (`ES1!` -> `ES`, `MESZ2026` -> `MES`): map it to your broker's contract |
| `bar_time` | unix time of the closed bar that triggered (indicator / EMA alerts); `null` for price alerts |
| `plots` | the indicator's plot values on that bar, by column (indicator alerts) |
| `test` | `true` for *Send test signal* - never trade it |
| `sl` / `tp` | stop loss / take profit **on the TradingView symbol**, or `null` (see below) |
| `price_time` | when `price` was the market price: the bar close for bar-based alerts, else the fire time |

**Stop / target.** A buy or sell alert can carry a stop and a target (*Alerts* list, or the indicator alert dialog): in points, in % of the price, from one of the indicator's plots (a trailing stop, a swing low…), and the target also as a multiple of the stop (R). They are computed on TradingView's price at the bar close. If a level cannot be computed (the plot has no value on that bar) or lands on the wrong side of the price, the signal is **blocked** (`bad_levels`), never sent without the stop you asked for.

Verify the signature (Python):

```python
import hashlib, hmac
expected = "sha256=" + hmac.new(SECRET.encode(), raw_body, hashlib.sha256).hexdigest()
ok = hmac.compare_digest(expected, request.headers["X-TVWS-Signature"])
```

Answer `2xx` once the signal is accepted.

### MT5 receiver EA

1. *Settings → Signal out*: set the MT5 folder (`%APPDATA%\MetaQuotes\Terminal\Common\Files` on Windows) and turn signal out on.
2. Copy [`mql5/TvwsSignalReceiver.mq5`](mql5/TvwsSignalReceiver.mq5) to `MQL5\Experts\` (*File → Open Data Folder* in MT5), compile it in MetaEditor, attach it to any chart and allow algo trading.
3. Map TradingView roots to your broker's symbols: `InpSymbolMap = "ES=US500,NQ=US100,XAUUSD=GOLD"` (unmapped roots are tried as-is, e.g. `XAUUSD`, `BTCUSD`).
4. It starts in **dry run** (`InpDryRun = true`): it only prints what it would do in the *Experts* log. Use *Send test signal*, then a real alert on a **demo account**, before turning dry run off.

The EA polls `tvws\inbox` every 500 ms, handles files oldest first, skips test signals and signals past `expires_at`, and moves every file to `tvws\done\` (prefixed `expired_`, `fail_`, `nosym_`… when not traded) so nothing is executed twice. Sizing: fixed `InpLots`, or `InpRiskPercent` of equity over the stop distance (the signal's `sl`, else `InpStopPoints`; never rounds up to the minimum lot). Also: `InpTakePoints`, `InpMaxSpreadPoints`, `InpCloseOpposite`, `InpOnePosition`, `InpAllowedRoots`, `InpMagic` (only its own positions are closed).

Signals are computed on **TradingView's** data (e.g. CME futures) while the EA trades the broker's instrument (e.g. a US500 CFD): prices and sessions differ. The EA (v1.20+) moves the signal's `sl` / `tp` to its own symbol by the **basis**:

```
broker level = signal level + (broker mid at price_time − signal price)
```

The broker mid at `price_time` comes from the terminal's tick history, so a stop placed under an ES swing low lands under the same swing on US500 even if the signal arrives seconds late (falls back to the current mid when there is no tick history). Inputs: `InpUseSignalLevels` (default on), `InpLevelAnchor` (*same market level*, default, or *same distance from my fill*), `InpMaxBasisPct` (default 3%: a larger gap usually means a wrong `InpSymbolMap`, the signal is skipped). A stop or target the price has already passed, or closer than the broker's stops level, is skipped with the reason. Signals without levels use `InpStopPoints` / `InpTakePoints` as before.

### Execution Mirror (EA reports)

For every signal it handles, the EA (v1.10+; v1.20 adds `sl`, `tp`, `basis`, `basis_src`; v1.30 adds exit reports) writes a report to `tvws\outbox\<signal id>.json`. The app reads it back within a second, stores it with the signal in `signals.db`, and *Alerts → Recent signals* shows, under each signal, what MT5 did with it:

- status: `filled`, `closed`, `dry_run`, `skipped`, `failed`, `expired`, `nosym`, `no_quote`, or `received` for a test signal (so *Send test signal* confirms the EA is listening)
- the broker's bid/ask when the EA read the signal, the fill price and time (from the deal, in GMT ms), volume, realized P/L of positions it closed, and the reason when it did not trade
- computed by the app: **basis** (broker mid − TradingView price, e.g. US500 CFD vs ES futures), **spread**, **slippage** (fill vs the quote at receipt; positive = worse for you, also in account currency), and **latency** (signal created → EA read it → broker fill)

A summary line on top of the list (and `GET /api/signals/summary`) adds it up over the last 200 signals: how many were filled, blocked or never answered by MT5, average slippage / spread / latency, realized P/L, and the average basis per symbol pair. That answers "my TradingView signals look good, where does the money go on the live account?" with numbers instead of guesses.

Report body (all times GMT):

```
{"v": 1, "id": "<signal id>", "status": "filled", "reason": "", "symbol": "US500", "account": "demo",
 "dry_run": false, "bid": 5302.6, "ask": 5303.1, "quote_ms": 1733130301712, "received_at": 1733130301.95,
 "fill_price": 5303.6, "fill_ms": 1733130302130, "volume": 0.1, "profit": -0.35, "ticket": 123,
 "retcode": 10009, "point": 0.1, "tick_size": 0.1, "tick_value": 0.1, "closed": 0, "ea": "1.20",
 "sl": 5293.6, "tp": 5323.6, "basis": -18.4, "basis_src": "tick"}
```

Your own receiver can write the same file to get the same breakdown.

**Exits (EA 1.30+).** Every 5 s the EA scans the deal history (last 30 days) for closes of positions it opened (entry deal with its magic and the `tvws:<first 8 chars of the signal id>` comment) — stop, target, stop-out, manual close or an opposite / close signal — and writes `tvws\outbox\x_<deal>.json`:

```
{"v": 1, "event": "exit", "ref": "<first 8 chars of the signal id>", "deal": 9001, "position": 123,
 "symbol": "US500", "side": "long", "price": 5323.6, "time_ms": 1733130900000, "volume": 0.1,
 "profit": 2.0, "reason": "tp", "account": "demo", "ea": "1.30", "comment": "[tp 5323.6]"}
```

`reason` is `sl`, `tp`, `so` (stop-out), `ea` (closed by a signal), `manual` or `other`; `profit` includes commission, swap and fees. Exits that happened while the EA was off are reported when it starts again (the app stores each deal once). The app attaches each exit to its signal, computes points and R from the fill and the stop, and the summary's P/L becomes the sum of the exits. Some brokers overwrite order comments: then exits cannot be matched.

**On the chart.** The chart of a symbol shows its signals and what MT5 did (legend chip *Signals & MT5*, click ◉ to hide): ▲ / ▼ signal at its TradingView price (grey with the reason when blocked / skipped), ○ fill with the broker price and the same price on the TradingView symbol (broker − basis), a dashed line to ■ the exit labelled with reason, R and P/L, or to the last bar while the position is open.

### Signal statistics

*Alerts → Recent signals → Statistics → Replay on TradingView bars* (or `GET /api/signals/stats?days=30`) replays the logged buy / sell / close signals of the period on TradingView bars, per symbol, the way the EA trades them with its default inputs: an opposite signal closes the open position first, a same-direction signal while one is open is skipped, `close_*` closes at the signal's price, and the stop / target are checked on every bar after the signal's `price_time` (a gap through a level exits at the bar's open; a bar that touches both counts as the stop). Blocked signals count too (they are still the strategy's signals), test signals do not.

It shows, overall and per alert: trades (closed + open), win rate, average and total **R** (points ÷ initial risk, for signals with a stop), profit factor, max drawdown in R, average **MFE / MAE** (best / worst excursion before the exit) and the sum of points, plus the list of trades. Bars are the finest interval no coarser than the alerts' that covers the period in one request (≤ 5000 bars: 5 min covers ~17 days, longer periods use 15 min, 1 h…).

This is the TradingView side. Compare it with the Execution Mirror numbers above to see what spread, slippage and basis cost on the broker.

## Research lab (daily monitor)

*🧪 Lab* in the top bar. For when you have no strategy yet: instead of guessing, measure. Three textbook rule families — **EMA trend** (cross, stop-and-reverse), **Donchian breakout**, **RSI(2) pullback** in the direction of EMA200 — with a small grid of parameters (16 sets) are replayed on up to 5000 TradingView bars per (symbol, interval) exactly like the MT5 EA trades signals (server/sigstats.py), paying a round-trip cost.

- **walk-forward**: the last half of the bars is cut into 5 windows; each window is traded with the parameter set that was best on all bars *before* it, so every out-of-sample trade was chosen blind. The windows together judge the whole procedure (choose, then trade), with a bootstrap 95% interval of the average R. *Stable* = how many different sets the windows picked (1 = stable, 5 of 5 = the choice is noise). The parameters for live use are then chosen on all bars
- **cost**: the round trip measured on your own MT5 reports for that root (average spread + 2 × average entry slippage, from ≥ 5 reports, dry runs count for the spread) — otherwise 2 ticks
- verdict: **candidate** (interval above 0), **unproven** (positive but could be luck), **reject**, **too few trades** (< 20)
- *All sets* = out-of-sample average of every parameter set of the family: if only the chosen one is good it was probably luck
- trades are split by market regime at entry (Kaufman efficiency ratio ≥ 0.3 = trend, else range)

**Monitor** (`server/monitor.py`): once a day at the chosen hour while the app runs (or *Run now*), it re-runs the lab on the watch list (default ES and NQ on 1h / 4h / 1D, editable), freezes every new candidate (parameters, cost, date) and **forward-tests** it on bars that arrive afterwards only: *passed* after ≥ 20 trades with the interval above 0, *failed* if it loses. It also checks the TradingView protocol (canary), signals MT5 never answered, signals blocked for delayed quotes, and live alerts that lost money over their last ≥ 10 replayed trades (30 days). The summary is shown in the panel and sent to Telegram / Discord when set up. API: `GET/PUT /api/lab`, `POST /api/lab/run`.

It never trades and never creates alerts by itself: a passed strategy is a tested hypothesis, wiring it to a signal is your decision.

**Run live.** On a candidate (or a forward test) *🔔 Run live* creates an alert of kind `strategy` that runs the same rules on every closed bar (1000 bars of history) and sends the strategy's own signals — buy / sell with its ATR stop and R target, close_long / close_short — through Signal out, e.g. to the MT5 demo. It keeps its own position like the EA (a buy while long, or a close while flat, is not sent; after a stop / target it is flat again), so live signals equal the backtest bar for bar (tested on all three families). Each bar is acted on once, also across restarts (`last_bar` is stored with the alert), and a bar that closed before the alert was watching is never traded late. In *Alerts* choose *Strategy signals* or *Notify only*. Daily bars need years for 20 forward trades — that is the honest price of not fooling yourself.

## Protocol canary

The app relies on TradingView's private web protocol, which can change without notice. `python -m server.canary` checks every call it depends on (login, quotes + `update_mode`, bar history, listing / compiling your Pine scripts, running one, layouts) with your saved session, read-only:

```
python -m server.canary            # PASS/FAIL per check, exit code 1 if anything broke
python -m server.canary --notify   # also message Telegram/Discord on failure
```

Run it daily (cron / launchd / Task Scheduler); the last result is saved as `canary.json` in the data folder.

## Tests

```bash
pip install -r requirements-dev.txt
pytest tests --ignore=tests/e2e      # unit + API tests (no network)
pytest tests/e2e                     # Playwright UI tests against a running server (uses BINANCE:BTCUSDT, cleans up after itself)
```

Protocol notes were cross-checked with [Mathieu2301/Tradingview-API](https://github.com/Mathieu2301/Tradingview-API) (sessionid/sessionid_sign auth, `prodata` server, `request_more_data`, TA scanner).

## Support

If this project saves you time, you can support development on [Patreon](https://www.patreon.com/c/donaldit).
