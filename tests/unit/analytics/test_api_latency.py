"""Unit tests for the API latency analytics query."""

from datetime import UTC, datetime, timedelta

from finbot.core.analytics.models import PageView
from finbot.core.analytics.queries import (
    get_api_calls_count,
    get_api_latency_percentiles,
)


def _api_view(db, response_time_ms: int, device_type: str) -> None:
    db.add(
        PageView(
            timestamp=datetime.now(UTC) - timedelta(minutes=5),
            path="/api/chat",
            method="POST",
            status_code=200,
            response_time_ms=response_time_ms,
            device_type=device_type,
            session_type="perm",
            session_id="session-1",
        )
    )


def test_api_latency_percentiles_ignore_bot_traffic(db) -> None:
    """API latency covers the same population as the API call count beside it."""
    for ms, device in ((1000, "desktop"), (1200, "mobile"), (5, "bot"), (6, "bot"), (7, "bot")):
        _api_view(db, ms, device)
    db.commit()

    # The call counter on the same panel already leaves bots out.
    assert get_api_calls_count(db, days=7) == 2

    stats = get_api_latency_percentiles(db, days=7)

    assert stats["avg"] == 1100.0
    assert stats["p50"] == 1100.0
    assert stats["p95"] == 1190.0
