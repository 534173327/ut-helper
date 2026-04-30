"""Tests for ut_helper.updater (offline, no network)."""

from __future__ import annotations

import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from ut_helper.updater import (
    InstallMode,
    UpdateResult,
    VersionInfo,
    _detect_install,
    _parse_ver,
    _version_gt,
    apply_update,
)


# ---------- version comparison ----------

@pytest.mark.parametrize(
    "s, expected",
    [
        ("0.1.0", (0, 1, 0)),
        ("v1.2.3", (1, 2, 3)),
        ("V2", (2, 0, 0)),
        ("3.4", (3, 4, 0)),
        ("   1.0.1   ", (1, 0, 1)),
        ("not-a-version", (0, 0, 0)),
        ("", (0, 0, 0)),
        # pre-release / build metadata get ignored
        ("1.2.3-beta.1", (1, 2, 3)),
        ("v0.1.0+build5", (0, 1, 0)),
    ],
)
def test_parse_ver(s, expected):
    assert _parse_ver(s) == expected


@pytest.mark.parametrize(
    "a, b, expected",
    [
        ("0.2.0", "0.1.0", True),
        ("v0.1.1", "0.1.0", True),
        ("0.1.0", "0.1.0", False),
        ("0.1.0", "0.1.1", False),
        ("1.0.0", "0.99.99", True),
        # prefix 'v' and pre-release tolerated
        ("v1.0.0", "1.0.0-rc1", False),
    ],
)
def test_version_gt(a, b, expected):
    assert _version_gt(a, b) is expected


# ---------- install-mode detection ----------

def test_detect_install_editable(tmp_path: Path):
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    pkg = repo / "ut_helper"
    pkg.mkdir()
    mode, git_root = _detect_install(pkg)
    assert mode is InstallMode.EDITABLE
    assert git_root == repo


def test_detect_install_pypi(tmp_path: Path):
    # Isolated directory without any .git anywhere up the tree.
    site_like = tmp_path / "site-packages" / "ut_helper"
    site_like.mkdir(parents=True)
    mode, git_root = _detect_install(site_like)
    assert mode is InstallMode.PYPI
    assert git_root is None


# ---------- apply_update guards ----------

def _make_info(**overrides) -> VersionInfo:
    base = dict(
        local="0.1.0",
        remote="0.2.0",
        remote_source="GitHub",
        install_mode=InstallMode.EDITABLE,
        install_path=Path("/fake"),
        git_root=Path("/fake"),
        is_dirty=False,
    )
    base.update(overrides)
    return VersionInfo(**base)


def test_apply_update_rejects_dirty_tree():
    info = _make_info(is_dirty=True)
    res = apply_update(info)
    assert not res.ok
    assert "未提交" in res.message or "stash" in res.message.lower()


def test_apply_update_rejects_unknown_install_mode():
    info = _make_info(install_mode=InstallMode.UNKNOWN, git_root=None, install_path=Path("/fake"))
    res = apply_update(info)
    assert not res.ok
    assert "无法识别" in res.message


def test_apply_update_editable_runs_git_pull(tmp_path: Path, monkeypatch):
    # Lay down a fake editable checkout.
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    info = _make_info(git_root=repo, install_path=repo / "ut_helper")

    calls: list[list[str]] = []

    def fake_run(cmd, cwd=None, capture_output=False, text=False, timeout=None):  # noqa: ARG001
        calls.append(cmd)
        # 'git remote' returns our preferred 'github' remote
        if cmd[:2] == ["git", "remote"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="github\norigin\n", stderr="")
        # 'git pull' succeeds
        if cmd[:2] == ["git", "pull"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="Already up to date.\n", stderr="")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    # apply_update re-reads local version at the end; stub it to avoid importlib.metadata.
    monkeypatch.setattr("ut_helper.updater._local_version", lambda: "0.2.0")

    res = apply_update(info)
    assert res.ok, res.message
    assert res.new_version == "0.2.0"
    # Must have consulted `git remote` then done `git pull --ff-only github main`.
    assert ["git", "remote"] in calls
    assert any(c[:2] == ["git", "pull"] and "github" in c and "main" in c for c in calls)


def test_apply_update_editable_reports_pull_failure(tmp_path: Path, monkeypatch):
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    info = _make_info(git_root=repo)

    def fake_run(cmd, cwd=None, capture_output=False, text=False, timeout=None):  # noqa: ARG001
        if cmd[:2] == ["git", "remote"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="origin\n", stderr="")
        if cmd[:2] == ["git", "pull"]:
            return subprocess.CompletedProcess(
                cmd, 1, stdout="", stderr="fatal: couldn't find remote ref main\n"
            )
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)

    res = apply_update(info)
    assert not res.ok
    assert "fatal" in res.message


def test_apply_update_pypi_runs_pip(monkeypatch):
    info = _make_info(install_mode=InstallMode.PYPI, git_root=None, install_path=Path("/fake"))

    seen: list[list[str]] = []

    def fake_run(cmd, cwd=None, capture_output=False, text=False, timeout=None):  # noqa: ARG001
        seen.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout="ok", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)

    res = apply_update(info)
    assert res.ok
    assert seen and seen[0][:3] == ["pip", "install", "-U"]
    assert seen[0][3] == "ut-helper"


# ---------- has_update ----------

def test_has_update_flag():
    assert _make_info(local="0.1.0", remote="0.2.0").has_update is True
    assert _make_info(local="0.2.0", remote="0.2.0").has_update is False
    assert _make_info(local="0.3.0", remote="0.2.0").has_update is False
    assert _make_info(local="0.1.0", remote=None).has_update is False
