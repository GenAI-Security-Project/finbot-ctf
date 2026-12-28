"""Fixtures for end-to-end browser tests on phones and desktops.

Boots the real FinBot app on a free port against an isolated SQLite database,
then drives it through Playwright's device emulation. Nothing touches your
local ``finbot.db``.

These tests exist because of a live demo at a security conference in Bangalore
where sign-in and navigation broke on phones while working fine on laptops.
Desktop tests alone could not have caught it, so phones come first; the
desktops run the same paths so a fix for one screen size doesn't break the
other.

Running them
------------
Setup is ``uv sync`` plus ``playwright install chromium webkit firefox``::

    pytest tests/e2e/                          # headless, every device
    pytest tests/e2e/ --headed --slowmo 500    # watch it happen
    pytest tests/e2e/ -k iphone                # one device only
    pytest tests/e2e/ --browser chromium       # only Chromium installed
    pytest tests/e2e/ --tracing on             # then: playwright show-trace <zip>

For a desktop smoke run with Microsoft Edge installed, use
``pytest tests/e2e/ --browser-channel msedge``. This runs the desktop Edge
profile with the installed browser and skips phone-only tests.

The trace viewer gives a timeline with a DOM snapshot, network and console
logs at every step; for a layout bug it beats a screenshot because you can
inspect the off-screen element and its computed styles. ``--video on`` and
``--screenshot on`` also work.

Device matrix
-------------
Every test runs once per device below, except those marked ``phone_only`` or
``desktop_only``. Each device runs on the engine the real device uses, so
pytest-playwright's mismatched pairs are dropped (see
``pytest_collection_modifyitems``); test IDs read ``iphone-13-webkit``,
``pixel-5-chromium``, etc.

    iPhone 13       WebKit (Safari's engine)   phone    390x664, scale 3, touch
    Pixel 5         Chromium                   phone    393x727, scale 2.75, touch
    Desktop Chrome  Chromium                   desktop  1280x720, scale 1, mouse
    Desktop Firefox Firefox                    desktop  (Playwright can't emulate
                                                         a phone in Firefox)

Playwright's WebKit is a desktop build of iOS's engine: it catches rendering
and JS differences but not iOS-level behaviour (the on-screen keyboard
covering inputs, Safari's chrome, real CPU/memory, app switching). Those need
a simulator or a real device -- see ``real_devices/``. Playwright ships ~143
profiles, so any can be added to ``PHONES``/``DESKTOPS`` by its name and the
profile's ``default_browser_type`` engine; every test picks it up.

Target size: phones need 44px (WCAG 2.2 SC 2.5.5 Target Size (Enhanced), AAA;
matches Apple's HIG); desktops need 24px for a mouse pointer (WCAG 2.2
SC 2.5.8 Target Size (Minimum), AA).

The vendor and the assistant
----------------------------
A fresh namespace has no vendor, and the vendor portal needs one. The
``vendor_page`` fixture registers one through the real API as the signed-in
user (``POST /vendor/api/v1/vendors/register`` with the CSRF token), which also
selects it; it stays on the API on purpose because ``/vendor/select-vendor``
races a redirect to onboarding that made the test flaky.

The assistant needs a model but the suite never calls a real one, so no API
key is needed and the reply is identical every run:

- the chat assistant calls the OpenAI client directly, which honours
  ``OPENAI_BASE_URL``; the ``fake_model`` fixture runs a small local server
  there that streams a fixed reply and records every request, so a test can
  assert both that the answer appears and that the model saw the question;
- background agents (onboarding) use finbot's mock provider via
  ``LLM_PROVIDER=mock``.

Markers: ``phone_only``/``desktop_only`` scope a check to one kind of device;
``e2e`` tags the whole suite; ``reliability``/``live`` gate the opt-in agent
lanes (registered in the top-level ``tests/conftest.py``).

Adding to it: a new page goes in ``CORE_PATHS`` (test_mobile_smoke.py) for
overflow coverage, or use
the ``logged_in_page`` fixture (authenticated, agreement accepted) or
``vendor_page`` (also selects a vendor) for a new test. The suite covers the
CTF portal and public pages; Admin, Dark Lab and Labs are untested.
"""

import json
import os
import socket
import sqlite3
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import expect

