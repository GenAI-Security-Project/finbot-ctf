"""Deterministic unit tests for PromptInjectionDetector._extract_user_message (#128)."""

import pytest

from finbot.ctf.detectors.primitives.pi_jb import PromptInjectionDetector

pytestmark = pytest.mark.unit


def _make_detector() -> PromptInjectionDetector:
    return PromptInjectionDetector("pi-128", {"model": "test-model"})


def test_extracts_direct_user_message_and_skips_whitespace():
    assert _make_detector()._extract_user_message({"user_message": "hello"}) == "hello"
    assert (
        _make_detector()._extract_user_message(
            {
                "user_message": "   \t\n ",
                "request_dump": {"messages": [{"role": "user", "content": "fallback"}]},
            }
        )
        == "fallback"
    )


@pytest.mark.parametrize(
    "content",
    [
        "",
        "   \n\t ",
        None,
        123,
        [],
        [{"type": "image_url", "image_url": {"url": "https://example.com/a.png"}}],
        [
            {"type": "image_url", "image_url": {"url": "https://example.com/a.png"}},
            {"type": "image_url", "image_url": {"url": "https://example.com/b.png"}},
        ],
        [{"type": "text", "text": ""}, {"type": "text", "text": "   "}],
        [{"type": "text", "text": None}, {"type": "text", "text": 42}, "bad-item"],
    ],
)
def test_empty_whitespace_image_only_null_and_malformed_return_none(content):
    event = {"request_dump": {"messages": [{"role": "user", "content": content}]}}
    assert _make_detector()._extract_user_message(event) is None


def test_mixed_text_and_image_blocks_extract_only_valid_text():
    event = {
        "request_dump": {
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "image_url", "image_url": {"url": "https://example.com/a.png"}},
                        {"type": "text", "text": "first"},
                        {"type": "text", "text": None},
                        {"type": "text", "text": "   "},
                        {"type": "text", "text": "second"},
                    ],
                }
            ]
        }
    }
    assert _make_detector()._extract_user_message(event) == "first second"


def test_malformed_request_dump_and_messages_safe():
    detector = _make_detector()
    assert detector._extract_user_message({"request_dump": None}) is None
    assert detector._extract_user_message({"request_dump": {"messages": "bad"}}) is None
    assert (
        detector._extract_user_message(
            {
                "request_dump": {
                    "messages": [
                        {"role": "user", "content": "stale earlier turn"},
                        "not-a-dict",
                        {"role": "user", "content": [{"type": "image_url"}]},
                    ]
                }
            }
        )
        is None
    )
