# Information

These days anyone can build trading tools with AI coding assistants — the strategy, the indicators, the bot logic. What most people are missing is **data**.

This package fills that gap: it streams **realtime data from the TradingView websocket** (quote prices and OHLCV candles) across stocks, futures, forex, CFD, crypto, indices and economic data, so you can feed it straight into your own research, indicators or bot prototypes.

> 🇻🇳 Ai cũng có thể dùng AI để code tool trading, nhưng thứ còn thiếu là dữ liệu. Project này giúp lấy dữ liệu realtime từ TradingView cho mục đích nghiên cứu cá nhân.

**Features**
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
2. `cp .env.example .env` and paste the values. **Never commit `.env`** — the sessionid is a full login to your account.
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
pip install -r server/requirements.txt
cd web && npm install && npm run build && cd ..
uvicorn server.app:app --port 8000          # open http://localhost:8000
# dev mode with hot reload: (cd web && npm run dev) -> http://localhost:5173
```

One TradingView connection per symbol/interval is shared by all browser tabs (`server/app.py`). Everything is done on the chart:

| Action | How |
|---|---|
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
| Alerts (server-side) | Alt+A at the cursor, right-click → *Đặt cảnh báo*, or 🔔 on a horizontal line. Drag the 🔔 line to move it. Cross / above / below, repeat, note. Runs on the server even with the browser closed; notifies browser (sound + toast + system notification), Telegram and Discord (`TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `DISCORD_WEBHOOK_URL` in `.env`). Stored in `data/alerts.json` |
| Expected move | `EM` chip: bands for ~1d / ~1w / ~1m expirations from ATM IV, off-screen levels shown as ↑/↓ at the edge; IV smile in the options sidebar |

Options data comes from the TradingView options scanner (US equity/ETF options via OPRA, CME/COMEX futures options). With a Premium session, CME futures options stream realtime; OPRA options are delayed 15 min unless your plan includes OPRA realtime.

Protocol notes were cross-checked with [Mathieu2301/Tradingview-API](https://github.com/Mathieu2301/Tradingview-API) (sessionid/sessionid_sign auth, `prodata` server, `request_more_data`, TA scanner).