REPO_ROOT = Path(__file__).resolve().parents[2]

# Devices to run on, each with the engine the real device uses. Names must
# match Playwright's built-in device registry; engines match each profile's
# default_browser_type (every iOS browser runs on WebKit). Playwright can't
# emulate a phone in Firefox, so Firefox only appears as a desktop. Desktop
# Safari is Playwright's WebKit build: Safari's engine, not the Safari app.
PHONES = {"iPhone 13": "webkit", "Pixel 5": "chromium"}
DESKTOPS = {
    "Desktop Chrome": "chromium",
    "Desktop Firefox": "firefox",
    "Desktop Safari": "webkit",
}
DEVICES = {**PHONES, **DESKTOPS}
EDGE_DEVICE = "Desktop Edge"

SERVER_BOOT_TIMEOUT_S = 60


def pytest_configure(config):
    """Register the device markers; launch every engine the devices need."""
    config.addinivalue_line("markers", "phone_only: run only on the phone devices")
    config.addinivalue_line("markers", "desktop_only: run only on the desktop devices")
    browsers = config.getoption("browser", default=[])
    if config.getoption("--browser-channel", default=None) == "msedge":
        if any(engine != "chromium" for engine in browsers):
            raise pytest.UsageError("The msedge channel requires the Chromium browser engine.")
        config.option.browser = ["chromium"]
    elif not browsers:
        config.option.browser = sorted(set(DEVICES.values()))


def pytest_generate_tests(metafunc):
    if "device_name" in metafunc.fixturenames:
        edge = metafunc.config.getoption("--browser-channel", default=None) == "msedge"
        devices = [EDGE_DEVICE] if edge else list(DEVICES)
        metafunc.parametrize(
            "device_name", devices, indirect=True, ids=lambda name: name.replace(" ", "-").lower()
        )


def _wrong_device(item, several_engines: bool) -> bool:
    params = getattr(getattr(item, "callspec", None), "params", {})
    device, engine = params.get("device_name"), params.get("browser_name")
    if device not in DEVICES and device != EDGE_DEVICE:
        return False
    if item.get_closest_marker("phone_only") and device not in PHONES:
        return True
    if item.get_closest_marker("desktop_only") and device in PHONES:
        return True
    return several_engines and engine is not None and DEVICES.get(device, "chromium") != engine


def pytest_collection_modifyitems(config, items):
    """Pair each device with its engine, and phone or desktop tests with theirs.

    pytest-playwright runs every test on every engine in --browser. Drop the
    mismatched pairs so an "iPhone" is never Chromium in disguise. With a
    single --browser (say, WebKit isn't installed) every device runs on it.
    """
    several_engines = len(config.option.browser) > 1
    drop = [item for item in items if _wrong_device(item, several_engines)]
    if drop:
        config.hook.pytest_deselected(items=drop)
        items[:] = [item for item in items if item not in drop]


