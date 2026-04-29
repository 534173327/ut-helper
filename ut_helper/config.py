"""Configuration loading, saving and first-run bootstrap for ut-helper."""

from __future__ import annotations

import os
import sys
import dataclasses
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any, TypeVar

if sys.version_info >= (3, 11):
    import tomllib as _toml_reader
else:  # pragma: no cover - py310 fallback
    import tomli as _toml_reader  # type: ignore[no-redef]

import tomli_w


CONFIG_DIR = Path(os.path.expanduser("~")) / ".ut-helper"
CONFIG_PATH = CONFIG_DIR / "config.toml"
MEMORY_DIR = CONFIG_DIR / "memory"
DEFAULT_OUTPUT_DIR = str(CONFIG_DIR / "output")

_T = TypeVar("_T")


def _dataclass_from_dict(cls: type[_T], data: dict[str, Any] | None) -> _T:
    """Instantiate a dataclass filtering out unknown keys (forward-compat)."""
    data = data or {}
    field_names = {f.name for f in dataclasses.fields(cls)}  # type: ignore[arg-type]
    filtered = {k: v for k, v in data.items() if k in field_names}
    return cls(**filtered)  # type: ignore[call-arg]


@dataclass
class LLMConfig:
    provider: str = "openai"
    base_url: str = "https://api.openai.com/v1"
    api_key: str = ""
    model: str = "gpt-4o-mini"


@dataclass
class GitHubConfig:
    token: str = ""


@dataclass
class UIConfig:
    language: str = "auto"  # auto / zh / en
    output_dir: str = DEFAULT_OUTPUT_DIR


@dataclass
class AppConfig:
    llm: LLMConfig = field(default_factory=LLMConfig)
    github: GitHubConfig = field(default_factory=GitHubConfig)
    ui: UIConfig = field(default_factory=UIConfig)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AppConfig":
        data = data or {}
        return cls(
            llm=_dataclass_from_dict(LLMConfig, data.get("llm")),
            github=_dataclass_from_dict(GitHubConfig, data.get("github")),
            ui=_dataclass_from_dict(UIConfig, data.get("ui")),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "llm": asdict(self.llm),
            "github": asdict(self.github),
            "ui": asdict(self.ui),
        }


def ensure_dirs() -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    MEMORY_DIR.mkdir(parents=True, exist_ok=True)


def config_exists() -> bool:
    return CONFIG_PATH.exists()


def load_config() -> AppConfig:
    ensure_dirs()
    if not CONFIG_PATH.exists():
        return AppConfig()
    with open(CONFIG_PATH, "rb") as f:
        data = _toml_reader.load(f)
    return AppConfig.from_dict(data)


def save_config(cfg: AppConfig) -> None:
    ensure_dirs()
    with open(CONFIG_PATH, "wb") as f:
        tomli_w.dump(cfg.to_dict(), f)


def interactive_setup(existing: AppConfig | None = None) -> AppConfig:
    """Guide the user through a first-time / reconfiguration flow."""
    from rich.console import Console
    from rich.prompt import Prompt

    console = Console()
    cfg = existing or AppConfig()

    console.print("\n[bold cyan]ut-helper 配置向导[/bold cyan]")
    console.print("按回车使用默认值。配置文件将写入 [dim]%s[/dim]\n" % CONFIG_PATH)

    console.print("[bold]LLM 设置[/bold]")
    cfg.llm.provider = Prompt.ask("  provider (openai / claude / kimi / custom)", default=cfg.llm.provider)
    cfg.llm.base_url = Prompt.ask("  base_url", default=cfg.llm.base_url)
    # password=True 避免终端明文回显 API key。
    new_key = Prompt.ask(
        "  api_key (留空保持不变)" if cfg.llm.api_key else "  api_key",
        default="",
        password=True,
        show_default=False,
    )
    if new_key:
        cfg.llm.api_key = new_key
    cfg.llm.model = Prompt.ask("  model", default=cfg.llm.model)

    console.print("\n[bold]GitHub 设置[/bold]")
    cfg.github.token = Prompt.ask("  personal access token (可留空)", default=cfg.github.token or "")

    console.print("\n[bold]界面设置[/bold]")
    cfg.ui.language = Prompt.ask("  language (auto / zh / en)", default=cfg.ui.language)
    cfg.ui.output_dir = Prompt.ask("  output_dir", default=cfg.ui.output_dir)

    save_config(cfg)
    console.print("\n[green]配置已保存。[/green]\n")
    return cfg
