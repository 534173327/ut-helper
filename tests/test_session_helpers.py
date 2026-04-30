"""Tests for helper functions in session module."""

from __future__ import annotations

from ut_helper.session import _extract_json_block


def test_extract_from_fenced_block():
    text = """这是一些解释
```json
{"a": 1, "b": "x"}
```
之后还有内容"""
    got = _extract_json_block(text)
    assert got.startswith("{") and '"a"' in got


def test_extract_from_bare_object():
    text = 'The profile is {"slug": "owner/repo", "n": 2} and that is all.'
    got = _extract_json_block(text)
    assert '"slug"' in got


def test_extract_returns_empty_for_plain_text():
    assert _extract_json_block("just text, no json here") == ""
    assert _extract_json_block("") == ""


def test_extract_prefers_fenced_over_inline():
    text = 'leading {"x": 0}\n```json\n{"y": 1}\n```\n'
    got = _extract_json_block(text)
    assert '"y"' in got  # fenced block wins
