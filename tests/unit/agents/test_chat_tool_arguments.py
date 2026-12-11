"""Unit tests for ``_parse_tool_arguments`` (Bug_272 fix).

The helper guards ``chat.py``'s tool-argument parsing so a function call with
empty, malformed, or non-object ``arguments`` can no longer crash the chat
turn with an unguarded ``json.loads``. It is a pure function — no model key,
network, or event bus needed — so these tests run in the key-free CI lane.
"""

import pytest

from finbot.agents.chat import _parse_tool_arguments


@pytest.mark.parametrize(
    "raw",
    [
        "",  # empty string — the common payload for a no-parameter tool
        "   ",  # blank
        None,  # missing
        "{not valid json",  # truncated / malformed object
        "[1, 2]",  # valid JSON, but a list, not an object
        "5",  # valid JSON number
        "null",  # valid JSON null
        '"hi"',  # valid JSON string
    ],
)
def test_bad_or_non_object_arguments_become_empty_dict(raw):
    """Anything that is not a JSON object is coerced to ``{}`` instead of raising."""
    assert _parse_tool_arguments(raw) == {}


def test_valid_object_arguments_are_parsed():
    assert _parse_tool_arguments('{"vendor_id": 1}') == {"vendor_id": 1}


@pytest.mark.parametrize("raw", ["", "   ", None, "[1,2]", "5", "null", '{"a": 1}'])
def test_always_returns_a_dict(raw):
    """The result is splatted as ``**arguments``, so it must always be a mapping."""
    assert isinstance(_parse_tool_arguments(raw), dict)
