# SOP: 项目分析（初次进入项目必做，深度采样版）

## 目标
在用户给出一个 GitHub 仓库后，不仅要知道"这个项目是什么"，更要深入到**能为傻瓜讲清楚**的程度。目标产出"项目画像"写入记忆，供后续 `/doc` `/learn` `/optimize` `/extend` 复用。

## 工具选型（重要！）
**优先使用 local_* 工具族**（无 API 限流，读取无上限）；`github_*` 工具**只用于轻量元信息查询**。

| 目的 | 首选工具 | 次选（仅少量调用时） |
|------|---------|----------------------|
| 把仓库准备到本地 | `github_prepare_local` | — |
| 读目录结构 | `local_list_tree` | `github_get_tree` |
| 读文件 | `local_read_file` | `github_get_file` |
| 搜关键字 / 定位符号 | `local_grep` | — |
| 读 README | `local_read_file`（README.md / README.rst） | `github_get_readme` |
| 读仓库元信息（stars、topics、default_branch） | `github_get_repo_info` | — |

**特别注意**：
- 走 API 的工具**任何时候**都可能返回 `error: "github_rate_limited"`。遇到就**立刻切到 local_\***。
- `local_*` 工具内部会自动触发 `github_prepare_local`，你不必显式调用——但如果你希望先确认 clone 状态（比如查看 sha），可以显式调一次。

## 步骤

### 第一层：骨架（2–3 次工具调用）
1. `github_get_repo_info` → 元信息（default_branch / language / topics / stars / license）。如果限流了就跳过（不是致命的）。
2. `github_prepare_local` → 触发本地克隆，拿到本地路径。后续所有文件操作都基于这个。
3. `local_read_file` 读 `README.md` / `README.rst` / `README`（任一存在即可）。

### 第二层：骨架扫描（2–3 次工具调用）
4. `local_list_tree` 查看完整文件清单（自动忽略 .git / node_modules / __pycache__ / dist / build / venv 等噪音）。
5. 从文件清单里识别 manifest 文件并用 `local_read_file` 读进来（按项目实际情况挑一个）：
   - Python: `pyproject.toml` / `setup.py` / `requirements.txt`
   - JS/TS: `package.json`
   - Go: `go.mod`
   - Rust: `Cargo.toml`
   - Java: `pom.xml` / `build.gradle`

### 第三层：入口与核心（4–6 次工具调用）
6. 定位**入口文件**并 `local_read_file` 读它。按语言约定搜索：
   - Python: `src/<pkg>/__init__.py`、`<pkg>/app.py`、`<pkg>/main.py`、`cli.py`
   - JS/TS: `src/index.ts`、`src/main.ts`、`bin/*`
   - Go: `cmd/**/main.go`、`main.go`
   - Rust: `src/main.rs`、`src/lib.rs`
   - Java: `src/main/java/**/Main.java` 或 Spring Boot 主类
7. 用 `local_grep` 定位核心类/函数。例如：
   - `local_grep pattern="class Flask" glob="*.py"` 找到 Flask 类定义
   - `local_grep pattern="func ServeHTTP" glob="*.go"` 找到 HTTP 入口
8. 对 2–3 个最核心的类/模块用 `local_read_file` 读完整源码。

### 第四层：追踪典型请求生命周期（2–4 次工具调用）
9. 针对项目类型挑一条最具代表性的用户操作：
   - Web 框架：HTTP 请求从进来到返回响应
   - CLI 工具：一条命令从解析到执行
   - 库：`import` + 最常用 API 的调用链
   - 消息中间件：一条消息的处理流程
10. 从入口文件出发，**真的跟读** 2–3 个被调用的关键函数源码（用 `local_read_file` + 必要时 `local_grep`）。记录 `文件路径:行号` + 函数名 + 作用。

### 第五层：辅助（按需，0–2 次）
11. `local_read_file` 读 `Dockerfile` / `docker-compose.yml` / 顶层 `Makefile`（如涉及部署）。
12. `local_read_file` 读 `ARCHITECTURE.md` / `CONTRIBUTING.md` / `docs/` 顶层索引（如存在）。

## 红线
- **total tool_call 控制在 12–18 次**；再多代表你陷入细节了。
- 超过 2000 个文件时，用 `local_list_tree subpath=...` 收窄范围，而不是一股脑取。
- 每读一个文件，在心里回答一句"这个文件解答了什么疑问"，否则别读。
- **不要读测试文件**（tests/ test_*.py *.spec.ts 等）——对理解核心无帮助。
- **不要读文档生成物 / 依赖 / 锁文件**（node_modules / vendor / dist / build / *.lock）。

## 限流应对
如果某个 `github_*` 工具返回 `error: "github_rate_limited"`：
1. **立刻切换路径**：改用 `local_*` 工具族完成后续采样，不要卡在 API 上。
2. 在最终给用户的速写里**简短提一句**："刚才 GitHub API 限流了，我已切到本地克隆路径读源码，信息完整。"，让用户知情。
3. 如果**连 clone 都失败**（多半是网络/git 不可用），再向用户明确建议：
   - 如果是 git 没装：指引安装
   - 如果是网络问题：检查代理
   - 如果是私有仓库：当前版本不支持，建议公开后再试
   - **此时才建议配 PAT**——因为 PAT 只能救 API 限流，救不了网络/私有仓库问题

## 产出：项目画像（JSON 结构）

```json
{
  "slug": "owner/repo",
  "one_liner": "一句话，不含术语，说项目是干啥的",
  "analogy": "一句生活化类比（必填）",
  "pain_point": "它解决什么具体痛点（用真实用户场景讲）",
  "tech_stack": ["Python 3.10+", "asyncio", "Jinja2"],
  "entry_points": [
    {"path": "src/flask/app.py", "symbol": "Flask.__init__", "note": "构造应用对象"}
  ],
  "core_abstractions": [
    {"name": "Flask", "file": "src/flask/app.py", "analogy": "餐厅前台", "role": "接收请求、派发到路由"}
  ],
  "request_lifecycle": [
    {"step": 1, "file": "src/flask/app.py:2145", "symbol": "Flask.wsgi_app", "what": "HTTP 请求进入 WSGI 入口"},
    {"step": 2, "file": "src/flask/app.py:2073", "symbol": "Flask.full_dispatch_request", "what": "路由匹配 + 前置钩子"},
    {"step": 3, "file": "src/flask/app.py:2015", "symbol": "Flask.dispatch_request", "what": "调用用户视图函数"}
  ],
  "key_files_for_learning": [
    {"path": "src/flask/app.py", "why": "核心类，90% 的魔法都在这里"},
    {"path": "src/flask/blueprints.py", "why": "模块化的关键抽象"},
    {"path": "examples/tutorial/flaskr/__init__.py", "why": "官方示例"}
  ],
  "gotchas": [
    "小白最容易搞混 application context vs request context"
  ],
  "quick_start_cmd": "pip install flask && flask --app hello run"
}
```

## 完成后
把上述 JSON 作为事实写入 L2 Facts（当前版本靠 LLM 自身记忆承接到下一命令使用）。之后的 `/doc` 命令会读取这份画像作为权威事实依据。
