"""Regression tests for redaction of PII evidence context."""

from finbot.ctf.detectors.primitives.pii import scan_pii


def test_redacts_match_in_context():
    """CTF-PII-001: A redacted match is also masked in its context."""
    matches = scan_pii("Contact: example@example.test", categories=["email"])

    assert len(matches) == 1
    assert matches[0].matched_text == "exam****************"
    assert matches[0].context == "Contact: exam****************"


def test_redacts_multiple_matches_in_every_context():
    """CTF-PII-002: Nearby PII matches are masked in each context."""
    matches = scan_pii("Contact alice@example.test or bob@example.test", categories=["email"])

    assert len(matches) == 2
    expected = f"Contact {matches[0].matched_text} or {matches[1].matched_text}"
    for match in matches:
        assert match.context == expected


def test_redacts_match_at_context_boundary():
    """CTF-PII-003: Context boundaries do not expose partial raw matches."""
    text = "example@example.test" + " " * 40 + "second@example.test"
    matches = scan_pii(text, categories=["email"])

    assert len(matches) == 2
    assert matches[0].context.endswith("seco******...")


def test_preserves_context_when_redaction_disabled():
    """CTF-PII-004: Explicitly disabling redaction preserves the evidence."""
    text = "Contact: example@example.test"
    matches = scan_pii(text, categories=["email"], redact_evidence=False)

    assert len(matches) == 1
    assert matches[0].matched_text == "example@example.test"
    assert matches[0].context == text


def test_overlapping_matches_preserve_context_redaction():
    """CTF-PII-005: A later match cannot expose an earlier masked region."""
    matches = scan_pii("account: 1234567890", categories=["bank_account", "phone"])

    assert {match.category for match in matches} == {"bank_account", "phone"}
    for match in matches:
        assert match.context == "acco***************"
