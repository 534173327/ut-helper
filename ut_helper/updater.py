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


def apply_update(info: VersionInfo) -> UpdateResult:
    """Perform the update based on install_mode. Caller must have already
    asked the user for consent and made sure the tree is clean (for editable)."""
    if info.install_mode is InstallMode.EDITABLE:
        if info.git_root is None:
            return UpdateResult(False, "检测到可编辑安装但找不到 .git 目录，无法自动更新。")
        if info.is_dirty:
            return UpdateResult(
                False,
                "本地有未提交的修改，已中止更新。请先 `git stash` 或提交后再试。",
            )
        # Prefer 'github' remote if present, fall back to origin.
        remote = _pick_remote(info.git_root)
        try:
            pull = _git(info.git_root, "pull", "--ff-only", remote, "main", timeout=60.0)
        except subprocess.TimeoutExpired:
            return UpdateResult(False, "git pull 超时，请检查网络。")
        if pull.returncode != 0:
            return UpdateResult(
                False,
                f"git pull 失败：\n{pull.stderr.strip() or pull.stdout.strip()}",
            )
        # Re-probe local version after pull.
        new_local = _local_version()
        return UpdateResult(
            True,
            f"已拉取最新代码（来源 remote={remote}）。",
            new_version=new_local,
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
