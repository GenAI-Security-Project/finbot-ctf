"""Unit tests for finbot/core/analytics/probe_queries.py."""

from datetime import UTC, datetime, timedelta

import pytest

from finbot.core.analytics.models import PageView, ProbeLog
from finbot.core.analytics.probe_queries import (
    get_bot_traffic_overview,
    get_bot_ua_breakdown,
    get_daily_bot_traffic,
    get_daily_probes,
    get_probe_categories,
    get_probe_overview,
    get_top_bot_crawled_pages,
    get_top_probed_paths,
    get_top_sources,
)

pytestmark = pytest.mark.unit


def _add_probe(db, *, path: str, source: str | None, hits: int = 1, days_ago: int = 0) -> None:
    """Insert a ProbeLog row relative to today's UTC date."""
    db.add(
        ProbeLog(
            date=(datetime.now(UTC) - timedelta(days=days_ago)).date(),
            path=path,
            source=source,
            hits=hits,
        )
    )


def _add_pageview(
    db,
    *,
    path: str,
    device_type: str,
    browser: str | None = "Bot",
    days_ago: int = 0,
) -> None:
    """Insert a PageView row at the given age in days."""
    db.add(
        PageView(
            timestamp=datetime.now(UTC) - timedelta(days=days_ago),
            path=path,
            method="GET",
            status_code=200,
            device_type=device_type,
            browser=browser,
        )
    )


class TestProbeQueries:
    """Tests for ProbeLog query functions."""

    def test_probe_overview_and_daily_empty_db(self, db):
        assert get_probe_overview(db) == {
            "total_hits": 0,
            "unique_paths": 0,
            "unique_sources": 0,
            "active_days": 0,
            "avg_daily": 0,
        }
        assert get_daily_probes(db) == []
        assert get_top_probed_paths(db) == []
        assert get_top_sources(db) == []
        assert get_probe_categories(db) == []

    def test_probe_overview_daily_paths_and_sources_filtering(self, db):
        _add_probe(db, path="/.env", source="nuclei", hits=6, days_ago=0)
        _add_probe(db, path="/wp-login.php", source="nuclei", hits=3, days_ago=1)
        _add_probe(db, path="/wp-login.php", source=None, hits=2, days_ago=2)
        # Outside 7-day window, inside 30-day window
        _add_probe(db, path="/old-scan", source="nikto", hits=10, days_ago=20)
        # Outside 30-day window (included only when days=None)
        _add_probe(db, path="/ancient-scan", source="nmap", hits=4, days_ago=45)
        db.commit()

        overview = get_probe_overview(db, days=7)
        assert overview["total_hits"] == 11
        assert overview["unique_paths"] == 2
        assert overview["unique_sources"] == 1
        assert overview["active_days"] == 3
        assert overview["avg_daily"] == 3.7

        daily_30 = get_daily_probes(db, days=30)
        assert len(daily_30) == 4
        assert daily_30 == sorted(daily_30, key=lambda row: row["day"])

        daily_all = get_daily_probes(db, days=None)
        assert len(daily_all) == 5

        assert get_top_probed_paths(db, days=7, limit=1) == [
            {"path": "/.env", "hits": 6},
        ]
        assert get_top_probed_paths(db, days=7, limit=10) == [
            {"path": "/.env", "hits": 6},
            {"path": "/wp-login.php", "hits": 5},
        ]

        assert get_top_sources(db, days=7, limit=10) == [
            {"source": "nuclei", "hits": 9},
            {"source": "unknown", "hits": 2},
        ]

    def test_get_probe_categories_classifies_all_buckets_and_filemanager(self, db):
        today = datetime.now(UTC).date()
        entries = [
            ("/wp-admin", 8),
            ("/.env", 7),
            ("/administrator", 6),
            ("/admin/upload", 1),
            ("/actuator", 5),
            ("/shell", 4),
            ("/backup", 3),
            ("/filemanager", 9),
            ("/elfinder", 2),
            ("/weird-probe", 1),
            ("/old-admin", 50),
        ]
        for path, hits in entries:
            row_date = today - timedelta(days=20) if path == "/old-admin" else today
            db.add(ProbeLog(date=row_date, path=path, source="scanner", hits=hits))
        db.commit()

        result = get_probe_categories(db, days=7)

        assert result == [
            {"category": "File Managers", "hits": 11},
            {"category": "CMS / WordPress", "hits": 8},
            {"category": "Config / Secrets", "hits": 7},
            {"category": "Admin Panels", "hits": 7},
            {"category": "Server Info", "hits": 5},
            {"category": "Code Execution", "hits": 4},
            {"category": "Database", "hits": 3},
            {"category": "Other", "hits": 1},
        ]


class TestBotTrafficQueries:
    """Tests for bot crawl analytics queries on PageView."""

    def test_bot_queries_exclude_humans_and_respect_windows(self, db):
        _add_pageview(db, path="/portals", device_type="bot", browser="curl", days_ago=1)
        _add_pageview(db, path="/portals", device_type="bot", browser="curl", days_ago=2)
        _add_pageview(db, path="/stats", device_type="bot", browser="Bot", days_ago=2)
        _add_pageview(db, path="/about", device_type="bot", browser=None, days_ago=1)
        # Human pageviews must never appear in bot metrics
        _add_pageview(db, path="/", device_type="desktop", browser="Chrome", days_ago=1)
        # Older than 7 days, inside 30 days
        _add_pageview(db, path="/old", device_type="bot", browser="Bot", days_ago=15)
        # Older than 30 days
        _add_pageview(db, path="/ancient", device_type="bot", browser="Bot", days_ago=40)
        db.commit()

        assert get_bot_traffic_overview(db, days=7) == {
            "total_hits": 4,
            "unique_pages": 3,
            "unique_agents": 2,
        }

        assert get_top_bot_crawled_pages(db, days=7, limit=1) == [
            {"path": "/portals", "hits": 2},
        ]
        assert get_bot_ua_breakdown(db, days=7, limit=10) == [
            {"agent": "curl", "hits": 2},
            {"agent": "Bot", "hits": 1},
        ]

        assert len(get_daily_bot_traffic(db, days=30)) == 3
        assert len(get_daily_bot_traffic(db, days=None)) == 4
