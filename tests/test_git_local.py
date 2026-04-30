"""Tests for git_local clone/pull/TTL orchestration.

The subprocess `git` is stubbed so we don't actually hit the network;
these tests focus on orchestration logic: caching, TTL, metadata, errors.
"""

from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path

import pytest

from ut_helper.tools import git_local


@pytest.fixture()
def patched_git(tmp_path: Path, monkeypatch):
    """Stub _which_git and subprocess.run so we control clone/pull behavior."""
    monkeypatch.setattr(git_local, "_which_git", lambda: "/fake/git")

    state = {"clones": [], "pulls": 0, "pull_returncode": 0, "clone_returncode": 0, "pull_err": ""}

    def fake_run(args, cwd=None, capture_output=False, text=False, timeout=None):  # noqa: ARG001
        # git clone --depth=1 --single-branch URL DIR
        if len(args) >= 3 and args[1] == "clone":
            dest = Path(args[-1])
            if state["clone_returncode"] == 0:
                dest.mkdir(parents=True, exist_ok=True)
                (dest / ".git").mkdir(parents=True, exist_ok=True)
                (dest / "README.md").write_text("hi\n", encoding="utf-8")
                state["clones"].append(args[-2])  # URL
                return subprocess.CompletedProcess(args, 0, stdout="", stderr="")
            return subprocess.CompletedProcess(
                args, state["clone_returncode"], stdout="", stderr="clone failed\n"
            )

        # git pull --ff-only --depth=1
        if len(args) >= 2 and args[1] == "pull":
            state["pulls"] += 1
            return subprocess.CompletedProcess(
                args,
                state["pull_returncode"],
                stdout="" if state["pull_returncode"] == 0 else "",
                stderr=state["pull_err"] if state["pull_returncode"] else "",
            )

        # git rev-parse --short HEAD
        if args[:2] == ["git", "rev-parse"]:
            return subprocess.CompletedProcess(args, 0, stdout="abcdef1\n", stderr="")

        return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    return state


# ---------- fresh clone ----------

def test_prepare_clones_first_time(tmp_path: Path, patched_git):
    info = git_local.prepare("o", "r", repos_root=tmp_path)
    assert info.action == "cloned"
    assert info.fresh
    assert info.path.exists()
    assert (info.path / "README.md").exists()
    meta = json.loads((info.path / ".ut-helper-meta.json").read_text())
    assert "cloned_at" in meta
    assert "last_pull_at" in meta


def test_prepare_reuses_fresh_cache(tmp_path: Path, patched_git):
    first = git_local.prepare("o", "r", repos_root=tmp_path)
    assert first.action == "cloned"
    # Immediate second call: within TTL -> should reuse (no pull).
    second = git_local.prepare("o", "r", repos_root=tmp_path)
    assert second.action == "reused"
    assert not second.fresh
    assert patched_git["pulls"] == 0


def test_prepare_pulls_when_stale(tmp_path: Path, patched_git):
    first = git_local.prepare("o", "r", repos_root=tmp_path)
    # Age the metadata beyond TTL.
    meta_path = first.path / ".ut-helper-meta.json"
    meta = json.loads(meta_path.read_text())
    meta["last_pull_at"] = time.time() - 48 * 3600
    meta_path.write_text(json.dumps(meta), encoding="utf-8")

    second = git_local.prepare("o", "r", repos_root=tmp_path)
    assert second.action == "pulled"
    assert second.fresh
    assert patched_git["pulls"] == 1


def test_prepare_force_refresh_bypasses_ttl(tmp_path: Path, patched_git):
    git_local.prepare("o", "r", repos_root=tmp_path)
    info = git_local.prepare("o", "r", repos_root=tmp_path, force_refresh=True)
    assert info.action == "pulled"
    assert patched_git["pulls"] == 1


def test_prepare_pull_failure_serves_stale_copy(tmp_path: Path, patched_git):
    first = git_local.prepare("o", "r", repos_root=tmp_path)
    # Age cache.
    meta_path = first.path / ".ut-helper-meta.json"
    meta = json.loads(meta_path.read_text())
    meta["last_pull_at"] = time.time() - 48 * 3600
    meta_path.write_text(json.dumps(meta), encoding="utf-8")
    # Make pull fail.
    patched_git["pull_returncode"] = 1
    patched_git["pull_err"] = "network unreachable"

    # Must NOT raise—serves stale but doesn't block user.
    info = git_local.prepare("o", "r", repos_root=tmp_path)
    assert info.action == "reused"
    meta_after = json.loads(meta_path.read_text())
    assert "last_pull_error" in meta_after


def test_prepare_clone_failure_raises(tmp_path: Path, patched_git):
    patched_git["clone_returncode"] = 128
    with pytest.raises(git_local.GitCloneError):
        git_local.prepare("missing", "nope", repos_root=tmp_path)


def test_prepare_refuses_non_git_existing_dir(tmp_path: Path, patched_git):
    target = tmp_path / "o__r"
    target.mkdir()
    (target / "someone_else.txt").write_text("hi", encoding="utf-8")
    with pytest.raises(git_local.GitCloneError):
        git_local.prepare("o", "r", repos_root=tmp_path)


def test_prepare_git_not_installed(tmp_path: Path, monkeypatch):
    # Force _which_git to raise.
    def no_git():
        raise git_local.GitNotAvailableError("no git")
    monkeypatch.setattr(git_local, "_which_git", no_git)
    with pytest.raises(git_local.GitNotAvailableError):
        git_local.prepare("o", "r", repos_root=tmp_path)
