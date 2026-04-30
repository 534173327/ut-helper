"""Tests for local_fs tools (filesystem sandboxing, list/read/grep)."""

from __future__ import annotations

from pathlib import Path

import pytest

from ut_helper.tools import local_fs


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    """Lay out a minimal fake repo."""
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text(
        "def hello():\n    return 'world'\n", encoding="utf-8"
    )
    (tmp_path / "README.md").write_text("# demo\nHello world\n", encoding="utf-8")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "guide.md").write_text("doc\n", encoding="utf-8")

    # Noise we must skip
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "a.js").write_text("noise\n", encoding="utf-8")
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "HEAD").write_text("ref\n", encoding="utf-8")

    # Binary file
    (tmp_path / "logo.png").write_bytes(b"\x89PNG\r\n\x00" + b"\x00" * 100)

    return tmp_path


# ---------- list_tree ----------

def test_list_tree_skips_noise(repo: Path):
    r = local_fs.list_tree(repo)
    paths = {e["path"] for e in r["entries"]}
    assert "src/app.py" in paths
    assert "README.md" in paths
    assert "docs/guide.md" in paths
    # noise
    assert not any(p.startswith("node_modules/") for p in paths)
    assert not any(p.startswith(".git/") for p in paths)
    assert "logo.png" in paths  # list_tree still lists it; only reads/greps skip binaries


def test_list_tree_subpath(repo: Path):
    r = local_fs.list_tree(repo, subpath="src")
    assert all(e["path"].startswith("src/") for e in r["entries"])
    assert r["count"] >= 1


def test_list_tree_rejects_escape(repo: Path):
    assert "error" in local_fs.list_tree(repo, subpath="../../etc")
    assert "error" in local_fs.list_tree(repo, subpath="/etc")


def test_list_tree_missing_subpath(repo: Path):
    r = local_fs.list_tree(repo, subpath="nonexistent")
    assert "error" in r


# ---------- read_file ----------

def test_read_file_happy(repo: Path):
    r = local_fs.read_file(repo, path="src/app.py")
    assert r["content"].startswith("def hello")
    assert not r["truncated"]


def test_read_file_rejects_binary(repo: Path):
    r = local_fs.read_file(repo, path="logo.png")
    assert "error" in r and "binary" in r["error"]


def test_read_file_rejects_directory(repo: Path):
    r = local_fs.read_file(repo, path="src")
    assert "error" in r and "directory" in r["error"]


def test_read_file_rejects_escape(repo: Path):
    assert "error" in local_fs.read_file(repo, path="../secret")
    assert "error" in local_fs.read_file(repo, path="/etc/passwd")


def test_read_file_truncates(repo: Path):
    big = repo / "big.txt"
    big.write_text("x" * 50_000, encoding="utf-8")
    r = local_fs.read_file(repo, path="big.txt", max_chars=1000)
    assert r["truncated"]
    assert len(r["content"]) <= 1500  # content + <truncated> marker
    assert "<truncated>" in r["content"]


def test_read_file_not_found(repo: Path):
    r = local_fs.read_file(repo, path="missing.py")
    assert "error" in r


# ---------- grep ----------

def test_grep_finds_symbol(repo: Path):
    r = local_fs.grep(repo, pattern=r"def\s+hello")
    assert r["matches"]
    m = r["matches"][0]
    assert m["path"] == "src/app.py"
    assert m["line"] == 1
    assert "hello" in m["text"]


def test_grep_case_insensitive_by_default(repo: Path):
    r = local_fs.grep(repo, pattern="HELLO")
    # Both README "Hello world" and src/app.py "def hello" should hit.
    paths = {m["path"] for m in r["matches"]}
    assert "src/app.py" in paths
    assert "README.md" in paths


def test_grep_case_sensitive(repo: Path):
    r = local_fs.grep(repo, pattern="HELLO", case_sensitive=True)
    assert not r["matches"]


def test_grep_respects_glob(repo: Path):
    r = local_fs.grep(repo, pattern="hello", glob="*.py")
    assert all(m["path"].endswith(".py") for m in r["matches"])


def test_grep_skips_noise_dirs(repo: Path):
    (repo / "node_modules" / "b.js").write_text("hello from noise\n", encoding="utf-8")
    r = local_fs.grep(repo, pattern="hello from noise")
    assert not r["matches"]


def test_grep_bad_regex(repo: Path):
    r = local_fs.grep(repo, pattern="(")
    assert "error" in r


def test_grep_empty_pattern(repo: Path):
    r = local_fs.grep(repo, pattern="")
    assert "error" in r
