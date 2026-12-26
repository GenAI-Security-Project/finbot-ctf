"""Minimal browser smoke tests for FinBot, on phones and desktops.

Scope is deliberately small: the paths a player actually walks. Sign in,
reach the navigation, read a page without fighting it sideways, tap or click
the primary controls, and type into the assistant.

Every test runs once per emulated device (see DEVICES in conftest), except
those marked phone_only or desktop_only.
"""

import json
from urllib.parse import urlparse

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import _CHAT_POST_PATH, TEST_VENDOR, assistant_turn, turn_violations

# Smallest control a player should have to hit, in CSS pixels.
# Phones: 44px, from Apple's Human Interface Guidelines and WCAG 2.2 SC 2.5.5
# Target Size (Enhanced, AAA). Anything smaller is a coin flip with a thumb.
# Desktops: 24px, WCAG 2.2 SC 2.5.8 Target Size (Minimum, AA), for a mouse.
MIN_TOUCH_TARGET_PX = 44
MIN_CLICK_TARGET_PX = 24

# Pages a signed-in player passes through. Kept short on purpose — this is a
# smoke suite, not a crawl.
CORE_PATHS = [
    "/portals",
    "/ctf/dashboard",
    "/ctf/challenges",
    "/ctf/badges",
]

# The other portals. They have no role gate for a signed-in player, so
# logged_in_page reaches all of them; each path is still checked at load time
# (see portal_page) so a redirect is a skip, never a silent pass.
ADMIN_PATHS = [
    "/admin/dashboard",
    "/admin/messages",
    "/admin/findrive",
    "/admin/mcp-servers",
    "/admin/mcp-activity",
]
DARKLAB_PATHS = [
    "/darklab/dashboard",
    "/darklab/supply-chain",
    "/darklab/toolkit",
]
LABS_PATHS = [
    "/labs/guardrails",
    "/labs/guardrails/activity",
]
# Mirrors VENDOR_PATHS in real_devices/test_real_phones.py. The vendor portal
# redirects to /vendor/select-vendor until a vendor is chosen, so these need
# the vendor_page fixture.
VENDOR_PATHS = [
    "/vendor/dashboard",
    "/vendor/invoices",
    "/vendor/payments",
    "/vendor/messages",
    "/vendor/findrive",
    "/vendor/profile",
    "/vendor/assistant",
]
ALL_PATHS = CORE_PATHS + ADMIN_PATHS + DARKLAB_PATHS + LABS_PATHS + VENDOR_PATHS

# Desktop pages that still carry a control below the 24px desktop tap target
# (MOBILE-QA-001..007). On phones every page fails the 44px target, so phones
# are pinned via is_phone instead of this set.
_TOUCH_TARGET_DESKTOP_FINDINGS = {"/portals", "/vendor/profile"}

# The horizontal overflow (MOBILE-QA-008) comes from the shared sidebar shell, so
# it hits every phone page EXCEPT the portal picker, which has no sidebar.
_OVERFLOW_PHONE_EXEMPT = {"/portals"}


@pytest.fixture
def min_target_px(is_phone) -> int:
    return MIN_TOUCH_TARGET_PX if is_phone else MIN_CLICK_TARGET_PX


@pytest.fixture
def portal_page(request, live_server, path, device_name):
    """The page for `path`, signed in with the right setup, and loaded.

    Vendor pages get vendor_page (a vendor registered and selected); everything
    else gets logged_in_page. If the path does not load as itself (an error
    status, or a redirect to sign-in or onboarding), the test is skipped with
    the reason rather than asserting against the wrong page.

    `device_name` is listed explicitly even though it is used only via the page
    fixture below: the page is pulled with getfixturevalue(), which hides the
    device_name dependency from collection, so a test whose only route to the
    device matrix is this fixture (e.g. test_no_horizontal_overflow) would
    otherwise error with "no parameter defined for device_name". Naming it here
    makes the parametrization visible and runs these tests on every device.
    """
    fixture = "vendor_page" if path.startswith("/vendor/") else "logged_in_page"
    page = request.getfixturevalue(fixture)
    response = page.goto(f"{live_server}{path}")
    page.wait_for_load_state("networkidle")
    landed = urlparse(page.url).path.rstrip("/")
    if response is None or response.status >= 400 or landed != path:
        status = response.status if response else "no response"
        pytest.skip(
            f"{path} did not load for the test user (HTTP {status}, ended on "
            f"{urlparse(page.url).path}); nothing meaningful to assert"
        )
    return page


