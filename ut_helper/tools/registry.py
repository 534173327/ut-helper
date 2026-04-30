"""Register ut-helper tools into a ToolRegistry.

Tools exposed to the LLM:

  GitHub REST API (rate-limited; 60/h anon, 5000/h with PAT):
    - github_get_repo_info(owner, repo)
    - github_get_tree(owner, repo, ref)
    - github_get_file(owner, repo, path, ref)
    - github_get_readme(owner, repo)

  Local clone (rate-limit-free strategic fallback):
    - github_prepare_local(owner, repo [, force_refresh])
    - local_list_tree(owner, repo [, subpath, max_entries])
    - local_read_file(owner, repo, path [, max_chars])
    - local_grep(owner, repo, pattern [, glob, case_sensitive])

  Output:
    - write_output(filename, content)
"""

from __future__ import annotations

from pathlib import Path

from ..ga_core.tools import Tool, ToolRegistry
from . import git_local, local_fs
from .github_client import GitHubClient, GitHubRateLimitError


# Soft caps to protect context budget.
MAX_FILE_CHARS = 40000      # ~ a mid-sized source file
MAX_TREE_ENTRIES = 2000     # huge repos will be truncated with notice


def _truncate(text: str, limit: int) -> tuple[str, bool]:
    if len(text) <= limit:
        return text, False
    return text[:limit] + "\n...<truncated>", True


def _rate_limit_payload(e: GitHubRateLimitError) -> dict:
    """Convert a rate-limit exception into structured guidance for the LLM."""
    return e.to_dict()


