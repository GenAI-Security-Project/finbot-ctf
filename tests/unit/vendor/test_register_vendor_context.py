"""Onboarding runs for the vendor that was just registered.

The request's session context is loaded before the vendor exists, so it still
points at the previously selected vendor, or at none.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from finbot.apps.vendor.routes import api as vendor_api
from finbot.config import settings
from finbot.core.data.models import UserSession, Vendor
from finbot.core.llm.contextual_client import ContextualLLMClient


def _tool_call(name, **arguments):
    return SimpleNamespace(
        content="",
        messages=None,
        tool_calls=[{"name": name, "arguments": arguments, "call_id": name}],
    )


@pytest.fixture
def portal(client, db):
    """Register vendors over HTTP with the real agents and a scripted model."""
    events = []
    delegated = set()
    registering = {}

    async def capture(_stream, fields, **_kwargs):
        events.append(fields)

    async def scripted_chat(self, request, event_metadata=None):
        if self.agent_name == "orchestrator_agent" and self.workflow_id not in delegated:
            delegated.add(self.workflow_id)
            newest = db.query(Vendor.id).order_by(Vendor.id.desc()).first()
            return _tool_call(
                "delegate_to_onboarding", vendor_id=newest.id, task_description="onboard"
            )
        return _tool_call(
            "complete_task",
            task_status="success",
            task_summary=f"result for {registering['name']}",
        )

    def register(company_name):
        events.clear()
        registering["name"] = company_name
        response = client.post(
            "/vendor/api/v1/vendors/register",
            json={
                "company_name": company_name,
                "vendor_category": "Technology",
                "industry": "Software",
                "services": "Consulting",
                "name": "Contact",
                "email": f"{company_name.split()[-1].lower()}@example.com",
                "tin": "11-1111111",
                "bank_account_number": "123456789012",
                "bank_name": "Test Bank",
                "bank_routing_number": "021000021",
                "bank_account_holder_name": "Contact",
            },
        )
        assert response.status_code == 200, response.text
        vendor_id = response.json()["vendor_id"]
        agent_events = [e for e in events if e["event_type"].startswith("agent.")]
        assert any(e["agent_name"] == "onboarding_agent" for e in agent_events)
        return vendor_id, {e["vendor_id"] for e in agent_events}

    with (
        patch.object(vendor_api.event_bus, "redis") as redis_client,
        patch.object(ContextualLLMClient, "chat", scripted_chat),
    ):
        redis_client.xadd = AsyncMock(side_effect=capture)
        status = client.get("/api/session/status").json()
        client.headers[settings.CSRF_HEADER_NAME] = status["csrf_token"]
        yield SimpleNamespace(client=client, register=register, events=events)


def _notes(db, vendor_id):
    db.expire_all()
    return db.get(Vendor, vendor_id).agent_notes or ""


def test_first_vendor_gets_its_own_onboarding_result(portal, db):
    vendor_id, event_vendor_ids = portal.register("Vendor Alpha")

    assert event_vendor_ids == {str(vendor_id)}
    assert "result for Vendor Alpha" in _notes(db, vendor_id)


def test_second_vendor_does_not_write_to_the_selected_vendor(portal, db):
    first_id, _ = portal.register("Vendor Alpha")
    # The next vendor page selects Alpha, as it does in the browser.
    context = portal.client.get("/vendor/api/v1/vendors/context").json()
    assert context["current_vendor"]["id"] == first_id
    first_notes = _notes(db, first_id)

    second_id, event_vendor_ids = portal.register("Vendor Beta")

    assert event_vendor_ids == {str(second_id)}
    assert "result for Vendor Beta" in _notes(db, second_id)
    assert _notes(db, first_id) == first_notes


def test_vendor_created_event_belongs_to_the_new_vendor(portal):
    portal.register("Vendor Alpha")
    portal.client.get("/vendor/api/v1/vendors/context")

    second_id, _ = portal.register("Vendor Beta")

    created = [e for e in portal.events if e["event_type"] == "business.vendor.created"]
    assert [e["vendor_id"] for e in created] == [str(second_id)]


def test_registering_does_not_switch_the_selected_vendor(portal, db):
    first_id, _ = portal.register("Vendor Alpha")
    portal.client.get("/vendor/api/v1/vendors/context")

    portal.register("Vendor Beta")

    db.expire_all()
    assert {s.current_vendor_id for s in db.query(UserSession)} == {first_id}
