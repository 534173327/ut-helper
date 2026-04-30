# SOP: 项目分析（初次进入项目必做，深度采样版）

## 目标
在用户给出一个 GitHub 仓库后，不仅要知道"这个项目是什么"，更要深入到**能为傻瓜讲清楚**的程度。目标产出"项目画像"写入记忆，供后续 `/doc` `/learn` `/optimize` `/extend` 复用。

## 与旧版的差别
旧 SOP 只拉 6 个文件，够 /doc 粗浅写个 README。这版要拉 **10–15 个**，而且必须读到**核心函数的真实代码**，否则 /doc 写出来就是照抄 README。

## 步骤

### 第一层：骨架（必做，3–4 次工具调用）
1. `github_get_repo_info` → 元信息（主语言、默认分支、topics、stars、license）
2. `github_get_readme` → README 全文
3. `github_get_tree` → 完整目录树（可能截断）
4. 清单文件：从 `pyproject.toml` / `package.json` / `setup.py` / `go.mod` / `Cargo.toml` / `pom.xml` / `requirements.txt` 里挑项目实际用的那个读进来

### 第二层：入口与核心（必做，3–5 次工具调用）
5. **入口文件**：主程序的 main 函数 / 应用启动点。按语言约定找：
   - Python: `src/<pkg>/__init__.py`、`<pkg>/app.py`、`<pkg>/main.py`、`cli.py`
   - JS/TS: `src/index.ts`、`src/main.ts`、`bin/*`
   - Go: `cmd/**/main.go`、`main.go`
   - Rust: `src/main.rs`、`src/lib.rs`
   - Java: `src/main/java/**/Main.java` 或 Spring Boot 主类
6. **核心抽象的定义文件**：从 README / 目录名猜 2–3 个最核心的类/模块并读进来。比如 Flask 要读 `Flask` 类；FastAPI 要读 `FastAPI` 和 `APIRouter`；Django 要读 `django/core/handlers/base.py`。

### 第三层：一条典型请求的生命周期（必做，2–3 次工具调用）
7. 追踪**一条最常见的用户操作**从入口到出口的链路。例如：
   - Web 框架："一个 HTTP 请求从进来到返回响应"
   - CLI 工具："用户敲一个命令从解析到执行"
   - 库："用户 `import` 并调用最常用的那个 API 后发生了什么"
   - 数据库/中间件："一次 query / 消费一条消息 的处理流程"
8. 从入口文件出发，**真的读 2–3 个被调用的关键函数源码**，别猜。记录函数名 + 文件路径 + 作用。

### 第四层：辅助（按需，0–2 次）
9. 配置/构建：`Dockerfile` / `docker-compose.yml` / 顶层 `Makefile`（如果项目涉及部署就读）
10. 架构文档：`ARCHITECTURE.md` / `CONTRIBUTING.md` / `docs/` 顶层索引（如果存在就瞥一眼）

## 红线
- **总 tool_call 次数控制在 10–15 次**；再多代表你陷入细节了。
- 超过 2000 条目录树时，先做一轮"按后缀/关键字过滤"再挑文件。
- 每读一个文件，在心里回答一句"这个文件解答了什么疑问"，否则别读。
- **不要读测试文件**（tests/ test_*.py *.spec.ts 等）——测试文件对理解项目核心没帮助。
- **不要读文档/生成物**（docs/ generated/ vendor/ node_modules/ 等）。

## 产出：项目画像（写入 L2 Facts，JSON 结构）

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
    {"path": "examples/tutorial/flaskr/__init__.py", "why": "官方 1 分钟示例"}
  ],
  "gotchas": [
    "小白最容易搞混 application context vs request context"
  ],
  "quick_start_cmd": "pip install flask && flask --app hello run"
}
```

## 完成后
调用 `update_working_checkpoint`（或当前没有此工具时，靠 LLM 自身记住）把上述 JSON 写入记忆；之后的 `/doc` 命令会读取这份画像作为权威事实依据。
