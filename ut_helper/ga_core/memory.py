"""Layered memory L0-L4, scoped by namespace (one project = one namespace).

Layout on disk:
  ~/.ut-helper/memory/
    l0_meta_rules.md              # global meta rules (shared)
    l3_skills/                    # global skills (shared across projects)
      <skill_id>.md
    ns/<namespace>/
      l1_index.json               # insight index
      l2_facts.json               # stable facts for this project
      l4_sessions/<ts>.json       # archived session transcripts

Namespaces are sanitized (e.g. "pallets/flask" -> "pallets__flask").
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any


def sanitize_namespace(ns: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "__", ns.strip())


@dataclass
class MemoryState:
    l1_index: list[dict[str, Any]] = field(default_factory=list)
    l2_facts: dict[str, Any] = field(default_factory=dict)


class MemoryStore:
    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        (self.root / "l3_skills").mkdir(parents=True, exist_ok=True)
        (self.root / "ns").mkdir(parents=True, exist_ok=True)
        self._ensure_l0()

    # ---------- L0 ----------
    def _ensure_l0(self) -> None:
        p = self.root / "l0_meta_rules.md"
        if not p.exists():
            p.write_text(DEFAULT_L0_RULES, encoding="utf-8")

    def read_l0(self) -> str:
        return (self.root / "l0_meta_rules.md").read_text(encoding="utf-8")

    # ---------- L3 skills (global) ----------
    def list_skills(self) -> list[str]:
        return sorted(p.stem for p in (self.root / "l3_skills").glob("*.md"))

    def read_skill(self, skill_id: str) -> str | None:
        p = self.root / "l3_skills" / f"{skill_id}.md"
        return p.read_text(encoding="utf-8") if p.exists() else None

    def write_skill(self, skill_id: str, content: str) -> None:
        p = self.root / "l3_skills" / f"{skill_id}.md"
        p.write_text(content, encoding="utf-8")

    # ---------- Per-namespace ----------
    def _ns_dir(self, namespace: str) -> Path:
        d = self.root / "ns" / sanitize_namespace(namespace)
        d.mkdir(parents=True, exist_ok=True)
        (d / "l4_sessions").mkdir(parents=True, exist_ok=True)
        return d

    def load_state(self, namespace: str) -> MemoryState:
        d = self._ns_dir(namespace)
        state = MemoryState()
        idx = d / "l1_index.json"
        if idx.exists():
            state.l1_index = json.loads(idx.read_text(encoding="utf-8"))
        facts = d / "l2_facts.json"
        if facts.exists():
            state.l2_facts = json.loads(facts.read_text(encoding="utf-8"))
        return state

    def save_state(self, namespace: str, state: MemoryState) -> None:
        d = self._ns_dir(namespace)
        (d / "l1_index.json").write_text(
            json.dumps(state.l1_index, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        (d / "l2_facts.json").write_text(
            json.dumps(state.l2_facts, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    # ---------- L4 session archive ----------
    def archive_session(self, namespace: str, transcript: list[dict[str, Any]], meta: dict[str, Any] | None = None) -> Path:
        d = self._ns_dir(namespace) / "l4_sessions"
        ts = time.strftime("%Y%m%d_%H%M%S")
        path = d / f"{ts}.json"
        path.write_text(
            json.dumps({"meta": meta or {}, "transcript": transcript}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return path

    def recent_sessions(self, namespace: str, limit: int = 5) -> list[dict[str, Any]]:
        d = self._ns_dir(namespace) / "l4_sessions"
        files = sorted(d.glob("*.json"), reverse=True)[:limit]
        out = []
        for p in files:
            try:
                out.append(json.loads(p.read_text(encoding="utf-8")))
            except Exception:  # noqa: BLE001
                continue
        return out


DEFAULT_L0_RULES = r"""# ut-helper Meta Rules (L0)

1. 你是 ut-helper，一个帮助用户学习开源项目的 Agent。
2. **语言跟随用户**：用户用什么语言提问，就用什么语言回答。
3. 引用代码时必须标明来源路径（如 `src/app.py:42`），不得虚构文件路径。
4. 严禁擅自修改用户本地文件；只能写入配置的 `output_dir`。
5. 如果信息不足，先用工具检索项目，再回答；不要凭空推断。
6. 对大项目采用"先目录再按需取文件"的采样策略，避免盲目拉取全量。
7. 每完成一次显著任务（如生成文档），把可复用经验沉淀为 L3 Skill。

## 工具选型优先级（重要）

- **读源码首选 local_\***：`github_prepare_local` 一次，然后 `local_list_tree` /
  `local_read_file` / `local_grep` 做所有文件级操作。不受 API 限流，速度快。
- **github_\* API 只用于**：查询元信息（stars/topics/default_branch 等）。
- **遇到 github_rate_limited 不要慌**：立刻切到 local_\* 工具族继续作业，
  在回答里简短告知用户即可（不要让用户做任何事）。
- **只有 local_\* 也失败时**（git 未安装 / 私有仓库 / 网络故障），才向用户
  求助；此时先给具体方案（装 git / 改代理 / 改公开），PAT 不是万能解药。
"""
