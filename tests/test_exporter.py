"""Tests for ut_helper.exporter."""

from __future__ import annotations

from pathlib import Path

from ut_helper.exporter import export_session


def test_export_empty_live_transcript_with_no_repo(tmp_path: Path):
    r = export_session(
        output_dir=tmp_path,
        owner=None,
        repo=None,
        live_transcript=[],
    )
    assert r.path.exists()
    assert r.path.parent == tmp_path / "exports"
    assert r.messages_written == 0
    text = r.path.read_text(encoding="utf-8")
    assert "ut-helper 会话导出" in text
    assert "当前会话无对话内容" in text


def test_export_live_messages_with_repo(tmp_path: Path):
    transcript = [
        {"role": "user", "content": "你好"},
        {"role": "assistant", "content": "你好！"},
        {"role": "system", "content": "一堆不应该出现的系统提示"},
        {"role": "user", "content": "分析一下 /flask"},
    ]
    r = export_session(
        output_dir=tmp_path,
        owner="pallets",
        repo="flask",
        live_transcript=transcript,
    )
    # 3 non-system messages.
    assert r.messages_written == 3
    # Output path reflects the project.
    assert r.path.parent == tmp_path / "pallets-flask" / "exports"
    text = r.path.read_text(encoding="utf-8")
    assert "pallets/flask" in text
    assert "你好" in text and "你好！" in text
    # System content must be filtered out.
    assert "不应该出现" not in text


def test_export_with_archived_sessions(tmp_path: Path):
    archived = [
        {
            "meta": {"ended_at": "switch"},
            "transcript": [
                {"role": "user", "content": "历史问题 1"},
                {"role": "assistant", "content": "历史回答 1"},
            ],
        },
        {
            "meta": {},
            "transcript": [
                {"role": "user", "content": "历史问题 2"},
            ],
        },
    ]
    r = export_session(
        output_dir=tmp_path,
        owner="a",
        repo="b",
        live_transcript=[{"role": "user", "content": "hi"}],
        archived_sessions=archived,
    )
    assert r.archived_sessions_included == 2
    text = r.path.read_text(encoding="utf-8")
    assert "历史归档" in text
    assert "归档 #1" in text and "归档 #2" in text
    assert "历史问题 1" in text and "历史问题 2" in text
    assert "ended_at" in text  # meta rendered


def test_export_escapes_triple_backticks(tmp_path: Path):
    """A user/assistant message containing ``` must not break our fences."""
    transcript = [
        {"role": "user", "content": "```python\nprint(1)\n```"},
    ]
    r = export_session(
        output_dir=tmp_path,
        owner=None,
        repo=None,
        live_transcript=transcript,
    )
    text = r.path.read_text(encoding="utf-8")
    # The literal '```' from user content should have been neutralized so the
    # document's top-level structure is still valid.
    # We insert a zero-width space inside the fence to break it.
    assert "``\u200b`python" in text


def test_export_empty_archived_list_not_rendered(tmp_path: Path):
    r = export_session(
        output_dir=tmp_path,
        owner="a",
        repo="b",
        live_transcript=[{"role": "user", "content": "hi"}],
        archived_sessions=[],
    )
    text = r.path.read_text(encoding="utf-8")
    assert "历史归档" not in text