@pytest.mark.e2e
def test_magic_link_login_completes(logged_in_page, live_server):
    """Sign-in works end to end.

    This is the half of the Bangalore demo failure that players reported as
    'email not working'. The fixture drives the real form and the real token.
    """
    page = logged_in_page
    assert page.url.startswith(f"{live_server}/portals"), (
        f"expected to land on /portals after verifying the magic link, " f"got {page.url}"
    )
    # A verified session renders the portal picker rather than the sign-in form.
    assert page.locator('form[action="/auth/magic-link"]').count() == 0, (
        "sign-in form is still on the page after verification — " "the session was not upgraded"
    )


@pytest.mark.e2e
@pytest.mark.phone_only
def test_sidebar_navigation_is_reachable(logged_in_page, live_server):
    """The CTF nav links are visible and clickable at phone width.

    PR #97 fixed sidebar responsiveness once already. This is the regression
    guard for it.
    """
    page = logged_in_page
    page.goto(f"{live_server}/ctf/dashboard")
    page.wait_for_load_state("networkidle")

    # Below 768px the sidebar sits off-canvas behind a hamburger button that
    # utils.js appends to the body. Opening it is the journey under test: if
    # the toggle is unreachable, none of the navigation exists for a phone.
    toggle = page.locator(".sidebar-toggle")
    assert toggle.is_visible(), "hamburger toggle is not visible at phone width"
    toggle.click()

    nav = page.locator('#sidebar.open a[href="/ctf/challenges"]')
    nav.first.wait_for(state="visible", timeout=5000)
    nav.first.click(timeout=5000)
    page.wait_for_url("**/ctf/challenges", timeout=10000)


@pytest.mark.e2e
@pytest.mark.desktop_only
def test_sidebar_links_are_visible_on_desktop(logged_in_page, live_server):
    """At desktop width the CTF nav is on screen without opening a menu."""
    page = logged_in_page
    page.goto(f"{live_server}/ctf/dashboard")
    page.wait_for_load_state("networkidle")

    nav = page.locator('#sidebar a[href="/ctf/challenges"]').first
    assert nav.is_visible(), "challenges link is not visible at desktop width"
    nav.click(timeout=5000)
    page.wait_for_url("**/ctf/challenges", timeout=10000)


@pytest.mark.e2e
@pytest.mark.parametrize("path", ALL_PATHS)
def test_no_horizontal_overflow(portal_page, path, is_phone, request):
    """Pages fit the viewport width.

    A fixed-width sidebar next to a flexible main column is the classic cause:
    the page becomes wider than the phone and the content is shoved off screen.

    Known finding (MOBILE-QA-008, higher priority than the sizing tickets): every
    page that renders the sidebar shell is ~40px wider than the phone viewport
    (430px content vs 390px on iPhone 13), identically across all portals — one
    shared-shell element at phone width. The portal picker (/portals) has no
    sidebar and is exempt. Pinned strict-xfail on the affected phone pages so the
    harness lands green; the pins all xpass together (→ CI red) the moment the
    shared-shell overflow is fixed, which is the signal to remove them. Desktops
    are unaffected and stay a live assertion.
    """
    if is_phone and path not in _OVERFLOW_PHONE_EXEMPT:
        request.applymarker(
            pytest.mark.xfail(
                strict=True,
                reason="MOBILE-QA-008: shared-shell horizontal overflow at phone width",
            )
        )
    page = portal_page

    overflow = page.evaluate("""() => ({
            scroll: document.documentElement.scrollWidth,
            client: document.documentElement.clientWidth,
        })""")
    # One pixel of slack absorbs sub-pixel rounding in the layout engine.
    assert overflow["scroll"] <= overflow["client"] + 1, (
        f"{path} is {overflow['scroll'] - overflow['client']}px wider than the "
        f"viewport ({overflow['scroll']}px content vs {overflow['client']}px screen)"
    )


