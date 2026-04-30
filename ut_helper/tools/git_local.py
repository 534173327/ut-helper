"""Local git clone + TTL-based cache for GitHub repos.

Why this exists:
- GitHub REST API is rate-limited to 60 req/h anonymously. A single project
  analyze SOP burns 10-15 of those. Shared IPs run dry fast.
- Anonymous `git clone` has no such quota. It is the strategic fallback
  (and will become the primary path) for reading source files.

Layout on disk:
  ~/.ut-helper/repos/
    <owner>__<repo>/
      .ut-helper-meta.json    # { sha, cloned_at, last_pull_at }
      <actual git worktree>

Strategy (beta cache, TTL 24h):
- prepare(owner, repo) -> local Path
    * If no clone yet: git clone --depth=1 --single-branch <url> <dir>
    * If clone exists and last_pull_at < TTL ago: reuse as-is
    * If clone exists and stale: git pull --ff-only (best-effort;
      failure doesn't block, we log and reuse old content)
- force=True bypasses TTL.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path


DEFAULT_REPOS_ROOT = Path(os.path.expanduser("~")) / ".ut-helper" / "repos"
DEFAULT_TTL_SECONDS = 24 * 3600  # 24h

# Mirror sources to try, in order. For each we try HTTPS + .git URL.
# GitHub is primary; we also try Gitee's GitHub mirror for flaky networks.
_REMOTE_URL_BUILDERS = [
    lambda owner, repo: f"https://github.com/{owner}/{repo}.git",
    # Gitee mirrors can be created by users; not all exist, but falling
    # back is cheap if the user has proxies / mirror registered under
    # their Gitee namespace.
]


class GitNotAvailableError(RuntimeError):
    """Raised when the `git` CLI cannot be found on PATH."""


class GitCloneError(RuntimeError):
    """Raised when clone of a public repo fails (network / 404 / auth)."""


@dataclass
class PreparedRepo:
    """Result of preparing a local worktree for a GitHub project."""

    owner: str
    repo: str
    path: Path           # absolute path to the local worktree
    fresh: bool          # True if we just cloned/pulled this call
    sha: str | None      # current HEAD short SHA, if detectable
    source_url: str      # the remote URL that succeeded
    action: str          # "cloned" / "pulled" / "reused"


def _which_git() -> str:
    """Return path to a usable git binary, or raise."""
    from shutil import which
    p = which("git")
    if not p:
        raise GitNotAvailableError(
            "找不到 `git` 命令。请先安装 Git（macOS: 已内置；Linux: apt/yum install git；"
            "Windows: https://git-scm.com/）。"
        )
    return p


def _run(
    args: list[str],
    cwd: Path | None = None,
    timeout: float = 120.0,
) -> subprocess.CompletedProcess:
    return subprocess.run(
        args,
        cwd=str(cwd) if cwd else None,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def _slug(owner: str, repo: str) -> str:
    # 文件系统可读友好；避免使用 '/'。
    return f"{owner}__{repo}"


def _meta_path(worktree: Path) -> Path:
    return worktree / ".ut-helper-meta.json"


def _read_meta(worktree: Path) -> dict:
    p = _meta_path(worktree)
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def _write_meta(worktree: Path, meta: dict) -> None:
    _meta_path(worktree).write_text(
        json.dumps(meta, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def _head_sha(worktree: Path) -> str | None:
    try:
        cp = _run(["git", "rev-parse", "--short", "HEAD"], cwd=worktree, timeout=10)
    except Exception:  # noqa: BLE001
        return None
    if cp.returncode != 0:
        return None
    return cp.stdout.strip() or None


def _is_git_worktree(path: Path) -> bool:
    return path.exists() and (path / ".git").exists()


def prepare(
    owner: str,
    repo: str,
    *,
    repos_root: Path | None = None,
    ttl_seconds: int = DEFAULT_TTL_SECONDS,
    force_refresh: bool = False,
    clone_timeout: float = 180.0,
    pull_timeout: float = 60.0,
) -> PreparedRepo:
    """Ensure a local clone exists and is fresh enough; return its path."""
    root = (repos_root or DEFAULT_REPOS_ROOT).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    worktree = root / _slug(owner, repo)

    git_path = _which_git()
    now = time.time()

    # Case A: fresh clone (never seen this repo, or corrupt directory).
    if not _is_git_worktree(worktree):
        # If the directory is somehow there but not a git repo, refuse to wipe
        # silently—that would surprise users.
        if worktree.exists():
            raise GitCloneError(
                f"目标路径已存在但不是一个 git 仓库：{worktree}。请手动清理后重试。"
            )
        last_err = ""
        for build in _REMOTE_URL_BUILDERS:
            url = build(owner, repo)
            cp = _run(
                [git_path, "clone", "--depth=1", "--single-branch", url, str(worktree)],
                timeout=clone_timeout,
            )
            if cp.returncode == 0:
                meta = {"sha": _head_sha(worktree), "cloned_at": now, "last_pull_at": now, "source_url": url}
                _write_meta(worktree, meta)
                return PreparedRepo(
                    owner=owner, repo=repo, path=worktree, fresh=True,
                    sha=meta["sha"], source_url=url, action="cloned",
                )
            last_err = (cp.stderr or cp.stdout or "").strip()[-400:]
        raise GitCloneError(
            f"git clone 失败（{owner}/{repo}）：{last_err or '未知错误'}。"
            f"如果是私有仓库，当前版本暂不支持；如果是网络问题，请检查代理设置。"
        )

    # Case B: already cloned, decide whether to pull.
    meta = _read_meta(worktree)
    last_pull = float(meta.get("last_pull_at") or 0)
    stale = force_refresh or (now - last_pull) > ttl_seconds
    source_url = meta.get("source_url") or f"https://github.com/{owner}/{repo}.git"

    if not stale:
        return PreparedRepo(
            owner=owner, repo=repo, path=worktree, fresh=False,
            sha=_head_sha(worktree), source_url=source_url, action="reused",
        )

    # Try to pull. Best-effort: if it fails we still serve the stale content.
    cp = _run(
        [git_path, "pull", "--ff-only", "--depth=1"],
        cwd=worktree,
        timeout=pull_timeout,
    )
    sha = _head_sha(worktree)
    if cp.returncode == 0:
        meta.update({"last_pull_at": now, "sha": sha})
        _write_meta(worktree, meta)
        return PreparedRepo(
            owner=owner, repo=repo, path=worktree, fresh=True,
            sha=sha, source_url=source_url, action="pulled",
        )

    # Pull failed; note the attempt but continue with existing tree.
    meta.update({"last_pull_at": now, "last_pull_error": (cp.stderr or cp.stdout or "").strip()[-300:]})
    _write_meta(worktree, meta)
    return PreparedRepo(
        owner=owner, repo=repo, path=worktree, fresh=False,
        sha=sha, source_url=source_url, action="reused",
    )