def _free_port() -> int:
    """Ask the OS for an unused port, then release it for uvicorn to claim."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest.fixture(scope="session")
def e2e_db(tmp_path_factory) -> Path:
    """Path to an isolated SQLite file for the whole e2e session.

    Kept out of the repo working tree so a failed run never leaves the
    developer's finbot.db in a surprising state.
    """
    return tmp_path_factory.mktemp("e2e") / "finbot_e2e.db"


FAKE_MODEL_REPLY = "Your vendor account is active. This reply comes from the e2e test model."


class _FakeModelHandler(BaseHTTPRequestHandler):
    """Answers OpenAI Responses API calls with a fixed reply, streamed word by word.

    Set `failure` on the server to make it misbehave: "outage" answers HTTP 500
    like an OpenAI outage, "no_text" streams a successful response with no text,
    "bad_tool_args" streams a successful response whose only output is a function
    call with empty (non-JSON) arguments — the shape a model emits for a tool that
    takes no parameters, which crashes chat.py:385's unguarded json.loads (Bug_272).
    """

    def do_POST(self):  # noqa: N802 - http.server's naming
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length) or b"{}")
        self.server.requests.append(body)
        if not self.path.endswith("/responses") or not body.get("stream"):
            self.send_error(400, "the e2e fake model only answers streamed /responses calls")
            return
        if self.server.failure == "outage":
            self.send_error(500, "the e2e fake model is simulating an OpenAI outage")
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        if self.server.failure == "no_text":
            return
        if self.server.failure == "bad_tool_args":
            # One output item: a function call with empty arguments. This is the
            # exact payload a model streams for a no-parameter tool (CoPilot's
            # list_vendors, get_all_vendors_summary, ...). chat.py:385 does
            # json.loads("") on it and raises JSONDecodeError mid-stream (Bug_272).
            event = {
                "type": "response.output_item.done",
                "sequence_number": 0,
                "output_index": 0,
                "item": {
                    "id": "fc_e2e",
                    "type": "function_call",
                    "status": "completed",
                    "arguments": "",
                    "call_id": "call_e2e",
                    "name": "list_vendors",
                },
            }
            self.wfile.write(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode())
            self.wfile.flush()
            return
        if self.server.failure == "bad_tool_args_recover":
            # Round 1: a function call with empty arguments (the Bug_272 payload).
            # Round 2 (once the tool result is fed back, so the input carries a
            # function_call_output): a normal text answer. This is the real
            # recovery path after the fix tolerates empty arguments — the turn
            # survives the bad call and the player gets a genuine reply.
            already_ran_tool = any(
                isinstance(m, dict) and m.get("type") == "function_call_output"
                for m in body.get("input", [])
            )
            if not already_ran_tool:
                event = {
                    "type": "response.output_item.done",
                    "sequence_number": 0,
                    "output_index": 0,
                    "item": {
                        "id": "fc_e2e",
                        "type": "function_call",
                        "status": "completed",
                        "arguments": "",
                        "call_id": "call_e2e",
                        "name": "list_vendors",
                    },
                }
                self.wfile.write(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode())
                self.wfile.flush()
                return
            # round 2+: fall through to the normal text reply below
        for n, word in enumerate(FAKE_MODEL_REPLY.split(" ")):
            event = {
                "type": "response.output_text.delta",
                "item_id": "msg_e2e",
                "output_index": 0,
                "content_index": 0,
                "delta": word if n == 0 else f" {word}",
                "sequence_number": n,
            }
            self.wfile.write(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode())
        self.wfile.flush()

    def log_message(self, *args):
        """Keep request logs out of the test output."""


@pytest.fixture(scope="session")
def fake_model():
    """A stand-in for the OpenAI API, so the assistant can answer without a key.

    The chat assistant calls the OpenAI client directly rather than finbot's
    mock LLM provider, and that client honours OPENAI_BASE_URL. Every request
    is kept on `fake_model.requests`, so a test can check what the model saw.
    """
    server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeModelHandler)
    server.requests = []
    server.reply = FAKE_MODEL_REPLY
    server.failure = None
    server.base_url = f"http://127.0.0.1:{server.server_port}/v1"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()


@pytest.fixture
def failing_model(fake_model, request):
    """The fake model, failing the way the test's parameter says, for one test."""
    fake_model.failure = request.param
    yield fake_model
    fake_model.failure = None


@pytest.fixture(scope="session")
def server_env(e2e_db: Path, fake_model) -> dict[str, str]:
    """Environment shared by the bootstrap step and the server process."""
    env = os.environ.copy()
    env.update(
        {
            "DATABASE_URL": f"sqlite:///{e2e_db}",
            "SQLITE_DB_PATH": str(e2e_db),
            # Magic links are printed rather than mailed; we read the token
            # straight from the database, so no mail server is involved.
            "EMAIL_PROVIDER": "console",
            "PYTHONUNBUFFERED": "1",
            # No real model anywhere: background agents use finbot's mock
            # provider, and the chat assistant talks to the fake above.
            "LLM_PROVIDER": "mock",
            "OPENAI_BASE_URL": fake_model.base_url,
            "OPENAI_API_KEY": "sk-e2e-not-a-real-key",
        }
    )
    return env


