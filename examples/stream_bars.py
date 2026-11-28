"""Stream realtime OHLCV, save closed bars to CSV, print indicator snapshot each close.

    python examples/stream_bars.py ES --market futures --interval 5
"""
from _common import parse_args
import tradingview_ws as td
from tradingview_ws.research import BarRecorder, snapshot

args = parse_args(__doc__, with_interval=True)
trading = td.TradingViewWs(args.symbol, args.market)

recorder = BarRecorder(args.symbol, args.interval, args.data_dir,
                       on_close=lambda df: print("[closed]", snapshot(df)))
print("history loaded, waiting for bars... (Ctrl+C to stop)")
trading.realtime_bar_chart(args.interval, args.candles, recorder)
