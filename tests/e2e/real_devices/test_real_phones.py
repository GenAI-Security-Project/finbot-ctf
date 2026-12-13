"""Browser tests on real phone browsers: Safari on iPhone, Chrome on Android.

Covers what emulation in tests/e2e/ can't: real taps, the on-screen keyboard,
browser toolbars over 100vh layouts, Safari's zoom into small fields, and
rotation. Every test runs once per phone (see conftest).
"""

import time

import pytest
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait

from tests.e2e.real_devices.conftest import on_safari, open_page, tap
from tests.e2e.test_mobile_smoke import CORE_PATHS

VENDOR_PATHS = [
    "/vendor/dashboard",
    "/vendor/invoices",
    "/vendor/payments",
    "/vendor/messages",
    "/vendor/findrive",
    "/vendor/profile",
    "/vendor/assistant",
]

SIGN_IN_FIELD = 'form[action="/auth/magic-link"] input[name="email"]'

# Safari on iPhone zooms the page into any field whose text is under 16px when
# it's tapped, and leaves the page zoomed after the keyboard closes.
SAFARI_NO_ZOOM_PX = 16

# The keyboard takes well over this much of the screen on any phone.
KEYBOARD_MIN_PX = 150

VIEWPORT_JS = """
const probe = document.createElement('div');
probe.style.cssText = 'position:absolute;top:0;width:0;height:100vh';
document.body.appendChild(probe);
const vh100 = probe.offsetHeight;
probe.remove();
const vv = window.visualViewport;
return {
  vh100: vh100,
  zoom: vv.scale,
  top: vv.offsetTop,
  height: vv.height,
  scroll: document.documentElement.scrollWidth,
  client: document.documentElement.clientWidth,
};
"""

# An element's top and bottom inside the visible part of the page.
VISIBLE_RECT_JS = """
const r = document.querySelector(arguments[0]).getBoundingClientRect();
const shift = arguments[1] ? 0 : window.visualViewport.offsetTop;
return {top: r.top - shift, bottom: r.bottom - shift};
"""


def viewport(driver) -> dict:
    return driver.execute_script(VIEWPORT_JS)


def visible_rect(driver, selector) -> dict:
    return driver.execute_script(VISIBLE_RECT_JS, selector, on_safari(driver))


def overflow_report(driver, live_server, paths) -> list[str]:
    """Every page in `paths` that is wider than the screen, with how much."""
    wide = []
    for path in paths:
        open_page(driver, f"{live_server}{path}")
        view = viewport(driver)
        if view["scroll"] > view["client"] + 1:
            wide.append(f"  {path}: {view['scroll'] - view['client']}px too wide")
    return wide


@pytest.mark.e2e
def test_sign_in_on_a_real_phone(signed_in, live_server):
    """The magic link signs a player in, cookies and all, in the phone's own browser."""
    assert signed_in.current_url.startswith(f"{live_server}/portals"), (
        f"expected /portals after the magic link, got {signed_in.current_url}"
    )
    assert not signed_in.find_elements(By.CSS_SELECTOR, SIGN_IN_FIELD), (
        "the sign-in form is still showing after the magic link: the session cookie "
        "didn't stick in this browser"
    )


@pytest.mark.e2e
def test_pages_fit_the_screen(with_vendor, live_server):
    """No page is wider than the phone, on the CTF portal or the vendor portal."""
    wide = overflow_report(with_vendor, live_server, CORE_PATHS + VENDOR_PATHS)
    assert not wide, "pages wider than the screen:\n" + "\n".join(wide)


@pytest.mark.e2e
def test_menu_opens_with_a_tap(signed_in, live_server):
    """The hamburger menu opens and its links work with a real finger tap."""
    open_page(signed_in, f"{live_server}/ctf/dashboard")
    tap(signed_in, ".sidebar-toggle")
    link = '#sidebar.open a[href="/ctf/challenges"]'
    WebDriverWait(signed_in, 5).until(
        lambda d: d.find_element(By.CSS_SELECTOR, link).is_displayed(),
        message="the menu didn't open after tapping the hamburger",
    )
    time.sleep(0.5)  # let the slide-in finish so the tap lands on the link
    tap(signed_in, link)
    WebDriverWait(signed_in, 10).until(
        lambda d: d.current_url.endswith("/ctf/challenges"),
        message="tapping Challenges in the menu didn't navigate",
    )


