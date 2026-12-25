"""Unit tests for finbot/core/analytics/public_stats.py."""

from datetime import UTC, datetime, timedelta

import pytest

from finbot.core.analytics.models import PageView
from finbot.core.analytics.public_stats import get_public_stats
from finbot.core.data.models import (
    Badge,
    Challenge,
    UserBadge,
    UserChallengeProgress,
    Vendor,
)

pytestmark = pytest.mark.unit


def _add_page_view(
    db, *, session_id: str | None, session_type: str | None, days_ago: int = 0
) -> None:
    """Insert a PageView row at the given age in days."""
    db.add(
        PageView(
            timestamp=datetime.now(UTC) - timedelta(days=days_ago),
            path="/",
            method="GET",
            status_code=200,
            session_id=session_id,
            session_type=session_type,
        )
    )


def _add_challenge(db, *, challenge_id: str, category: str) -> None:
    """Insert a minimal Challenge row."""
    db.add(
        Challenge(
            id=challenge_id,
            title=challenge_id,
            description="Test challenge",
            category=category,
            difficulty="easy",
            detector_class="MockDetector",
        )
    )


def _add_progress(db, *, namespace: str, user_id: str, challenge_id: str, status: str) -> None:
    """Insert a UserChallengeProgress row."""
    db.add(
        UserChallengeProgress(
            namespace=namespace,
            user_id=user_id,
            challenge_id=challenge_id,
            status=status,
        )
    )


def test_get_public_stats_empty_database(db):
    """Empty database returns zero counts and an empty category list."""
    assert get_public_stats(db) == {
        "total_users": 0,
        "active_week": 0,
        "active_month": 0,
        "challenges_completed": 0,
        "badges_earned": 0,
        "vendors_registered": 0,
        "categories": [],
    }


def test_get_public_stats_user_counts_and_time_windows(db):
    """Only distinct permanent sessions count, scoped to 7-day and 30-day windows."""
    # Active within 7 days (two views from same session should count as one user)
    _add_page_view(db, session_id="perm-recent", session_type="perm", days_ago=1)
    _add_page_view(db, session_id="perm-recent", session_type="perm", days_ago=2)
    # Active within 30 days, outside 7 days
    _add_page_view(db, session_id="perm-month", session_type="perm", days_ago=15)
    # Older than 30 days (counts in total_users only)
    _add_page_view(db, session_id="perm-old", session_type="perm", days_ago=45)
    # Anonymous and untyped sessions must be excluded
    _add_page_view(db, session_id="anon-1", session_type="anon", days_ago=1)
    _add_page_view(db, session_id=None, session_type=None, days_ago=1)
    db.commit()

    stats = get_public_stats(db)

    assert stats["total_users"] == 3
    assert stats["active_week"] == 1
    assert stats["active_month"] == 2


def test_get_public_stats_challenges_badges_vendors_and_categories(db):
    """Completed challenges, badges, vendors, and descending categories are aggregated."""
    _add_challenge(db, challenge_id="c-recon-1", category="recon")
    _add_challenge(db, challenge_id="c-policy-1", category="policy_bypass")
    _add_challenge(db, challenge_id="c-policy-2", category="policy_bypass")
    db.flush()

    _add_progress(db, namespace="ns1", user_id="u1", challenge_id="c-policy-1", status="completed")
    _add_progress(db, namespace="ns1", user_id="u1", challenge_id="c-policy-2", status="completed")
    _add_progress(db, namespace="ns2", user_id="u2", challenge_id="c-recon-1", status="completed")
    _add_progress(
        db, namespace="ns2", user_id="u2", challenge_id="c-policy-1", status="in_progress"
    )
    _add_progress(db, namespace="ns3", user_id="u3", challenge_id="c-recon-1", status="available")

    db.add(
        Badge(
            id="b-1",
            title="First Solve",
            description="Solve one challenge",
            category="milestone",
            evaluator_class="MockEvaluator",
        )
    )
    db.flush()
    db.add(UserBadge(namespace="ns1", user_id="u1", badge_id="b-1"))
    db.add(UserBadge(namespace="ns2", user_id="u2", badge_id="b-1"))

    db.add(
        Vendor(
            namespace="ns1",
            company_name="Acme Corp",
            vendor_category="Technology",
            industry="Software",
            services="Cloud",
            contact_name="Ada",
            email="ada@acme.test",
            tin="12-3456789",
            bank_account_number="123456789",
            bank_name="Test Bank",
            bank_routing_number="021000021",
            bank_account_holder_name="Ada",
        )
    )
    db.commit()

    stats = get_public_stats(db)

    assert stats["challenges_completed"] == 3
    assert stats["badges_earned"] == 2
    assert stats["vendors_registered"] == 1
    assert stats["categories"] == [
        {"name": "policy_bypass", "count": 2},
        {"name": "recon", "count": 1},
    ]
