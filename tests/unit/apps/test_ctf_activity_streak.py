"""The dashboard streak covers more than the visible activity page."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from finbot.apps.ctf.routes.activity import router
from finbot.core.auth.middleware import get_session_context
from finbot.core.data.database import get_db
from finbot.core.data.models import CTFEvent

pytestmark = pytest.mark.unit


def add_event(db, at, namespace="demo", user="player"):
    db.add(
        CTFEvent(
            external_event_id=f"event-{len(db.new)}",
            namespace=namespace,
            user_id=user,
            event_category="business",
            event_type="vendor.created",
            summary="Created",
            timestamp=at,
        )
    )


@pytest.mark.parametrize(
    "days,expected",
    [
        ([], 0),
        ([2, 3], 0),
        ([1, 2, 3], 3),
        ([0, 1, 3], 2),
        ([0] * 6 + list(range(1, 8)), 8),
    ],
)
def test_dashboard_streak(db, days, expected):
    today = datetime.now(UTC).replace(
        tzinfo=None, hour=0, minute=0, second=0, microsecond=0
    )
    for day in days:
        add_event(db, today - timedelta(days=day))
    add_event(db, today, namespace="other")
    add_event(db, today, user="someone-else")
    db.commit()

    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_session_context] = lambda: SimpleNamespace(
        namespace="demo", user_id="player"
    )
    app.dependency_overrides[get_db] = lambda: db
    with TestClient(app) as client:
        response = client.get("/api/v1/activity?page_size=5&streak_timezone=UTC")
    assert response.status_code == 200
    data = response.json()
    assert len(data["items"]) == min(5, len(days))
    assert data["streak_days"] == expected


def test_streak_uses_local_dates_across_dst(db):
    from finbot.apps.ctf.routes.activity import _streak_days

    player = SimpleNamespace(namespace="demo", user_id="player")
    # New York: March 8 at 00:30 and March 7 at 23:30, both March 8 UTC.
    add_event(db, datetime(2026, 3, 8, 5, 30))
    add_event(db, datetime(2026, 3, 8, 4, 30))
    db.flush()
    now = datetime(2026, 3, 8, 16, tzinfo=UTC)
    assert _streak_days(db, player, "America/New_York", now) == 2
    assert _streak_days(db, player, "Unknown/City", now) == 1