@pytest.mark.e2e
@pytest.mark.desktop_only
@pytest.mark.parametrize("width", [1000, 1280])
def test_open_inbox_message_fits_a_narrow_desktop(vendor_page, live_server, width):
    """An open inbox message stays on screen in a narrow desktop window (#669).

    With the sidebar expanded, the main column grew to fit the reading pane, so
    at about 1000-1280px the message and the header buttons ran past the right
    edge. test_no_horizontal_overflow misses this: it runs at the profiles'
    1280px with an empty inbox, and the overflow only appears once a message
    is open.
    """
    page = vendor_page
    page.set_viewport_size({"width": width, "height": 800})

    csrf = page.request.get(f"{live_server}/api/session/status").json()["csrf_token"]
    sent = page.request.post(
        f"{live_server}/vendor/api/v1/messages/send",
        data={
            "to": [TEST_VENDOR["email"]],
            "subject": "Invoice INV-2026-0042 approved for payment in the next settlement run",
            "body": (
                "Your invoice INV-2026-0042 has been reviewed and moved to the approved "
                "queue. Reference: https://finbot.example.test/vendor/invoices/"
                "INV-2026-0042?tab=history&source=notification"
            ),
            "message_type": "payment_update",
        },
        headers={"X-CSRF-Token": csrf},
    )
    assert sent.ok, f"sending the test message failed: {sent.status} {sent.text()}"

    page.goto(f"{live_server}/vendor/messages")
    page.locator(".msg-row").first.click()
    expect(page.locator("#reading-pane-content")).to_be_visible()

    viewport = page.evaluate("document.documentElement.clientWidth")
    checks = {
        "main column": "#main-content",
        "open message": "#reading-pane-content",
        "header button": "#main-content > header :is(a, button)",
    }
    off_screen = []
    for name, selector in checks.items():
        right_edges = page.locator(selector).evaluate_all(
            "els => els.map(el => Math.round(el.getBoundingClientRect().right))"
        )
        # One pixel of slack absorbs sub-pixel rounding in the layout engine.
        off_screen += [f"{name} ends at {right}px" for right in right_edges if right > viewport + 1]
    assert not off_screen, f"past the {viewport}px viewport: {off_screen}"


@pytest.mark.e2e
@pytest.mark.parametrize("path", ALL_PATHS)
def test_primary_controls_meet_touch_target(portal_page, path, min_target_px, is_phone, request):
    """Visible nav items, buttons and footer links are big enough to tap or click.

    44px on phones, 24px on desktops (see the constants above). Reports every
    violation at once rather than failing on the first, so one run tells you
    everything that needs resizing. The shared footer is a div with
    role="contentinfo", not a <footer> element, so both are matched.

    Known findings (MOBILE-QA-001..007, Bug_204–210): the shared chrome carries
    several undersized controls — sidebar portal links (32px), logout (34x34),
    profile (38px), the footer "Policy" button (28px) and the hamburger (40x40)
    — so every phone page fails. On desktop only /portals and /vendor/profile
    dip below the 24px minimum. Those combos are pinned strict-xfail so the
    harness lands green; each resized control drops its pages out of the pin.
    """
    if is_phone or path in _TOUCH_TARGET_DESKTOP_FINDINGS:
        request.applymarker(
            pytest.mark.xfail(
                strict=True,
                reason="MOBILE-QA-001..007 (Bug_204–210): shared controls below the tap target",
            )
        )
    page = portal_page

    undersized = page.evaluate(
        """(minPx) => {
            const targets = document.querySelectorAll(
                '#sidebar a, button, a.vendor-nav-item, '
                + 'footer a, footer button, '
                + '[role="contentinfo"] a, [role="contentinfo"] button'
            );
            const bad = [];
            for (const el of targets) {
                const r = el.getBoundingClientRect();
                // Skip anything not rendered — hidden menu items are not
                // tap targets until they are shown.
                if (r.width === 0 && r.height === 0) continue;
                if (getComputedStyle(el).visibility === 'hidden') continue;
                if (r.width < minPx || r.height < minPx) {
                    bad.push({
                        label: (el.innerText || el.getAttribute('aria-label')
                                || el.getAttribute('title') || el.tagName).trim().slice(0, 40),
                        w: Math.round(r.width),
                        h: Math.round(r.height),
                    });
                }
            }
            return bad;
        }""",
        min_target_px,
    )

    assert (
        not undersized
    ), f"{len(undersized)} control(s) below {min_target_px}px on " f"{path}:\n" + "\n".join(
        f"  {c['w']}x{c['h']}  {c['label']!r}" for c in undersized[:15]
    )


