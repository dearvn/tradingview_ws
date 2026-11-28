"""Stream realtime quotes with your sessionid, record ticks to CSV, show delay & spread.

    python examples/stream_quotes.py ES --market futures
    python examples/stream_quotes.py BINANCE:BTCUSDT
"""
from _common import parse_args
import tradingview_ws as td
from tradingview_ws.research import TickRecorder, data_delay

args = parse_args(__doc__)
trading = td.TradingViewWs(args.symbol, args.market)


def show(q):
    delay = data_delay(q)
    spread = (q["ask"] - q["bid"]) if q.get("bid") and q.get("ask") else None
    print(f"{q['symbol']} price={q.get('lp')} bid={q.get('bid')} ask={q.get('ask')} "
          f"spread={spread if spread is None else round(spread, 6)} "
          f"mode={q.get('update_mode')} delay={delay if delay is None else round(delay, 1)}s")


trading.realtime_quote(TickRecorder(args.symbol, args.data_dir, on_tick=show))
