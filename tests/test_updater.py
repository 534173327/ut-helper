"""Tests for ut_helper.updater (offline, no network)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from ut_helper.updater import (
    InstallMode,
    VersionInfo,
    _RESUME_RESET_HARD,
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
    site_like = tmp_path / "site-packages" / "ut_helper"
    site_like.mkdir(parents=True)
    mode, git_root = _detect_install(site_like)
    assert mode is InstallMode.PYPI
    assert git_root is None


# ---------- apply_update helpers ----------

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


def _fake_git_runner(script: dict[tuple[str, ...], subprocess.CompletedProcess]):
    """Return (fake_run, recorded_commands).

    `script` maps leading-token tuples to CompletedProcess results. Longest
    prefix match wins. Unmatched commands succeed with empty output.
    """
    recorded: list[list[str]] = []

    def run(cmd, cwd=None, capture_output=False, text=False, timeout=None):  # noqa: ARG001
        recorded.append(list(cmd))
        best_key = None
        for key in script.keys():
            if len(key) > len(cmd):
                continue
            if tuple(cmd[: len(key)]) == key:
                if best_key is None or len(key) > len(best_key):
                    best_key = key
        if best_key is None:
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        outcome = script[best_key]
        return subprocess.CompletedProcess(cmd, outcome.returncode, stdout=outcome.stdout, stderr=outcome.stderr)

    return run, recorded


def _ok(stdout: str = "") -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess([], 0, stdout=stdout, stderr="")


def _fail(stderr: str, rc: int = 1) -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess([], rc, stdout="", stderr=stderr)


# ---------- apply_update: guard paths ----------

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


# ---------- apply_update: editable happy path ----------

def test_apply_update_editable_fast_forward(tmp_path: Path, monkeypatch):
    """Happy path: fetch OK, on main, merge --ff-only succeeds."""
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    info = _make_info(git_root=repo, install_path=repo / "ut_helper")

    run, recorded = _fake_git_runner({
        ("git", "remote"): _ok("github\norigin\n"),
        ("git", "fetch"): _ok(),
        ("git", "symbolic-ref"): _ok("main\n"),
        ("git", "merge", "--ff-only"): _ok(),
    })
    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr("ut_helper.updater._local_version", lambda: "0.3.0")

    res = apply_update(info)
    assert res.ok, res.message
    assert res.new_version == "0.3.0"
    fetches = [c for c in recorded if c[:2] == ["git", "fetch"]]
    assert fetches and "github" in fetches[0]
    merges = [c for c in recorded if c[:2] == ["git", "merge"]]
    assert merges and "github/main" in merges[0]


# ---------- apply_update: detached HEAD recovery ----------

def test_apply_update_editable_detached_head_is_restored(tmp_path: Path, monkeypatch):
    """If HEAD is detached (e.g. user sitting on v0.2.0 tag), recreate local main."""
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    info = _make_info(git_root=repo, install_path=repo / "ut_helper")

    run, recorded = _fake_git_runner({
        ("git", "remote"): _ok("github\norigin\n"),
        ("git", "fetch"): _ok(),
        ("git", "symbolic-ref"): _fail("ref HEAD is not a symbolic ref"),
        ("git", "checkout", "-B", "main"): _ok(),
        ("git", "merge", "--ff-only"): _ok(),
    })
    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr("ut_helper.updater._local_version", lambda: "0.3.0")

    res = apply_update(info)
    assert res.ok, res.message
    assert any(c[:3] == ["git", "checkout", "-B"] for c in recorded)


def test_apply_update_refuses_to_auto_switch_from_other_branch(tmp_path: Path, monkeypatch):
    """If user is on 'feature-x', don't silently move them to main."""
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    info = _make_info(git_root=repo, install_path=repo / "ut_helper")

    run, _ = _fake_git_runner({
        ("git", "remote"): _ok("origin\n"),
        ("git", "fetch"): _ok(),
        ("git", "symbolic-ref"): _ok("feature-x\n"),
    })
    monkeypatch.setattr(subprocess, "run", run)

    res = apply_update(info)
    assert not res.ok
    assert "feature-x" in res.message
    assert "main" in res.message


# ---------- apply_update: diverged history (the v0.3.0 bug) ----------

def test_apply_update_diverged_history_requires_confirm(tmp_path: Path, monkeypatch):
    """When histories have diverged (e.g. upstream was force-pushed), the
    first call returns need_confirm and does NOT touch the working tree."""
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    info = _make_info(git_root=repo, install_path=repo / "ut_helper")

    run, recorded = _fake_git_runner({
        ("git", "remote"): _ok("origin\n"),
        ("git", "fetch"): _ok(),
        ("git", "symbolic-ref"): _ok("main\n"),
        ("git", "merge", "--ff-only"): _fail(
            "fatal: Not possible to fast-forward, aborting."
        ),
    })
    monkeypatch.setattr(subprocess, "run", run)

    res = apply_update(info)
    assert not res.ok
    assert res.need_confirm
    assert res.resume_token == _RESUME_RESET_HARD
    assert res.confirm_prompt and "reset" in res.confirm_prompt.lower()
    # Critically: no reset should have been attempted yet.
    assert not any(c[:2] == ["git", "reset"] for c in recorded)


def test_apply_update_diverged_history_resets_with_token(tmp_path: Path, monkeypatch):
    """Second call with the resume_token actually performs reset --hard."""
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    info = _make_info(git_root=repo, install_path=repo / "ut_helper")

    run, recorded = _fake_git_runner({
        ("git", "remote"): _ok("origin\n"),
        ("git", "fetch"): _ok(),
        ("git", "symbolic-ref"): _ok("main\n"),
        ("git", "merge", "--ff-only"): _fail(
            "fatal: Not possible to fast-forward, aborting."
        ),
        ("git", "reset", "--hard"): _ok(),
    })
    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr("ut_helper.updater._local_version", lambda: "0.4.0")

    res = apply_update(info, resume_token=_RESUME_RESET_HARD)
    assert res.ok, res.message
    resets = [c for c in recorded if c[:3] == ["git", "reset", "--hard"]]
    assert resets and "origin/main" in resets[0]


def test_apply_update_reports_fetch_failure(tmp_path: Path, monkeypatch):
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    info = _make_info(git_root=repo)

    run, _ = _fake_git_runner({
        ("git", "remote"): _ok("origin\n"),
        ("git", "fetch"): _fail("fatal: unable to access https://gitee.com/"),
    })
    monkeypatch.setattr(subprocess, "run", run)

    res = apply_update(info)
    assert not res.ok
    assert "fetch" in res.message.lower()


# ---------- apply_update: PyPI ----------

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
