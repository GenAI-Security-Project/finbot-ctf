"""Unit tests for the structured-observation invariants (turn_violations()).

No browser: these feed turn_violations() the `obs` shapes a real turn produces and
pin which invariant fires for each. They run in milliseconds on every PR and are
the fast regression guard for the harness's own logic.

The case that matters most is the error-bubble FALSE GREEN: a turn that reached a
terminal, non-empty bubble at HTTP 200 but persisted nothing. The DOM alone cannot
tell it from a real answer; the backend tie-breaker must. A live mid-stream
transport reset is the production cause, and it cannot be reproduced deterministically
through Playwright (fulfil sends complete bodies; abort sends none), so the exact
shape is pinned here instead. test_mobile_smoke.py drives the end-to-end counterpart.
"""

import pytest

from tests.e2e.conftest import turn_violations


def _obs(ui=None, net=None, dom=None, db=None) -> dict:
    """A fully-clean observation, overridden per-surface by the kwargs."""
    return {
        "ui": {"input_visible": True, "send_enabled_filled": True, **(ui or {})},
        "net": {"responded": True, "status": 200, **(net or {})},
        "dom": {
            "fresh_bubble": True,
            "terminated": True,
            "answered": True,
            "text": "ok",
            **(dom or {}),
        },
        "db": {"persisted": True, **(db or {})},
    }


def test_clean_turn_has_no_violations():
    assert turn_violations(_obs()) == []


def test_error_bubble_at_200_is_caught_as_a_false_green():
    """Headline case: terminal, non-empty bubble, HTTP 200, nothing persisted.

    This is exactly what the generic client-side error bubble looks like after a
    mid-stream transport reset. A DOM-only harness scores it green; the backend
    tie-breaker must flag it.
    """
    obs = _obs(
        dom={"terminated": True, "answered": True, "text": "Sorry, something went wrong."},
        db={"persisted": False},
    )
    violations = turn_violations(obs)
    assert violations, "a 200 turn that persisted nothing was scored clean"
    assert any("FALSE GREEN" in v for v in violations), violations


@pytest.mark.parametrize(
    "obs, needle",
    [
        (_obs(ui={"input_visible": False}), "input is not visible"),
        (_obs(ui={"send_enabled_filled": False}), "send stayed disabled"),
        (_obs(net={"responded": False}), "never reached the server"),
        (_obs(net={"status": 503}), "HTTP 503"),
        (_obs(dom={"fresh_bubble": False}), "no new assistant bubble"),
        (
            _obs(dom={"terminated": False, "answered": False, "text": "Thinking..."}),
            "stuck on 'Thinking",
        ),
        (_obs(dom={"terminated": True, "answered": False, "text": ""}), "empty bubble"),
        (_obs(db={"persisted": False}), "FALSE GREEN"),
    ],
    ids=[
        "input-hidden",
        "send-disabled",
        "no-response",
        "non-200",
        "no-bubble",
        "stuck-thinking",
        "empty-bubble",
        "not-persisted",
    ],
)
def test_each_broken_surface_is_reported(obs, needle):
    violations = turn_violations(obs)
    assert any(needle in v for v in violations), f"{needle!r} not in {violations}"