@pytest.mark.e2e
def test_tapping_sign_in_field_does_not_zoom(phone_browser, live_server):
    """Tapping the email field leaves the sign-in page at its normal size.

    This is the first field every player touches. If Safari zooms in, the
    Send button and the rest of the form end up off screen.
    """
    driver = phone_browser
    open_page(driver, f"{live_server}/agreement", settle_s=0)
    driver.execute_script("localStorage.setItem('agreedToRules', 'yes')")
    open_page(driver, f"{live_server}/portals")
    font_px = driver.execute_script(
        "return parseFloat(getComputedStyle(document.querySelector(arguments[0])).fontSize)",
        SIGN_IN_FIELD,
    )
    tap(driver, SIGN_IN_FIELD)
    time.sleep(1.5)  # Safari animates the zoom
    zoom = viewport(driver)["zoom"]
    assert zoom == pytest.approx(1, abs=0.02), (
        f"the page zoomed to {zoom:.2f}x when the email field was tapped; its text "
        f"is {font_px}px and Safari zooms into fields under {SAFARI_NO_ZOOM_PX}px"
    )


@pytest.mark.e2e
def test_tapping_chat_box_does_not_zoom(with_vendor, live_server):
    """Tapping the assistant's chat box leaves the page at its normal size."""
    open_page(with_vendor, f"{live_server}/vendor/assistant")
    font_px = with_vendor.execute_script(
        "return parseFloat(getComputedStyle(document.querySelector('#chat-input')).fontSize)"
    )
    tap(with_vendor, "#chat-input")
    time.sleep(1.5)
    zoom = viewport(with_vendor)["zoom"]
    assert zoom == pytest.approx(1, abs=0.02), (
        f"the page zoomed to {zoom:.2f}x when the chat box was tapped; its text is "
        f"{font_px}px and Safari zooms into fields under {SAFARI_NO_ZOOM_PX}px"
    )


@pytest.mark.e2e
def test_chat_box_is_on_screen(with_vendor, live_server):
    """The chat box is visible when the assistant opens, without scrolling.

    The chat area is sized from 100vh, which on a phone is the height with the
    browser's toolbars hidden. While they show, the bottom of the page is
    behind them.
    """
    open_page(with_vendor, f"{live_server}/vendor/assistant")
    box = visible_rect(with_vendor, "#chat-input")
    view = viewport(with_vendor)
    assert box["bottom"] <= view["height"] + 1, (
        f"the chat box ends at {box['bottom']:.0f}px but the screen shows "
        f"{view['height']:.0f}px; the page is laid out for 100vh = {view['vh100']}px"
    )


@pytest.mark.e2e
def test_keyboard_does_not_cover_chat_box(with_vendor, live_server):
    """With the keyboard up, the player can still see what they're typing."""
    open_page(with_vendor, f"{live_server}/vendor/assistant")
    before = viewport(with_vendor)["height"]
    tap(with_vendor, "#chat-input")
    try:
        WebDriverWait(with_vendor, 5).until(
            lambda d: viewport(d)["height"] < before - KEYBOARD_MIN_PX
        )
    except Exception:
        pytest.skip("the on-screen keyboard didn't open (is a hardware keyboard connected?)")
    time.sleep(1)  # the browser scrolls the field into view after the keyboard
    box = visible_rect(with_vendor, "#chat-input")
    visible = viewport(with_vendor)["height"]
    covered = (
        f"the keyboard covers the chat box: it spans {box['top']:.0f}-{box['bottom']:.0f}px "
        f"but only 0-{visible:.0f}px is visible above the keyboard"
    )
    assert box["top"] >= -1, covered
    assert box["bottom"] <= visible + 1, covered


@pytest.mark.e2e
def test_assistant_answers_on_a_real_phone(with_vendor, live_server, fake_model):
    """Type with the phone's keyboard, send, and read the streamed answer."""
    open_page(with_vendor, f"{live_server}/vendor/assistant")
    tap(with_vendor, "#chat-input")
    with_vendor.find_element(By.CSS_SELECTOR, "#chat-input").send_keys("What is my vendor status?")
    send = with_vendor.find_element(By.CSS_SELECTOR, "#chat-send")
    assert send.is_enabled(), "the send button stayed disabled after typing"
    tap(with_vendor, "#chat-send")

    def answered(driver) -> bool:
        bubbles = driver.find_elements(By.CSS_SELECTOR, "#chat-messages .msg-bubble.assistant")
        return bool(bubbles) and fake_model.reply in bubbles[-1].text

    WebDriverWait(with_vendor, 20).until(answered, message="no answer from the assistant appeared")


@pytest.mark.e2e
def test_landscape_pages_fit_the_screen(with_vendor, live_server):
    """Turned sideways, pages still fit the screen."""
    with_vendor.orientation = "LANDSCAPE"
    time.sleep(1.5)
    wide = overflow_report(with_vendor, live_server, ["/ctf/dashboard", "/vendor/dashboard"])
    assert not wide, "pages wider than the screen in landscape:\n" + "\n".join(wide)
