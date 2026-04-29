"""Load bundled SOP seed prompts."""

from __future__ import annotations

from pathlib import Path

_DIR = Path(__file__).parent


def load(name: str) -> str:
    p = _DIR / f"{name}.md"
    if not p.exists():
        return ""
    return p.read_text(encoding="utf-8")


def all_sops() -> dict[str, str]:
    return {p.stem: p.read_text(encoding="utf-8") for p in _DIR.glob("*.md")}
