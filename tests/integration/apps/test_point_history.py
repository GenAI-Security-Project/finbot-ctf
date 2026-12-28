"""Dashboard point gains use the same player scope and modifiers as stats."""

from datetime import datetime
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from finbot.apps.ctf.routes.web import router
from finbot.core.auth.middleware import get_session_context
from finbot.core.data.database import get_db
from finbot.core.data.models import Badge, Challenge, UserBadge, UserChallengeProgress

pytestmark = pytest.mark.integration


@pytest.fixture
def dashboard(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'points.db'}")
    for model in (Challenge, Badge, UserChallengeProgress, UserBadge):
        model.__table__.create(engine)
    sessions = sessionmaker(engine)

    def database():
        with sessions() as db:
            yield db

    app = FastAPI()
    app.mount("/static", StaticFiles(directory="finbot/static"), name="static")
    app.include_router(router, prefix="/ctf")
    app.dependency_overrides[get_db] = database
    app.dependency_overrides[get_session_context] = lambda: SimpleNamespace(
        namespace="demo", user_id="player", email=None
    )
    try:
        with TestClient(app) as client:
            yield client, sessions
    finally:
        engine.dispose()


def test_empty_history(dashboard):
    client, _ = dashboard
    response = client.get("/ctf/dashboard")
    assert response.status_code == 200
    assert "No points earned yet" in response.text


def test_history_orders_gains_and_scopes_both_sources(dashboard):
    client, sessions = dashboard
    player = {"namespace": "demo", "user_id": "player"}
    with sessions.begin() as db:
        for i in range(6):
            definition = dict(
                id=str(i),
                category="demo",
                description="test",
                points=0 if i == 5 else 101,
            )
            db.add(
                Challenge(
                    **definition,
                    title=f"Task {i}",
                    difficulty="easy",
                    detector_class="Demo",
                )
            )
            db.add(Badge(**definition, title=f"Award {i}", evaluator_class="Demo"))
            owner = player.copy()
            if i == 2:
                owner["user_id"] = "another"
            if i == 3:
                owner["namespace"] = "elsewhere"
            db.add(
                UserChallengeProgress(
                    **owner,
                    challenge_id=str(i),
                    completed_at=datetime(2026, 1, i + 1),
                    status="available" if i == 4 else "completed",
                    points_modifier=0.5,
                )
            )
            if i in (0, 2, 3, 5):
                db.add(
                    UserBadge(
                        **owner, badge_id=str(i), earned_at=datetime(2026, 1, 1, 12)
                    )
                )

    response = client.get("/ctf/dashboard")
    assert response.status_code == 200
    html = response.text
    assert html.index("Task 1") < html.index("Award 0") < html.index("Task 0")
    assert "+50 pts" in html and "+51 pts" in html and "+101 pts" in html
    for excluded in (
        "Task 2",
        "Task 3",
        "Task 4",
        "Task 5",
        "Award 5",
        "Award 2",
        "Award 3",
    ):
        assert excluded not in html
