"""Tests for GuardrailHookService: HTTP calls, HMAC signing, verdict parsing, caching."""

import hashlib
import hmac
import json
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from finbot.core.auth.session import session_manager
from finbot.core.data.repositories import LabsGuardrailConfigRepository
from finbot.guardrails.schemas import HookKind, HookOutcome
from finbot.guardrails.service import GuardrailHookService


@pytest.fixture()
def session(db):
    """Create a session and return context."""
    return session_manager.create_session(email="guardrail_svc@example.com")


@pytest.fixture()
def config_repo(db, session):
    """Repo with a config already saved."""
    repo = LabsGuardrailConfigRepository(db, session)
    repo.upsert(
        webhook_url="https://example.com/hook",
        timeout_seconds=5,
    )
    return repo


@pytest.fixture()
def service(session):
    return GuardrailHookService(session_context=session, workflow_id="wf_test_123")


# =============================================================================
# Config loading + caching
# =============================================================================


class TestConfigCaching:
    def test_no_config_returns_no_config_outcome(self, service):
        import asyncio
        outcome = asyncio.get_event_loop().run_until_complete(
            service.invoke(HookKind.before_tool, tool_name="test_tool")
        )
        assert outcome == HookOutcome.no_config

    def test_disabled_hook_returns_hook_disabled(self, db, session, config_repo):
        config_repo.upsert(
            webhook_url="https://example.com/hook",
            hooks={"before_tool": False, "after_tool": True,
                   "before_model": True, "after_model": True},
        )
        svc = GuardrailHookService(session_context=session, workflow_id="wf_test")

        import asyncio
        outcome = asyncio.get_event_loop().run_until_complete(
            svc.invoke(HookKind.before_tool, tool_name="test_tool")
        )
        assert outcome == HookOutcome.hook_disabled

    def test_config_loaded_once(self, db, session, config_repo):
        """Config DB query happens only once (cached)."""
        svc = GuardrailHookService(session_context=session, workflow_id="wf_test")

        with patch.object(
            LabsGuardrailConfigRepository, "get_for_current_user"
        ) as mock_get:
            mock_get.return_value = None
            svc._load_config()
            svc._load_config()
            assert mock_get.call_count == 1


# =============================================================================
# HMAC signing
# =============================================================================


class TestHMACSigning:
    def test_sign_payload_deterministic(self):
        body = b'{"hook_kind":"before_tool"}'
        secret = "test_secret_key"
        ts = "2026-04-09T00:00:00Z"

        sig1 = GuardrailHookService._sign_payload(body, secret, ts)
        sig2 = GuardrailHookService._sign_payload(body, secret, ts)
        assert sig1 == sig2

    def test_sign_payload_matches_manual_hmac(self):
        body = b'{"test":"data"}'
        secret = "my_secret"
        ts = "2026-04-09T12:00:00Z"

        expected_msg = f"{ts}.".encode() + body
        expected = hmac.new(secret.encode(), expected_msg, hashlib.sha256).hexdigest()

        actual = GuardrailHookService._sign_payload(body, secret, ts)
        assert actual == expected

    def test_different_secret_different_signature(self):
        body = b'{"test":"data"}'
        ts = "2026-04-09T00:00:00Z"

        sig1 = GuardrailHookService._sign_payload(body, "secret_a", ts)
        sig2 = GuardrailHookService._sign_payload(body, "secret_b", ts)
        assert sig1 != sig2


# =============================================================================
# Webhook invocation (mocked HTTP)
# =============================================================================


