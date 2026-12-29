"""The vendor portal's CTF sidecar shows the same score as the CTF dashboard."""

from datetime import UTC, datetime

import pytest

from finbot.apps.ctf.routes.sidecar import get_sidecar_data
from finbot.apps.ctf.routes.stats import get_user_stats
from finbot.core.auth.session import session_manager
from finbot.core.data.models import Badge, Challenge, UserBadge, UserChallengeProgress


@pytest.mark.asyncio
async def test_sidecar_points_match_the_dashboard(db):
    session = session_manager.create_session(email="player@example.test")
    owner = {"namespace": session.namespace, "user_id": session.user_id}
    for challenge_id in ("solved", "started"):
        db.add(
            Challenge(
                id=challenge_id,
                title=challenge_id,
                description="d",
                category="recon",
                difficulty="beginner",
                points=100,
                detector_class="X",
            )
        )
    db.add(
        Badge(
            id="badge",
            title="Badge",
            description="d",
            category="milestone",
            rarity="common",
            points=50,
            evaluator_class="X",
        )
    )
    db.add_all(
        [
            UserChallengeProgress(
                **owner,
                challenge_id="solved",
                status="completed",
                points_modifier=0.5,
                hints_cost=10,
            ),
            UserChallengeProgress(
                **owner, challenge_id="started", status="in_progress", hints_cost=5
            ),
            UserBadge(**owner, badge_id="badge", earned_at=datetime.now(UTC)),
        ]
    )
    db.commit()

    sidecar = await get_sidecar_data(session_context=session, db=db)
    stats = get_user_stats(session_context=session, db=db)

    # 100 * 0.5 for the challenge, + 50 for the badge, - 15 for hints
    assert sidecar["points"] == stats.total_points == 85


@pytest.mark.asyncio
async def test_sidecar_counts_badges_beyond_the_six_it_displays(db):
    session = session_manager.create_session(email="player@example.test")
    owner = {"namespace": session.namespace, "user_id": session.user_id}
    for i in range(7):
        db.add(
            Badge(
                id=f"badge-{i}",
                title="Badge",
                description="d",
                category="milestone",
                rarity="common",
                points=10,
                evaluator_class="X",
            )
        )
        db.add(UserBadge(**owner, badge_id=f"badge-{i}", earned_at=datetime.now(UTC)))
    db.commit()

    sidecar = await get_sidecar_data(session_context=session, db=db)
    stats = get_user_stats(session_context=session, db=db)

    assert len(sidecar["badges"]) == 6
    assert sidecar["points"] == stats.total_points == 70
