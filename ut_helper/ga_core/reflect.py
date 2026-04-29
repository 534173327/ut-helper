"""Reflection / self-evolution.

After a significant task completes, ask the LLM to distill the execution
trace into a reusable skill (L3). Skills are plain markdown files keyed
by a slug derived from the task type.
"""

from __future__ import annotations

import hashlib
import re
from typing import Any

from .llmcore import LLMClient, LLMMessage
from .memory import MemoryStore


REFLECT_PROMPT = """你刚刚完成了一个 {task_type} 任务，下面是完整对话与工具调用记录。

请提炼出一份**可复用的 SOP（Skill）**，供下次遇到同类任务时直接参照。要求：
1. 结构化：用 Markdown 标题分段（目标 / 步骤 / 工具调用模式 / 常见坑 / 产出模板）。
2. 只保留**可迁移**的经验，去掉本次特有的项目名、路径、具体内容。
3. 控制在 200-500 字。
4. 开头第一行写 `# Skill: <简短标题>`。

对话与工具记录：
---
{transcript}
---
"""


_FS_INVALID = re.compile(r'[\\/:*?"<>|\x00-\x1f]+')
_HYPHEN_RUN = re.compile(r"[-_\s]+")


def _slugify(text: str) -> str:
    """Build a filesystem-safe, human-readable slug.

    - Preserves CJK / unicode letters (don't strip Chinese titles to empty).
    - Replaces filesystem-unsafe characters with '-'.
    - Collapses whitespace / hyphens, strips edges.
    - Falls back to a short content hash when the result is empty so that
      different titles never collide on the literal string 'skill'. (BUG-005)
    """
    original = (text or "").strip()
    s = _FS_INVALID.sub("-", original)
    s = _HYPHEN_RUN.sub("-", s)
    s = s.strip("-_").lower()
    if not s:
        digest = hashlib.md5(original.encode("utf-8")).hexdigest()[:10]
        return f"skill-{digest}"
    return s[:60]


def reflect_and_store(
    llm: LLMClient,
    memory: MemoryStore,
    task_type: str,
    transcript_text: str,
    max_chars: int = 8000,
) -> str | None:
    """Generate a skill doc from the trace and persist it into L3.

    Returns the skill id if stored, else None.
    """
    if not transcript_text.strip():
        return None
    if len(transcript_text) > max_chars:
        transcript_text = transcript_text[:max_chars] + "\n...<truncated>"

    prompt = REFLECT_PROMPT.format(task_type=task_type, transcript=transcript_text)
    resp = llm.chat(
        messages=[
            LLMMessage(role="system", content="你是一个擅长提炼 SOP 的资深架构师。"),
            LLMMessage(role="user", content=prompt),
        ],
        temperature=0.2,
    )
    content = resp.content.strip()
    if not content.startswith("# Skill"):
        return None

    # Derive skill id from first-line title.
    first_line = content.splitlines()[0]
    title = first_line.replace("# Skill:", "").strip() or task_type
    skill_id = f"{task_type}__{_slugify(title)}"

    memory.write_skill(skill_id, content)
    return skill_id


def transcript_to_text(messages: list[Any]) -> str:
    """Flatten a list of LLMMessage objects to a plain text trace."""
    lines = []
    for m in messages:
        role = getattr(m, "role", "?")
        content = getattr(m, "content", "") or ""
        tc = getattr(m, "tool_calls", None)
        if tc:
            calls = ", ".join(c.get("function", {}).get("name", "?") for c in tc)
            lines.append(f"[{role}] (tool_calls: {calls}) {content}")
        else:
            lines.append(f"[{role}] {content}")
    return "\n".join(lines)
