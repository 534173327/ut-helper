"""Session: the interactive REPL that ties everything together.

Holds the current project namespace, chat history, agent, tools, memory
store. Dispatches slash commands and delegates free-text input to the agent.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from pathlib import Path

import httpx
from prompt_toolkit import PromptSession
from prompt_toolkit.history import InMemoryHistory
from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel

from .config import AppConfig, CONFIG_DIR, MEMORY_DIR, load_config, interactive_setup
from .ga_core.agent_loop import Agent, AgentConfig
from .ga_core.llmcore import LLMClient, LLMMessage
from .ga_core.memory import MemoryStore
from .ga_core.reflect import reflect_and_store, transcript_to_text
from .ga_core.tools import ToolRegistry
from .sops import load as load_sop
from .tools.github_client import GitHubClient, parse_repo, RepoRef
from .tools.html_export import md_to_html
from .tools.registry import register_all as register_tools


def _print_error(console: Console, e: BaseException) -> None:
    """Render actionable error info, especially for HTTP failures. (BUG-008.4)"""
    if isinstance(e, httpx.HTTPStatusError):
        status = e.response.status_code
        body = (e.response.text or "")[:500]
        console.print(
            f"[red]HTTP {status}:[/red] {e.request.method} {e.request.url}\n"
            f"[dim]{body}[/dim]"
        )
    elif isinstance(e, httpx.HTTPError):
        console.print(f"[red]网络错误：[/red]{type(e).__name__}: {e}")
    else:
        console.print(f"[red]出错了：[/red]{type(e).__name__}: {e}")


HELP_TEXT = """可用命令：
  /doc [--html] [--deep]  为当前项目生成介绍文档
                          --html  同时导出 HTML
                          --deep  多阶段深度生成（分析→大纲→6 章→润色，
                                   token 消耗 3–5 倍，质量显著提升）
  /learn            学习路径建议
  /optimize         优化建议
  /extend           二开建议
  /export [--with-archive [N]]  导出当前会话为 Markdown
                    附带 --with-archive 可一并导出最近 N 次 L4 归档（默认 5）
  /switch <url>     切换到另一个 GitHub 项目
  /clear            清除当前对话上下文（记忆保留）
  /config           重新运行配置向导
  /version          查看当前版本与远端最新版
  /update           检查并更新到最新版（询问确认后执行）
  /help             显示此帮助
  /exit             退出

