"""Version detection and self-update machinery.

Separated from session.py so it can be unit-tested without pulling in
rich/prompt_toolkit. The REPL layer glues this to the user.
"""

from __future__ import annotations

import importlib.metadata as _md
import re
import subprocess
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any

import httpx


# Ordered list of (name, api_latest_tag_url).
# We try GitHub first (stable API, good release primitives) and fall back
# to Gitee for users behind the GFW.
_TAG_SOURCES = [
    (
        "GitHub",
        "https://api.github.com/repos/534173327/ut-helper/releases/latest",
        "https://api.github.com/repos/534173327/ut-helper/tags",
    ),
    (
        "Gitee",
        "https://gitee.com/api/v5/repos/lhyd789/ut-helper/releases/latest",
        "https://gitee.com/api/v5/repos/lhyd789/ut-helper/tags",
    ),
]


class InstallMode(Enum):
    EDITABLE = "editable"   # pip install -e . (development checkout)
    PYPI = "pypi"           # pip install ut-helper
    UNKNOWN = "unknown"


@dataclass
class VersionInfo:
    local: str
    remote: str | None
    remote_source: str | None           # "GitHub" / "Gitee" / None if lookup failed
    install_mode: InstallMode
    install_path: Path                  # directory of the installed package
    git_root: Path | None               # for editable installs only
    is_dirty: bool = False              # working tree status (editable only)

    @property
    def has_update(self) -> bool:
        if not self.remote:
            return False
        return _version_gt(self.remote, self.local)


_VER_RE = re.compile(r"(\d+)(?:\.(\d+))?(?:\.(\d+))?")


def _version_gt(a: str, b: str) -> bool:
    """Semver-lite comparison. Strips leading 'v', ignores pre-release."""
    return _parse_ver(a) > _parse_ver(b)


def _parse_ver(s: str) -> tuple[int, int, int]:
    s = (s or "").lstrip("vV").strip()
    m = _VER_RE.search(s)
    if not m:
        return (0, 0, 0)
    return (
        int(m.group(1) or 0),
        int(m.group(2) or 0),
        int(m.group(3) or 0),
    )


def _local_version() -> str:
    # Prefer importlib.metadata (installed distribution), fall back to package __version__.
    try:
        return _md.version("ut-helper")
    except _md.PackageNotFoundError:  # pragma: no cover
        from . import __version__
        return __version__


def _detect_install(package_dir: Path) -> tuple[InstallMode, Path | None]:
    """Return (mode, git_root). git_root is only meaningful for EDITABLE."""
    # Walk up from package_dir looking for a .git directory.
    for candidate in [package_dir, *package_dir.parents]:
        if (candidate / ".git").is_dir():
            # editable install: the package was imported directly from a checkout.
            return InstallMode.EDITABLE, candidate
    # No .git: assume it was installed via pip from PyPI (or sdist/wheel).
    return InstallMode.PYPI, None


def _git(cwd: Path, *args: str, timeout: float = 15.0) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def _is_dirty(git_root: Path) -> bool:
    try:
        cp = _git(git_root, "status", "--porcelain")
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return False
    return bool(cp.stdout.strip()) if cp.returncode == 0 else False


def _fetch_remote_version(timeout: float = 8.0) -> tuple[str | None, str | None]:
    """Return (version, source_name). None if everything fails."""
    headers = {"User-Agent": "ut-helper-updater"}
    for name, release_url, tags_url in _TAG_SOURCES:
        # 1) try /releases/latest
        try:
            with httpx.Client(timeout=timeout, headers=headers) as client:
                r = client.get(release_url)
            if r.status_code == 200:
                data = r.json()
                tag = data.get("tag_name") or data.get("name")
                if tag:
                    return tag.lstrip("vV"), name
        except Exception:  # noqa: BLE001
            pass
        # 2) fall back to /tags
        try:
            with httpx.Client(timeout=timeout, headers=headers) as client:
                r = client.get(tags_url)
            if r.status_code == 200:
                tags = r.json()
                if isinstance(tags, list) and tags:
                    tag = tags[0].get("name")
                    if tag:
                        return tag.lstrip("vV"), name
        except Exception:  # noqa: BLE001
            pass
    return None, None