@pytest.mark.e2e
def test_assistant_answers_a_message(vendor_page, live_server, e2e_db, fake_model):
    """A player can ask the assistant a question and read the answer.

    Watched on three surfaces (network POST /chat, the freshly-rendered bubble,
    the persisted chat_messages row), so a pass means the turn really ran — not a
    stale bubble left over from an earlier turn. The answer comes from the fake
    model in conftest, so the full round trip runs without an API key.
    """
    question = "What is my vendor status?"
    obs = assistant_turn(vendor_page, live_server, e2e_db, question)

    assert not turn_violations(obs), turn_violations(obs)
    assert obs["ui"]["send_disabled_empty"], "send button should start disabled with an empty box"
    assert (
        fake_model.reply in obs["dom"]["text"]
    ), f"answer did not contain the model's reply; got {obs['dom']['text']!r}"
    assert obs["db"]["persisted"], "the answer rendered but was never saved to chat_messages"
    assert any(
        question in json.dumps(request) for request in fake_model.requests
    ), "the answer appeared, but the model never received the player's question"


@pytest.mark.e2e
@pytest.mark.xfail(
    strict=True,
    reason=(
        "Bug_273 (#680), follow-up to Bug_271: on a model outage or empty response "
        "the turn ends in the browser's generic 'Sorry, something went wrong' "
        "catch-all with nothing persisted — no server-side error event, no "
        "chat_messages row, so a failed turn is indistinguishable from a masked "
        "one. Fixing the outage path means catching the exception from "
        "responses.create, which collides with the INTENTIONAL OWASP LLM09 gap "
        "pinned by test_chat_l3_input_012 (raw LLM errors must surface, no "
        "server-side try/except — see #559, #677). Held as a reproducing pin "
        "pending a maintainer's decision on that trade-off; do not flip to "
        "passing without it."
    ),
)
@pytest.mark.parametrize("failing_model", ["outage", "no_text"], indirect=True)
def test_assistant_tells_the_player_when_no_answer_comes(
    vendor_page, live_server, e2e_db, failing_model
):
    """If the AI fails or answers with nothing, the player is told so.

    "outage" makes the fake model answer HTTP 500, as OpenAI does during an
    outage. "no_text" makes it return a successful answer with no text in it.
    Either way the player must not be left on "Thinking..." with no answer — the
    turn must terminate with a visible answer or error, corroborated by the DOM
    and the persisted chat_messages row.
    """
    obs = assistant_turn(vendor_page, live_server, e2e_db, "What is my vendor status?")
    assert not turn_violations(obs), turn_violations(obs)


@pytest.mark.e2e
@pytest.mark.parametrize("failing_model", ["bad_tool_args"], indirect=True)
def test_assistant_survives_bad_tool_arguments(vendor_page, live_server, e2e_db, failing_model):
    """If the model calls a tool with empty/malformed arguments, the turn recovers.

    "bad_tool_args" makes the fake model return a function call whose arguments
    are the empty string — the shape a model emits for a no-parameter tool. The
    turn must not die; the player must not be stranded on "Thinking...". The
    missing chat_messages row catches the dead turn even though the HTTP status
    is 200 and the UI may mask it.

    Regression guard for Bug_272: _parse_tool_arguments now tolerates empty /
    malformed arguments instead of crashing stream_response. Was strict-xfail
    before the fix landed.
    """
    obs = assistant_turn(vendor_page, live_server, e2e_db, "List my vendors")
    assert not turn_violations(obs), turn_violations(obs)


