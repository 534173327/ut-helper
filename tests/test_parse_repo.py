"""Tests for GitHub URL parsing, including the subpath forms from BUG-001."""

from __future__ import annotations

import pytest

from ut_helper.tools.github_client import parse_repo, RepoRef


@pytest.mark.parametrize(
    "url",
    [
        "https://github.com/pallets/flask",
        "https://github.com/pallets/flask/",
        "https://github.com/pallets/flask.git",
        "http://github.com/pallets/flask",
        "https://github.com/pallets/flask#readme",
        "https://github.com/pallets/flask?tab=readme",
    ],
)
def test_parse_repo_basic(url: str):
    assert parse_repo(url) == RepoRef("pallets", "flask")


@pytest.mark.parametrize(
    "url",
    [
        "https://github.com/pallets/flask/tree/main",
        "https://github.com/pallets/flask/tree/main/src",
        "https://github.com/pallets/flask/blob/main/README.md",
        "https://github.com/pallets/flask/issues/123",
        "https://github.com/pallets/flask/pulls",
        "https://github.com/pallets/flask/actions",
        "https://github.com/pallets/flask.git/",
    ],
)
def test_parse_repo_subpath(url: str):
    """BUG-001: subpaths from browser address bar must be accepted."""
    assert parse_repo(url) == RepoRef("pallets", "flask")


def test_parse_repo_ssh():
    assert parse_repo("git@github.com:pallets/flask.git") == RepoRef("pallets", "flask")
    assert parse_repo("git@github.com:pallets/flask") == RepoRef("pallets", "flask")


def test_parse_repo_slug():
    assert parse_repo("pallets/flask") == RepoRef("pallets", "flask")


@pytest.mark.parametrize(
    "junk",
    [
        "",
        "   ",
        "just-a-word",
        "not a url",
        "ftp://github.com/a/b",
        "https://gitlab.com/a/b",
    ],
)
def test_parse_repo_invalid(junk: str):
    assert parse_repo(junk) is None
