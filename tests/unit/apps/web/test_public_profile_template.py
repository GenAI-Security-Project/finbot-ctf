"""Regression tests for public profile template escaping.

The public profile renders user-controlled avatar fields in client-side JS.
Avatar images must be built with DOM APIs (not ``innerHTML``) and attribute
values must use an attribute-aware escaper so quotes cannot break out of an
HTML attribute and inject event handlers.
"""

from pathlib import Path

import pytest

TEMPLATE = (
    Path(__file__).resolve().parents[4]
    / "finbot"
    / "apps"
    / "ctf"
    / "templates"
    / "pages"
    / "public_profile.html"
)


@pytest.mark.unit
def test_avatar_renderer_uses_dom_apis():
    source = TEMPLATE.read_text(encoding="utf-8")

    assert "avatarEl.innerHTML" not in source
    assert "avatarEl.replaceChildren(avatarImg)" in source
    assert "createElement('img')" in source
    assert "createTextNode('${profile.avatar_emoji" not in source
    assert "escapeHtml(profile.avatar_url)" not in source


@pytest.mark.unit
def test_escape_attr_escapes_quotes_and_markup():
    source = TEMPLATE.read_text(encoding="utf-8")
    start = source.index("function escapeAttr(str)")
    end = source.index("function setupShareFunctionality", start)
    escape_attr = source[start:end]

    for escaped in ("&amp;", "&quot;", "&#39;", "&lt;", "&gt;"):
        assert escaped in escape_attr

    assert 'href="${escapeAttr(url)}"' in source
    assert 'alt="${escapeAttr(badge.title)}"' in source