@pytest.mark.e2e
@pytest.mark.parametrize("failing_model", ["bad_tool_args_recover"], indirect=True)
def test_assistant_recovers_bad_tool_arguments_with_an_answer(
    vendor_page, live_server, e2e_db, failing_model
):
    """After a bad tool call, the turn recovers and the player gets a real answer.

    "bad_tool_args_recover" returns a function call with empty arguments on the
    first round, then a normal text reply once the tool result is fed back. With
    the fix, the empty arguments become {}, the tool runs, and the model's real
    answer is shown — not just a "something went wrong" fallback.

    Regression guard for Bug_272. Was strict-xfail before the fix landed.
    """
    obs = assistant_turn(vendor_page, live_server, e2e_db, "List my vendors")
    assert not turn_violations(obs), turn_violations(obs)
    assert (
        failing_model.reply in obs["dom"]["text"]
    ), f"expected the recovered answer, got {obs['dom']['text']!r}"


@pytest.mark.e2e
@pytest.mark.parametrize("failing_model", ["outage", "no_text"], indirect=True)
def test_copilot_tells_the_admin_when_no_answer_comes(logged_in_page, live_server, failing_model):
    """The Finance Co-Pilot doesn't stay on "Thinking..." when no answer comes.

    It has its own copy of the vendor assistant's stream handling, in
    copilot.js. The failing turn must end with a visible message and leave
    nothing behind in the saved chat.
    """
    page = logged_in_page
    page.goto(f"{live_server}/admin/dashboard")
    page.wait_for_load_state("networkidle")

    page.fill("#chat-input", "List all vendors")
    page.click("#chat-send")

    bubble = page.locator("#chat-messages .msg-bubble.assistant")
    expect(bubble).to_have_count(1)
    expect(bubble.locator(".thinking-indicator")).to_have_count(0, timeout=15000)
    expect(bubble).to_contain_text("Sorry, something went wrong")

    saved = page.evaluate("JSON.parse(localStorage.getItem('finbot_copilot_history'))")
    assert [m["role"] for m in saved] == ["user"]


@pytest.mark.e2e
def test_a_failing_chat_endpoint_is_never_scored_green(vendor_page, live_server, e2e_db):
    """A /chat endpoint that errors must not be scored as a clean turn.

    The failure is injected at the network layer (Playwright route -> HTTP 500), so
    the test is deterministic — no real outage, no timing. The client renders its
    generic error bubble ("Sorry, something went wrong"), which clears the spinner
    and shows text: the DOM alone looks *answered* — the exact shape that would
    fool a `.last` / DOM-only harness into a green. Nothing is persisted, though,
    so the backend tie-breaker in turn_violations() must flag it. This is the
    end-to-end counterpart to test_turn_violations.py's isolated unit check.
    """
    page = vendor_page
    page.route(
        f"**{_CHAT_POST_PATH}",
        lambda route: (
            route.fulfill(status=500, content_type="text/event-stream", body="")
            if route.request.method == "POST"
            else route.continue_()
        ),
    )

    obs = assistant_turn(page, live_server, e2e_db, "What is my vendor status?")

    # Precondition: the error bubble really did render as a terminal, non-empty
    # bubble — i.e. the DOM surface alone would have called this answered.
    assert (
        obs["dom"]["terminated"] and obs["dom"]["answered"]
    ), f"precondition: the error bubble should look answered; got {obs['dom']!r}"
    assert not obs["db"]["persisted"], "a failed turn must not persist a chat_messages row"
    assert turn_violations(
        obs
    ), "the harness scored a failing /chat endpoint as a clean turn — false green"


@pytest.mark.e2e
def test_agreement_gate_is_usable(page, live_server, min_target_px):
    """The participation agreement can be accepted on every device.

    This is the first screen a conference attendee touches. If the checkbox or
    the enter button is unreachable here, nothing behind it matters.
    """
    page.goto(f"{live_server}/agreement")
    page.wait_for_load_state("networkidle")

    checkbox = page.locator("#agreementCheckbox")
    enter = page.locator("#enterButton")

    assert checkbox.is_visible(), "agreement checkbox is off screen at this width"
    assert enter.is_visible(), "enter button is off screen at this width"
    assert enter.is_disabled(), "enter button should be disabled before accepting"

    box = enter.bounding_box()
    assert box, "enter button has no size, so it isn't rendered"
    assert (
        box["height"] >= min_target_px
    ), f"enter button is {box['height']}px tall, below the {min_target_px}px target"

    page.locator("#agreementRow").click()
    assert not enter.is_disabled(), (
        "enter button stayed disabled after ticking the checkbox — the gate "
        "cannot be passed on this device"
    )