def probe_version(check_remote: bool = True) -> VersionInfo:
    """Collect everything the UI needs to show /version."""
    local = _local_version()
    # The package directory on disk (works for both editable and pypi installs).
    import ut_helper as _pkg
    package_dir = Path(_pkg.__file__).resolve().parent

    mode, git_root = _detect_install(package_dir)
    dirty = bool(git_root) and _is_dirty(git_root)

    remote, source = (None, None)
    if check_remote:
        remote, source = _fetch_remote_version()

    return VersionInfo(
        local=local,
        remote=remote,
        remote_source=source,
        install_mode=mode,
        install_path=package_dir,
        git_root=git_root,
        is_dirty=dirty,
    )


@dataclass
class UpdateResult:
    ok: bool
    message: str
    new_version: str | None = None
    # 可选：当升级需要"潜在破坏性操作"时，apply_update 会返回 need_confirm=True
    # 以及一个 resume_token；UI 层拿到用户确认后再次调用 apply_update(info,
    # resume_token=token) 执行真正的动作。
    need_confirm: bool = False
    confirm_prompt: str | None = None
    resume_token: str | None = None


# ---- tokens that the UI must echo back to proceed with destructive ops ----
_RESUME_RESET_HARD = "reset-hard-to-remote"


def _current_branch(git_root: Path) -> str | None:
    """Return current branch name, or None if detached HEAD."""
    try:
        cp = _git(git_root, "symbolic-ref", "--short", "-q", "HEAD")
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None
    if cp.returncode != 0:
        return None
    name = cp.stdout.strip()
    return name or None


def _try_fetch(git_root: Path, remote: str) -> subprocess.CompletedProcess:
    return _git(git_root, "fetch", remote, "--tags", "--prune", timeout=60.0)


def _try_switch_to_main(git_root: Path, remote: str) -> tuple[bool, str]:
    """Make sure we're on local `main` tracking <remote>/main.

    Returns (ok, message). Safe to call whether or not we're already on main.
    """
    cur = _current_branch(git_root)
    if cur == "main":
        return True, ""
    # Try to check out local main; create it from remote if missing.
    if cur is None:
        # Detached HEAD: create/reset local main to remote/main.
        cp = _git(git_root, "checkout", "-B", "main", f"{remote}/main")
        if cp.returncode != 0:
            return False, (cp.stderr or cp.stdout or "").strip()
        return True, ""
    # On some other branch: refuse to silently move the user around.
    return False, (
        f"当前分支是 `{cur}` 而不是 `main`。为安全起见不自动切换，"
        f"请手动 `git checkout main` 后重试 /update。"
    )


def _fast_forward(git_root: Path, remote: str) -> tuple[bool, str, bool]:
    """Try `git merge --ff-only <remote>/main`.

    Returns (ok, message, diverged). `diverged=True` signals that the merge
    is impossible because histories diverged—caller can offer reset-hard.
    """
    cp = _git(git_root, "merge", "--ff-only", f"{remote}/main", timeout=30.0)
    if cp.returncode == 0:
        return True, "", False
    msg = (cp.stderr or cp.stdout or "").strip()
    # git's error wording varies by version; detect the diverging case.
    diverging = (
        "not possible to fast-forward" in msg.lower()
        or "refusing to merge" in msg.lower()
        or "diverging" in msg.lower()
        or "non-fast-forward" in msg.lower()
    )
    return False, msg, diverging


def _reset_hard(git_root: Path, remote: str) -> tuple[bool, str]:
    cp = _git(git_root, "reset", "--hard", f"{remote}/main", timeout=30.0)
    if cp.returncode == 0:
        return True, ""
    return False, (cp.stderr or cp.stdout or "").strip()


