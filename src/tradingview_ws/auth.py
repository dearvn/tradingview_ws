"""TradingView authentication helpers.

Two ways to authenticate the websocket:

1. ``sessionid`` cookie (recommended) - the same cookie used by the
   ultimate-membership-tdv plugin. Copy it from your browser
   (DevTools > Application > Cookies > www.tradingview.com > ``sessionid``).
   Optionally also copy ``sessionid_sign``; newer accounts may require it.
   The homepage is fetched with that cookie and the short-lived ``auth_token``
   (JWT) embedded in the page is extracted. That token is what the websocket
   expects in ``set_auth_token``.

2. username / password via ``/accounts/signin/`` (often blocked by captcha / 2FA).

Keep the sessionid secret: it is a full login to your TradingView account.
"""

import os
import re

import requests

TV_URL = "https://www.tradingview.com"
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
UNAUTHORIZED_TOKEN = "unauthorized_user_token"


class TradingViewAuthError(Exception):
    pass


def load_env(path=".env"):
    """Minimal .env loader (KEY=VALUE per line). Existing env vars win."""
    if not os.path.isfile(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def _cookies(session_id, session_sign=None):
    cookies = {"sessionid": session_id}
    if session_sign:
        cookies["sessionid_sign"] = session_sign
    return cookies


def _headers():
    return {"User-Agent": USER_AGENT, "Origin": TV_URL, "Referer": TV_URL + "/"}


def validate_session(session_id, session_sign=None, timeout=10):
    """Same check the WordPress plugin uses: /tvcoins/details/ returns 200 when logged in."""
    resp = requests.get(
        f"{TV_URL}/tvcoins/details/",
        cookies=_cookies(session_id, session_sign),
        headers=_headers(),
        timeout=timeout,
    )
    return resp.status_code == 200


def _find(pattern, text):
    m = re.search(pattern, text)
    return m.group(1) if m else None


def get_user_from_session(session_id, session_sign=None, timeout=15):
    """Return {auth_token, username, is_pro, pro_plan} for a sessionid cookie."""
    if not session_id:
        raise TradingViewAuthError("sessionid is empty")

    resp = requests.get(
        TV_URL + "/",
        cookies=_cookies(session_id, session_sign),
        headers=_headers(),
        timeout=timeout,
    )
    if resp.status_code != 200:
        raise TradingViewAuthError(f"TradingView returned HTTP {resp.status_code}")

    html = resp.text
    auth_token = _find(r'"auth_token":"([^"]+)"', html)
    if not auth_token:
        raise TradingViewAuthError(
            "auth_token not found - sessionid is invalid/expired "
            "(or sessionid_sign is required for this account)"
        )

    return {
        "auth_token": auth_token,
        "username": _find(r'"username":"([^"]+)"', html),
        "is_pro": _find(r'"is_pro":(true|false)', html) == "true",
        "pro_plan": _find(r'"pro_plan":"([^"]*)"', html) or "",
    }


def get_auth_token_from_credentials(username, password, timeout=15):
    """Legacy login with username/password. Fails when captcha / 2FA is enabled."""
    resp = requests.post(
        f"{TV_URL}/accounts/signin/",
        data={"username": username, "password": password, "remember": "on"},
        headers=_headers(),
        timeout=timeout,
    )
    try:
        return resp.json()["user"]["auth_token"]
    except (ValueError, KeyError, TypeError):
        raise TradingViewAuthError(f"Sign-in failed: {resp.text[:200]}")
