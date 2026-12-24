"""Unit tests for the analytics query helpers."""

from datetime import UTC, datetime, timedelta

from finbot.core.analytics.models import PageView
from finbot.core.analytics.queries import get_daily_latency, get_response_time_percentiles


def _view(db, response_time_ms: int, device_type: str, path: str = "/ctf") -> None:
    db.add(
        PageView(
            timestamp=datetime.now(UTC) - timedelta(minutes=5),
            path=path,
            method="GET",
            status_code=200,
            response_time_ms=response_time_ms,
            device_type=device_type,
            session_type="perm",
            session_id="session-1",
        )
    )


def _seed_humans_and_bots(db) -> None:
    _view(db, 1000, "desktop")
    _view(db, 1200, "mobile")
    for fast in (5, 6, 7):
        _view(db, fast, "bot")
    db.commit()


def test_response_time_percentiles_ignore_bot_traffic(db) -> None:
    """Bot requests are fast; counting them makes the page look faster than it is."""
    _seed_humans_and_bots(db)

    stats = get_response_time_percentiles(db, days=7)

    assert stats["avg"] == 1100.0
    assert stats["p50"] == 1100.0
    assert stats["p95"] == 1190.0


def test_daily_latency_ignores_bot_traffic(db) -> None:
    """The daily latency series excludes bots like every other dashboard metric."""
    _seed_humans_and_bots(db)

    rows = get_daily_latency(db, days=30)

    assert len(rows) == 1
    assert rows[0]["avg_ms"] == 1100.0
    assert rows[0]["p95_ms"] == 1190.0
