"""Unit tests for finbot/core/email (base, factory, console, resend_client)."""

import logging
from unittest.mock import MagicMock

import pytest

from finbot.core.email.base import EmailService
from finbot.core.email.console import ConsoleEmailService
from finbot.core.email.factory import get_email_service
from finbot.core.email.resend_client import ResendEmailService

pytestmark = [pytest.mark.unit, pytest.mark.asyncio]


class _IncompleteEmailService(EmailService):
    """Minimal subclass used to verify the abstract base fallback raises."""

    async def send_magic_link(self, to_email: str, magic_link: str) -> bool:
        return await super().send_magic_link(to_email, magic_link)


class TestEmailServiceBase:
    """Tests for EmailService abstract base class."""

    async def test_cannot_instantiate_abstract_base(self):
        with pytest.raises(TypeError):
            EmailService()  # type: ignore[abstract]

    async def test_super_send_magic_link_raises_not_implemented(self):
        service = _IncompleteEmailService()
        with pytest.raises(NotImplementedError):
            await service.send_magic_link("user@example.com", "https://example.com/verify")


class TestEmailServiceFactory:
    """Tests for get_email_service factory."""

    @pytest.mark.parametrize("provider", ["console", "unknown", ""])
    async def test_returns_console_service_by_default(self, monkeypatch, provider):
        monkeypatch.setattr("finbot.core.email.factory.settings.EMAIL_PROVIDER", provider)
        service = get_email_service()
        assert isinstance(service, ConsoleEmailService)

    async def test_returns_resend_service_when_configured(self, monkeypatch):
        monkeypatch.setattr("finbot.core.email.factory.settings.EMAIL_PROVIDER", "resend")
        service = get_email_service()
        assert isinstance(service, ResendEmailService)


class TestConsoleEmailService:
    """Tests for ConsoleEmailService."""

    async def test_send_magic_link_prints_details_and_returns_true(self, capsys):
        service = ConsoleEmailService()
        link = "https://owasp-finbot-ctf.org/auth/verify?token=abc123"

        sent = await service.send_magic_link("alice@example.com", link)

        captured = capsys.readouterr()
        assert sent is True
        assert "To: alice@example.com" in captured.out
        assert "Subject: Sign in to OWASP ASI FinBot CTF" in captured.out
        assert link in captured.out


class TestResendEmailService:
    """Tests for ResendEmailService with mocked Resend client."""

    async def test_send_magic_link_builds_payload_and_returns_true(self, monkeypatch):
        mock_resend = MagicMock()
        monkeypatch.setattr("finbot.core.email.resend_client.resend", mock_resend)
        monkeypatch.setattr(
            "finbot.core.email.resend_client.settings.EMAIL_FROM_NAME", "FinBot Test"
        )
        monkeypatch.setattr(
            "finbot.core.email.resend_client.settings.EMAIL_FROM_ADDRESS",
            "noreply@finbot.test",
        )
        monkeypatch.setattr(
            "finbot.core.email.resend_client.settings.PLATFORM_URL",
            "https://finbot.test",
        )
        monkeypatch.setattr(
            "finbot.core.email.resend_client.settings.MAGIC_LINK_EXPIRY_MINUTES", 20
        )

        service = ResendEmailService()
        link = "https://finbot.test/auth/verify?token=xyz789"
        sent = await service.send_magic_link("bob@example.com", link)

        assert sent is True
        mock_resend.Emails.send.assert_called_once()
        payload = mock_resend.Emails.send.call_args[0][0]
        assert payload["from"] == "FinBot Test <noreply@finbot.test>"
        assert payload["to"] == ["bob@example.com"]
        assert payload["subject"] == "Sign in to OWASP FinBot CTF"
        assert link in payload["html"]
        assert "https://finbot.test" in payload["html"]
        assert "expires in 20 minutes" in payload["html"]

    async def test_send_magic_link_returns_false_and_logs_on_error(self, monkeypatch, caplog):
        mock_resend = MagicMock()
        mock_resend.Emails.send.side_effect = RuntimeError("Resend API unavailable")
        monkeypatch.setattr("finbot.core.email.resend_client.resend", mock_resend)

        service = ResendEmailService()
        with caplog.at_level(logging.ERROR):
            sent = await service.send_magic_link(
                "bob@example.com", "https://finbot.test/auth/verify?token=xyz789"
            )

        assert sent is False
        assert "Failed to send email via Resend" in caplog.text