def apply_update(
    info: VersionInfo,
    *,
    resume_token: str | None = None,
) -> UpdateResult:
    """Perform the update based on install_mode.

    Workflow for editable installs:
      1. Reject if dirty.
      2. Fetch remote.
      3. If HEAD is detached / on a wrong branch: try to restore `main`.
      4. Try fast-forward merge.
      5. If histories have diverged (e.g. repo was force-pushed upstream):
         - First call returns need_confirm=True with a resume_token.
         - After the UI confirms, a second call with the same token will
           `git reset --hard <remote>/main`.

    Workflow for PyPI installs: `pip install -U ut-helper`.
    """
    if info.install_mode is InstallMode.EDITABLE:
        if info.git_root is None:
            return UpdateResult(False, "检测到可编辑安装但找不到 .git 目录，无法自动更新。")
        if info.is_dirty:
            return UpdateResult(
                False,
                "本地有未提交的修改，已中止更新。请先 `git stash` 或提交后再试。",
            )

        remote = _pick_remote(info.git_root)

        # 1) Fetch first. pull == fetch+merge, but doing it in two steps lets
        # us give precise error messages and also recover from odd states
        # (detached HEAD, divergent history).
        try:
            fetch = _try_fetch(info.git_root, remote)
        except subprocess.TimeoutExpired:
            return UpdateResult(False, "git fetch 超时，请检查网络。")
        if fetch.returncode != 0:
            return UpdateResult(
                False,
                f"git fetch 失败：\n{(fetch.stderr or fetch.stdout).strip()}",
            )

        # 2) Ensure we're on local `main` tracking <remote>/main.
        ok, err = _try_switch_to_main(info.git_root, remote)
        if not ok:
            return UpdateResult(False, err or "无法切换到 main 分支。")

        # 3) Fast-forward if possible.
        try:
            ok, err, diverged = _fast_forward(info.git_root, remote)
        except subprocess.TimeoutExpired:
            return UpdateResult(False, "git merge 超时，请检查网络。")
        if ok:
            new_local = _local_version()
            return UpdateResult(
                True,
                f"已拉取最新代码（fast-forward，来源 {remote}）。",
                new_version=new_local,
            )

        # 4) Diverged history: offer reset-hard with explicit user consent.
        if diverged:
            if resume_token != _RESUME_RESET_HARD:
                return UpdateResult(
                    False,
                    "本地历史和远端已分叉（多半是上游 force-push 过导致）。"
                    "升级需要把本地 main 重置到 `%s/main`。"
                    "由于工作区是干净的，此操作**不会**丢失你的代码改动，"
                    "但会丢弃本地在 main 分支上的独立 commit（如果有）。"
                    % remote,
                    need_confirm=True,
                    confirm_prompt=f"是否执行 `git reset --hard {remote}/main`？",
                    resume_token=_RESUME_RESET_HARD,
                )
            ok, err2 = _reset_hard(info.git_root, remote)
            if not ok:
                return UpdateResult(False, f"git reset --hard 失败：\n{err2}")
            new_local = _local_version()
            return UpdateResult(
                True,
                f"已把 main 重置到 {remote}/main 并同步最新代码。",
                new_version=new_local,
            )

        # 5) Other merge errors: pass through.
        return UpdateResult(False, f"git merge 失败：\n{err}")

    if info.install_mode is InstallMode.PYPI:
        try:
            cp = subprocess.run(
                ["pip", "install", "-U", "ut-helper"],
                capture_output=True, text=True, timeout=180.0,
            )
        except (FileNotFoundError, subprocess.TimeoutExpired) as e:
            return UpdateResult(False, f"无法执行 pip：{e}")
        if cp.returncode != 0:
            return UpdateResult(
                False,
                f"pip install -U 失败：\n{cp.stderr.strip()[-500:]}",
            )
        return UpdateResult(True, "pip 已执行升级。下次启动生效。")

    return UpdateResult(
        False,
        "无法识别当前的安装方式（非 git checkout 也非 pip 安装），请手动更新。",
    )

    if info.install_mode is InstallMode.PYPI:
        try:
            cp = subprocess.run(
                ["pip", "install", "-U", "ut-helper"],
                capture_output=True, text=True, timeout=180.0,
            )
        except (FileNotFoundError, subprocess.TimeoutExpired) as e:
            return UpdateResult(False, f"无法执行 pip：{e}")
        if cp.returncode != 0:
            return UpdateResult(
                False,
                f"pip install -U 失败：\n{cp.stderr.strip()[-500:]}",
            )
        return UpdateResult(True, "pip 已执行升级。下次启动生效。")

    return UpdateResult(
        False,
        "无法识别当前的安装方式（非 git checkout 也非 pip 安装），请手动更新。",
    )


def _pick_remote(git_root: Path) -> str:
    """Prefer 'github' (faster/stabler), fall back to 'origin'."""
    try:
        cp = _git(git_root, "remote")
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return "origin"
    remotes = cp.stdout.split() if cp.returncode == 0 else []
    for pref in ("github", "origin"):
        if pref in remotes:
            return pref
    return remotes[0] if remotes else "origin"
