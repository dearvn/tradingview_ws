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
| Repaint check | ⟲ on an indicator chip: the server records the indicator's values at every bar close, then has TradingView recompute the same bars from history and compares. Reports values/signals that changed afterwards and signals that appeared and vanished inside a bar. Keeps running with the window closed |
| Members of invite-only scripts | *My TradingView → Indicators → Members* on a script you published invite-only: list who has access with expiry date (or never), filter expiring/expired, add a username with or without an expiry, change it, remove access. Same calls as TradingView's *Manage access* |
| IV history | the server samples ATM IV + EM every 5 min for ES, NQ, SPY and any symbol whose options you open; the sidebar shows the ATM IV curve, IV rank and IV percentile |
| Expected move | `EM` chip: bands for ~1d / ~1w / ~1m expirations from ATM IV, off-screen levels shown as ↑/↓ at the edge; IV smile in the options sidebar |

Options data comes from the TradingView options scanner (US equity/ETF options via OPRA, CME/COMEX futures options). With a Premium session, CME futures options stream realtime; OPRA options are delayed 15 min unless your plan includes OPRA realtime.

## Tests

```bash
pip install -r requirements-dev.txt
pytest tests --ignore=tests/e2e      # unit + API tests (no network)
pytest tests/e2e                     # Playwright UI tests against a running server (uses BINANCE:BTCUSDT, cleans up after itself)
```

Protocol notes were cross-checked with [Mathieu2301/Tradingview-API](https://github.com/Mathieu2301/Tradingview-API) (sessionid/sessionid_sign auth, `prodata` server, `request_more_data`, TA scanner).

## Support

If this project saves you time, you can support development on [Patreon](https://www.patreon.com/c/donaldit).
