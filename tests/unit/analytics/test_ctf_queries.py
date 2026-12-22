"""Unit tests for CTF profile adoption funnel queries."""

from finbot.core.analytics.ctf_queries import get_profile_adoption
from finbot.core.data.models import User, UserProfile


def _add_user(db, user_id="u1", email="user1@example.com"):
    db.add(User(user_id=user_id, email=email, display_name="User", namespace="default"))
    db.commit()


def test_profile_with_only_bugcrowd_link_counts_as_having_social_links(db):
    """A Bugcrowd link is a social link and must be counted."""
    _add_user(db)
    db.add(UserProfile(user_id="u1", social_bugcrowd="https://bugcrowd.com/alice"))
    db.commit()

    stats = get_profile_adoption(db)

    assert stats["profiles_created"] == 1
    assert stats["with_social_links"] == 1, stats


def test_profile_with_only_github_link_counts_as_having_social_links(db):
    """Control case: the other social fields keep working."""
    _add_user(db)
    db.add(UserProfile(user_id="u1", social_github="https://github.com/alice"))
    db.commit()

    stats = get_profile_adoption(db)

    assert stats["with_social_links"] == 1, stats


def test_empty_string_social_link_does_not_count(db):
    """An empty string is an unset link, not a link."""
    _add_user(db)
    db.add(UserProfile(user_id="u1", social_github="", social_website=""))
    db.commit()

    stats = get_profile_adoption(db)

    assert stats["with_social_links"] == 0, stats


def test_profile_without_any_social_link_does_not_count(db):
    """A profile with no social fields at all is not counted."""
    _add_user(db)
    db.add(UserProfile(user_id="u1"))
    db.commit()

    stats = get_profile_adoption(db)

    assert stats["profiles_created"] == 1
    assert stats["with_social_links"] == 0, stats