def register_all(
    registry: ToolRegistry,
    gh: GitHubClient,
    output_dir: Path,
    *,
    repos_root: Path | None = None,
) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)

    # ---------------------------------------------------------------------
    # GitHub REST API tools (rate-limited, no auth by default)
    # ---------------------------------------------------------------------

    def tool_repo_info(owner: str, repo: str) -> dict:
        try:
            data = gh.get_repo(owner, repo)
        except GitHubRateLimitError as e:
            return _rate_limit_payload(e)
        return {
            k: data.get(k)
            for k in [
                "full_name", "description", "language", "default_branch",
                "stargazers_count", "forks_count", "topics", "license",
                "homepage", "archived", "pushed_at", "size",
            ]
        }

    registry.register(Tool(
        name="github_get_repo_info",
        description="获取 GitHub 仓库的元信息（描述、主语言、默认分支、topics 等）。走 API，受 60/h 匿名限流约束。",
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

    def tool_tree(owner: str, repo: str, ref: str) -> dict:
        try:
            tree = gh.get_tree(owner, repo, ref)
        except GitHubRateLimitError as e:
            return _rate_limit_payload(e)
        truncated = False
        if len(tree) > MAX_TREE_ENTRIES:
            tree = tree[:MAX_TREE_ENTRIES]
            truncated = True
        slim = [{"path": t.get("path"), "type": t.get("type"), "size": t.get("size")} for t in tree]
        return {"entries": slim, "truncated": truncated, "count": len(slim)}

    registry.register(Tool(
        name="github_get_tree",
        description="递归获取仓库在指定 ref 下的完整目录树。走 API，大仓库会截断。若限流优先改用 local_list_tree。",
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

    def tool_file(owner: str, repo: str, path: str, ref: str | None = None) -> dict:
        try:
            data = gh.get_content(owner, repo, path, ref)
        except GitHubRateLimitError as e:
            return _rate_limit_payload(e)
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
        description="读取仓库中某个文件的内容（走 API，超 40KB 截断）。若限流优先改用 local_read_file。",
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

    def tool_readme(owner: str, repo: str) -> dict:
        try:
            content = gh.get_readme(owner, repo)
        except GitHubRateLimitError as e:
            return _rate_limit_payload(e)
        if content is None:
            return {"error": "no README"}
        content, truncated = _truncate(content, MAX_FILE_CHARS)
        return {"content": content, "truncated": truncated}

    registry.register(Tool(
        name="github_get_readme",
        description="读取仓库的 README 文件内容（走 API）。若限流改用 local_read_file 读 README.*。",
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

    # ---------------------------------------------------------------------
    # Local clone tools (no API rate limit; strategic primary path)
    # ---------------------------------------------------------------------

    def tool_prepare_local(owner: str, repo: str, force_refresh: bool = False) -> dict:
        try:
            prepared = git_local.prepare(
                owner, repo,
                repos_root=repos_root,
                force_refresh=bool(force_refresh),
            )
        except git_local.GitNotAvailableError as e:
            return {"error": "git_not_available", "message": str(e)}
        except git_local.GitCloneError as e:
            return {"error": "git_clone_failed", "message": str(e)}
        return {
            "path": str(prepared.path),
            "sha": prepared.sha,
            "source_url": prepared.source_url,
            "action": prepared.action,  # cloned / pulled / reused
            "fresh": prepared.fresh,
        }

    registry.register(Tool(
        name="github_prepare_local",
        description=(
            "把 GitHub 仓库（浅）克隆到本地缓存目录（~/.ut-helper/repos/），"
            "返回本地路径。**不走 API，不受限流**。缓存 TTL 24 小时，超时自动 pull。"
            "这是读取源码文件的首选工具——先 prepare_local，再用 local_* 系列读文件。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "owner": {"type": "string"},
                "repo": {"type": "string"},
                "force_refresh": {"type": "boolean", "description": "跳过 TTL 强制 pull 最新"},
            },
            "required": ["owner", "repo"],
        },
        func=tool_prepare_local,
    ))

    def _prepared_path(owner: str, repo: str) -> tuple[Path | None, dict | None]:
        """Resolve the local worktree; returns (path, error_dict)."""
        try:
            prepared = git_local.prepare(owner, repo, repos_root=repos_root)
        except git_local.GitNotAvailableError as e:
            return None, {"error": "git_not_available", "message": str(e)}
        except git_local.GitCloneError as e:
            return None, {"error": "git_clone_failed", "message": str(e)}
        return prepared.path, None

    def tool_local_list_tree(
        owner: str, repo: str,
        subpath: str = "",
        max_entries: int = local_fs.MAX_TREE_ENTRIES,
    ) -> dict:
        path, err = _prepared_path(owner, repo)
        if err:
            return err
        return local_fs.list_tree(path, subpath=subpath, max_entries=int(max_entries))

    registry.register(Tool(
        name="local_list_tree",
        description=(
            "列出已克隆到本地的仓库的文件树（默认忽略 .git / node_modules / __pycache__ 等噪音目录，"
            "并跳过二进制文件）。首次调用会自动克隆。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "owner": {"type": "string"},
                "repo": {"type": "string"},
                "subpath": {"type": "string", "description": "相对仓库根的子目录（留空即全仓库）"},
                "max_entries": {"type": "integer", "default": local_fs.MAX_TREE_ENTRIES},
            },
            "required": ["owner", "repo"],
        },
        func=tool_local_list_tree,
    ))

    def tool_local_read_file(
        owner: str, repo: str, path: str,
        max_chars: int = local_fs.MAX_FILE_CHARS,
    ) -> dict:
        repo_path, err = _prepared_path(owner, repo)
        if err:
            return err
        return local_fs.read_file(repo_path, path=path, max_chars=int(max_chars))

    registry.register(Tool(
        name="local_read_file",
        description=(
            "读取已克隆到本地的仓库中某个文件的文本内容（超 40KB 自动截断，二进制文件拒绝）。"
            "首次调用会自动克隆。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "owner": {"type": "string"},
                "repo": {"type": "string"},
                "path": {"type": "string", "description": "相对仓库根的文件路径"},
                "max_chars": {"type": "integer", "default": local_fs.MAX_FILE_CHARS},
            },
            "required": ["owner", "repo", "path"],
        },
        func=tool_local_read_file,
    ))

    def tool_local_grep(
        owner: str, repo: str,
        pattern: str,
        glob: str | None = None,
        case_sensitive: bool = False,
    ) -> dict:
        repo_path, err = _prepared_path(owner, repo)
        if err:
            return err
        return local_fs.grep(
            repo_path,
            pattern=pattern,
            glob=glob,
            case_sensitive=bool(case_sensitive),
        )

    registry.register(Tool(
        name="local_grep",
        description=(
            "在已克隆到本地的仓库里用正则搜索（跳过 .git/node_modules 等噪音、跳过二进制文件）。"
            "用于快速定位符号/配置项/关键字。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "owner": {"type": "string"},
                "repo": {"type": "string"},
                "pattern": {"type": "string", "description": "Python 正则表达式"},
                "glob": {"type": ["string", "null"], "description": "可选的 glob 过滤，如 '*.py'"},
                "case_sensitive": {"type": "boolean", "default": False},
            },
            "required": ["owner", "repo", "pattern"],
        },
        func=tool_local_grep,
    ))

    # ---------------------------------------------------------------------
    # Output
    # ---------------------------------------------------------------------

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