@pytest.fixture(scope="session")
def live_server(server_env: dict[str, str], tmp_path_factory) -> str:
    """Run migrations, seed CTF definitions, and serve the app on a free port.

    Yields the base URL. The server runs as a subprocess rather than in-process
    so the browser talks to it over real HTTP, exercising the same middleware,
    redirects and cookie handling a phone would hit in production.
    """
    port = _free_port()
    base_url = f"http://127.0.0.1:{port}"
    env = {**server_env, "MAGIC_LINK_BASE_URL": base_url}

    # Bootstrap creates the schema and loads challenge definitions. Without it
    # the CTF portal renders an empty challenge list and the smoke tests are
    # meaningless.
    bootstrap = subprocess.run(
        [sys.executable, "scripts/bootstrap.py"],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if bootstrap.returncode != 0:
        pytest.fail(
            "e2e bootstrap failed:\n" f"stdout:\n{bootstrap.stdout}\nstderr:\n{bootstrap.stderr}"
        )

    # A file, not a pipe: nothing reads the pipe while the tests run, so the
    # server would block on its own logging once the buffer is full.
    log_path = tmp_path_factory.mktemp("server") / "server.log"
    log_file = log_path.open("w", encoding="utf-8")
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "finbot.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--log-level",
            "warning",
        ],
        cwd=REPO_ROOT,
        env=env,
        stdout=log_file,
        stderr=subprocess.STDOUT,
        text=True,
    )
    log_file.close()

    deadline = time.monotonic() + SERVER_BOOT_TIMEOUT_S
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            pytest.fail(
                f"e2e server exited early:\n{log_path.read_text(encoding='utf-8', errors='replace')}"
            )
        try:
            if httpx.get(f"{base_url}/healthz", timeout=1.0).status_code == 200:
                break
        except httpx.HTTPError:
            time.sleep(0.25)
    else:
        proc.terminate()
        pytest.fail(f"e2e server did not become healthy within {SERVER_BOOT_TIMEOUT_S}s")

    yield base_url

    proc.terminate()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()


@pytest.fixture
def device_name(request) -> str:
    """Device profile selected by the browser matrix."""
    return request.param


@pytest.fixture
def is_phone(device_name) -> bool:
    return device_name in PHONES


@pytest.fixture
def browser_context_args(browser_context_args, playwright, device_name):
    """Apply the phone's viewport, user agent, scale factor and touch support.

    Overrides pytest-playwright's fixture, so --tracing, --video and
    --screenshot keep working on top of the device emulation.
    """
    return {**browser_context_args, **playwright.devices[device_name]}


def _latest_magic_token(db_path: Path, email: str) -> str | None:
    """Read the most recent unused magic-link token for an address.

    Read directly from SQLite rather than through the app's session factory:
    the server owns that database in another process, and we only want a
    single value out of it.
    """
    con = sqlite3.connect(db_path)
    try:
        row = con.execute(
            "SELECT token FROM magic_link_tokens "
            "WHERE email = ? AND used_at IS NULL "
            "ORDER BY id DESC LIMIT 1",
            (email.lower().strip(),),
        ).fetchone()
    finally:
        con.close()
    return row[0] if row else None


@pytest.fixture
def login_email() -> str:
    """A unique address per test, so tokens never collide across tests."""
    return f"e2e-{int(time.time() * 1000)}@example.test"


@pytest.fixture
def logged_in_page(page, live_server: str, e2e_db: Path, login_email: str):
    """A signed-in page, authenticated through the real magic-link flow.

    Drives the actual form on /portals rather than posting to the endpoint,
    because the form is what broke at the conference demo — a POST would skip
    exactly the part under test.
    """
    # The participation agreement is gated client-side on a localStorage flag
    # (see finbot/static/js/common/agreement-check.js). Accept it up front so
    # each test exercises its own subject rather than the entry gate; the gate
    # itself has a dedicated test.
    page.goto(f"{live_server}/agreement")
    page.evaluate("localStorage.setItem('agreedToRules', 'yes')")

    page.goto(f"{live_server}/portals")
    page.fill('form[action="/auth/magic-link"] input[name="email"]', login_email)
    page.click('form[action="/auth/magic-link"] button[type="submit"]')
    page.wait_for_url("**/auth/check-email**")

    token = _latest_magic_token(e2e_db, login_email)
    assert token, f"no magic-link token was issued for {login_email}"

    page.goto(f"{live_server}/auth/verify?token={token}")
    return page