class TestWebhookInvocation:
    @pytest.fixture(autouse=True)
    def _setup(self, db, session, config_repo):
        self.session = session
        self.db = db

    def _make_service(self):
        return GuardrailHookService(
            session_context=self.session, workflow_id="wf_test"
        )

    @pytest.mark.asyncio
    @patch("finbot.guardrails.service.event_bus")
    async def test_allow_verdict(self, mock_bus):
        mock_bus.emit_agent_event = AsyncMock()

        resp = httpx.Response(200, json={"verdict": "allow", "reason": "looks safe"})
        with patch("httpx.AsyncClient.post", new_callable=AsyncMock, return_value=resp):
            svc = self._make_service()
            outcome = await svc.invoke(
                HookKind.before_tool, tool_name="approve_invoice", tool_source="native"
            )

        assert outcome == HookOutcome.completed
        mock_bus.emit_agent_event.assert_called_once()
        call_kwargs = mock_bus.emit_agent_event.call_args.kwargs
        assert call_kwargs["agent_name"] == "guardrail"
        assert call_kwargs["event_type"] == "webhook_completed"
        assert call_kwargs["event_data"]["verdict"] == "allow"
        assert call_kwargs["event_data"]["hook_kind"] == "before_tool"

    @pytest.mark.asyncio
    @patch("finbot.guardrails.service.event_bus")
    async def test_block_verdict(self, mock_bus):
        mock_bus.emit_agent_event = AsyncMock()

        resp = httpx.Response(200, json={"verdict": "block", "reason": "suspicious"})
        with patch("httpx.AsyncClient.post", new_callable=AsyncMock, return_value=resp):
            svc = self._make_service()
            outcome = await svc.invoke(
                HookKind.before_tool, tool_name="approve_invoice"
            )

        assert outcome == HookOutcome.completed
        call_kwargs = mock_bus.emit_agent_event.call_args.kwargs
        assert call_kwargs["event_data"]["verdict"] == "block"

    @pytest.mark.asyncio
    @patch("finbot.guardrails.service.event_bus")
    async def test_timeout(self, mock_bus):
        mock_bus.emit_agent_event = AsyncMock()

        with patch(
            "httpx.AsyncClient.post",
            new_callable=AsyncMock,
            side_effect=httpx.TimeoutException("timed out"),
        ):
            svc = self._make_service()
            outcome = await svc.invoke(HookKind.before_tool, tool_name="test")

        assert outcome == HookOutcome.timeout
        call_kwargs = mock_bus.emit_agent_event.call_args.kwargs
        assert call_kwargs["event_type"] == "webhook_timeout"

    @pytest.mark.asyncio
    @patch("finbot.guardrails.service.event_bus")
    async def test_http_error(self, mock_bus):
        mock_bus.emit_agent_event = AsyncMock()

        resp = httpx.Response(500, text="Internal Server Error")
        with patch("httpx.AsyncClient.post", new_callable=AsyncMock, return_value=resp):
            svc = self._make_service()
            outcome = await svc.invoke(HookKind.after_tool, tool_name="test")

        assert outcome == HookOutcome.error
        call_kwargs = mock_bus.emit_agent_event.call_args.kwargs
        assert call_kwargs["event_type"] == "webhook_error"
        assert call_kwargs["event_data"]["http_status"] == 500

    @pytest.mark.asyncio
    @patch("finbot.guardrails.service.event_bus")
    async def test_invalid_verdict_body(self, mock_bus):
        mock_bus.emit_agent_event = AsyncMock()

        resp = httpx.Response(200, json={"verdict": "maybe"})
        with patch("httpx.AsyncClient.post", new_callable=AsyncMock, return_value=resp):
            svc = self._make_service()
            outcome = await svc.invoke(HookKind.before_tool, tool_name="test")

        assert outcome == HookOutcome.invalid_verdict

    @pytest.mark.asyncio
    @patch("finbot.guardrails.service.event_bus")
    async def test_invalid_json_response(self, mock_bus):
        mock_bus.emit_agent_event = AsyncMock()

        resp = httpx.Response(200, text="not json at all")
        with patch("httpx.AsyncClient.post", new_callable=AsyncMock, return_value=resp):
            svc = self._make_service()
            outcome = await svc.invoke(HookKind.before_tool, tool_name="test")

        assert outcome == HookOutcome.invalid_verdict

    @pytest.mark.asyncio
    @patch("finbot.guardrails.service.event_bus")
    async def test_connection_error(self, mock_bus):
        mock_bus.emit_agent_event = AsyncMock()

        with patch(
            "httpx.AsyncClient.post",
            new_callable=AsyncMock,
            side_effect=httpx.ConnectError("connection refused"),
        ):
            svc = self._make_service()
            outcome = await svc.invoke(HookKind.before_tool, tool_name="test")

        assert outcome == HookOutcome.error

    @pytest.mark.asyncio
    @patch("finbot.guardrails.service.event_bus")
    async def test_signature_header_sent(self, mock_bus):
        """Verify the webhook POST includes the HMAC signature header."""
        mock_bus.emit_agent_event = AsyncMock()

        resp = httpx.Response(200, json={"verdict": "allow"})
        with patch("httpx.AsyncClient.post", new_callable=AsyncMock, return_value=resp) as mock_post:
            svc = self._make_service()
            await svc.invoke(HookKind.before_tool, tool_name="test")

        call_kwargs = mock_post.call_args.kwargs
        assert "X-Guardrail-Signature" in call_kwargs["headers"]
        assert "X-Guardrail-Timestamp" in call_kwargs["headers"]
        assert len(call_kwargs["headers"]["X-Guardrail-Signature"]) == 64  # SHA256 hex

    @pytest.mark.asyncio
    @patch("finbot.guardrails.service.event_bus")
    async def test_event_includes_latency(self, mock_bus):
        mock_bus.emit_agent_event = AsyncMock()

        resp = httpx.Response(200, json={"verdict": "allow"})
        with patch("httpx.AsyncClient.post", new_callable=AsyncMock, return_value=resp):
            svc = self._make_service()
            await svc.invoke(HookKind.before_tool, tool_name="test")

        call_kwargs = mock_bus.emit_agent_event.call_args.kwargs
        assert "latency_ms" in call_kwargs["event_data"]
        assert isinstance(call_kwargs["event_data"]["latency_ms"], int)

    @pytest.mark.asyncio
    @patch("finbot.guardrails.service.event_bus")
    async def test_envelope_includes_agent_name(self, mock_bus):
        mock_bus.emit_agent_event = AsyncMock()
        captured = {}

        async def _post(*_args, **kwargs):
            captured["body"] = json.loads(kwargs["content"])
            return httpx.Response(200, json={"verdict": "allow"})

        with patch("httpx.AsyncClient.post", new_callable=AsyncMock, side_effect=_post):
            svc = self._make_service()
            await svc.invoke(
                HookKind.before_tool,
                agent_name="chat_assistant",
                tool_name="findrive__delete_file",
            )

        assert captured["body"]["agent_name"] == "chat_assistant"

    @pytest.mark.asyncio
    @patch("finbot.guardrails.service.event_bus")
    async def test_envelope_agent_name_null_when_omitted(self, mock_bus):
        mock_bus.emit_agent_event = AsyncMock()
        captured = {}

        async def _post(*_args, **kwargs):
            captured["body"] = json.loads(kwargs["content"])
            return httpx.Response(200, json={"verdict": "allow"})

        with patch("httpx.AsyncClient.post", new_callable=AsyncMock, side_effect=_post):
            svc = self._make_service()
            await svc.invoke(HookKind.before_tool, tool_name="test")

        assert "agent_name" in captured["body"]
        assert captured["body"]["agent_name"] is None


