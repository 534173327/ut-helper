"""ut-helper CLI entry point."""

from __future__ import annotations

import argparse
import sys

from rich.console import Console

from . import __version__
from .config import config_exists, interactive_setup, load_config


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="ut-helper",
        description="A CLI agent that helps you learn open-source projects on GitHub.",
    )
    parser.add_argument("--version", action="version", version=f"ut-helper {__version__}")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("config", help="Run interactive configuration wizard.")

    args = parser.parse_args(argv)
    console = Console()

    if args.command == "config":
        cfg = load_config() if config_exists() else None
        interactive_setup(cfg)
        return 0

    # Default: enter interactive chat mode.
    if not config_exists():
        console.print("[yellow]首次使用，先走一下配置向导。[/yellow]")
        interactive_setup(None)

    cfg = load_config()
    if not cfg.llm.api_key:
        console.print("[red]未配置 LLM api_key。请运行 `ut-helper config`。[/red]")
        return 1

    # Lazy import to avoid pulling in heavy deps for --help / config.
    from .session import run_repl

    try:
        run_repl(cfg)
    except KeyboardInterrupt:
        console.print("\n[dim]再见。[/dim]")
    return 0


if __name__ == "__main__":
    sys.exit(main())