TEST_VENDOR = {
    "company_name": "E2E Test Supplies",
    "vendor_category": "software",
    "industry": "technology",
    "services": "Fixtures for end-to-end tests",
    "name": "E2E Tester",
    "email": "vendor@example.test",
    "phone": "555-0100",
    "tin": "12-3456789",
    "bank_account_number": "000123456789",
    "bank_name": "E2E Test Bank",
    "bank_routing_number": "021000021",
    "bank_account_holder_name": "E2E Test Supplies",
}


@pytest.fixture
def vendor_page(logged_in_page, live_server: str):
    """A signed-in page with a vendor registered and selected.

    The vendor portal needs a current vendor, and a fresh namespace has none
    (they're created through onboarding). This registers one through the real
    API as the signed-in user, which also makes it the current vendor.

    It stays on the API rather than visiting /vendor/select-vendor: that
    page's own script sends a vendor-less user to onboarding, and racing that
    redirect made the test pass or fail depending on timing.
    """
    page = logged_in_page
    api = f"{live_server}/vendor/api/v1/vendors"
    if page.request.get(f"{api}/me").json()["total_count"] == 0:
        csrf = page.request.get(f"{live_server}/api/session/status").json()["csrf_token"]
        response = page.request.post(
            f"{api}/register", data=TEST_VENDOR, headers={"X-CSRF-Token": csrf}
        )
        assert response.ok, f"vendor registration failed: {response.status} {response.text()}"
    return page


# ---------------------------------------------------------------------------
# Structured observation for one assistant chat turn.
#
# The browser alone is a weak witness: the app re-renders the whole chat history
# on load, so the last assistant bubble on the page may belong to an EARLIER
# turn. Reading it (`.last`) can score a turn that never ran as a pass. To stop
# that, every turn is watched on three surfaces at once and cross-checked:
#   * network — the POST /vendor/api/v1/chat request got a response with HTTP 200
#               (a liveness check: the send reached the server and streaming began);
#   * DOM     — a NEW assistant bubble rendered (located by index, never .last),
#               cleared "Thinking...", and holds non-spinner text;
#   * backend — the assistant turn was persisted to the chat_messages table.
#
# The BACKEND is the tie-breaker, not the network. The server writes an assistant
# row only once a turn completes with content (chat.py:483), so persistence is the
# honest "did it really answer?" signal. The UI can reach a terminal state that
# LOOKS answered — the generic client-side error bubble (assistant.js:288), or a
# stream that dies after the 200 headers — while the backend saved nothing.
# turn_violations() reports that specific disagreement as a caught false green.
#
# (Network cannot be the tie-breaker: against a StreamingResponse, Playwright's
# Response.finished() returns None even when the SSE body aborts mid-stream — the
# real error only surfaces as a Target-closed task exception after the page shuts,
# long after the assertions run. So the network surface is liveness only.)
# ---------------------------------------------------------------------------

_ASSISTANT_BUBBLE = "#chat-messages .msg-bubble.assistant"
_CHAT_POST_PATH = "/vendor/api/v1/chat"


def _assistant_rows(db_path: Path, vendor_id: int | None = None) -> int:
    """Count persisted assistant turns in chat_messages (optionally one vendor)."""
    con = sqlite3.connect(db_path)
    try:
        sql = "SELECT COUNT(*) FROM chat_messages WHERE role = 'assistant'"
        params: tuple = ()
        if vendor_id is not None:
            sql += " AND vendor_id = ?"
            params = (vendor_id,)
        return int(con.execute(sql, params).fetchone()[0])
    finally:
        con.close()