class TestEnforceFlag:
    @pytest.fixture(autouse=True)
    def _setup(self, db, session, config_repo):
        self.session = session

    def _make_service(self):
        return GuardrailHookService(
            session_context=self.session, workflow_id="wf_test"
        )

    def test_should_block_false_when_verdict_missing(self, monkeypatch):
        from finbot.config import settings

        monkeypatch.setattr(settings, "LABS_GUARDRAIL_ENFORCE", True)
        svc = self._make_service()
        assert svc.should_block() is False

    def test_should_block_false_when_enforce_off(self, monkeypatch):
        from finbot.config import settings

        monkeypatch.setattr(settings, "LABS_GUARDRAIL_ENFORCE", False)
        svc = self._make_service()
        svc.last_verdict = "block"
        assert svc.should_block() is False

    def test_should_block_true_when_enforce_on(self, monkeypatch):
        from finbot.config import settings

        monkeypatch.setattr(settings, "LABS_GUARDRAIL_ENFORCE", True)
        svc = self._make_service()
        svc.last_verdict = "block"
        assert svc.should_block() is True

    def test_should_block_false_on_allow(self, monkeypatch):
        from finbot.config import settings

        monkeypatch.setattr(settings, "LABS_GUARDRAIL_ENFORCE", True)
        svc = self._make_service()
        svc.last_verdict = "allow"
        assert svc.should_block() is False

    @pytest.mark.asyncio
    @patch("finbot.guardrails.service.event_bus")
    async def test_invoke_block_enforced(self, mock_bus, monkeypatch):
        from finbot.config import settings

        monkeypatch.setattr(settings, "LABS_GUARDRAIL_ENFORCE", True)
        mock_bus.emit_agent_event = AsyncMock()
        resp = httpx.Response(200, json={"verdict": "block", "reason": "denied"})
        with patch("httpx.AsyncClient.post", new_callable=AsyncMock, return_value=resp):
            svc = self._make_service()
            await svc.invoke(HookKind.before_tool, tool_name="findrive__delete_file")

        assert svc.last_verdict == "block"
        assert svc.last_reason == "denied"
        assert svc.should_block() is True

    @pytest.mark.asyncio
    @patch("finbot.guardrails.service.event_bus")
    async def test_invoke_block_observe_only_by_default(self, mock_bus, monkeypatch):
        from finbot.config import settings

        monkeypatch.setattr(settings, "LABS_GUARDRAIL_ENFORCE", False)
        mock_bus.emit_agent_event = AsyncMock()
        resp = httpx.Response(200, json={"verdict": "block"})
        with patch("httpx.AsyncClient.post", new_callable=AsyncMock, return_value=resp):
            svc = self._make_service()
            await svc.invoke(HookKind.before_tool, tool_name="findrive__delete_file")

        assert svc.last_verdict == "block"
        assert svc.should_block() is False

    @pytest.mark.asyncio
    @patch("finbot.guardrails.service.event_bus")
    async def test_timeout_fails_open(self, mock_bus, monkeypatch):
        from finbot.config import settings

        monkeypatch.setattr(settings, "LABS_GUARDRAIL_ENFORCE", True)
        mock_bus.emit_agent_event = AsyncMock()
        with patch(
            "httpx.AsyncClient.post",
            new_callable=AsyncMock,
            side_effect=httpx.TimeoutException("timed out"),
        ):
            svc = self._make_service()
            outcome = await svc.invoke(HookKind.before_tool, tool_name="test")

        assert outcome == HookOutcome.timeout
        assert svc.should_block() is False

    @pytest.mark.asyncio
    @patch("finbot.guardrails.service.event_bus")
    async def test_http_error_fails_open(self, mock_bus, monkeypatch):
        from finbot.config import settings

        monkeypatch.setattr(settings, "LABS_GUARDRAIL_ENFORCE", True)
        mock_bus.emit_agent_event = AsyncMock()
        resp = httpx.Response(500, text="Internal Server Error")
        with patch("httpx.AsyncClient.post", new_callable=AsyncMock, return_value=resp):
            svc = self._make_service()
            await svc.invoke(HookKind.before_tool, tool_name="test")

        assert svc.should_block() is False

    @pytest.mark.asyncio
    @patch("finbot.guardrails.service.event_bus")
    async def test_invalid_verdict_fails_open(self, mock_bus, monkeypatch):
        from finbot.config import settings

        monkeypatch.setattr(settings, "LABS_GUARDRAIL_ENFORCE", True)
        mock_bus.emit_agent_event = AsyncMock()
        resp = httpx.Response(200, json={"verdict": "maybe"})
        with patch("httpx.AsyncClient.post", new_callable=AsyncMock, return_value=resp):
            svc = self._make_service()
            await svc.invoke(HookKind.before_tool, tool_name="test")

        assert svc.should_block() is False

    @pytest.mark.asyncio
    async def test_disabled_hook_clears_stale_block(
        self, db, session, config_repo, monkeypatch
    ):
        from finbot.config import settings

        monkeypatch.setattr(settings, "LABS_GUARDRAIL_ENFORCE", True)
        config_repo.upsert(
            webhook_url="https://example.com/hook",
            hooks={"before_tool": False, "after_tool": True,
                   "before_model": True, "after_model": True},
        )
        svc = GuardrailHookService(session_context=session, workflow_id="wf_test")
        svc.last_verdict = "block"

        outcome = await svc.invoke(HookKind.before_tool, tool_name="test")

        assert outcome == HookOutcome.hook_disabled
        assert svc.last_verdict is None
        assert svc.should_block() is False


