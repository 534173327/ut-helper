# ut-helper

> 一款 CLI 形态的**开源项目学习 Agent**。给它一个 GitHub 地址，它帮你把项目讲明白、
> 回答关于它的任何问题、给出学习路径、优化与二开建议。

[![Python](https://img.shields.io/badge/python-3.10%2B-blue)](https://www.python.org/)
[![License](https://img.shields.io/badge/license-MIT-green)](./LICENSE)
[![tests](https://img.shields.io/badge/tests-46%20passed-success)](./tests)

---

## 📌 一句话

**贴 URL → 自动拉代码 → 傻瓜级讲解 → 持续对话 → 越用越懂这个项目**。
CLI 无 GUI，LLM 你自己接（OpenAI 兼容即可），所有记忆存本地。

## ✨ 能做什么

| 场景 | 你输入 | 它输出 |
|------|--------|--------|
| 快速认识一个项目 | `https://github.com/pallets/flask` | 自动分析、生成项目速写 |
| 生成介绍文档 | `/doc` 或 `/doc --html` | 章节完备的 Markdown / HTML 介绍 |
| 随便问 | `这个项目的路由是怎么分发的？` | 定位文件→读代码→作答（带路径引用） |
| 学习路径 | `/learn` | 阶梯式任务清单（入门→精通） |
| 优化建议 | `/optimize` | 指到函数级的可落地改进 |
| 二开建议 | `/extend` | 扩展点、改什么文件、示例片段 |
| 切项目 | `/switch <url>` | 归档当前上下文，开新项目 |

## 🏗️ 架构

```
┌──────────────────────────────────────────────────────────────┐
│  CLI 前端（rich + prompt_toolkit）                           │
│  对话 REPL / 斜杠命令 / 错误渲染                              │
└──────────────────────────────┬───────────────────────────────┘
                               │
┌──────────────────────────────▼───────────────────────────────┐
│  业务层（ut_helper/session.py）                              │
│  · 命令路由：/doc /learn /optimize /extend /switch …         │
│  · 系统 Prompt 组装：注入 L0 规则 + 5 份 SOP + 自进化 Skills  │
│  · 任务完成后触发 reflect → 沉淀 L3 Skill                    │
└──────────────────────────────┬───────────────────────────────┘
                               │
┌──────────────────────────────▼───────────────────────────────┐
│  Agent 核心（ut_helper/ga_core/）—— 派生自 GenericAgent      │
│                                                               │
│   ┌──── agent_loop.py ─────────────────────┐                  │
│   │  while 未完成 and step < 12:            │                 │
│   │    1. LLM 推理（看得到工具清单）          │                 │
│   │    2. 无 tool_calls → 出最终答案，break │                  │
│   │    3. 有 tool_calls → 执行→回灌→继续    │                  │
│   └────────────────────────────────────────┘                  │
│                                                               │
│   ┌──── memory.py ───── 分层记忆 L0–L4 ────────────────────┐  │
│   │  L0 Meta Rules   全局行为准则（语言跟随 / 路径必带源等）│   │
│   │  L1 Insight Index  项目召回索引                       │   │
│   │  L2 Global Facts   每项目事实（按 owner/repo 隔离）    │   │
│   │  L3 Task Skills    可复用 SOP（自进化产物）           │   │
│   │  L4 Session Archive 对话归档，/switch /exit 时写入     │   │
│   └──────────────────────────────────────────────────────┘   │
│                                                               │
│   ┌──── reflect.py ─── 自进化 ──────────────────────────┐    │
│   │  任务完成 → 提炼 SOP → 写入 L3 → 下次自动注入 Prompt │    │
│   └─────────────────────────────────────────────────────┘    │
│                                                               │
│   ┌──── llmcore.py ── OpenAI 兼容协议 ──────────────────┐    │
│   │  base_url + api_key + model，支持 tool calls & stream│   │
│   └─────────────────────────────────────────────────────┘    │
└──────────────────────────────┬───────────────────────────────┘
                               │
┌──────────────────────────────▼───────────────────────────────┐
│  原子工具集（ToolRegistry → OpenAI function schema）          │
│                                                               │
│   github_get_repo_info   仓库元信息                            │
│   github_get_tree        递归目录树（大仓库自动截断）           │
│   github_get_file        按路径取单文件（超 40KB 截断）         │
│   github_get_readme      README                                │
│   write_output           写入 output_dir（沙箱校验）            │
└──────────────────────────────┬───────────────────────────────┘
                               │
                    ┌──────────┴──────────┐
                    ▼                     ▼
        用户自配 LLM API         GitHub REST API
       (OpenAI/Kimi/…)          (匿名 60/h，PAT 5000/h)
```

## 🧠 工作原理

### 1. 智能采样（Smart Sampling）

学习一个大项目，不可能把几万个文件全喂给 LLM。ut-helper 的 SOP 流程：

1. `github_prepare_local` → 浅克隆到 `~/.ut-helper/repos/`（**不走 API，不受 60/h 限流**，TTL 24h 自动 pull）
2. `local_read_file` 读 `README.md` / `pyproject.toml` 等
3. `local_list_tree` 查看完整文件树（自动过滤 `.git` / `node_modules` / 二进制等噪音）
4. LLM 自己挑 **≤6 个** 高信息密度文件并用 `local_read_file` 读：
   - 清单类：`pyproject.toml` / `package.json` / `go.mod` / `Cargo.toml` …
   - 入口：`main.*` / `app.*` / `__init__.py` / `cmd/.../main.go`
   - 架构：`ARCHITECTURE.md` / `Dockerfile` / 顶层 `Makefile`
5. 需要定位符号时 `local_grep pattern=... glob="*.py"` 直接搜

**结果**：一个 10 万行的项目，上下文占用通常 < 30K token，且全程不消耗 GitHub API 配额。

> 为什么不直接用 GitHub REST API？匿名只有 60 次/小时，一次分析就能耗尽；配 PAT 也只是
> 从 60 提到 5000。我们选择**本地浅克隆作为默认路径**：不限量、更快、断网情况下也能
> 读缓存内容。API 工具保留作为元信息查询（stars / topics / default_branch）的轻量补充。

### 2. 分层记忆（L0–L4）

按"信息稳定度"分层，保证每一层的**信息密度最大化**：

| 层 | 稳定度 | 示例 | 落地 |
|----|--------|------|------|
| L0 | 永不变 | "引用代码必须带路径" | 每次 system prompt 注入 |
| L1 | 召回索引 | 这个项目讲过什么话题 | JSON 索引 |
| L2 | 项目级事实 | `flask` 默认分支是 `main`、入口是 `src/flask/app.py` | 每次进项目加载 |
| L3 | 可迁移技能 | "分析 Python 后端项目的 SOP" | system prompt 注入 |
| L4 | 会话归档 | 历史对话转写 | `/switch` / `/exit` 时存档 |

**namespace 隔离**：每个 `owner/repo` 独立目录，切项目时自动归档，不串味。

### 3. 自进化（Self-Evolution）

流程：

```
完成一个实质性任务（/doc, /learn, /optimize, /extend）
  ↓
transcript → reflect.py 提炼 SOP
  ↓
写入 L3（Markdown 文件）
  ↓
下次同类任务时，这份 Skill 自动出现在 system prompt 里
```

冷启动有 5 份种子 SOP（`ut_helper/sops/*.md`），运行中通过 reflect 持续叠加。
一个一直在用的 ut-helper，跑过几十个项目后，会长出专属于你的 Skill 库。

### 4. 安全底线

- `code_run` **默认未注册**（防止 LLM 直接执行代码）
- `write_output` 做了三重校验：拒绝绝对路径、拒绝 `..` segment、目标必须 resolve 到 `output_dir` 内
- `file_read` **未开放**（v0.1 仅读 GitHub，不碰本地）

## 🚀 安装

ut-helper 暂未发布到 PyPI，先从源码安装。**需要 Python 3.10+**：

```bash
git clone https://gitee.com/lhyd789/ut-helper.git
cd ut-helper

# 建议用 venv 隔离
python3 -m venv .venv
source .venv/bin/activate    # Windows: .venv\Scripts\activate

pip install -e .
```

验证：

```bash
ut-helper --version
# ut-helper 0.1.0
```

## 🏁 快速上手

```bash
# 1. 首次配置 LLM（会交互式问你 base_url / api_key / model）
ut-helper config

# 2. 进入对话
ut-helper

»  https://github.com/pallets/flask
   正在分析项目…
   分析完成，你可以 /doc 生成文档或直接提问。

»  /doc
   → tool: github_get_repo_info {"owner":"pallets","repo":"flask"}
   → tool: github_get_readme    …
   → tool: write_output         filename="pallets-flask/README.md" …
   HTML 已导出：/Users/you/.ut-helper/output/pallets-flask/README.html

»  这个项目的核心路由是怎么分发的？

»  /learn

»  /switch https://github.com/tiangolo/fastapi
```

## ⌨️ 命令

| 命令 | 说明 |
|------|------|
| `/doc [--html] [--deep]` | 生成项目文档（`--html` 同时导出 HTML；`--deep` 走 4 阶段深度流水线） |
| `/learn` | 阶梯式学习路径建议 |
| `/optimize` | 指向具体函数的优化建议 |
| `/extend` | 二开方向与扩展点建议 |
| `/switch <url>` | 切换到另一个项目（当前会话会被归档到 L4） |
| `/clear` | 清除当前对话上下文（记忆保留） |
| `/config` | 重新运行配置向导 |
| `/version` | 查看本地版本 / 远端最新版 / 安装方式 |
| `/update` | 检查并升级到最新版（询问确认后执行） |
| `/help` | 显示帮助 |
| `/exit` | 退出（自动归档当前会话） |

直接粘 GitHub URL 也可以切项目，不需要 `/switch`。
直接输入文字则进入自由对话，Agent 会按需调用工具答复。

## ⚙️ 配置

配置文件：`~/.ut-helper/config.toml`

```toml
[llm]
provider = "openai"                        # 仅作标记，实际走 OpenAI 兼容协议
base_url = "https://api.openai.com/v1"     # 可换成 Kimi / DeepSeek / OpenRouter / 自建网关
api_key = "sk-..."
model = "gpt-4o-mini"

[github]
token = ""                                  # 可选 PAT；匿名 60 次/小时，PAT 提升到 5000

[ui]
language = "auto"                           # auto / zh / en
output_dir = "~/.ut-helper/output"          # 生成的文档默认写到这
```

调试：设环境变量 `UT_HELPER_DEBUG=1` 打开工具调用的完整 traceback。

## 🧩 目录结构

```
ut-helper/
├── ut_helper/
│   ├── cli.py              # 入口（pip install 后暴露为 ut-helper 命令）
│   ├── config.py           # 配置加载 / 首次引导
│   ├── session.py          # REPL + 命令路由 + 自进化触发
│   ├── sops/               # 5 份 L3 种子 Skill（MD）
│   ├── tools/              # ut-helper 专属工具
│   │   ├── github_client.py    # GitHub API 客户端（支持 PAT / 限流识别）
│   │   ├── registry.py         # 工具注册到 Agent
│   │   └── html_export.py      # Markdown → HTML
│   └── ga_core/            # Agent 运行时（派生自 GenericAgent）
│       ├── agent_loop.py       # 感知→推理→执行→终止
│       ├── memory.py           # L0–L4 分层记忆，按 owner/repo 隔离
│       ├── reflect.py          # 提炼 SOP 的自进化
│       ├── llmcore.py          # OpenAI 兼容的 LLM 客户端
│       └── tools.py            # ToolRegistry 原子工具抽象
├── tests/                  # 46 个 pytest 单元/集成测试
├── pyproject.toml
├── LICENSE (MIT)
└── NOTICE                  # GenericAgent 派生声明
```

## 🧪 开发与测试

```bash
pip install -e ".[dev]"
pytest -q
# 46 passed
```

代码规范：可用 `ruff` 做 lint（`ruff check ut_helper tests`）。

## 🗺️ Roadmap

**v0.1 / v0.2 / v0.3**（已发布）

- [x] CLI REPL + 斜杠命令
- [x] 分层记忆 L0–L4 + 自进化
- [x] `/doc` Markdown + HTML + `--deep` 多阶段流水线
- [x] 5 份种子 SOP
- [x] 用户自配 OpenAI 兼容 LLM
- [x] `/version` 与 `/update`：查看版本与一键升级
- [x] 本地克隆读源码（绕开 GitHub API 60/h 限流）

**v0.4**（计划）

- [ ] LLM 请求重试 / 退避
- [ ] `/export` 导出对话笔记
- [ ] GitLab / Gitee 项目支持

**v0.5**（架构演进，见 [ADR-001](./docs/adr/001-tool-philosophy.md)）

- [ ] 引入带沙箱的 `code_run`，回归 GenericAgent 的原子工具哲学
- [ ] 废弃 `local_list_tree` / `local_read_file` / `local_grep`，统一用 `code_run`
- [ ] 工具数从 9 降到 7

**v1.0**（远期）

- [ ] GitLab / Gitee 项目支持
- [ ] 发布到 PyPI（`pip install ut-helper`）
- [ ] 真正改用户本地代码的二开能力（依赖 v0.5 沙箱）

## 🙏 致谢

核心 Agent 运行时设计与实现派生自 [GenericAgent](https://github.com/lsdefine/GenericAgent)（MIT License），具体说明见 [NOTICE](./NOTICE)。

## 📄 License

MIT — 详见 [LICENSE](./LICENSE)。
