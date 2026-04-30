"""Tests for GitHubRateLimitError.to_dict() surfacing structured guidance."""

from __future__ import annotations

import time

from ut_helper.tools.github_client import GitHubRateLimitError


def test_to_dict_has_core_fields():
    e = GitHubRateLimitError(
        "API 限流",
        authed=False,
        limit=60,
        remaining=0,
        reset_epoch=int(time.time()) + 600,
    )
    d = e.to_dict()
    assert d["error"] == "github_rate_limited"
    assert d["authed"] is False
    assert d["limit"] == 60
    assert d["remaining"] == 0
    assert "reset_in_seconds" in d
    # 600s window -> ~10 min
    assert 9 <= d["reset_in_minutes"] <= 11
    assert "recovery_hints" in d and d["recovery_hints"]


def test_recovery_hint_mentions_local_first():
    e = GitHubRateLimitError("x", authed=False)
    hints = e.to_dict()["recovery_hints"]
    # First hint should steer the LLM to local_* tools, not to PAT config.
    assert "github_prepare_local" in hints[0] or "local" in hints[0].lower()


def test_authed_hint_does_not_mention_pat():
    """When already authed, suggesting 'configure a PAT' would be silly."""
    e = GitHubRateLimitError("x", authed=True)
    hints = " | ".join(e.to_dict()["recovery_hints"])
    assert "PAT" not in hints and "personal access token" not in hints.lower()
