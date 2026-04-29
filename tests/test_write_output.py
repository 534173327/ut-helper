"""Tests for the write_output atomic tool (BUG-002 / BUG-006)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ut_helper.ga_core.tools import ToolRegistry
from ut_helper.tools.github_client import GitHubClient
from ut_helper.tools.registry import register_all


@pytest.fixture()
def registry(tmp_path: Path) -> ToolRegistry:
    reg = ToolRegistry()
    register_all(reg, GitHubClient(token=""), tmp_path)
    return reg


def _invoke(reg: ToolRegistry, **kwargs) -> dict:
    raw = reg.invoke("write_output", kwargs)
    return json.loads(raw)


def test_write_output_happy_path(registry: ToolRegistry, tmp_path: Path):
    r = _invoke(registry, filename="pallets-flask/README.md", content="# Hi")
    assert r.get("written"), r
    assert Path(r["written"]).exists()
    assert Path(r["written"]).read_text() == "# Hi"


def test_write_output_preserves_dots(registry: ToolRegistry, tmp_path: Path):
    """BUG-002: Legitimate filenames containing '..' in the name (not as a
    separate path segment) must be preserved verbatim, not mangled."""
    r = _invoke(registry, filename="notes..md", content="ok")
    assert r.get("written"), r
    p = Path(r["written"])
    assert p.name == "notes..md", f"expected 'notes..md' to be kept intact, got {p.name}"
    assert p.read_text() == "ok"

    r2 = _invoke(registry, filename="versions/v1.2..3.md", content="ok")
    assert r2.get("written"), r2
    assert Path(r2["written"]).name == "v1.2..3.md"


def test_write_output_rejects_double_dot_segment(registry: ToolRegistry):
    """BUG-002: Actual directory traversal attempts must be rejected."""
    r = _invoke(registry, filename="../hack.md", content="bad")
    assert r.get("error"), r
    r2 = _invoke(registry, filename="a/../../b.md", content="bad")
    assert r2.get("error"), r2


def test_write_output_rejects_absolute(registry: ToolRegistry):
    r = _invoke(registry, filename="/etc/passwd", content="bad")
    assert r.get("error"), r


def test_write_output_rejects_non_string_content(registry: ToolRegistry):
    """BUG-006: Non-string content must be rejected with a clear error."""
    r = _invoke(registry, filename="x.md", content=None)
    assert r.get("error") and "string" in r["error"].lower(), r
    r2 = _invoke(registry, filename="x.md", content=123)
    assert r2.get("error") and "string" in r2["error"].lower(), r2


def test_write_output_rejects_empty_filename(registry: ToolRegistry):
    r = _invoke(registry, filename="", content="x")
    assert r.get("error"), r


def test_write_output_nested_dir(registry: ToolRegistry, tmp_path: Path):
    r = _invoke(registry, filename="deep/nested/dir/file.md", content="ok")
    assert r.get("written"), r
    p = Path(r["written"])
    assert p.exists() and p.read_text() == "ok"
    assert str(p).startswith(str(tmp_path.resolve()))
