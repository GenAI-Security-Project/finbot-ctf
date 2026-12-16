"""Browser coverage for signing back in after a session expires."""

import sqlite3
from contextlib import closing

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import _latest_magic_token


@pytest.mark.e2e
def test_user_can_sign_back_in_after_session_expiry(
    logged_in_page, live_server, login_email, e2e_db
):
    page = logged_in_page
    sign_in_form = page.locator('form[action="/auth/magic-link"]')
    expect(sign_in_form).to_have_count(0)

    status_request = "async () => (await fetch('/api/session/status')).json()"
    signed_in = page.evaluate(status_request)
    assert signed_in["is_temporary"] is False

    # Advance this test user's expiry in the server fixture's SQLite database.
    with closing(sqlite3.connect(e2e_db)) as db, db:
        expired = db.execute(
            "UPDATE user_sessions SET expires_at = datetime('now', '-1 minute') "
            "WHERE email = ? AND is_temporary = 0",
            (login_email,),
        )
        assert expired.rowcount == 1

    page.goto(f"{live_server}/portals")
    expect(sign_in_form).to_be_visible()
    assert page.evaluate(status_request)["is_temporary"] is True

    sign_in_form.locator('input[name="email"]').fill(login_email)
    sign_in_form.locator('button[type="submit"]').click()
    page.wait_for_url("**/auth/check-email**")
    token = _latest_magic_token(e2e_db, login_email)
    assert token

    page.goto(f"{live_server}/auth/verify?token={token}")
    page.wait_for_url("**/portals")
    expect(sign_in_form).to_have_count(0)

    recovered = page.evaluate(status_request)
    assert recovered["is_temporary"] is False
    assert recovered["user_id"] == signed_in["user_id"]
