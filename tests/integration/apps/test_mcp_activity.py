"""Integration tests for the admin MCP activity log API."""

from datetime import datetime
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from finbot.apps.admin.routes.api import router
from finbot.core.auth.middleware import get_session_context
from finbot.core.data.models import MCPActivityLog

pytestmark = pytest.mark.integration
ACTIVITY = "/admin/api/v1/mcp/activity"


@pytest.fixture
def activity_client(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'activity.db'}")
    sessions = sessionmaker(engine)
    monkeypatch.setattr("finbot.core.data.database.SessionLocal", sessions)
    app = FastAPI()
    app.include_router(router, prefix="/admin")
    app.dependency_overrides[get_session_context] = lambda: SimpleNamespace(
        namespace="demo"
    )
    try:
        MCPActivityLog.__table__.create(engine)
        with sessions.begin() as db:
            for namespace, server, workflow, second in [
                ("demo", "finmail", "first", 2),
                ("demo", "finmail", "first", 2),
                ("demo", "findrive", "first", 3),
                ("demo", "finmail", "second", 1),
                ("other", "finmail", "first", 4),
            ]:
                db.add(
                    MCPActivityLog(
                        namespace=namespace,
                        server_type=server,
                        workflow_id=workflow,
                        direction="request",
                        method="tools/call",
                        tool_name="list",
                        created_at=datetime(2026, 1, 1, 0, 0, second),
                    )
                )
        with TestClient(app) as client:
            yield client
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    "filters, expected_ids",
    [
        ({}, [3, 2, 1, 4]),
        ({"server_type": "finmail"}, [2, 1, 4]),
        ({"workflow_id": "first"}, [3, 2, 1]),
        ({"workflow_id": "missing"}, []),
        ({"server_type": "findrive", "workflow_id": "second"}, []),
    ],
)
def test_activity_filters(activity_client, filters, expected_ids):
    response = activity_client.get(ACTIVITY, params=filters)
    assert response.status_code == 200
    data = response.json()
    assert data["total_count"] == len(expected_ids)
    assert [entry["id"] for entry in data["entries"]] == expected_ids


def test_simultaneous_calls_on_separate_pages(activity_client):
    filters = {"server_type": "finmail", "workflow_id": "first", "limit": 1}
    for offset, expected_id in enumerate([2, 1]):
        response = activity_client.get(ACTIVITY, params={**filters, "offset": offset})
        assert response.status_code == 200
        data = response.json()
        assert data["total_count"] == 2
        (entry,) = data["entries"]
        assert entry["id"] == expected_id
        assert entry["server_type"] == "finmail"
        assert entry["direction"] == "request"
        assert entry["method"] == "tools/call"
        assert entry["tool_name"] == "list"
        assert entry["created_at"].startswith("2026-01-01T00:00:02")
