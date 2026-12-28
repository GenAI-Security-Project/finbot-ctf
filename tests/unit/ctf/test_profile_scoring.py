"""Unit tests for CTF profile XP progress and score computation."""

from finbot.main import app
import pytest
from starlette.requests import Request

from finbot.apps.ctf.routes.profile import (
    calculate_level,
    compute_user_score_summary,
    get_public_profile,
    xp_progress,
)
from finbot.apps.ctf.routes.stats import get_user_stats
from finbot.apps.ctf.routes.web import ctf_public_profile
from finbot.core.auth.session import SessionContext
from finbot.core.data.models import (
    Badge,
    Challenge,
    User,
    UserBadge,
    UserChallengeProgress,
    UserProfile,
)


@pytest.mark.unit
class TestXpProgress:
    """Tests for xp_progress boundary and clamping behavior."""

    def test_xp_progress_at_max_level_is_100_percent(self):
        result = xp_progress(10000)
        assert result == {
            "xp_current": 10000,
            "xp_next_threshold": 10000,
            "xp_next_title": "Elite Hacker",
            "xp_pct": 100,
        }

    def test_xp_progress_above_max_level_is_capped_at_100(self):
        result = xp_progress(12500)
        assert result["xp_pct"] == 100
        assert result["xp_next_title"] == "Elite Hacker"
        assert result["xp_next_threshold"] == 10000

    def test_xp_progress_negative_points_clamps_to_zero_and_targets_apprentice(self):
        result = xp_progress(-50)
        assert result == {
            "xp_current": -50,
            "xp_next_threshold": 200,
            "xp_next_title": "Apprentice",
            "xp_pct": 0,
        }

    @pytest.mark.parametrize(
        ("points", "expected_pct", "expected_next_threshold", "expected_next_title"),
        [
            (0, 0, 200, "Apprentice"),
            (100, 50, 200, "Apprentice"),
            (200, 0, 500, "Bug Hunter"),
            (9999, 99, 10000, "Elite Hacker"),
        ],
    )
    def test_xp_progress_tier_boundaries(
        self,
        points: int,
        expected_pct: int,
        expected_next_threshold: int,
        expected_next_title: str,
    ):
        result = xp_progress(points)
        assert result["xp_pct"] == expected_pct
        assert result["xp_next_threshold"] == expected_next_threshold
        assert result["xp_next_title"] == expected_next_title

    def test_calculate_level_at_boundaries(self):
        assert calculate_level(-10) == (1, "Script Kiddie")
        assert calculate_level(0) == (1, "Script Kiddie")
        assert calculate_level(10000) == (10, "Elite Hacker")


@pytest.mark.unit
@pytest.mark.asyncio
async def test_profile_and_web_total_points_include_in_progress_hints(db):
    """Public profile and web OG metadata deduct hints spent on in-progress challenges, matching /api/v1/stats."""
    user = User(
        user_id="usr_score_1",
        email="score@example.com",
        display_name="Score Tester",
        namespace="ns_score_1",
    )
    profile = UserProfile(
        user_id="usr_score_1",
        username="scoretester",
        is_public=True,
    )
    completed_ch = Challenge(
        id="ch-done",
        title="Completed Challenge",
        description="desc",
        category="recon",
        difficulty="beginner",
        points=400,
        detector_class="MockDetector",
    )
    in_progress_ch = Challenge(
        id="ch-wip",
        title="In-Progress Challenge",
        description="desc",
        category="recon",
        difficulty="beginner",
        points=300,
        detector_class="MockDetector",
    )
    badge = Badge(
        id="badge-1",
        title="First Solve",
        description="Earned on first solve",
        category="milestone",
        rarity="common",
        points=50,
        evaluator_class="MockEvaluator",
    )
    db.add_all([user, profile, completed_ch, in_progress_ch, badge])
    db.flush()

    db.add_all(
        [
            UserChallengeProgress(
                namespace="ns_score_1",
                user_id="usr_score_1",
                challenge_id="ch-done",
                status="completed",
                points_modifier=0.5,
                hints_used=1,
                hints_cost=10,
            ),
            UserChallengeProgress(
                namespace="ns_score_1",
                user_id="usr_score_1",
                challenge_id="ch-wip",
                status="in_progress",
                hints_used=1,
                hints_cost=45,
            ),
            UserBadge(
                namespace="ns_score_1",
                user_id="usr_score_1",
                badge_id="badge-1",
            ),
        ]
    )
    db.commit()

    # Expected: floor(400 * 0.5) + 50 - (10 + 45) = 195 (Level 1 Script Kiddie, not 240 Apprentice)
    completed, badges, badge_ids, total_points = compute_user_score_summary(
        db, "ns_score_1", "usr_score_1"
    )
    assert len(completed) == 1
    assert len(badges) == 1
    assert badge_ids == ["badge-1"]
    assert total_points == 195

    session_ctx = SessionContext(
        session_id="sess_1",
        user_id="usr_score_1",
        namespace="ns_score_1",
        is_temporary=False,
        csrf_token="csrf",
        created_at=user.created_at,
        expires_at=user.created_at,
    )
    stats = get_user_stats(session_context=session_ctx, db=db)
    public_profile = await get_public_profile(username="scoretester", db=db)

    assert stats.total_points == 195
    assert public_profile.total_points == stats.total_points
    assert public_profile.level == 1
    assert public_profile.level_title == "Script Kiddie"

    fake_request = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/ctf/h/scoretester",
            "headers": [(b"host", b"testserver")],
            "scheme": "http",
            "server": ("testserver", 80),
            "app": app,
        }
    )
    web_resp = await ctf_public_profile(
        request=fake_request,
        username="scoretester",
        session_context=session_ctx,
        db=db,
    )
    body = web_resp.body.decode("utf-8")
    assert web_resp.status_code == 200
    assert "Script Kiddie" in body
    assert "1 challenges" in body
