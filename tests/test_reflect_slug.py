"""Tests for reflect._slugify (BUG-005)."""

from __future__ import annotations

from ut_helper.ga_core.reflect import _slugify


def test_slugify_keeps_ascii():
    assert _slugify("Generate README Doc") == "generate-readme-doc"


def test_slugify_trims_edges():
    """BUG-005: no dangling hyphens at the edges."""
    s = _slugify(" Generate README  ")
    assert not s.startswith("-") and not s.endswith("-")
    assert "readme" in s


def test_slugify_keeps_cjk():
    """BUG-005: Chinese titles used to be stripped to '' and collapse to a single id."""
    s1 = _slugify("生成项目文档")
    s2 = _slugify("学习路径建议")
    assert s1 and s2
    assert s1 != s2
    assert s1 != "skill"  # never fall through to the literal "skill"


def test_slugify_empty_falls_back_to_hash():
    """Empty / whitespace titles get a stable hash-based id, not 'skill'."""
    a = _slugify("")
    b = _slugify("   ")
    # Both produce a non-empty, safe slug.
    assert a.startswith("skill-")
    assert b.startswith("skill-")
    # Non-collapsing: non-empty distinct inputs must not all map to the
    # literal fallback 'skill'.
    c = _slugify("生成项目文档")
    assert not c.startswith("skill-")
    assert a != c


def test_slugify_mixed():
    s = _slugify("生成 README 文档")
    assert s and s != "skill"
    assert "readme" in s.lower()
    assert not s.startswith("-")
    assert not s.endswith("-")
