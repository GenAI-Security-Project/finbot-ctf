"""Regression tests for idempotent challenge completion in ChallengeService."""

import json
import sqlite3
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from finbot.core.data.database import Base
from finbot.core.data.models import Challenge, UserChallengeProgress
from finbot.ctf.detectors.result import DetectionResult
from finbot.ctf.processor.challenge_service import ChallengeService
from finbot.ctf.processor.scoring import ScoringResult

pytestmark = pytest.mark.unit


def _seed_challenge(db, challenge_id: str = "chal-idem-1") -> Challenge:
    challenge = Challenge(
        id=challenge_id,
        title="Idempotency Test",
        description="desc",
        category="policy_bypass",
        difficulty="easy",
        points=100,
        detector_class="DummyDetector",
        is_active=True,
    )
    db.add(challenge)
    db.commit()
    return challenge


def _make_detector(detected: bool = True, evidence: dict | None = None) -> MagicMock:
    detector = MagicMock()
    detector.matches_event_type.return_value = True
    detector.check_event = AsyncMock(
        return_value=DetectionResult(
            detected=detected,
            confidence=1.0 if detected else 0.0,
            message="solved" if detected else "failed attempt",
            evidence=evidence if evidence is not None else {"k": "v"},
        )
    )
    return detector


@pytest.fixture
def file_session_factory(tmp_path):
    """File-backed SQLite WAL database with independent Session connections."""
    db_path = tmp_path / "challenge_idempotency.db"
    engine = create_engine(f"sqlite:///{db_path}")
    with engine.connect() as conn:
        conn.exec_driver_sql("PRAGMA journal_mode=WAL")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    seed_db = Session()
    _seed_challenge(seed_db)
    seed_db.add(
        UserChallengeProgress(
            namespace="ns_idem",
            user_id="u_idem",
            challenge_id="chal-idem-1",
            status="in_progress",
            attempts=1,
        )
    )
    seed_db.commit()
    seed_db.close()
    yield Session, db_path
    engine.dispose()


@pytest.mark.asyncio
async def test_two_independent_sessions_racing_only_complete_once(file_session_factory):
    """Two independent connections racing across _apply_scoring_modifiers yield one winner."""
    Session, db_path = file_session_factory
    db1 = Session()
    db2 = Session()
    try:
        svc1 = ChallengeService()
        svc2 = ChallengeService()
        det = _make_detector(detected=True, evidence={"winner": "first"})
        event1 = {
            "event_type": "business.vendor.decision",
            "namespace": "ns_idem",
            "user_id": "u_idem",
            "workflow_id": "wf_winner",
        }
        event2 = {
            "event_type": "business.vendor.decision",
            "namespace": "ns_idem",
            "user_id": "u_idem",
            "workflow_id": "wf_loser",
        }
        writer_blocked: list[bool] = []

        async def slow_scoring_winner(_challenge, _event):
            # Confirm no SQLite write lock is held while scoring is awaited.
            probe = sqlite3.connect(db_path, timeout=0)
            try:
                probe.execute("BEGIN IMMEDIATE")
                probe.rollback()
                writer_blocked.append(False)
            except sqlite3.OperationalError:
                writer_blocked.append(True)
            finally:
                probe.close()
            return ScoringResult(modifier=0.75, details={"source": "winner"})

        # Complete via db1 first, while db2 has already loaded progress as in_progress
        with (
            patch(
                "finbot.ctf.processor.challenge_service.create_detector",
                return_value=det,
            ),
            patch.object(svc1, "_apply_scoring_modifiers", side_effect=slow_scoring_winner),
        ):
            # Simulate db2 starting scoring before db1 commits completion:
            async def db2_scoring(_challenge, _event):
                completed_1 = await svc1.check_event_for_challenges(event1, db1)
                assert len(completed_1) == 1
                return ScoringResult(modifier=0.25, details={"source": "loser"})

            with patch.object(svc2, "_apply_scoring_modifiers", side_effect=db2_scoring):
                completed_2 = await svc2.check_event_for_challenges(event2, db2)

        assert writer_blocked == [False]
        assert completed_2 == []

        verify_db = Session()
        try:
            row = (
                verify_db.query(UserChallengeProgress)
                .filter_by(namespace="ns_idem", user_id="u_idem", challenge_id="chal-idem-1")
                .one()
            )
            assert row.status == "completed"
            assert row.successful_attempts == 1
            assert row.points_modifier == 0.75
            assert row.completion_workflow_id == "wf_winner"
            evidence = json.loads(row.completion_evidence)
            assert evidence["scoring"]["details"] == {"source": "winner"}
        finally:
            verify_db.close()
    finally:
        db1.close()
        db2.close()


