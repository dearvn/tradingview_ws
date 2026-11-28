import argparse
import logging
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from tradingview_ws import load_env  # noqa: E402


def parse_args(description, with_interval=False):
    load_env()
    p = argparse.ArgumentParser(description=description)
    p.add_argument("symbol", nargs="?", default="BINANCE:BTCUSDT",
                   help='"ES", "BTCUSDT" or full id "CME_MINI:ES1!"')
    p.add_argument("--market", default="crypto",
                   help="stock|futures|forex|cfd|crypto|index|economic (used for search)")
    p.add_argument("--data-dir", default="data")
    if with_interval:
        p.add_argument("--interval", default="1", help='1, 5, 15, 60, "1D" ...')
        p.add_argument("--candles", type=int, default=300)
    p.add_argument("-v", "--verbose", action="store_true")
    args = p.parse_args()
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    return args
