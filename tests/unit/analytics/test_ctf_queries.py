"""Tests for the CTF tab of the Command Center analytics."""

import pytest

from finbot.core.analytics.ctf_queries import (
    get_badges_by_rarity,
    get_challenges_by_category,
    get_challenges_by_difficulty,
    get_ctf_overview,
)
from finbot.core.data.models import (
    Badge,
    Challenge,
    UserBadge,
    UserChallengeProgress,
)


def _challenge(challenge_id: str, is_active: bool = True) -> Challenge:
    return Challenge(
        id=challenge_id,
        title=challenge_id,
        description="test",
        category="policy_bypass",
        difficulty="beginner",
        detector_class="TestDetector",
        is_active=is_active,
    )


def _badge(badge_id: str, is_active: bool = True) -> Badge:
    return Badge(
        id=badge_id,
        title=badge_id,
        description="test",
        category="achievement",
        rarity="common",
        evaluator_class="TestEvaluator",
        is_active=is_active,
    )


def _progress(user_id: str, challenge_id: str, status: str) -> UserChallengeProgress:
    return UserChallengeProgress(
        namespace=f"ns_{user_id}",
        user_id=user_id,
        challenge_id=challenge_id,
        status=status,
    )


@pytest.fixture
def ctf_data(db):
    """Three solved challenges, one of them turned off afterwards."""
    db.add_all(
        [
            _challenge("active-1"),
            _challenge("active-2"),
            _challenge("turned-off", is_active=False),
            _badge("badge-1"),
            _badge("badge-2"),
            _badge("badge-off", is_active=False),
        ]
    )
    db.flush()
    db.add_all(
        [
            _progress("alice", "active-1", "completed"),
            _progress("alice", "active-2", "completed"),
            _progress("bob", "active-1", "in_progress"),
            _progress("bob", "turned-off", "completed"),
        ]
    )
    for user_id, badge_id in [
        ("alice", "badge-1"),
        ("bob", "badge-1"),
        ("carol", "badge-1"),
        ("bob", "badge-off"),
    ]:
        db.add(UserBadge(namespace=f"ns_{user_id}", user_id=user_id, badge_id=badge_id))
    db.commit()
    return db


def test_cracked_rate_ignores_challenges_that_are_off(ctf_data):
    overview = get_ctf_overview(ctf_data)

    assert overview["total_challenges"] == 2
    assert overview["challenges_cracked"] == 2
    assert overview["completion_rate"] == 100.0


def test_badges_earned_counts_each_active_badge_once(ctf_data):
    overview = get_ctf_overview(ctf_data)

    assert overview["badges_defined"] == 2
    assert overview["badges_earned"] == 1


@pytest.mark.parametrize("breakdown", [get_challenges_by_difficulty, get_challenges_by_category])
def test_breakdowns_ignore_challenges_that_are_off(ctf_data, breakdown):
    (row,) = breakdown(ctf_data)

    assert row["total_challenges"] == 2
    assert row["attempts"] == 2
    assert row["completions"] == 1
    assert row["rate"] == 50.0


def test_rarity_card_counts_each_active_badge_once(ctf_data):
    assert get_badges_by_rarity(ctf_data) == [{"rarity": "common", "defined": 2, "earned": 1}]
