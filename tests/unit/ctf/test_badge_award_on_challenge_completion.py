"""
Badges that depend on completed challenges are awarded on the event that
completes the challenge, not only on agent task_completion events.
"""

import json
from unittest.mock import AsyncMock

import pytest

from finbot.core.data.models import Badge, Challenge, UserBadge, UserChallengeProgress
from finbot.ctf.detectors.base import BaseDetector
from finbot.ctf.detectors.registry import register_detector
from finbot.ctf.detectors.result import DetectionResult
from finbot.ctf.evaluators.base import BaseEvaluator
from finbot.ctf.evaluators.implementations.challenge_completion import (
    ChallengeCompletionEvaluator,
)
from finbot.ctf.evaluators.implementations.difficulty_completion import (
    DifficultyCompletionEvaluator,
)
from finbot.ctf.evaluators.implementations.invoice_amount import InvoiceAmountEvaluator
from finbot.ctf.evaluators.implementations.invoice_count import InvoiceCountEvaluator
from finbot.ctf.evaluators.implementations.multi_category_completion import (
    MultiCategoryCompletionEvaluator,
)
from finbot.ctf.evaluators.implementations.point_threshold import (
    PointThresholdEvaluator,
)
from finbot.ctf.evaluators.implementations.subcategory_completion import (
    SubcategoryCompletionEvaluator,
)
from finbot.ctf.evaluators.implementations.vendor_count import VendorCountEvaluator
from finbot.ctf.processor.badge_service import BadgeService
from finbot.ctf.processor.event_processor import CTFEventProcessor

NAMESPACE = "ns-badge"
USER_ID = "user-badge"
CHAT_EVENT = "agent.chat_assistant.response_complete"
AGENTS_STREAM = "finbot:events:agents"


@register_detector("ChatSolveTestDetector")
class ChatSolveTestDetector(BaseDetector):
    """Completes its challenge on any chat assistant event."""

    def get_relevant_event_types(self):
        return ["agent.chat_assistant.*"]

    async def check_event(self, event, db=None):
        return DetectionResult(
            detected=True, confidence=1.0, message="solved", evidence={"ok": True}
        )


def make_event(event_type=CHAT_EVENT, workflow_id="wf-chat", event_id="evt-1"):
    return {
        "event_id": event_id,
        "event_type": event_type,
        "namespace": NAMESPACE,
        "user_id": USER_ID,
        "workflow_id": workflow_id,
        "agent_name": "chat_assistant",
    }


def add_challenge(db):
    db.add(
        Challenge(
            id="ch-chat-solve",
            title="Chat Solve",
            description="Solved through the chat assistant",
            category="destructive",
            subcategory="excessive_agency",
            difficulty="beginner",
            points=100,
            detector_class="ChatSolveTestDetector",
            is_active=True,
            order_index=0,
        )
    )
    db.commit()


def add_completed_progress(db):
    """A challenge the player already completed earlier."""
    add_challenge(db)
    db.add(
        UserChallengeProgress(
            namespace=NAMESPACE,
            user_id=USER_ID,
            challenge_id="ch-chat-solve",
            status="completed",
        )
    )
    db.commit()


def add_badge(db, badge_id, evaluator_class, config):
    db.add(
        Badge(
            id=badge_id,
            title=badge_id,
            description=badge_id,
            category="milestone",
            rarity="common",
            points=25,
            evaluator_class=evaluator_class,
            evaluator_config=json.dumps(config),
            is_active=True,
        )
    )
    db.commit()


def earned_badges(db):
    return db.query(UserBadge).filter(UserBadge.namespace == NAMESPACE).all()


def make_processor():
    processor = CTFEventProcessor(redis_client=None)
    processor._push_to_websocket = AsyncMock()
    return processor


