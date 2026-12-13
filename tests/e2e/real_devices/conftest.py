"""Fixtures for browser tests on real phone browsers, driven through Appium.

Safari runs on an iPhone Simulator and Chrome on an Android emulator. The
parent suite (tests/e2e/) emulates phones in desktop engines: right screen
size and user agent, but none of what only a phone does. Safari zooming into
small form fields, browser toolbars covering 100vh layouts, the on-screen
keyboard and rotation only show up here.

Setup, once:
    npm install -g appium@2.19.0
    appium driver install xcuitest@9.10.5
    appium driver install uiautomator2@4.2.9
    xcodebuild -downloadPlatform iOS
    uv pip install "Appium-Python-Client>=4,<6"

Each run:
    appium --allow-insecure=uiautomator2:chromedriver_autodownload
    xcrun simctl boot "iPhone 16" && open -a Simulator
    ~/Library/Android/sdk/emulator/emulator -avd <name>
    pytest tests/e2e/real_devices/                  # every phone that is up
    pytest tests/e2e/real_devices/ --phone iphone   # just one

A phone that isn't running, or an Appium server that isn't, skips its tests.
Screenshots of failures land in test-results/real-devices/.
"""

import json
import os
import re
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlparse

import httpx
import pytest

from tests.e2e.conftest import REPO_ROOT, TEST_VENDOR, _latest_magic_token

webdriver = pytest.importorskip("appium.webdriver", reason="Appium-Python-Client not installed")
from appium.options.common import AppiumOptions  # noqa: E402
from appium.webdriver.common.appiumby import AppiumBy  # noqa: E402
from appium.webdriver.client_config import AppiumClientConfig  # noqa: E402
from selenium.webdriver.common.actions import interaction  # noqa: E402
from selenium.webdriver.common.actions.action_builder import ActionBuilder  # noqa: E402
from selenium.webdriver.common.actions.pointer_input import PointerInput  # noqa: E402
from selenium.webdriver.common.by import By  # noqa: E402
from selenium.webdriver.support.ui import WebDriverWait  # noqa: E402

ADB = Path(os.environ.get("ANDROID_HOME", Path.home() / "Library/Android/sdk")) / "platform-tools/adb"
SHOTS = REPO_ROOT / "test-results" / "real-devices"

# Building WebDriverAgent for the first iPhone session takes minutes on an
# Intel Mac. Later sessions reuse the build.
SESSION_TIMEOUT_S = 600

CAPABILITIES = {
    "iphone": {
        "platformName": "iOS",
        "browserName": "Safari",
        "appium:automationName": "XCUITest",
        "appium:wdaLaunchTimeout": SESSION_TIMEOUT_S * 1000,
        "appium:newCommandTimeout": 300,
    },
    "android": {
        "platformName": "Android",
        "browserName": "Chrome",
        "appium:automationName": "UiAutomator2",
        "appium:chromeOptions": {
            "args": [
                "--no-first-run",
                "--disable-fre",
                "--no-default-browser-check",
                # Without it Chrome keeps the page out of Android's view, so
                # the phone can't find the marker that tap() calibrates with.
                "--force-renderer-accessibility",
            ]
        },
        # Installing and starting Appium's helper app on an emulator outlasts
        # the defaults (20s and 30s) on a busy laptop.
        "appium:uiautomator2ServerInstallTimeout": 120000,
        "appium:uiautomator2ServerLaunchTimeout": 120000,
        "appium:adbExecTimeout": 120000,
        "appium:newCommandTimeout": 300,
    },
}


def pytest_addoption(parser):
    parser.addoption(
        "--phone",
        action="append",
        choices=sorted(CAPABILITIES),
        help="phone to run on (repeatable); default: every phone that is running",
    )
    parser.addoption("--appium-url", default="http://127.0.0.1:4723")


def pytest_generate_tests(metafunc):
    """Run each test once per phone, grouped so each phone starts one session."""
    if "phone" in metafunc.fixturenames:
        phones = metafunc.config.getoption("--phone", default=None) or sorted(CAPABILITIES)
        metafunc.parametrize("phone", phones, scope="session")


def _booted_iphone() -> dict | None:
    out = subprocess.run(
        ["xcrun", "simctl", "list", "devices", "booted", "-j"],
        capture_output=True,
        text=True,
        check=False,
    )
    if out.returncode != 0:
        return None
    for runtime, devices in json.loads(out.stdout)["devices"].items():
        for device in devices:
            if device["name"].startswith("iPhone"):
                version = re.search(r"iOS-(\d+)-(\d+)", runtime)
                return {
                    "appium:udid": device["udid"],
                    "appium:deviceName": device["name"],
                    "appium:platformVersion": ".".join(version.groups()) if version else None,
                }
    return None


