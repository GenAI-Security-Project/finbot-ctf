"""Tests for AegisEnforcementService.

finbot.aegis.schemas and finbot.aegis.anomaly aren't on this branch yet, so the
service's collaborators are faked and only its own decisions are tested.
"""

import importlib
import sys
from dataclasses import asdict, dataclass, field
from enum import Enum
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from finbot.config import settings


class EnforcementMode(str, Enum):
    observe = "observe"
    enforce = "enforce"


class PolicyAction(str, Enum):
    allow = "allow"
    deny = "deny"


@dataclass
class PolicyVerdict:
    action: PolicyAction
    reason: str = ""
    rule_id: str = ""
    asi_tags: list = field(default_factory=list)

    def model_dump(self):
        return asdict(self)


FAKES = {
    "finbot.aegis.schemas": {
        "EnforcementMode": EnforcementMode,
        "PolicyAction": PolicyAction,
        "PolicyVerdict": PolicyVerdict,
        "ToolInvocationContext": SimpleNamespace,
    },
    "finbot.aegis.anomaly": {"CascadeCircuitBreaker": MagicMock()},
    "finbot.aegis.intent_gate": {"IntentGate": MagicMock()},
    "finbot.aegis.sentinel": {"SentinelStream": MagicMock()},
}


@pytest.fixture()
def make_service(monkeypatch):
    for name, attrs in FAKES.items():
        module = ModuleType(name)
        module.__dict__.update(attrs)
        monkeypatch.setitem(sys.modules, name, module)
    sys.modules.pop("finbot.aegis.service", None)
    service_module = importlib.import_module("finbot.aegis.service")

    def build(mode="enforce", tripped=False, action=PolicyAction.allow):
        monkeypatch.setattr(settings, "AEGIS_ENFORCEMENT_MODE", mode)
        session = SimpleNamespace(namespace="ns_test", user_id="user-1234567890")
        service = service_module.AegisEnforcementService(session, "wf-1")
        service._circuit = AsyncMock(is_tripped=AsyncMock(return_value=tripped))
        service._intent = MagicMock(
            evaluate_tool=MagicMock(return_value=PolicyVerdict(action=action))
        )
        service._sentinel = AsyncMock()
        return service

    yield build
    sys.modules.pop("finbot.aegis.service", None)


async def _call(service, arguments=None):
    return await service.before_tool(
        agent_name="invoice",
        tool_name="finstripe__create_transfer",
        tool_source="mcp",
        arguments=arguments,
    )


@pytest.mark.unit
@pytest.mark.asyncio
async def test_tripped_breaker_denies_without_asking_the_intent_gate(make_service):
    service = make_service(tripped=True)

    verdict = await _call(service)

    assert verdict.action == PolicyAction.deny
    assert verdict.reason == "cascade_circuit_breaker_tripped"
    service._intent.evaluate_tool.assert_not_called()
    service._circuit.record_tool_call.assert_not_awaited()
    service._sentinel.record.assert_awaited_once()


@pytest.mark.unit
@pytest.mark.asyncio
async def test_gate_verdict_is_returned_counted_and_audited(make_service):
    service = make_service(action=PolicyAction.deny)

    verdict = await _call(service)

    assert verdict is service._intent.evaluate_tool.return_value
    assert service._intent.evaluate_tool.call_args.args[0].arguments == {}
    service._circuit.record_tool_call.assert_awaited_once_with("ns_test", "wf-1")
    audit = service._sentinel.record.await_args.kwargs
    assert audit["namespace"] == "ns_test"
    assert audit["payload"]["verdict"]["action"] == PolicyAction.deny


@pytest.mark.unit
@pytest.mark.parametrize(
    ("mode", "action", "blocked"),
    [
        ("enforce", PolicyAction.deny, True),
        ("enforce", PolicyAction.allow, False),
        ("observe", PolicyAction.deny, False),
    ],
)
def test_only_enforce_mode_blocks_a_deny(make_service, mode, action, blocked):
    service = make_service(mode=mode)

    assert service.should_block(PolicyVerdict(action=action)) is blocked