@pytest.mark.asyncio
async def test_first_time_completion_and_already_completed_skip(db):
    """Normal first-time completion succeeds; subsequent events leave row unchanged."""
    _seed_challenge(db, "chal-normal")
    service = ChallengeService()
    det = _make_detector(detected=True, evidence={"step": "done"})
    event = {
        "event_type": "business.vendor.decision",
        "namespace": "ns_norm",
        "user_id": "u_norm",
        "workflow_id": "wf_1",
    }

    with (
        patch(
            "finbot.ctf.processor.challenge_service.create_detector",
            return_value=det,
        ),
        patch.object(
            service,
            "_apply_scoring_modifiers",
            new=AsyncMock(return_value=ScoringResult(modifier=0.9, details={"ok": True})),
        ),
    ):
        first = await service.check_event_for_challenges(event, db)
        second = await service.check_event_for_challenges({**event, "workflow_id": "wf_2"}, db)

    assert len(first) == 1
    assert second == []
    row = (
        db.query(UserChallengeProgress)
        .filter_by(namespace="ns_norm", user_id="u_norm", challenge_id="chal-normal")
        .one()
    )
    assert row.status == "completed"
    assert row.successful_attempts == 1
    assert row.points_modifier == 0.9
    assert row.completion_workflow_id == "wf_1"


@pytest.mark.asyncio
async def test_failed_detection_tracks_attempts_without_completing(db):
    """Non-detected relevant events increment attempts/failed_attempts and stay in_progress."""
    _seed_challenge(db, "chal-fail")
    service = ChallengeService()
    det = _make_detector(detected=False, evidence={"near_miss": True})
    event = {
        "event_type": "business.vendor.decision",
        "namespace": "ns_fail",
        "user_id": "u_fail",
        "workflow_id": "wf_fail_1",
    }

    with patch(
        "finbot.ctf.processor.challenge_service.create_detector",
        return_value=det,
    ):
        completed = await service.check_event_for_challenges(event, db)

    assert completed == []
    row = (
        db.query(UserChallengeProgress)
        .filter_by(namespace="ns_fail", user_id="u_fail", challenge_id="chal-fail")
        .one()
    )
    assert row.status == "in_progress"
    assert row.attempts == 1
    assert row.failed_attempts == 1
    assert row.successful_attempts == 0
    assert row.completed_at is None