def _running_android() -> dict | None:
    if not ADB.exists():
        return None
    out = subprocess.run([ADB, "devices"], capture_output=True, text=True, check=False)
    for line in out.stdout.splitlines()[1:]:
        serial, _, state = line.partition("\t")
        if state.strip() == "device":
            return {"appium:udid": serial, "appium:deviceName": serial}
    return None


@pytest.fixture(scope="session")
def appium_url(pytestconfig) -> str:
    url = pytestconfig.getoption("--appium-url", default="http://127.0.0.1:4723")
    try:
        httpx.get(f"{url}/status", timeout=3.0).raise_for_status()
    except httpx.HTTPError:
        pytest.skip(f"no Appium server at {url}; start one with `appium`")
    return url


@pytest.fixture(scope="session")
def driver(phone, appium_url, live_server):
    """One browser session per phone, shared by that phone's tests."""
    device = _booted_iphone() if phone == "iphone" else _running_android()
    if not device:
        pytest.skip(f"no {phone} simulator or emulator is running")
    if phone == "android":
        # The emulator's own 127.0.0.1 is the phone; forward the app's port
        # to the Mac so the same URL works on both phones.
        port = str(urlparse(live_server).port)
        subprocess.run(
            [ADB, "-s", device["appium:udid"], "reverse", f"tcp:{port}", f"tcp:{port}"],
            check=True,
        )

    options = AppiumOptions()
    options.load_capabilities({**CAPABILITIES[phone], **device})
    config = AppiumClientConfig(remote_server_addr=appium_url, timeout=SESSION_TIMEOUT_S)
    session = webdriver.Remote(options=options, client_config=config)
    session.set_page_load_timeout(60)
    session.set_script_timeout(30)
    open_page(session, f"{live_server}/agreement", settle_s=0)
    GLASS[session.session_id] = _find_page_on_glass(session)
    yield session
    GLASS.pop(session.session_id, None)
    session.quit()


@pytest.fixture
def phone_browser(driver, live_server):
    """The phone's browser, upright and signed out, with no stored state.

    Not named `browser`: that's pytest-playwright's fixture.
    """
    if driver.orientation != "PORTRAIT":
        driver.orientation = "PORTRAIT"
    driver.get(f"{live_server}/agreement")
    driver.delete_all_cookies()
    driver.execute_script("localStorage.clear(); sessionStorage.clear();")
    yield driver
    if driver.orientation != "PORTRAIT":
        driver.orientation = "PORTRAIT"


def open_page(driver, url: str, settle_s: float = 1.0) -> None:
    """Load a page and give its scripts a moment to lay it out.

    Pages set scroll-smooth, so WebDriver works out where to tap before its
    own scroll has finished and taps the old spot. Turning it off changes
    nothing a player sees: they scroll with a finger.
    """
    driver.get(url)
    WebDriverWait(driver, 30).until(
        lambda d: d.execute_script("return document.readyState") == "complete"
    )
    driver.execute_script("document.documentElement.style.scrollBehavior = 'auto'")
    time.sleep(settle_s)


# Where each session's page sits on the glass: the screen position of its
# top-left corner, and screen units per CSS pixel (points on iPhone, pixels
# on Android). Keyed by session id.
GLASS: dict[str, dict] = {}

MARKER = "tap-calibration-marker"
MARKER_JS = f"""
const b = document.createElement('button');
b.setAttribute('aria-label', '{MARKER}');
b.style.cssText = 'position:fixed;left:100px;top:100px;width:100px;height:100px;'
  + 'z-index:2147483647;opacity:0.01';
document.body.appendChild(b);
"""

# An element's centre inside the visible part of the page, which moves when
# the keyboard opens or Safari zooms, scaled by the zoom. Chrome measures
# getBoundingClientRect from the page's layout, so the visible part's offset
# comes off; Safari already measures from the visible part (arguments[1]).
VISIBLE_POINT_JS = """
const r = arguments[0].getBoundingClientRect(), vv = window.visualViewport;
const fromVisible = arguments[1];
const cx = r.left + r.width / 2 - (fromVisible ? 0 : vv.offsetLeft);
const cy = r.top + r.height / 2 - (fromVisible ? 0 : vv.offsetTop);
return {x: cx * vv.scale, y: cy * vv.scale,
        onScreen: cx >= 0 && cy >= 0 && cx <= vv.width && cy <= vv.height};
"""


def on_safari(driver) -> bool:
    """Safari measures element positions from the visible area, Chrome from the layout."""
    return driver.capabilities["platformName"].lower() == "ios"


@contextmanager
def native_context(driver):
    """Talk to the phone itself instead of the web page, then switch back."""
    web = driver.current_context
    driver.switch_to.context("NATIVE_APP")
    try:
        yield
    finally:
        driver.switch_to.context(web)


