"""End-to-end UI tests (Playwright, real browser, real server).

    ./scripts/run.sh --no-browser &          # needs a TradingView session saved in Settings for realtime
    pip install -r requirements-dev.txt && playwright install chromium   # or use installed Chrome
    pytest tests/e2e -q                      # finds URL + token in <data dir>/launch.json
                                             # (or E2E_URL / E2E_TOKEN)

Uses BINANCE:BTCUSDT so the tests work 24/7. Creates and deletes its own alerts/drawings.
"""

import json
import os

import pytest
import requests

pw = pytest.importorskip("playwright.sync_api")

SYM = "BINANCE:BTCUSDT"


def _launch():
    try:
        import sys
        sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
        from server.config import APP_NAME
        from platformdirs import user_data_dir
        d = os.getenv("TVWS_E2E_DATA_DIR") or user_data_dir(APP_NAME, appauthor=False, roaming=True)
        with open(os.path.join(d, "launch.json"), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


URL = os.getenv("E2E_URL") or _launch().get("url", "http://127.0.0.1:8000")
TOKEN = os.getenv("E2E_TOKEN") or _launch().get("token", "")
requests = requests.Session()
requests.headers["Authorization"] = f"Bearer {TOKEN}"
RequestException = __import__("requests").RequestException


def _server_up():
    try:
        return requests.get(URL + "/api/health", timeout=3).ok
    except RequestException:
        return False


# OHLC row is filled only once bar history has arrived (the big price may come from the quote first)
READY = "(() => { const b = document.querySelector('.legend .ohlc b'); return b && b.textContent !== '–'; })()"


def wait_ready(pg):
    pg.wait_for_function(READY, timeout=20000)


pytestmark = pytest.mark.skipif(not _server_up(), reason=f"chart server not running at {URL}")


@pytest.fixture(scope="module")
def browser():
    with pw.sync_playwright() as p:
        try:
            b = p.chromium.launch(channel=os.getenv("E2E_CHANNEL", "chrome"), headless=True)
        except Exception:
            b = p.chromium.launch(headless=True)
        yield b
        b.close()


def _snapshot():
    """Remember existing alerts/drawings so tests only remove what they created."""
    alerts = {a["id"] for a in requests.get(URL + "/api/alerts").json()}
    drawings = requests.get(URL + "/api/drawings", params={"symbol": SYM}).json()["drawings"]
    return alerts, drawings


def _restore(snap):
    alerts, drawings = snap
    for a in requests.get(URL + "/api/alerts").json():
        if a["id"] not in alerts:
            requests.delete(f"{URL}/api/alerts/{a['id']}")
    requests.put(URL + "/api/drawings", params={"symbol": SYM}, json={"drawings": drawings, "client": "e2e"})


@pytest.fixture
def page(browser):
    snap = _snapshot()
    requests.put(URL + "/api/drawings", params={"symbol": SYM}, json={"drawings": [], "client": "e2e"})
    ctx = browser.new_context(viewport={"width": 1440, "height": 820})
    pg = ctx.new_page()
    errors = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(f"{URL}/#t={TOKEN}")
    panes = [{"id": "p1", "symbol": SYM, "interval": "1", "chartType": "candles",
              "ind": {"ema20": True, "ema50": True, "vwap": False, "bb": False, "volume": True, "rsi": False}}]
    pg.evaluate(f"localStorage.clear(); localStorage.setItem('panes', {json.dumps(json.dumps(panes))}); localStorage.setItem('layout', '\"1\"')")
    pg.reload()
    wait_ready(pg)
    yield pg
    ctx.close()
    _restore(snap)
    assert not errors, errors


def test_loads_realtime_and_status(page):
    assert page.locator(".dot.ok").count() == 1
    page.wait_for_selector(".badge.ok", timeout=15000)  # Realtime badge


def test_search_tabs_and_pick(page):
    page.locator(".topbar .sym").click()
    page.get_by_role("button", name="Crypto", exact=True).click()
    page.locator(".search li", has_text="BINANCE:ETHUSDT").click()
    assert page.locator(".topbar .sym").inner_text() == "BINANCE:ETHUSDT"
    page.locator(".topbar .chip", has_text="←").click()
    assert page.locator(".topbar .sym").inner_text() == SYM


def test_type_digits_changes_interval(page):
    page.mouse.click(600, 400)
    page.keyboard.type("15")
    page.keyboard.press("Enter")
    assert page.locator(".iv.on").inner_text() == "15m"


def test_drawing_persists_on_server_and_undo(page):
    page.keyboard.press("Alt+KeyT")
    page.mouse.click(400, 600)
    page.mouse.click(900, 300)
    page.wait_for_selector(".selbar")
    page.wait_for_timeout(800)  # debounced save
    saved = requests.get(URL + "/api/drawings", params={"symbol": SYM}).json()["drawings"]
    assert len(saved) == 1 and saved[0]["kind"] == "trend"
    page.reload()
    wait_ready(page)
    page.wait_for_timeout(300)
    assert "<line" in page.locator(".overlay").first.inner_html()
    page.mouse.click(600, 400)
    page.keyboard.press("Meta+z")  # no-op after reload (history is per session) must not crash
    page.keyboard.press("Alt+KeyH")
    page.mouse.click(700, 250)
    page.keyboard.press("Meta+z")
    page.wait_for_timeout(800)
    assert len(requests.get(URL + "/api/drawings", params={"symbol": SYM}).json()["drawings"]) == 1


def test_price_alert_alt_a_and_trend_alert(page):
    page.mouse.move(700, 250)
    page.keyboard.press("Alt+KeyA")
    page.wait_for_selector(".toast")
    alerts = [a for a in requests.get(URL + "/api/alerts").json() if a["symbol"] == SYM]
    assert any(a["kind"] == "price" for a in alerts)  # cleaned up by _restore
    page.keyboard.press("Alt+KeyT")
    page.mouse.click(400, 600)
    page.mouse.click(900, 300)
    page.locator(".selbar .chip", has_text="🔔").click()
    page.wait_for_timeout(500)
    alerts = [a for a in requests.get(URL + "/api/alerts").json() if a["symbol"] == SYM]
    assert any(a["kind"] == "trend" and a["drawing_id"] for a in alerts)
    page.locator(".topbar .chip", has_text="🔔").click()
    assert page.locator(".alert-row").count() >= 2


def test_layout_two_panes_and_active(page):
    page.locator(".topbar .chip[aria-label='Chart layout']").click()
    page.get_by_role("button", name="2 charts side by side").click()
    page.wait_for_function("document.querySelectorAll('.pane').length === 2", timeout=5000)
    page.locator(".pane").nth(1).click(position={"x": 200, "y": 300})
    assert "active" in page.locator(".pane").nth(1).get_attribute("class")


def test_context_menu_stays_in_viewport(page):
    page.mouse.click(1000, 800, button="right")
    box = page.locator(".menu").bounding_box()
    assert box["y"] + box["height"] <= 820


def test_phone_layout_no_horizontal_scroll(browser):
    ctx = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
    pg = ctx.new_page()
    pg.goto(f"{URL}/#t={TOKEN}")
    pg.wait_for_selector(".legend .big", timeout=20000)
    assert pg.evaluate("document.documentElement.scrollWidth") <= 390
    ctx.close()