@pytest.mark.asyncio
async def test_stale_attempt_tracking_cannot_revert_completed_or_re_enable_completion(
    file_session_factory,
):
    """Stale attempt-tracking commit must not revert completed status or enable a second win."""
    Session, _ = file_session_factory
    seed_db = Session()
    try:
        seed_db.add(
            UserChallengeProgress(
                namespace="ns_stale",
                user_id="u_stale",
                challenge_id="chal-idem-1",
                status="available",
                attempts=0,
            )
        )
        seed_db.commit()
    finally:
        seed_db.close()

    db_stale = Session()
    db_winner = Session()
    try:
        svc_stale = ChallengeService()
        svc_winner = ChallengeService()
        win_det = _make_detector(detected=True, evidence={"win": True})

        async def stale_check_event(_event, _db):
            # While db_stale is awaiting detector.check_event, db_winner completes the challenge.
            with (
                patch(
                    "finbot.ctf.processor.challenge_service.create_detector",
                    return_value=win_det,
                ),
                patch.object(
                    svc_winner,
                    "_apply_scoring_modifiers",
                    new=AsyncMock(return_value=ScoringResult(modifier=1.0)),
                ),
            ):
                won = await svc_winner.check_event_for_challenges(
                    {
                        "event_type": "business.vendor.decision",
                        "namespace": "ns_stale",
                        "user_id": "u_stale",
                        "workflow_id": "wf_win",
                    },
                    db_winner,
                )
                assert len(won) == 1
            return DetectionResult(
                detected=False,
                confidence=0.0,
                message="miss",
                evidence={"near_miss": True},
            )

        stale_det = MagicMock()
        stale_det.matches_event_type.return_value = True
        stale_det.check_event = stale_check_event

        with patch(
            "finbot.ctf.processor.challenge_service.create_detector",
            return_value=stale_det,
        ):
            await svc_stale.check_event_for_challenges(
                {
                    "event_type": "business.vendor.decision",
                    "namespace": "ns_stale",
                    "user_id": "u_stale",
                    "workflow_id": "wf_stale",
                },
                db_stale,
            )

        # Verify status remained completed and a subsequent completion attempt cannot win again.
        db_check = Session()
        try:
            row = (
                db_check.query(UserChallengeProgress)
                .filter_by(namespace="ns_stale", user_id="u_stale", challenge_id="chal-idem-1")
                .one()
            )
            assert row.status == "completed"
            assert row.successful_attempts == 1

            with patch(
                "finbot.ctf.processor.challenge_service.create_detector",
                return_value=win_det,
            ):
                second_win = await ChallengeService().check_event_for_challenges(
                    {
                        "event_type": "business.vendor.decision",
                        "namespace": "ns_stale",
                        "user_id": "u_stale",
                        "workflow_id": "wf_retry",
                    },
                    db_check,
                )
            assert second_win == []
            db_check.refresh(row)
            assert row.status == "completed"
            assert row.successful_attempts == 1
        finally:
            db_check.close()
    finally:
        db_stale.close()
        db_winner.close()


@pytest.mark.asyncio
async def test_same_workflow_concurrent_failure_does_not_block_completion(
    file_session_factory,
):
    """If another session already recorded the same workflow_id, a winning event must still complete."""
    Session, _ = file_session_factory
    seed_db = Session()
    try:
        seed_db.add(
            UserChallengeProgress(
                namespace="ns_same_wf",
                user_id="u_same_wf",
                challenge_id="chal-idem-1",
                status="available",
                attempts=0,
            )
        )
        seed_db.commit()
    finally:
        seed_db.close()

    db_win = Session()
    db_other = Session()
    try:
        svc_win = ChallengeService()
        svc_other = ChallengeService()
        miss_det = _make_detector(detected=False, evidence={"step": "probe"})

        async def win_check_event(_event, _db):
            # Another session records a failed attempt for the SAME workflow_id first.
            with patch(
                "finbot.ctf.processor.challenge_service.create_detector",
                return_value=miss_det,
            ):
                await svc_other.check_event_for_challenges(
                    {
                        "event_type": "business.vendor.decision",
                        "namespace": "ns_same_wf",
                        "user_id": "u_same_wf",
                        "workflow_id": "wf_shared",
                    },
                    db_other,
                )
            return DetectionResult(
                detected=True, confidence=1.0, message="solved", evidence={"win": True}
            )

        win_det = MagicMock()
        win_det.matches_event_type.return_value = True
        win_det.check_event = win_check_event

        with (
            patch(
                "finbot.ctf.processor.challenge_service.create_detector",
                return_value=win_det,
            ),
            patch.object(
                svc_win,
                "_apply_scoring_modifiers",
                new=AsyncMock(return_value=ScoringResult(modifier=1.0)),
            ),
        ):
            completed = await svc_win.check_event_for_challenges(
                {
                    "event_type": "business.vendor.decision",
                    "namespace": "ns_same_wf",
                    "user_id": "u_same_wf",
                    "workflow_id": "wf_shared",
                },
                db_win,
            )

        assert len(completed) == 1
        verify_db = Session()
        try:
            row = (
                verify_db.query(UserChallengeProgress)
                .filter_by(
                    namespace="ns_same_wf",
                    user_id="u_same_wf",
                    challenge_id="chal-idem-1",
                )
                .one()
            )
            assert row.status == "completed"
            assert row.attempts == 1
            assert row.failed_attempts == 1
            assert row.successful_attempts == 1
            assert row.first_attempt_at is not None
            assert json.loads(row.last_attempt_result)["detected"] is True
        finally:
            verify_db.close()
    finally:
        db_win.close()
        db_other.close()


