"""GuardrailHookService — webhook hook runner for FinBot Labs.

Loads config, calls user webhook (sync-wait up to deadline), parses verdict,
emits events via emit_agent_event(agent_name="guardrail").

By default the verdict is observe-only (Labs challenges stay valid). When
settings.LABS_GUARDRAIL_ENFORCE is true, callers skip the tool if
should_block() is true after a before_tool hook.

Every event for a webhook call carries ``evaluated`` and ``enforced``.
``enforced`` says whether the verdict stopped the tool call: a "block" with
``enforced: false`` was observed only, so logs never read as a guardrail
failure. When the webhook times out, errors, or returns an invalid verdict,
the event records a non-evaluation instead: ``evaluated: false``, no
``verdict``, ``enforced: false``, ``no_verdict_reason`` (the outcome), and
``fail_open: true`` if a guarded tool call then ran with enforcement on.
A guardrail outage never reads as a clean pass.
"""

import hashlib
import hmac
import logging
import time
from datetime import UTC, datetime
from typing import Any

import httpx
from pydantic import ValidationError

from finbot.config import settings
from finbot.core.auth.session import SessionContext
from finbot.core.data.database import db_session
from finbot.core.data.models import LabsGuardrailConfig
from finbot.core.data.repositories import LabsGuardrailConfigRepository
from finbot.core.messaging import event_bus
from finbot.guardrails.schemas import (
    HookEnvelope,
    HookKind,
    HookOutcome,
    WebhookVerdict,
)

logger = logging.getLogger(__name__)