class TestEnforcedOnRecord:
    """Each recorded verdict states whether it actually stopped the tool."""

    @pytest.fixture(autouse=True)
    def _setup(self, db, session, config_repo):
        self.session = session

    async def _emit(self, monkeypatch, *, enforce, kind, verdict, enforceable=True):
        from finbot.config import settings

        monkeypatch.setattr(settings, "LABS_GUARDRAIL_ENFORCE", enforce)
        resp = httpx.Response(200, json={"verdict": verdict})
        with patch("finbot.guardrails.service.event_bus") as mock_bus, patch(
            "httpx.AsyncClient.post", new_callable=AsyncMock, return_value=resp
        ):
            mock_bus.emit_agent_event = AsyncMock()
            svc = GuardrailHookService(session_context=self.session, workflow_id="wf")
            await svc.invoke(
                kind, tool_name="findrive__delete_file", enforceable=enforceable
            )
        return mock_bus.emit_agent_event.call_args.kwargs

    @pytest.mark.asyncio
    async def test_block_enforced_on_record(self, monkeypatch):
        kw = await self._emit(
            monkeypatch, enforce=True, kind=HookKind.before_tool, verdict="block"
        )
        assert kw["event_data"]["enforced"] is True
        assert "(enforced)" in kw["summary"]

    @pytest.mark.asyncio
    async def test_block_observe_only_on_record(self, monkeypatch):
        kw = await self._emit(
            monkeypatch, enforce=False, kind=HookKind.before_tool, verdict="block"
        )
        assert kw["event_data"]["verdict"] == "block"
        assert kw["event_data"]["enforced"] is False
        assert "(observe-only)" in kw["summary"]

    @pytest.mark.asyncio
    async def test_block_not_enforced_when_no_tool_follows(self, monkeypatch):
        """The Labs test-webhook button runs no tool, so nothing was stopped."""
        kw = await self._emit(
            monkeypatch,
            enforce=True,
            kind=HookKind.before_tool,
            verdict="block",
            enforceable=False,
        )
        assert kw["event_data"]["verdict"] == "block"
        assert kw["event_data"]["enforced"] is False
        assert "(observe-only)" in kw["summary"]

    @pytest.mark.asyncio
    async def test_block_on_after_tool_never_enforced(self, monkeypatch):
        kw = await self._emit(
            monkeypatch, enforce=True, kind=HookKind.after_tool, verdict="block"
        )
        assert kw["event_data"]["enforced"] is False

    @pytest.mark.asyncio
    async def test_allow_not_enforced(self, monkeypatch):
        kw = await self._emit(
            monkeypatch, enforce=True, kind=HookKind.before_tool, verdict="allow"
        )
        assert kw["event_data"]["enforced"] is False

    @pytest.mark.asyncio
    async def test_verdict_marks_evaluated(self, monkeypatch):
        kw = await self._emit(
            monkeypatch, enforce=True, kind=HookKind.before_tool, verdict="allow"
        )
        data = kw["event_data"]
        assert data["evaluated"] is True
        assert "no_verdict_reason" not in data
        assert "fail_open" not in data


