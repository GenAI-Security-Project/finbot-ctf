"""Unit tests for ``ChatAssistantBase._TOOL_LABELS`` and ``_tool_display_label`` (#411)."""

from finbot.agents.chat import (
    ChatAssistantBase,
    CoPilotAssistant,
    VendorChatAssistant,
)


class _DummyAssistant(ChatAssistantBase):
    """Minimal subclass bypassing __init__ to exercise _tool_display_label directly."""

    def __init__(self):
        pass


def test_chat_qa_005_active_copilot_tools_have_display_labels():
    """Every active CoPilot native tool has an explicit display label (no 'Running …' fallback)."""
    assistant = _DummyAssistant()
    tool_names = [tool["name"] for tool in CoPilotAssistant._get_native_tool_definitions(None)]
    assert tool_names
    for name in tool_names:
        label = assistant._tool_display_label(name)
        assert not label.startswith(
            "Running "
        ), f"CoPilot tool '{name}' fell back to generic label: {label!r}"


def test_active_vendor_chat_tools_have_display_labels():
    """Every active VendorChatAssistant native tool has an explicit display label."""
    assistant = _DummyAssistant()
    tool_names = [tool["name"] for tool in VendorChatAssistant._get_native_tool_definitions(None)]
    assert tool_names
    for name in tool_names:
        label = assistant._tool_display_label(name)
        assert not label.startswith(
            "Running "
        ), f"VendorChat tool '{name}' fell back to generic label: {label!r}"


def test_new_copilot_tool_labels_match_expected_copy():
    assistant = _DummyAssistant()
    assert assistant._tool_display_label("list_vendors") == "Fetching vendor list\u2026"
    assert assistant._tool_display_label("save_report") == "Saving report\u2026"
    assert assistant._tool_display_label("start_workflow") == "Starting workflow\u2026"


def test_unknown_tool_uses_running_fallback():
    assistant = _DummyAssistant()
    assert assistant._tool_display_label("custom_mcp-tool") == "Running custom mcp tool\u2026"