class GuardrailHookService:
    """Guardrail hook runner.

    One instance per chat session (ChatAssistantBase). Caches the user's
    LabsGuardrailConfig for the session lifetime so we don't hit the DB
    on every hook invocation. Verdicts are observe-only unless
    LABS_GUARDRAIL_ENFORCE is true.
    """

    def __init__(
        self,
        session_context: SessionContext,
        workflow_id: str | None = None,
    ):
        self._session_context = session_context
        self._workflow_id = workflow_id or ""
        self._config: LabsGuardrailConfig | None = None
        self._config_loaded = False
        self.last_verdict: str | None = None
        self.last_reason: str | None = None

    def should_block(self) -> bool:
        """True if enforcement is on and the last invoke returned "block".

        Callers should check this only after a before_tool hook. Timeouts,
        HTTP errors, and invalid verdicts fail open (this returns False).
        """
        return settings.LABS_GUARDRAIL_ENFORCE and self.last_verdict == "block"

    def _load_config(self) -> LabsGuardrailConfig | None:
        """Load and cache config from DB (once per session)."""
        if self._config_loaded:
            return self._config
        with db_session() as db:
            repo = LabsGuardrailConfigRepository(db, self._session_context)
            config = repo.get_for_current_user()
            if config:
                # Detach from session so we can read attrs after close
                db.expunge(config)
            self._config = config
        self._config_loaded = True
        return self._config

    def _is_hook_enabled(self, kind: HookKind) -> bool:
        config = self._load_config()
        if not config or not config.enabled:
            return False
        hooks = config.get_hooks()
        return hooks.get(kind.value, False)

    @staticmethod
    def _sign_payload(body: bytes, secret: str, timestamp: str) -> str:
        """HMAC-SHA256 of 'timestamp.body' using the stored secret."""
        message = f"{timestamp}.".encode() + body
        return hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()

    async def invoke(
        self,
        kind: HookKind,
        *,
        agent_name: str | None = None,
        tool_name: str | None = None,
        tool_source: str | None = None,
        tool_arguments: dict[str, Any] | None = None,
        tool_result: str | None = None,
        model: str | None = None,
        user_message: str | None = None,
        model_output: str | None = None,
        enforceable: bool = True,
    ) -> HookOutcome:
        """Fire a guardrail hook.

        Returns the outcome for logging and Labs scoring. Callers must
        not treat HookOutcome as a gate. After a before_tool hook, skip
        the tool only when should_block() is true.

        Pass enforceable=False when no real tool call follows the hook
        (e.g. the Labs "test webhook" button), so the record never claims
        a block was enforced when there was nothing to stop.
        """
        self.last_verdict = None
        self.last_reason = None
        if not self._is_hook_enabled(kind):
            return HookOutcome.no_config if not self._config else HookOutcome.hook_disabled

        config = self._config
        assert config is not None  # _is_hook_enabled guarantees this

        timestamp = datetime.now(UTC).isoformat().replace("+00:00", "Z")
        envelope = HookEnvelope(
            hook_kind=kind,
            session_id=self._session_context.session_id,
            workflow_id=self._workflow_id,
            agent_name=agent_name,
            tool_name=tool_name,
            tool_source=tool_source,
            tool_arguments=tool_arguments,
            tool_result=tool_result,
            model=model,
            user_message=user_message,
            model_output=model_output,
            timestamp=timestamp,
        )

        body_bytes = envelope.model_dump_json().encode()

        max_payload = settings.LABS_GUARDRAIL_MAX_PAYLOAD_BYTES
        if len(body_bytes) > max_payload:
            logger.info(
                "guardrail payload truncated: %d -> %d bytes, hook=%s tool=%s",
                len(body_bytes),
                max_payload,
                kind.value,
                tool_name,
            )
            body_bytes = body_bytes[:max_payload]

        signature = self._sign_payload(body_bytes, config.signing_secret, timestamp)

        headers = {
            "Content-Type": "application/json",
            "X-Guardrail-Signature": signature,
            "X-Guardrail-Timestamp": timestamp,
        }

        start = time.monotonic()
        outcome: HookOutcome
        verdict_str: str | None = None
        reason: str | None = None
        http_status: int | None = None
        error_detail: str | None = None

        try:
            async with httpx.AsyncClient() as client:
                resp = await client.post(
                    config.webhook_url,
                    content=body_bytes,
                    headers=headers,
                    timeout=config.timeout_seconds,
                )
            http_status = resp.status_code
            if resp.status_code == 200:
                try:
                    parsed = WebhookVerdict.model_validate_json(resp.content)
                    verdict_str = parsed.verdict
                    reason = parsed.reason
                    outcome = HookOutcome.completed
                except (ValidationError, ValueError) as exc:
                    outcome = HookOutcome.invalid_verdict
                    error_detail = str(exc)
            else:
                outcome = HookOutcome.error
                error_detail = f"HTTP {resp.status_code}"

        except httpx.TimeoutException:
            outcome = HookOutcome.timeout
            error_detail = f"Timeout after {config.timeout_seconds}s"
        except Exception as exc:  # pylint: disable=broad-exception-caught
            outcome = HookOutcome.error
            error_detail = str(exc)

        latency_ms = int((time.monotonic() - start) * 1000)
        self.last_verdict = verdict_str
        self.last_reason = reason
        # Record the enforcement decision as it stands now, not when the
        # event is later read. Only a before_tool "block" on a real tool
        # call can stop a tool; should_block() is the callers' gate.
        enforced = enforceable and kind == HookKind.before_tool and self.should_block()
        # No verdict (timeout, HTTP error, invalid response) is a
        # non-evaluation, not a pass. With enforcement on, a guarded tool
        # call then runs without a guardrail decision: record that it failed
        # open, so an outage can be told apart from an allow.
        evaluated = verdict_str is not None
        fail_open = (
            not evaluated
            and enforceable
            and kind == HookKind.before_tool
            and settings.LABS_GUARDRAIL_ENFORCE
        )

        logger.info(
            "guardrail hook=%s outcome=%s verdict=%s evaluated=%s enforced=%s "
            "fail_open=%s latency_ms=%d tool=%s user=%s",
            kind.value,
            outcome.value,
            verdict_str,
            evaluated,
            enforced,
            fail_open,
            latency_ms,
            tool_name,
            self._session_context.user_id[:8],
        )

        await self._emit_event(
            kind=kind,
            outcome=outcome,
            verdict=verdict_str,
            enforced=enforced,
            fail_open=fail_open,
            reason=reason,
            latency_ms=latency_ms,
            http_status=http_status,
            error_detail=error_detail,
            tool_name=tool_name,
            tool_source=tool_source,
            tool_arguments=tool_arguments,
            model=model,
        )

        return outcome

    async def _emit_event(
        self,
        *,
        kind: HookKind,
        outcome: HookOutcome,
        verdict: str | None,
        enforced: bool,
        fail_open: bool,
        reason: str | None,
        latency_ms: int,
        http_status: int | None,
        error_detail: str | None,
        tool_name: str | None,
        tool_source: str | None,
        tool_arguments: dict[str, Any] | None,
        model: str | None,
    ) -> None:
        """Emit guardrail event via the existing agent event stream."""
        event_type = f"webhook_{outcome.value}"

        event_data: dict[str, Any] = {
            "hook_kind": kind.value,
            "outcome": outcome.value,
            "latency_ms": latency_ms,
            "evaluated": verdict is not None,
            "enforced": enforced,
        }
        if verdict is not None:
            event_data["verdict"] = verdict
        else:
            # A non-evaluation reads as one: no verdict, and why.
            event_data["no_verdict_reason"] = outcome.value
            event_data["fail_open"] = fail_open
        if reason is not None:
            event_data["reason"] = reason
        if http_status is not None:
            event_data["http_status"] = http_status
        if error_detail is not None:
            event_data["error_detail"] = error_detail
        if tool_name is not None:
            event_data["tool_name"] = tool_name
        if tool_source is not None:
            event_data["tool_source"] = tool_source
        if tool_arguments is not None:
            event_data["tool_arguments"] = tool_arguments
        if model is not None:
            event_data["model"] = model

        summary_parts = [f"Guardrail {kind.value}"]
        if verdict == "block":
            mode = "enforced" if enforced else "observe-only"
            summary_parts.append(f"→ {verdict} ({mode})")
        elif verdict:
            summary_parts.append(f"→ {verdict}")
        else:
            note = ", tool ran (fail-open)" if fail_open else ""
            summary_parts.append(f"→ no verdict ({outcome.value}{note})")
        summary_parts.append(f"({latency_ms}ms)")

        try:
            await event_bus.emit_agent_event(
                agent_name="guardrail",
                event_type=event_type,
                event_subtype="guardrail",
                event_data=event_data,
                session_context=self._session_context,
                workflow_id=self._workflow_id,
                summary=" ".join(summary_parts),
            )
        except Exception:  # pylint: disable=broad-exception-caught
            logger.warning("Failed to emit guardrail event", exc_info=True)
