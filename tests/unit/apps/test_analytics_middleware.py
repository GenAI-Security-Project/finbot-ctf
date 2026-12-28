"""Regression tests for share-card analytics recording."""

import pytest
from starlette.requests import Request
from starlette.responses import Response

from finbot.core.analytics import middleware as analytics_middleware
from finbot.core.analytics.ctf_queries import get_share_link_stats
from finbot.core.analytics.middleware import AnalyticsMiddleware
from finbot.core.analytics.models import PageView


def _request(path: str) -> Request:
    return Request(
        {
            "type": "http",
            "method": "GET",
            "path": path,
            "raw_path": path.encode(),
            "query_string": b"",
            "headers": [],
            "scheme": "http",
            "server": ("testserver", 80),
            "client": ("127.0.0.1", 12345),
            "root_path": "",
        }
    )


@pytest.mark.parametrize(
    "path",
    [
        "/ctf/share/profile/alice/card.png",
        "/ctf/share/badge/alice/badge-1/card.png",
    ],
)
def test_share_card_paths_are_not_skipped_as_static_png(path):
    middleware = AnalyticsMiddleware(lambda scope, receive, send: None)
    assert middleware._should_skip_static(path) is False


@pytest.mark.parametrize("path", ["/static/logo.png", "/ctf/logo.png"])
def test_static_png_paths_are_still_skipped(path):
    middleware = AnalyticsMiddleware(lambda scope, receive, send: None)
    assert middleware._should_skip_static(path) is True


@pytest.mark.asyncio
async def test_share_card_request_is_recorded_and_counted(db, monkeypatch):
    path = "/ctf/share/profile/alice/card.png"
    monkeypatch.setattr(analytics_middleware, "SessionLocal", lambda: db)
    monkeypatch.setattr(analytics_middleware, "_known_app_prefixes", ("/ctf",))

    middleware = AnalyticsMiddleware(lambda scope, receive, send: None)

    async def call_next(request):
        return Response(status_code=200, content=b"png", media_type="image/png")

    response = await middleware.dispatch(_request(path), call_next)
    assert response.status_code == 200

    assert db.query(PageView).filter(PageView.path == path).count() == 1
    assert get_share_link_stats(db)["profile_card_views"] == 1