直接输入 GitHub URL 开始分析；分析完成后可自由提问。
"""


@dataclass
class Session:
    cfg: AppConfig
    console: Console
    memory: MemoryStore
    llm: LLMClient
    gh: GitHubClient
    registry: ToolRegistry
    output_dir: Path

    current_repo: RepoRef | None = None
    history: list[LLMMessage] = field(default_factory=list)

    @property
    def namespace(self) -> str:
        return self.current_repo.slug if self.current_repo else "_no_project_"


def _build_system_prompt(cfg: AppConfig, memory: MemoryStore, repo: RepoRef | None) -> str:
    parts = [memory.read_l0()]

    # 兼容老用户（其 L0 文件早于 v0.3.0 生成，没有"工具选型"章节），
    # 这里始终追加一段工具选型硬约束，保证即使老 L0 也能吃到新策略。
    parts.append(
        "\n## 工具选型硬约束\n"
        "- 读任何源码文件：**先** `github_prepare_local`（或直接调 local_*，会自动 clone），"
        "  **然后**用 `local_list_tree` / `local_read_file` / `local_grep`。\n"
        "- 不要重复用 `github_get_tree` / `github_get_file` 读源码——那会烧 API 配额。\n"
        "- 遇到 `github_rate_limited` 错误：**立刻切** local_*，不要向用户报错、不要让用户配 PAT。\n"
        "- 只有连 `github_prepare_local` 都失败时，才需要告知用户具体原因并给出修复建议。\n"
    )

    if cfg.ui.language == "zh":
        lang_rule = "使用简体中文回答。"
    elif cfg.ui.language == "en":
        lang_rule = "Respond in English."
    else:
        lang_rule = "默认使用用户输入的语言回答；无法判断时使用中文。"
    parts.append(f"\n## 语言策略\n{lang_rule}")

    # Attach bundled SOPs as built-in skills.
    parts.append("\n## 内置 SOPs\n以下是你处理常见任务时应遵循的 SOP。")
    for name in ["project_analyze", "doc_generate", "learn_path", "optimize_suggest", "extend_suggest"]:
        text = load_sop(name)
        if text:
            parts.append(f"\n<<SOP:{name}>>\n{text}\n<</SOP>>")

    # Attach evolved skills.
    evolved = memory.list_skills()
    if evolved:
        parts.append("\n## 自进化沉淀的 Skills")
        for sid in evolved[:20]:
            s = memory.read_skill(sid)
            if s:
                parts.append(f"\n<<EvolvedSkill:{sid}>>\n{s}\n<</EvolvedSkill>>")

    if repo is not None:
        state = memory.load_state(repo.slug)
        if state.l2_facts:
            import json as _json
            parts.append(
                f"\n## 当前项目已知事实（L2，{repo.slug}）\n"
                f"```json\n{_json.dumps(state.l2_facts, ensure_ascii=False, indent=2)}\n```"
            )
        parts.append(
            f"\n## 当前项目\n{repo.slug}（默认分支和文件请通过工具获取）。"
        )
    else:
        parts.append("\n## 当前项目\n尚未选定项目。用户输入 GitHub URL 后进入分析流程。")

    parts.append(
        "\n## 工作方式\n"
        "- 遇到未知信息先用 github_* 工具获取，再回答。\n"
        "- 生成文档时调用 write_output 保存。\n"
        "- 控制 token：按需读文件，不要一次性拉大批文件。\n"
    )
    return "\n".join(parts)


def _build_session(cfg: AppConfig) -> Session:
    console = Console()
    memory = MemoryStore(MEMORY_DIR)
    llm = LLMClient(
        base_url=cfg.llm.base_url,
        api_key=cfg.llm.api_key,
        model=cfg.llm.model,
    )
    gh = GitHubClient(token=cfg.github.token)
    registry = ToolRegistry()
    output_dir = Path(cfg.ui.output_dir).expanduser().resolve()
    register_tools(registry, gh, output_dir)
    return Session(
        cfg=cfg,
        console=console,
        memory=memory,
        llm=llm,
        gh=gh,
        registry=registry,
        output_dir=output_dir,
    )


def _run_agent(
    sess: Session,
    user_input: str,
    *,
    task_type: str = "chat",
) -> tuple[str, list[Path]]:
    """Run one agent turn. Returns (final_text, files_written_by_tools)."""
    sys_prompt = _build_system_prompt(sess.cfg, sess.memory, sess.current_repo)

    event_lines: list[str] = []
    written_files: list[Path] = []

    def on_event(kind: str, payload: str) -> None:
        if kind == "tool_call":
            event_lines.append(f"→ tool: {payload}")
            sess.console.print(f"[dim]→ tool: {payload[:120]}[/dim]")
        elif kind == "tool_result":
            event_lines.append(f"← {payload}")
            # Extract actually-written paths from write_output results so that
            # callers (e.g. /doc --html) don't have to guess the filename. (BUG-007)
            if payload.startswith("write_output -> "):
                body = payload[len("write_output -> "):]
                try:
                    import json as _json
                    obj = _json.loads(body.rstrip(".").split("...<truncated>")[0])
                    if isinstance(obj, dict) and obj.get("written"):
                        written_files.append(Path(obj["written"]))
                except Exception:  # noqa: BLE001
                    pass
        elif kind == "assistant_thought" and payload.strip():
            sess.console.print(f"[dim italic]{payload[:200]}[/dim italic]")

    agent = Agent(
        llm=sess.llm,
        tools=sess.registry,
        system_prompt=sys_prompt,
        config=AgentConfig(max_steps=12, on_event=on_event),
    )
    result = agent.run(user_input, history=sess.history)

    # Append only the user turn and the final assistant text to history
    # (tool turns stay inside the agent run, not global history, to save tokens).
    sess.history.append(LLMMessage(role="user", content=user_input))
    sess.history.append(LLMMessage(role="assistant", content=result.final_text))

    # Self-evolution trigger: for substantive tasks with tool usage.
    if task_type != "chat" and result.tool_calls_made >= 2:
        try:
            transcript = transcript_to_text(result.messages)
            skill_id = reflect_and_store(sess.llm, sess.memory, task_type, transcript)
            if skill_id:
                sess.console.print(f"[dim]↳ 已沉淀 Skill: {skill_id}[/dim]")
        except Exception as e:  # noqa: BLE001
            sess.console.print(f"[dim]↳ reflect 失败：{e}[/dim]")

    return result.final_text, written_files


def _cmd_switch(sess: Session, arg: str) -> None:
    repo = parse_repo(arg)
    if repo is None:
        sess.console.print("[red]无法解析为 GitHub 仓库：[/red]" + arg)
        return
    _switch_to(sess, repo)


def _switch_to(sess: Session, repo: RepoRef) -> None:
    # Archive current session if any.
    if sess.current_repo is not None and sess.history:
        sess.memory.archive_session(
            sess.current_repo.slug,
            [m.to_dict() for m in sess.history],
            meta={"ended_at": "switch"},
        )
    sess.current_repo = repo
    sess.history = []
    sess.console.print(
        Panel.fit(
            f"已切换到 [bold cyan]{repo.slug}[/bold cyan]\n正在分析项目…",
            border_style="cyan",
        )
    )
    # Kick off an analysis round.
    text, _ = _run_agent(
        sess,
        user_input=(
            f"用户刚刚选定 GitHub 项目 {repo.slug}。请按 SOP:project_analyze 走一遍，"
            f"最后给出一份简短的项目速写（用户语言默认中文）。"
        ),
        task_type="project_analyze",
    )
    sess.console.print(Markdown(text))


def _doc_pipeline_deep(sess: Session, filename: str) -> list[Path]:
    """Multi-stage document generation for /doc --deep.

    Splits the work into 4 focused stages so the model doesn't cut corners:
      1) Deep analysis   — re-run SOP:project_analyze with stricter depth
      2) Outline         — produce and sanity-check the chapter-by-chapter skeleton
      3) Draft           — fill each chapter one by one
      4) Polish + save   — consistency pass + write_output

    Each stage is an independent agent run; we don't accumulate stage-1 tool
    traces into stage-2's context. The key artifacts (project profile JSON,
    outline, per-chapter drafts) are passed forward explicitly via the next
    prompt, keeping every stage's context lean.
    """
    console = sess.console
    repo = sess.current_repo
    assert repo is not None

    console.print("[cyan]───[ /doc --deep 流水线 ]───[/cyan]")

    # Stage 1: deep analysis, output a project profile JSON.
    console.print("[cyan]· Stage 1/4 深度分析项目…[/cyan]")
    profile_prompt = (
        f"严格按 SOP:project_analyze 的深度采样要求分析 {repo.slug}。\n"
        f"**本轮唯一产出**：只输出一段合法的 JSON，对应 SOP 里定义的\"项目画像\"结构。\n"
        f"不要输出 Markdown、不要寒暄、不要解释——只输出一个 JSON 对象。\n"
        f"如果有字段信息不足，填 null 或空数组，不要瞎编。"
    )
    profile_text, _ = _run_agent(sess, profile_prompt, task_type="project_analyze")
    profile_json = _extract_json_block(profile_text)
    if profile_json:
        console.print("[dim]✓ 项目画像已生成[/dim]")
    else:
        console.print("[yellow]⚠ 未能解析项目画像 JSON，继续但效果可能打折[/yellow]")
        profile_json = profile_text  # 兜底：直接把文本传到下一步

    # Stage 2: outline.
    console.print("[cyan]· Stage 2/4 起草大纲…[/cyan]")
    outline_prompt = (
        f"基于下面的项目画像，按 SOP:doc_generate 的 6 章结构起草文档大纲。\n"
        f"**本轮唯一产出**：Markdown 格式的大纲，每章列出：\n"
        f"  - 核心论点一句话\n"
        f"  - 要用到的类比（如第 1/3/4 章）\n"
        f"  - 需要引用的代码 path:line 清单（如第 3/5 章）\n"
        f"  - 预估字数\n"
        f"不要开始写正文。\n\n"
        f"项目画像：\n```json\n{profile_json}\n```"
    )
    outline_text, _ = _run_agent(sess, outline_prompt, task_type="doc_outline")
    console.print("[dim]✓ 大纲完成[/dim]")

    # Stage 3: draft each chapter one by one. Keep each draft independent
    # to avoid the model getting lazy on later chapters.
    console.print("[cyan]· Stage 3/4 分章起草（6 章）…[/cyan]")
    chapter_titles = [
        ("1. 一分钟看懂", "面向完全小白。必有类比，禁止术语首次出现不解释。"),
        ("2. 第一次跑起来", "5 分钟看到第一个效果。命令带中文注释、代码带逐行解读。"),
        ("3. 核心概念", "3–5 个概念，每个都要：一句话定义 + 类比 + 真实代码片段（path:line）。"),
        ("4. 项目地图", "整体比喻 + 目录速查表（每个目录写清楚\"想做 X 时去这里\"）。"),
        ("5. 典型请求生命周期", "必须有 ASCII 流程图 + 逐步源码解读 + 一个 20–30 行的 mini 实现揭示原理。"),
        ("6. 下一步", "3 个必读文件 + 3 个由易到难练习 + 5–10 条新手 FAQ。"),
    ]
    chapters: list[str] = []
    for idx, (title, guidance) in enumerate(chapter_titles, start=1):
        console.print(f"[dim]  ↳ 第 {idx} 章：{title}[/dim]")
        chapter_prompt = (
            f"基于下面的项目画像和大纲，写 SOP:doc_generate 的第 {idx} 章「{title}」正文。\n"
            f"要求：\n- {guidance}\n"
            f"- 只输出这一章的 Markdown，不要写别的章节。\n"
            f"- 不要寒暄，直接开始章节标题与内容。\n"
            f"- 字数参考：第 1/6 章 300–500，第 2/3/4 章 400–700，第 5 章 600–900。\n\n"
            f"项目画像：\n```json\n{profile_json}\n```\n\n"
            f"大纲：\n{outline_text}"
        )
        chapter_text, _ = _run_agent(sess, chapter_prompt, task_type=f"doc_chapter_{idx}")
        chapters.append(chapter_text.strip())

    # Stage 4: polish and persist.
    console.print("[cyan]· Stage 4/4 整合润色并保存…[/cyan]")
    rough_doc = "\n\n".join(chapters)
    polish_prompt = (
        f"下面是分 6 章起草的完整草稿。请做一次**整合润色**：\n"
        f"- 消除重复话术\n"
        f"- 补上章节间的过渡句\n"
        f"- 统一语气和人称\n"
        f"- 检查 SOP:doc_generate 的 8 条硬约束与自检清单，修正违规\n"
        f"- 保持所有代码引用的 path:line 不变\n\n"
        f"完成后**必须**调用 write_output，filename='{filename}'，content 为润色后的完整 Markdown。\n"
        f"调用完 write_output 后用 1–2 句话简述你做了哪些润色。\n\n"
        f"原始草稿：\n{rough_doc}"
    )
    final_text, written = _run_agent(sess, polish_prompt, task_type="doc_polish")
    console.print(Markdown(final_text))
    return written


def _extract_json_block(text: str) -> str:
    """Extract the first JSON object from a mixed text/markdown answer."""
    import re as _re
    # fenced ```json ... ```
    m = _re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, _re.DOTALL)
    if m:
        return m.group(1).strip()
    # raw {...}
    m = _re.search(r"(\{.*\})", text, _re.DOTALL)
    if m:
        return m.group(1).strip()
    return ""


def _cmd_doc(sess: Session, arg: str) -> None:
    if sess.current_repo is None:
        sess.console.print("[yellow]还没选定项目。先贴一个 GitHub URL。[/yellow]")
        return
    want_html = "--html" in arg
    deep_mode = "--deep" in arg
    repo = sess.current_repo
    filename = f"{repo.owner}-{repo.repo}/README.md"

    if deep_mode:
        written = _doc_pipeline_deep(sess, filename)
    else:
        prompt = (
            f"为当前项目 {repo.slug} 生成项目介绍文档，严格遵循 SOP:doc_generate。\n"
            f"要求：\n"
            f"- 6 章固定结构全部写出，每章达到 SOP 描述的深度与字数要求\n"
            f"- 第 3、5 章必须包含真实代码片段（带 path:line）\n"
            f"- 文档语言跟随用户之前的对话语言（默认中文）\n"
            f"- 最后一步调用 write_output，filename='{filename}'，content 为完整 Markdown。"
        )
        text, written = _run_agent(sess, prompt, task_type="doc_generate")
        sess.console.print(Markdown(text))

    # HTML export if requested. Prefer the actual file written by write_output;
    # fall back to the most recent markdown under the repo's output folder. (BUG-007)
    if want_html:
        md_path: Path | None = None
        for p in reversed(written):
            if p.suffix.lower() == ".md" and p.exists():
                md_path = p
                break
        if md_path is None:
            preferred = sess.output_dir / filename
            if preferred.exists():
                md_path = preferred
            else:
                # Last resort: newest *.md anywhere under <output_dir>/<owner>-<repo>/
                repo_dir = sess.output_dir / f"{repo.owner}-{repo.repo}"
                if repo_dir.exists():
                    candidates = sorted(repo_dir.rglob("*.md"), key=lambda p: p.stat().st_mtime, reverse=True)
                    if candidates:
                        md_path = candidates[0]

        if md_path is None:
            sess.console.print(
                "[yellow]未发现已生成的 Markdown，无法导出 HTML。"
                "请检查 write_output 是否成功执行。[/yellow]"
            )
        else:
            html = md_to_html(md_path.read_text(encoding="utf-8"), title=repo.slug)
            html_path = md_path.with_suffix(".html")
            html_path.write_text(html, encoding="utf-8")
            sess.console.print(f"[green]HTML 已导出：[/green]{html_path}")


def _cmd_generic(sess: Session, sop_hint: str, task_type: str) -> None:
    if sess.current_repo is None:
        sess.console.print("[yellow]还没选定项目。先贴一个 GitHub URL。[/yellow]")
        return
    prompt = f"针对当前项目 {sess.current_repo.slug}，严格遵循 {sop_hint}。"
    text, _ = _run_agent(sess, prompt, task_type=task_type)
    sess.console.print(Markdown(text))


def _cmd_export(sess: Session, arg: str) -> None:
    """/export：把当前会话（可选包含历史归档）导出成 Markdown 文件。

    用法：
      /export              —— 仅导出当前会话
      /export --with-archive [N]  —— 附带最近 N 条 L4 归档（默认 5）
    """
    from .exporter import export_session

    include_archive = "--with-archive" in arg
    # crude arg parsing for N
    archive_n = 5
    tokens = [t for t in arg.split() if t and not t.startswith("--")]
    if tokens:
        try:
            archive_n = max(0, int(tokens[0]))
        except ValueError:
            pass

    owner = sess.current_repo.owner if sess.current_repo else None
    repo = sess.current_repo.repo if sess.current_repo else None

    archived = []
    if include_archive and sess.current_repo is not None:
        archived = sess.memory.recent_sessions(sess.current_repo.slug, limit=archive_n)

    result = export_session(
        output_dir=sess.output_dir,
        owner=owner,
        repo=repo,
        live_transcript=[m.to_dict() for m in sess.history],
        archived_sessions=archived,
    )

    sess.console.print(
        f"[green]✓ 已导出[/green]：{result.path}\n"
        f"  消息 {result.messages_written} 条"
        + (f"，附带历史归档 {result.archived_sessions_included} 次" if archived else "")
    )


def _render_version_panel(sess: Session, info) -> None:
    """Pretty-print a VersionInfo panel."""
    from .updater import InstallMode
    console = sess.console

    lines = [f"本地版本：[bold]{info.local}[/bold]"]
    if info.remote:
        if info.has_update:
            lines.append(
                f"远端最新：[bold yellow]{info.remote}[/bold yellow]"
                f"（来源 {info.remote_source}） ← 有新版本"
            )
        else:
            lines.append(
                f"远端最新：[bold green]{info.remote}[/bold green]"
                f"（来源 {info.remote_source}） ← 已是最新"
            )
    else:
        lines.append("远端最新：[dim]查询失败（网络或 API 不可达）[/dim]")

    mode_label = {
        InstallMode.EDITABLE: "可编辑安装（git clone + pip install -e .）",
        InstallMode.PYPI: "pip 安装（PyPI 或 wheel）",
        InstallMode.UNKNOWN: "未知",
    }.get(info.install_mode, "未知")
    lines.append(f"安装方式：{mode_label}")
    lines.append(f"安装路径：[dim]{info.install_path}[/dim]")
    if info.git_root:
        lines.append(f"仓库目录：[dim]{info.git_root}[/dim]")
        if info.is_dirty:
            lines.append("[yellow]⚠ 工作区有未提交修改[/yellow]")

    console.print(Panel.fit("\n".join(lines), title="ut-helper", border_style="cyan"))


def _cmd_version(sess: Session, arg: str) -> None:
    """/version：只看版本，不执行任何更新动作。"""
    from .updater import probe_version
    with sess.console.status("[cyan]正在查询版本信息…[/cyan]", spinner="dots"):
        info = probe_version(check_remote=True)
    _render_version_panel(sess, info)
    if info.has_update:
        sess.console.print("[dim]↳ 如需更新，执行 [bold]/update[/bold]。[/dim]")


def _cmd_update(sess: Session, arg: str) -> None:
    """/update：检查 → 确认 → 应用更新。全程由用户拍板。"""
    from prompt_toolkit.shortcuts import confirm
    from .updater import apply_update, InstallMode, probe_version

    console = sess.console

    with console.status("[cyan]正在查询版本信息…[/cyan]", spinner="dots"):
        info = probe_version(check_remote=True)
    _render_version_panel(sess, info)

    # 1) 已是最新（或查询失败）——不动
    if not info.has_update:
        if info.remote is None:
            console.print("[yellow]无法判断是否有新版本，已中止更新。[/yellow]")
        else:
            console.print("[green]当前已是最新版本，无需更新。[/green]")
        return

    # 2) dirty 阻止（editable 场景）
    if info.install_mode is InstallMode.EDITABLE and info.is_dirty:
        console.print(
            "[red]检测到本地有未提交的修改，已中止更新。[/red]\n"
            "请在仓库目录执行 [bold]git stash[/bold] 或先提交你的改动，再重新 /update。"
        )
        return

    # 3) 未知安装方式——给指引不自动执行
    if info.install_mode is InstallMode.UNKNOWN:
        console.print(
            "[yellow]无法识别当前安装方式，无法自动更新。请手动升级：[/yellow]\n"
            "  - 若 git 克隆安装：`cd <repo> && git pull`\n"
            "  - 若 pip 安装：`pip install -U ut-helper`"
        )
        return

    # 4) 交互确认（由用户决定是否真更新）
    try:
        go = confirm(f"是否将 {info.local} 升级到 {info.remote}？")
    except (KeyboardInterrupt, EOFError):
        console.print("[dim]已取消。[/dim]")
        return
    if not go:
        console.print("[dim]已取消。[/dim]")
        return

    # 5) 执行
    with console.status("[cyan]正在更新…[/cyan]", spinner="dots"):
        result = apply_update(info)

    # 5a) 需要二次确认的破坏性操作（如历史分叉时的 reset --hard）
    if not result.ok and result.need_confirm and result.resume_token:
        console.print(f"[yellow]{result.message}[/yellow]")
        try:
            go2 = confirm(result.confirm_prompt or "是否继续？")
        except (KeyboardInterrupt, EOFError):
            console.print("[dim]已取消。[/dim]")
            return
        if not go2:
            console.print("[dim]已取消。[/dim]")
            return
        with console.status("[cyan]正在执行强制同步…[/cyan]", spinner="dots"):
            result = apply_update(info, resume_token=result.resume_token)

    if result.ok:
        console.print(f"[green]✓ 更新成功：[/green]{result.message}")
        if result.new_version:
            console.print(f"  新版本号：[bold]{result.new_version}[/bold]")
        console.print(
            "[dim]Python 源码更新在**下次启动** ut-helper 时生效；"
            "本次对话仍运行在旧版本上。[/dim]"
        )
    else:
        console.print(f"[red]✗ 更新失败：[/red]{result.message}")


def _save_state_snapshot(sess: Session) -> None:
    if sess.current_repo is None:
        return
    # Persist L2 accumulated facts (minimal: last assistant summary of project).
    state = sess.memory.load_state(sess.current_repo.slug)
    state.l2_facts.setdefault("last_seen", sess.current_repo.slug)
    sess.memory.save_state(sess.current_repo.slug, state)


def run_repl(cfg: AppConfig) -> None:
    sess = _build_session(cfg)
    console = sess.console

    console.print(
        Panel.fit(
            "[bold cyan]ut-helper[/bold cyan] — 开源项目学习 Agent\n"
            "贴一个 GitHub URL 开始学习，或输入 [bold]/help[/bold] 查看命令。",
            border_style="cyan",
        )
    )

    pt = PromptSession(history=InMemoryHistory())

    while True:
        try:
            line = pt.prompt("» ").strip()
        except (EOFError, KeyboardInterrupt):
            console.print("\n[dim]再见。[/dim]")
            break
        if not line:
            continue

        # Slash commands.
        if line.startswith("/"):
            parts = line.split(None, 1)
            cmd = parts[0].lower()
            arg = parts[1] if len(parts) > 1 else ""

            if cmd in ("/exit", "/quit"):
                _save_state_snapshot(sess)
                if sess.current_repo and sess.history:
                    sess.memory.archive_session(
                        sess.current_repo.slug,
                        [m.to_dict() for m in sess.history],
                        meta={"ended_at": "exit"},
                    )
                console.print("[dim]再见。[/dim]")
                break
            if cmd == "/help":
                console.print(HELP_TEXT)
                continue
            if cmd == "/config":
                interactive_setup(sess.cfg)
                # reload
                sess.cfg = load_config()
                sess.llm = LLMClient(
                    base_url=sess.cfg.llm.base_url,
                    api_key=sess.cfg.llm.api_key,
                    model=sess.cfg.llm.model,
                )
                sess.gh = GitHubClient(token=sess.cfg.github.token)
                sess.registry = ToolRegistry()
                sess.output_dir = Path(sess.cfg.ui.output_dir).expanduser().resolve()
                register_tools(sess.registry, sess.gh, sess.output_dir)
                continue
            if cmd == "/clear":
                sess.history = []
                console.print("[dim]对话上下文已清除（记忆保留）。[/dim]")
                continue
            if cmd == "/switch":
                if not arg:
                    console.print("[yellow]用法：/switch <github_url_or_slug>[/yellow]")
                    continue
                _cmd_switch(sess, arg)
                continue
            if cmd == "/doc":
                _cmd_doc(sess, arg)
                continue
            if cmd == "/learn":
                _cmd_generic(sess, "SOP:learn_path", task_type="learn_path")
                continue
            if cmd == "/optimize":
                _cmd_generic(sess, "SOP:optimize_suggest", task_type="optimize_suggest")
                continue
            if cmd == "/extend":
                _cmd_generic(sess, "SOP:extend_suggest", task_type="extend_suggest")
                continue
            if cmd == "/export":
                _cmd_export(sess, arg)
                continue
            if cmd == "/version":
                _cmd_version(sess, arg)
                continue
            if cmd == "/update":
                _cmd_update(sess, arg)
                continue
            console.print(f"[yellow]未知命令：{cmd}。输入 /help 查看。[/yellow]")
            continue

        # Free-text input: if it parses as a GitHub URL, switch project; else chat.
        repo = parse_repo(line)
        if repo is not None:
            _switch_to(sess, repo)
            continue

        if sess.current_repo is None:
            console.print(
                "[yellow]还没选定项目。请先贴一个 GitHub URL（如 https://github.com/pallets/flask）。[/yellow]"
            )
            continue

        try:
            text, _ = _run_agent(sess, line, task_type="chat")
            console.print(Markdown(text))
        except Exception as e:  # noqa: BLE001
            _print_error(console, e)
