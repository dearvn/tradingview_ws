"""Check that TV_SESSIONID works and show which data server it will use.

    python examples/check_session.py
"""
import os

from _common import load_env  # noqa: F401  (sets sys.path)
from tradingview_ws import get_user_from_session, validate_session
from tradingview_ws.tdws import _WS_PRO_URL_, _WS_URL_

load_env()
sid, sign = os.getenv("TV_SESSIONID"), os.getenv("TV_SESSIONID_SIGN")
if not sid:
    raise SystemExit("Set TV_SESSIONID in .env (see .env.example)")

print("tvcoins check (same as WP plugin):", "OK" if validate_session(sid, sign) else "FAILED")
user = get_user_from_session(sid, sign)
print("username :", user["username"])
print("pro plan :", user["pro_plan"] or "free", "| is_pro:", user["is_pro"])
print("ws server:", _WS_PRO_URL_ if user["is_pro"] else _WS_URL_)
print("auth_token:", user["auth_token"][:16] + "...")
