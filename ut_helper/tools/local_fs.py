"""Filesystem tools scoped to a prepared local repo.

All paths are validated to live *inside* the prepared worktree, so the LLM
cannot read files outside the cache directory (which is itself inside the
user's home under ~/.ut-helper/repos/).
"""

from __future__ import annotations

import fnmatch
import re
from pathlib import Path
from typing import Iterable


# Defaults mirror GitHub's rate-limited tools, so SOP numbers stay valid.
MAX_TREE_ENTRIES = 2000
MAX_FILE_CHARS = 40000
MAX_GREP_MATCHES = 200

# Directories we never traverse—noise for code reading.
_SKIP_DIRS = {
    ".git", ".hg", ".svn",
    "node_modules", "__pycache__", ".pytest_cache", ".mypy_cache",
    ".ruff_cache", ".tox", ".venv", "venv", "env",
    "dist", "build", "target", "out",
    ".idea", ".vscode",
}

# Binary-ish extensions we skip by default when listing / searching.
_SKIP_EXT = {
    ".png", ".jpg", ".jpeg", ".gif", ".ico", ".webp", ".bmp", ".svg",
    ".pdf", ".zip", ".tar", ".gz", ".tgz", ".bz2", ".7z", ".rar",
    ".exe", ".dll", ".so", ".dylib", ".bin", ".class", ".jar", ".wasm",
    ".mp3", ".mp4", ".mov", ".avi", ".ogg", ".flac", ".wav",
    ".pyc", ".pyo", ".o", ".a",
}


def _sanitize_inside(root: Path, rel: str) -> Path:
    """Resolve `rel` under `root`, rejecting absolute paths and traversal."""
    if rel is None:
        raise ValueError("path required")
    rel = rel.strip()
    if not rel or rel in (".", "./"):
        return root.resolve()
    p = Path(rel)
    if p.is_absolute() or any(part == ".." for part in p.parts):
        raise ValueError("path must be relative and within the repo")
    target = (root / p).resolve()
    try:
        target.relative_to(root.resolve())
    except ValueError as e:
        raise ValueError("path escapes repo") from e
    return target


def _iter_files(root: Path, sub: Path) -> Iterable[Path]:
    """Yield files under `sub` while honoring skip rules."""
    for p in sub.rglob("*"):
        # Skip entire subtrees whose ancestor dir name is in _SKIP_DIRS.
        rel_parts = p.relative_to(root).parts
        if any(part in _SKIP_DIRS for part in rel_parts):
            continue
        if p.is_file():
            yield p


def list_tree(
    repo_path: Path,
    *,
    subpath: str = "",
    max_entries: int = MAX_TREE_ENTRIES,
) -> dict:
    """List file entries under `subpath` (relative), sandboxed to repo_path."""
    try:
        sub = _sanitize_inside(repo_path, subpath)
    except ValueError as e:
        return {"error": str(e)}
    if not sub.exists():
        return {"error": f"path not found: {subpath}"}

    entries = []
    truncated = False
    for p in _iter_files(repo_path, sub if sub.is_dir() else sub.parent):
        if len(entries) >= max_entries:
            truncated = True
            break
        try:
            size = p.stat().st_size
        except OSError:
            size = 0
        entries.append(
            {
                "path": str(p.relative_to(repo_path)),
                "size": size,
            }
        )
    return {
        "entries": entries,
        "count": len(entries),
        "truncated": truncated,
        "root": str(repo_path),
    }


def _is_probably_binary(p: Path) -> bool:
    if p.suffix.lower() in _SKIP_EXT:
        return True
    # Cheap heuristic: peek at first 2KB for NULs.
    try:
        with p.open("rb") as f:
            chunk = f.read(2048)
    except OSError:
        return True
    return b"\x00" in chunk


def read_file(
    repo_path: Path,
    *,
    path: str,
    max_chars: int = MAX_FILE_CHARS,
) -> dict:
    """Read a single file's content, truncated for safety."""
    try:
        target = _sanitize_inside(repo_path, path)
    except ValueError as e:
        return {"error": str(e)}

    if not target.exists():
        return {"error": f"not found: {path}"}
    if target.is_dir():
        return {"error": f"is a directory, not a file: {path}"}
    if _is_probably_binary(target):
        return {"error": f"file looks binary, refused: {path}"}

    size = target.stat().st_size
    try:
        text = target.read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        return {"error": f"read failed: {e}"}

    truncated = False
    if len(text) > max_chars:
        text = text[:max_chars] + "\n...<truncated>"
        truncated = True
    return {
        "path": str(target.relative_to(repo_path)),
        "size": size,
        "content": text,
        "truncated": truncated,
    }


def grep(
    repo_path: Path,
    *,
    pattern: str,
    glob: str | None = None,
    case_sensitive: bool = False,
    max_matches: int = MAX_GREP_MATCHES,
) -> dict:
    """Regex grep across the repo, respecting skip rules and binary filtering."""
    if not pattern:
        return {"error": "pattern required"}
    try:
        regex = re.compile(pattern, 0 if case_sensitive else re.IGNORECASE)
    except re.error as e:
        return {"error": f"bad regex: {e}"}

    matches: list[dict] = []
    scanned = 0
    for p in _iter_files(repo_path, repo_path):
        if glob and not fnmatch.fnmatch(str(p.relative_to(repo_path)), glob):
            continue
        if _is_probably_binary(p):
            continue
        scanned += 1
        try:
            with p.open("r", encoding="utf-8", errors="replace") as f:
                for i, line in enumerate(f, start=1):
                    if regex.search(line):
                        matches.append(
                            {
                                "path": str(p.relative_to(repo_path)),
                                "line": i,
                                "text": line.rstrip("\n")[:300],
                            }
                        )
                        if len(matches) >= max_matches:
                            return {
                                "matches": matches,
                                "scanned_files": scanned,
                                "truncated": True,
                            }
        except OSError:
            continue
    return {"matches": matches, "scanned_files": scanned, "truncated": False}
