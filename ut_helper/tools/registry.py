"""Register ut-helper tools into a ToolRegistry.

Tools exposed to the LLM:
  - github_get_repo_info(owner, repo)
  - github_get_tree(owner, repo, ref)
  - github_get_file(owner, repo, path, ref)
  - github_get_readme(owner, repo)
  - write_output(filename, content)  # writes into the configured output_dir
"""

from __future__ import annotations

import json
from pathlib import Path

from ..ga_core.tools import Tool, ToolRegistry
from .github_client import GitHubClient, GitHubRateLimitError


# Soft caps to protect context budget.
MAX_FILE_CHARS = 40000      # ~ a mid-sized source file
MAX_TREE_ENTRIES = 2000     # huge repos will be truncated with notice


def _truncate(text: str, limit: int) -> tuple[str, bool]:
    if len(text) <= limit:
        return text, False
    return text[:limit] + "\n...<truncated>", True


def register_all(
    registry: ToolRegistry,
    gh: GitHubClient,
    output_dir: Path,
) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)

    # ---- github_get_repo_info ----
    def tool_repo_info(owner: str, repo: str) -> dict:
        try:
            data = gh.get_repo(owner, repo)
        except GitHubRateLimitError as e:
            return {"error": str(e)}
        keep = {
            k: data.get(k)
            for k in [
                "full_name", "description", "language", "default_branch",
                "stargazers_count", "forks_count", "topics", "license",
                "homepage", "archived", "pushed_at", "size",
            ]
        }
        return keep

    registry.register(Tool(
        name="github_get_repo_info",
        description="获取 GitHub 仓库的元信息（描述、主语言、默认分支、topics 等）。",
        parameters={
            "type": "object",
            "properties": {
                "owner": {"type": "string"},
                "repo": {"type": "string"},
            },
            "required": ["owner", "repo"],
        },
        func=tool_repo_info,
    ))

    # ---- github_get_tree ----
    def tool_tree(owner: str, repo: str, ref: str) -> dict:
        try:
            tree = gh.get_tree(owner, repo, ref)
        except GitHubRateLimitError as e:
            return {"error": str(e)}
        truncated = False
        if len(tree) > MAX_TREE_ENTRIES:
            tree = tree[:MAX_TREE_ENTRIES]
            truncated = True
        # keep it compact
        slim = [{"path": t.get("path"), "type": t.get("type"), "size": t.get("size")} for t in tree]
        return {"entries": slim, "truncated": truncated, "count": len(slim)}

    registry.register(Tool(
        name="github_get_tree",
        description="递归获取仓库在指定 ref（分支或 commit sha）下的完整目录树。大仓库会截断。",
        parameters={
            "type": "object",
            "properties": {
                "owner": {"type": "string"},
                "repo": {"type": "string"},
                "ref": {"type": "string", "description": "branch name or commit sha, e.g. 'main'"},
            },
            "required": ["owner", "repo", "ref"],
        },
        func=tool_tree,
    ))

    # ---- github_get_file ----
    def tool_file(owner: str, repo: str, path: str, ref: str | None = None) -> dict:
        try:
            data = gh.get_content(owner, repo, path, ref)
        except GitHubRateLimitError as e:
            return {"error": str(e)}
        if data is None:
            return {"error": f"not found: {path}"}
        if data.get("type") == "dir":
            entries = [{"name": e.get("name"), "type": e.get("type"), "path": e.get("path")} for e in data.get("entries", [])]
            return {"type": "dir", "entries": entries}
        content = data.get("decoded") or ""
        content, truncated = _truncate(content, MAX_FILE_CHARS)
        return {
            "type": "file",
            "path": data.get("path"),
            "size": data.get("size"),
            "content": content,
            "truncated": truncated,
        }

    registry.register(Tool(
        name="github_get_file",
        description="读取仓库中某个文件的内容。返回的内容超过 40KB 会被截断。path 必须是仓库内相对路径。",
        parameters={
            "type": "object",
            "properties": {
                "owner": {"type": "string"},
                "repo": {"type": "string"},
                "path": {"type": "string"},
                "ref": {"type": ["string", "null"]},
            },
            "required": ["owner", "repo", "path"],
        },
        func=tool_file,
    ))

    # ---- github_get_readme ----
    def tool_readme(owner: str, repo: str) -> dict:
        try:
            content = gh.get_readme(owner, repo)
        except GitHubRateLimitError as e:
            return {"error": str(e)}
        if content is None:
            return {"error": "no README"}
        content, truncated = _truncate(content, MAX_FILE_CHARS)
        return {"content": content, "truncated": truncated}

    registry.register(Tool(
        name="github_get_readme",
        description="读取仓库的 README 文件内容。",
        parameters={
            "type": "object",
            "properties": {
                "owner": {"type": "string"},
                "repo": {"type": "string"},
            },
            "required": ["owner", "repo"],
        },
        func=tool_readme,
    ))

    # ---- write_output ----
    def tool_write_output(filename: str, content) -> dict:
        # Type guard: content must be a string (BUG-006).
        if not isinstance(filename, str) or not filename.strip():
            return {"error": "filename must be a non-empty string"}
        if not isinstance(content, str):
            return {
                "error": (
                    "content must be a string; got "
                    f"{type(content).__name__}. 请直接传 Markdown / 纯文本字符串。"
                )
            }

        # Reject absolute paths and any '..' segment (BUG-002).
        safe = Path(filename)
        if safe.is_absolute() or any(part == ".." for part in safe.parts):
            return {
                "error": "filename must be a relative path without '..' segments"
            }

        target = (output_dir / safe).resolve()
        try:
            target.relative_to(output_dir.resolve())
        except ValueError:
            return {"error": "path outside output_dir is not allowed"}
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return {"written": str(target), "bytes": len(content.encode("utf-8"))}

    registry.register(Tool(
        name="write_output",
        description=(
            "把内容写入配置的 output_dir 下的文件（如生成的文档）。filename 为相对路径，"
            "不允许逃逸出 output_dir。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "filename": {"type": "string", "description": "相对路径，如 'pallets-flask/README.md'"},
                "content": {"type": "string"},
            },
            "required": ["filename", "content"],
        },
        func=tool_write_output,
    ))
