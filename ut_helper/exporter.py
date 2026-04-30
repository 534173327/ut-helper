"""Export the current session (and recent archived sessions) as Markdown."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Iterable


_FENCE_RE = re.compile(r"```")


def _clean(text: str) -> str:
    """Escape triple-backticks so they don't break our markdown code fences."""
    if not text:
        return ""
    return _FENCE_RE.sub("``\u200b`", text)


def _render_message(role: str, content: str) -> list[str]:
    role_label = {
        "user": "👤 User",
        "assistant": "🤖 Assistant",
        "system": "⚙️ System",
        "tool": "🛠 Tool",
    }.get(role, role.capitalize())
    lines = [f"### {role_label}", "", _clean(content or "").rstrip(), ""]
    return lines


def _iter_transcript(transcript: Iterable[dict]) -> Iterable[tuple[str, str]]:
    for m in transcript:
        role = m.get("role", "?")
        # System prompts are huge and we already know what's in them; skip.
        if role == "system":
            continue
        yield role, m.get("content") or ""


@dataclass
class ExportResult:
    path: Path
    messages_written: int
    archived_sessions_included: int


def export_session(
    *,
    output_dir: Path,
    owner: str | None,
    repo: str | None,
    live_transcript: Iterable[dict],
    archived_sessions: Iterable[dict] | None = None,
    note: str = "",
) -> ExportResult:
    """Write a Markdown export of the current + archived sessions.

    Layout:
      <output_dir>/<owner>-<repo>/exports/session-<YYYYmmdd-HHMMSS>.md

    If there's no current repo, exports to output_dir/exports/.
    """
    output_dir = Path(output_dir)
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")

    if owner and repo:
        subdir = output_dir / f"{owner}-{repo}" / "exports"
        title = f"{owner}/{repo} — ut-helper 会话导出"
    else:
        subdir = output_dir / "exports"
        title = "ut-helper 会话导出"
    subdir.mkdir(parents=True, exist_ok=True)

    filename = subdir / f"session-{ts}.md"

    lines: list[str] = []
    lines.append(f"# {title}")
    lines.append("")
    lines.append(f"- 导出时间：{datetime.now().isoformat(timespec='seconds')}")
    if owner and repo:
        lines.append(f"- 项目：`{owner}/{repo}`")
    if note:
        lines.append(f"- 备注：{note}")
    lines.append("")

    # --- current live transcript ---
    live_list = list(live_transcript)
    msg_count = 0
    lines.append("## 当前会话")
    lines.append("")
    if not live_list:
        lines.append("*（当前会话无对话内容）*")
        lines.append("")
    for role, content in _iter_transcript(live_list):
        lines.extend(_render_message(role, content))
        msg_count += 1

    # --- archived sessions ---
    archived_list = list(archived_sessions or [])
    if archived_list:
        lines.append("---")
        lines.append("")
        lines.append(f"## 历史归档（最近 {len(archived_list)} 次）")
        lines.append("")
        for i, session in enumerate(archived_list, start=1):
            meta = session.get("meta") or {}
            lines.append(f"### 归档 #{i}")
            if meta:
                for k, v in meta.items():
                    lines.append(f"- {k}: `{v}`")
            lines.append("")
            for role, content in _iter_transcript(session.get("transcript") or []):
                lines.extend(_render_message(role, content))

    filename.write_text("\n".join(lines), encoding="utf-8")
    return ExportResult(
        path=filename,
        messages_written=msg_count,
        archived_sessions_included=len(archived_list),
    )