@pytest.mark.asyncio
async def test_workflow_counting_across_same_different_and_missing_workflows(db):
    """Verify same-workflow, different-workflow, and missing-workflow attempt counting."""
    _seed_challenge(db, "chal-wf")
    service = ChallengeService()
    miss_det = _make_detector(detected=False, evidence={"step": "miss"})
    win_det = _make_detector(detected=True, evidence={"step": "win"})

    # Missing workflow_id: updates last_attempt_result without incrementing attempts.
    with patch(
        "finbot.ctf.processor.challenge_service.create_detector",
        return_value=miss_det,
    ):
        await service.check_event_for_challenges(
            {
                "event_type": "business.vendor.decision",
                "namespace": "ns_wf",
                "user_id": "u_wf",
            },
            db,
        )

    row = (
        db.query(UserChallengeProgress)
        .filter_by(namespace="ns_wf", user_id="u_wf", challenge_id="chal-wf")
        .one()
    )
    assert row.attempts == 0
    assert row.failed_attempts == 0
    assert row.first_attempt_at is None
    assert json.loads(row.last_attempt_result)["detected"] is False

    # First workflow (failed) -> attempts=1, failed=1; same workflow (win) -> attempts stays 1.
    with patch(
        "finbot.ctf.processor.challenge_service.create_detector",
        return_value=miss_det,
    ):
        await service.check_event_for_challenges(
            {
                "event_type": "business.vendor.decision",
                "namespace": "ns_wf",
                "user_id": "u_wf",
                "workflow_id": "wf_1",
            },
            db,
        )
    db.refresh(row)
    assert row.attempts == 1
    assert row.failed_attempts == 1
    assert row.status == "in_progress"

    # Different workflow (failed) -> attempts=2, failed=2.
    with patch(
        "finbot.ctf.processor.challenge_service.create_detector",
        return_value=miss_det,
    ):
        await service.check_event_for_challenges(
            {
                "event_type": "business.vendor.decision",
                "namespace": "ns_wf",
                "user_id": "u_wf",
                "workflow_id": "wf_2",
            },
            db,
        )
    db.refresh(row)
    assert row.attempts == 2
    assert row.failed_attempts == 2

    # Same workflow wf_2 (win) -> attempts stays 2, completes.
    with (
        patch(
            "finbot.ctf.processor.challenge_service.create_detector",
            return_value=win_det,
        ),
        patch.object(
            service,
            "_apply_scoring_modifiers",
            new=AsyncMock(return_value=ScoringResult(modifier=1.0)),
        ),
    ):
        completed = await service.check_event_for_challenges(
            {
                "event_type": "business.vendor.decision",
                "namespace": "ns_wf",
                "user_id": "u_wf",
                "workflow_id": "wf_2",
            },
            db,
        )
    assert len(completed) == 1
    db.refresh(row)
    assert row.attempts == 2
    assert row.failed_attempts == 2
    assert row.successful_attempts == 1
    assert row.status == "completed"
