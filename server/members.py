"""Who can use the user's invite-only scripts (TradingView ``pine_perm`` endpoints, author's own session).

Same calls as TradingView's "Manage access" dialog: list members with their expiration,
add a TradingView username (with or without expiration), change the expiration, remove.
A member without ``expiration`` never expires.
"""

import datetime as dt
import re

import requests

from tradingview_ws.auth import TV_URL, USER_AGENT

PINE_ID = re.compile(r"^PUB;[A-Za-z0-9]{8,64}$")
USERNAME = re.compile(r"^[A-Za-z0-9_.\-]{1,64}$")
MAX_MEMBERS = 10000
PAGE = 30  # TradingView rejects larger pages (bad_pagination_request)


class MemberError(Exception):
    pass


def _check(pine_id, username=None):
    if not PINE_ID.match(pine_id or ""):
        raise ValueError("only published invite-only scripts (PUB;…) have members")
    if username is not None and not USERNAME.match(username or ""):
        raise ValueError("bad TradingView username")


def _session(sid, sign):
    s = requests.Session()
    s.cookies.set("sessionid", sid, domain=".tradingview.com")
    if sign:
        s.cookies.set("sessionid_sign", sign, domain=".tradingview.com")
    s.headers.update({"Origin": TV_URL, "Referer": TV_URL + "/", "User-Agent": USER_AGENT})
    return s


def _post(s, path, data, params=None):
    r = s.post(TV_URL + path, data=data, params=params, timeout=30)
    if r.status_code in (401, 403):
        raise MemberError("TradingView refused: only the script's author can manage its members")
    if r.status_code not in (200, 201):
        detail = r.text[:200].strip()
        raise MemberError(f"TradingView error {r.status_code}: {detail}")
    try:
        return r.json()
    except ValueError:
        return {}


def _member(item):
    return {"username": item.get("username") or "", "userpic": item.get("userpic") or None,
            "created": item.get("created"), "expiration": item.get("expiration") or None}


def _page(s, pine_id, path, params, username=None):
    data = {"pine_id": pine_id}
    if username:
        data["username"] = username
    return _post(s, path, data, params)


def list_members(pine_id, sid, sign=None):
    """All members, newest first: [{username, userpic, created, expiration|None}]."""
    _check(pine_id)
    s = _session(sid, sign)
    out = []
    path, params = "/pine_perm/list_users/", {"limit": PAGE, "order_by": "-created"}
    while path and len(out) < MAX_MEMBERS:
        j = _page(s, pine_id, path, params)
        out.extend(_member(x) for x in (j.get("results") or []))
        nxt = j.get("next")
        if not nxt or not str(nxt).startswith("/pine_perm/"):
            break
        path, params = nxt, None  # the cursor URL already carries limit/order
    return out


def find_member(s, pine_id, username):
    j = _page(s, pine_id, "/pine_perm/list_users/", {"limit": 10, "order_by": "-created"}, username)
    for x in j.get("results") or []:
        if str(x.get("username", "")).lower() == username.lower():
            return _member(x)
    return None


def canonical_username(s, username):
    """TradingView's spelling of ``username``, or None if no such user."""
    r = s.get(f"{TV_URL}/username_hint/", params={"s": username}, timeout=30)
    if r.status_code not in (200, 201):
        raise MemberError(f"username lookup failed ({r.status_code})")
    try:
        users = r.json()
    except ValueError:
        raise MemberError("username lookup returned no JSON")
    for u in users if isinstance(users, list) else []:
        name = str(u.get("username", "")) if isinstance(u, dict) else ""
        if name.lower() == username.lower():
            return name
    return None


def expiration_value(date):
    """'YYYY-MM-DD' -> end of that day UTC in TradingView's format; None = never expires."""
    if date in (None, ""):
        return None
    d = dt.date.fromisoformat(str(date))
    if d < dt.datetime.now(dt.timezone.utc).date():
        raise ValueError("expiration is in the past")
    return f"{d.isoformat()}T23:59:59.999Z"


def set_member(pine_id, username, expiration, sid, sign=None):
    """Add ``username`` or change their expiration (``expiration``: 'YYYY-MM-DD' or None = never)."""
    _check(pine_id, username)
    exp = expiration_value(expiration)
    s = _session(sid, sign)
    name = canonical_username(s, username)
    if not name:
        raise ValueError(f"TradingView user '{username}' not found")
    existing = find_member(s, pine_id, name)
    payload = {"pine_id": pine_id, "username_recip": name}
    if exp:
        payload["expiration"] = exp
    else:
        payload["noExpiration"] = "true"
    _post(s, "/pine_perm/modify_user_expiration/" if existing else "/pine_perm/add/", payload)
    return find_member(s, pine_id, name) or {"username": name, "userpic": None, "created": None, "expiration": exp}


def remove_member(pine_id, username, sid, sign=None):
    _check(pine_id, username)
    _post(_session(sid, sign), "/pine_perm/remove/", {"pine_id": pine_id, "username_recip": username})