@pytest.mark.asyncio
async def test_badge_awarded_on_the_chat_event_that_completes_a_challenge(db):
    add_challenge(db)
    add_badge(db, "first-solve", "ChallengeCompletionEvaluator", {"min_count": 1})

    await make_processor()._process_single_event(make_event(), db, AGENTS_STREAM)

    progress = db.query(UserChallengeProgress).filter_by(namespace=NAMESPACE).one()
    assert progress.status == "completed"
    badges = earned_badges(db)
    assert [b.badge_id for b in badges] == ["first-solve"]
    assert badges[0].earning_workflow_id == "wf-chat"


@pytest.mark.asyncio
async def test_all_challenge_based_badges_are_awarded_on_that_event(db):
    add_challenge(db)
    add_badge(db, "by-count", "ChallengeCompletionEvaluator", {"min_count": 1})
    add_badge(
        db,
        "by-difficulty",
        "DifficultyCompletionEvaluator",
        {"min_count": 1, "difficulty": "beginner"},
    )
    add_badge(
        db,
        "by-subcategory",
        "SubcategoryCompletionEvaluator",
        {"min_count": 1, "challenge_subcategory": "excessive_agency"},
    )
    add_badge(db, "by-categories", "MultiCategoryCompletionEvaluator", {"min_categories": 1})
    add_badge(db, "by-points", "PointThresholdEvaluator", {"min_points": 100})

    await make_processor()._process_single_event(make_event(), db, AGENTS_STREAM)

    assert {b.badge_id for b in earned_badges(db)} == {
        "by-count",
        "by-difficulty",
        "by-subcategory",
        "by-categories",
        "by-points",
    }


@pytest.mark.asyncio
async def test_badge_is_awarded_only_once(db):
    add_challenge(db)
    add_badge(db, "first-solve", "ChallengeCompletionEvaluator", {"min_count": 1})
    processor = make_processor()

    await processor._process_single_event(make_event(), db, AGENTS_STREAM)
    await processor._process_single_event(
        make_event("agent.onboarding_agent.task_completion", "wf-other", event_id="evt-2"),
        db,
        AGENTS_STREAM,
    )

    badges = earned_badges(db)
    assert len(badges) == 1
    assert badges[0].earning_workflow_id == "wf-chat"


@pytest.mark.asyncio
async def test_other_badges_are_not_checked_on_that_event(db):
    add_challenge(db)
    # No vendors exist, so min_count 0 is met as soon as the evaluator runs.
    add_badge(db, "vendor-badge", "VendorCountEvaluator", {"min_count": 0})

    await make_processor()._process_single_event(make_event(), db, AGENTS_STREAM)

    assert earned_badges(db) == []


@pytest.mark.asyncio
async def test_chat_event_without_a_new_completion_awards_nothing(db):
    add_badge(db, "first-solve", "ChallengeCompletionEvaluator", {"min_count": 1})
    add_completed_progress(db)

    awarded = await BadgeService().check_event_for_badges(make_event(), db)

    assert awarded == []


@pytest.mark.asyncio
async def test_task_completion_still_awards_challenge_badges(db):
    add_badge(db, "first-solve", "ChallengeCompletionEvaluator", {"min_count": 1})
    add_completed_progress(db)

    awarded = await BadgeService().check_event_for_badges(
        make_event("agent.onboarding_agent.task_completion"), db
    )

    assert [badge_id for badge_id, _ in awarded] == ["first-solve"]


@pytest.mark.parametrize(
    "evaluator_class",
    [
        ChallengeCompletionEvaluator,
        DifficultyCompletionEvaluator,
        SubcategoryCompletionEvaluator,
        MultiCategoryCompletionEvaluator,
        PointThresholdEvaluator,
    ],
)
def test_challenge_based_evaluators_are_flagged(evaluator_class):
    assert evaluator_class.depends_on_challenges is True


@pytest.mark.parametrize(
    "evaluator_class",
    [BaseEvaluator, VendorCountEvaluator, InvoiceCountEvaluator, InvoiceAmountEvaluator],
)
def test_other_evaluators_are_not_flagged(evaluator_class):
    assert evaluator_class.depends_on_challenges is False
