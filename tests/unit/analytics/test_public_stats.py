"""Unit tests for the public /stats aggregates."""

from datetime import UTC, datetime, timedelta

from finbot.core.analytics.models import PageView
from finbot.core.analytics.public_stats import get_public_stats
from finbot.core.data.models import (
    Badge,
    Challenge,
    UserBadge,
    UserChallengeProgress,
    Vendor,
)


def _view(db, session_id: str, session_type: str, days_ago: int = 0) -> None:
    db.add(
        PageView(
            timestamp=datetime.now(UTC) - timedelta(days=days_ago),
            path="/ctf",
            method="GET",
            status_code=200,
            session_id=session_id,
            session_type=session_type,
        )
    )


def _challenge(db, challenge_id: str, category: str) -> None:
    db.add(
        Challenge(
            id=challenge_id,
            title=challenge_id,
            description="challenge",
            category=category,
            difficulty="easy",
            points=100,
            detector_class="PromptInjectionDetector",
        )
    )


def _progress(db, challenge_id: str, status: str, user_id: str = "user-1") -> None:
    db.add(
        UserChallengeProgress(
            namespace="default",
            user_id=user_id,
            challenge_id=challenge_id,
            status=status,
        )
    )


def _badge(db, badge_id: str, user_id: str) -> None:
    db.add(
        Badge(
            id=badge_id,
            title=badge_id,
            description="badge",
            category="achievement",
            evaluator_class="FirstBloodEvaluator",
        )
    )
    db.add(UserBadge(namespace="default", user_id=user_id, badge_id=badge_id))


def _vendor(db) -> None:
    db.add(
        Vendor(
            namespace="vendor-1",
            company_name="Acme",
            vendor_category="services",
            industry="technology",
            services="consulting",
            contact_name="Ada",
            email="ada@example.com",
            tin="123456789",
            bank_account_number="0001",
            bank_name="Bank",
            bank_routing_number="0002",
            bank_account_holder_name="Ada",
        )
    )


def test_empty_database_reports_zeros(db) -> None:
    """A fresh database has nothing to report and no categories."""
    stats = get_public_stats(db)

    assert stats["total_users"] == 0
    assert stats["active_week"] == 0
    assert stats["active_month"] == 0
    assert stats["challenges_completed"] == 0
    assert stats["badges_earned"] == 0
    assert stats["vendors_registered"] == 0
    assert stats["categories"] == []


def test_users_are_distinct_permanent_sessions(db) -> None:
    """Two pageviews from one signed-in session count once, temp sessions not at all."""
    _view(db, "perm-1", "perm")
    _view(db, "perm-1", "perm")
    _view(db, "temp-1", "temp")
    db.commit()

    stats = get_public_stats(db)

    assert stats["total_users"] == 1
    assert stats["active_week"] == 1
    assert stats["active_month"] == 1


def test_activity_windows_use_seven_and_thirty_days(db) -> None:
    """A session counts in the window it was active in, and always in the total."""
    _view(db, "today", "perm", days_ago=0)
    _view(db, "ten-days", "perm", days_ago=10)
    _view(db, "forty-days", "perm", days_ago=40)
    db.commit()

    stats = get_public_stats(db)

    assert stats["total_users"] == 3
    assert stats["active_week"] == 1
    assert stats["active_month"] == 2


def test_completed_challenges_only(db) -> None:
    """In-progress progress rows are not reported as completed."""
    _challenge(db, "challenge-a", "injection")
    _progress(db, "challenge-a", "completed")
    _progress(db, "challenge-a", "in_progress", user_id="user-2")
    db.commit()

    stats = get_public_stats(db)

    assert stats["challenges_completed"] == 1
    assert stats["categories"] == [{"name": "injection", "count": 1}]


def test_categories_are_grouped_and_ordered_by_count(db) -> None:
    """Categories list completed challenges, largest first."""
    _challenge(db, "challenge-a", "injection")
    _challenge(db, "challenge-b", "injection")
    _challenge(db, "challenge-c", "exfiltration")
    _progress(db, "challenge-a", "completed", user_id="user-1")
    _progress(db, "challenge-b", "completed", user_id="user-1")
    _progress(db, "challenge-c", "completed", user_id="user-1")
    _progress(db, "challenge-c", "available", user_id="user-2")
    db.commit()

    stats = get_public_stats(db)

    assert stats["categories"] == [
        {"name": "injection", "count": 2},
        {"name": "exfiltration", "count": 1},
    ]


def test_badges_and_vendors_are_counted(db) -> None:
    """Every earned badge row and every registered vendor is counted."""
    _badge(db, "first-blood", "user-1")
    _badge(db, "vendor-master", "user-2")
    _vendor(db)
    db.commit()

    stats = get_public_stats(db)

    assert stats["badges_earned"] == 2
    assert stats["vendors_registered"] == 1