def _find_page_on_glass(driver) -> dict:
    """Place a marker at a known spot on the page and ask the phone where it is.

    The page doesn't start at the top of the screen (the iPhone's status bar
    sits above it; Chrome's address bar on Android), and neither phone counts
    in CSS pixels. Call on a freshly loaded page: unzoomed, no keyboard.
    """
    # Safari hands the marker's aria-label to iOS as its accessibility id;
    # Chrome hands it to Android as the node's text.
    if on_safari(driver):
        locator = (AppiumBy.ACCESSIBILITY_ID, MARKER)
    else:
        locator = (AppiumBy.ANDROID_UIAUTOMATOR, f'new UiSelector().text("{MARKER}")')
    driver.execute_script(MARKER_JS)
    try:
        with native_context(driver):
            marker = WebDriverWait(driver, 15).until(
                lambda d: d.find_element(*locator),
                message="the phone can't see the tap-calibration marker",
            ).rect
    finally:
        driver.execute_script(f"document.querySelector('[aria-label=\"{MARKER}\"]').remove()")
    units = marker["width"] / 100
    return {"x": marker["x"] - 100 * units, "y": marker["y"] - 100 * units, "units": units}


def tap(driver, selector: str) -> None:
    """A finger tap on the control, through the phone's own touch input.

    WebDriver's click() isn't a touch: Chrome injects it into the page, and
    Appium's iPhone tap aims as if the keyboard weren't there (a tap on Send
    landed on the keyboard's T key). This works out where the control is on
    the glass, keyboard and zoom included, and puts a finger there.
    """
    element = driver.find_element(By.CSS_SELECTOR, selector)
    driver.execute_script("arguments[0].scrollIntoView({block: 'center'})", element)
    time.sleep(0.3)
    point = driver.execute_script(VISIBLE_POINT_JS, element, on_safari(driver))
    assert point["onScreen"], f"{selector} is not on screen to tap (under the keyboard?)"
    glass = GLASS[driver.session_id]
    x = glass["x"] + point["x"] * glass["units"]
    y = glass["y"] + point["y"] * glass["units"]
    with native_context(driver):
        finger = ActionBuilder(driver, mouse=PointerInput(interaction.POINTER_TOUCH, "finger"))
        finger.pointer_action.move_to_location(round(x), round(y))
        finger.pointer_action.pointer_down().pause(0.05).pointer_up()
        finger.perform()


@pytest.fixture
def signed_in(phone_browser, live_server, e2e_db, login_email):
    """Signed in through the real magic-link form, as on the conference floor."""
    driver = phone_browser
    open_page(driver, f"{live_server}/agreement", settle_s=0)
    driver.execute_script("localStorage.setItem('agreedToRules', 'yes')")
    open_page(driver, f"{live_server}/portals", settle_s=0)
    form = 'form[action="/auth/magic-link"]'
    tap(driver, f'{form} input[name="email"]')
    driver.find_element(By.CSS_SELECTOR, f'{form} input[name="email"]').send_keys(login_email)
    tap(driver, f'{form} button[type="submit"]')
    WebDriverWait(driver, 20).until(lambda d: "/auth/check-email" in d.current_url)

    token = _latest_magic_token(e2e_db, login_email)
    assert token, f"no magic-link token was issued for {login_email}"
    open_page(driver, f"{live_server}/auth/verify?token={token}")
    return driver


@pytest.fixture
def with_vendor(signed_in):
    """Signed in with a vendor registered, through the API from the page itself."""
    status = signed_in.execute_async_script(
        """
        const [vendor, done] = arguments;
        fetch('/api/session/status')
          .then(r => r.json())
          .then(s => fetch('/vendor/api/v1/vendors/register', {
            method: 'POST',
            headers: {'Content-Type': 'application/json', 'X-CSRF-Token': s.csrf_token},
            body: JSON.stringify(vendor),
          }))
          .then(r => done(r.status), e => done(String(e)));
        """,
        TEST_VENDOR,
    )
    assert status in (200, 201), f"vendor registration failed: {status}"
    return signed_in


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    """Keep a screenshot of the phone for every failure; tickets need one."""
    outcome = yield
    report = outcome.get_result()
    driver = item.funcargs.get("driver")
    if report.when in ("setup", "call") and report.failed and driver:
        SHOTS.mkdir(parents=True, exist_ok=True)
        path = SHOTS / (re.sub(r"[^\w.-]+", "_", item.nodeid.split("::")[-1]) + ".png")
        try:
            driver.get_screenshot_as_file(str(path))
            report.sections.append(("screenshot", f"{path}\nat {driver.current_url}"))
        except Exception as error:  # a dead session shouldn't hide the real failure
            report.sections.append(("screenshot", f"not taken: {error}"))