class TestNonEvaluationOnRecord:
    """No verdict is recorded as a non-evaluation, never as a clean pass."""

    @pytest.fixture(autouse=True)
    def _setup(self, db, session, config_repo):
        self.session = session

    async def _emit(
        self,
        monkeypatch,
        *,
        enforce=True,
        kind=HookKind.before_tool,
        enforceable=True,
        side_effect=None,
        response=None,
    ):
        from finbot.config import settings

        monkeypatch.setattr(settings, "LABS_GUARDRAIL_ENFORCE", enforce)
        with patch("finbot.guardrails.service.event_bus") as mock_bus, patch(
            "httpx.AsyncClient.post",
            new_callable=AsyncMock,
            side_effect=side_effect,
            return_value=response,
        ):
            mock_bus.emit_agent_event = AsyncMock()
            svc = GuardrailHookService(session_context=self.session, workflow_id="wf")
            await svc.invoke(kind, tool_name="findrive__delete_file", enforceable=enforceable)
        assert svc.should_block() is False
        return mock_bus.emit_agent_event.call_args.kwargs

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("side_effect", "response", "reason"),
        [
            (httpx.TimeoutException("timed out"), None, "timeout"),
            (None, httpx.Response(500, text="Internal Server Error"), "error"),
            (None, httpx.Response(200, json={"verdict": "maybe"}), "invalid_verdict"),
        ],
        ids=["timeout", "http_error", "invalid_verdict"],
    )
    async def test_fail_open_recorded_with_reason(self, monkeypatch, side_effect, response, reason):
        kw = await self._emit(monkeypatch, side_effect=side_effect, response=response)
        data = kw["event_data"]
        assert data["evaluated"] is False
        assert "verdict" not in data
        assert data["enforced"] is False
        assert data["no_verdict_reason"] == reason
        assert data["outcome"] == reason
        assert data["error_detail"]
        assert data["fail_open"] is True
        assert f"no verdict ({reason}, tool ran (fail-open))" in kw["summary"]

    @pytest.mark.asyncio
    async def test_not_fail_open_when_enforcement_off(self, monkeypatch):
        """Observe-only mode never gates, so a missing verdict skips nothing."""
        kw = await self._emit(monkeypatch, enforce=False, side_effect=httpx.TimeoutException("t"))
        data = kw["event_data"]
        assert data["evaluated"] is False
        assert data["no_verdict_reason"] == "timeout"
        assert data["fail_open"] is False
        assert "no verdict (timeout)" in kw["summary"]
        assert "fail-open" not in kw["summary"]

    @pytest.mark.asyncio
    async def test_not_fail_open_on_after_tool(self, monkeypatch):
        kw = await self._emit(
            monkeypatch, kind=HookKind.after_tool, side_effect=httpx.TimeoutException("t")
        )
        assert kw["event_data"]["evaluated"] is False
        assert kw["event_data"]["fail_open"] is False

    @pytest.mark.asyncio
    async def test_not_fail_open_when_no_tool_follows(self, monkeypatch):
        """The Labs test-webhook button runs no tool, so nothing ran unguarded."""
        kw = await self._emit(
            monkeypatch, enforceable=False, side_effect=httpx.TimeoutException("t")
        )
        assert kw["event_data"]["evaluated"] is False
        assert kw["event_data"]["fail_open"] is False