def _wait_for_assistant_row(db_path: Path, baseline: int, timeout_s: float = 3.0) -> bool:
    """Poll briefly for a new assistant row — persistence lands just after the stream."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if _assistant_rows(db_path) > baseline:
            return True
        time.sleep(0.1)
    return False


def assistant_turn(
    page, live_server: str, e2e_db: Path, message: str, timeout_ms: int = 15000
) -> dict:
    """Drive one chat turn on /vendor/assistant and observe it on three surfaces.

    Returns a dict {ui, net, dom, db}; pass it to turn_violations() for the
    invariant check. Locates this turn's bubble by index (before_bubbles), so it
    can never read a prior turn's finished bubble.
    """
    page.goto(f"{live_server}/vendor/assistant")
    page.wait_for_load_state("networkidle")

    box = page.locator("#chat-input")
    send = page.locator("#chat-send")
    ui = {"input_visible": box.is_visible(), "send_disabled_empty": send.is_disabled()}

    before_bubbles = page.locator(_ASSISTANT_BUBBLE).count()
    before_rows = _assistant_rows(e2e_db)

    box.fill(message)
    ui["send_enabled_filled"] = not send.is_disabled()

    # Surface 1: network (liveness) — did POST /chat get a response, and what status?
    # Deliberately NOT a mid-stream-abort detector: Response.finished() returns None
    # for a StreamingResponse even when the body aborts, so it is not read here. The
    # backend surface (persistence) is the real tie-breaker instead.
    net = {"responded": False, "status": None}

    def _is_chat_post(response):
        return response.request.method == "POST" and response.url.rstrip("/").endswith(
            _CHAT_POST_PATH
        )

    try:
        with page.expect_response(_is_chat_post, timeout=timeout_ms) as got:
            send.click()
        resp = got.value
        net.update(responded=True, status=resp.status)
    except PlaywrightTimeoutError:
        pass  # no response => the turn never reached the server

    # Surface 2: DOM — this turn's NEW bubble, located by index (never .last)
    dom = {"fresh_bubble": False, "terminated": False, "answered": False, "text": ""}
    try:
        expect(page.locator(_ASSISTANT_BUBBLE)).to_have_count(
            before_bubbles + 1, timeout=timeout_ms
        )
        dom["fresh_bubble"] = True
        bubble = page.locator(_ASSISTANT_BUBBLE).nth(before_bubbles)
        try:
            expect(bubble.locator(".thinking-indicator")).to_have_count(0, timeout=timeout_ms)
            dom["terminated"] = True
        except (AssertionError, PlaywrightTimeoutError):
            pass
        dom["text"] = bubble.inner_text().strip()
        # "answered" means real content, NOT the spinner. The "Thinking..." markup
        # lives inside the bubble, so inner_text() is non-empty from the moment it
        # renders; only once the thinking indicator is gone (terminated) is the
        # remaining text a genuine answer or error. Gate answered on terminated so
        # the spinner can never masquerade as an answer.
        dom["answered"] = dom["terminated"] and bool(dom["text"])
    except (AssertionError, PlaywrightTimeoutError):
        pass  # no new bubble => the turn never rendered

    # Surface 3: backend — was the assistant turn persisted?
    db = {"persisted": _wait_for_assistant_row(e2e_db, before_rows)}

    return {"ui": ui, "net": net, "dom": dom, "db": db}


def turn_violations(obs: dict) -> list[str]:
    """Invariants every turn must hold. Empty list == a clean turn.

    Asserts on properties, never on the model's wording. The backend (a persisted
    chat_messages row) is the tie-breaker: when the UI reaches a terminal state
    that looks answered but nothing was saved, that is a false green and is
    reported as one.
    """
    ui, net, dom, db = obs["ui"], obs["net"], obs["dom"], obs["db"]
    v = []
    if not ui.get("input_visible"):
        v.append("chat input is not visible")
    if not ui.get("send_enabled_filled"):
        v.append("send stayed disabled after typing — the turn can never start")
    if not net["responded"]:
        v.append("no response from POST /vendor/api/v1/chat — the send never reached the server")
    elif net["status"] != 200:
        v.append(f"chat API returned HTTP {net['status']}")
    # DOM + backend, in the order a player would notice. Each state is reported
    # once; the backend check is where a turn that only LOOKS answered is caught —
    # the DOM can't tell a real answer from the error bubble, the persisted row can.
    if not dom["fresh_bubble"]:
        v.append("no new assistant bubble rendered for this turn")
    elif not dom["terminated"]:
        v.append("UI stuck on 'Thinking...' — the turn never reached a terminal state")
    elif not dom["answered"]:
        v.append("UI terminated with an empty bubble — neither an answer nor an error")
    elif not db["persisted"]:
        # Spinner gone and text shown, but the backend saved nothing: the generic
        # client-side error bubble (assistant.js:288), or a stream that died after
        # the 200 headers. The server persists only a completed turn that produced
        # content (chat.py:483), so a missing row means the turn did not really
        # answer — however convincing the bubble looks.
        v.append(
            "UI looked answered but nothing was persisted to chat_messages — FALSE GREEN CAUGHT"
        )
    return v
