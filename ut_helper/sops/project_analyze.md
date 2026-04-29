# SOP: 项目分析（初次进入项目必做）

## 目标
在用户给出一个 GitHub 仓库后，用尽量少的 API 调用快速掌握项目全貌，形成"项目速写"存入记忆。

## 步骤
1. 调用 `github_get_repo_info` 拿到元信息（描述、主语言、默认分支、topics、stars）。
2. 调用 `github_get_readme` 读 README（最重要的入门线索）。
3. 调用 `github_get_tree` 用默认分支读完整目录树（可能截断）。
4. 基于目录结构，挑选**不超过 6 个**最有信息量的文件按需读取：
   - manifest 类（优先级最高）：`package.json` / `pyproject.toml` / `setup.py` / `go.mod` / `Cargo.toml` / `pom.xml` / `requirements.txt` / `composer.json`
   - 入口：`main.py` / `app.py` / `index.js` / `cmd/**/main.go` / `src/main.rs` / 模块 `__init__.py`
   - 配置：`Dockerfile` / `docker-compose.yml` / 顶层 `Makefile`
   - 架构线索：`ARCHITECTURE.md` / `CONTRIBUTING.md` / `docs/` 索引
5. 合成"项目速写"：用途 / 技术栈 / 目录布局 / 入口 / 关键模块 / 快速运行方式。

## 常见坑
- 大仓库目录树被截断 → 根据已知线索二次 `github_get_tree` 子目录或用 `github_get_file` 直接定位。
- README 是 `.rst` 或纯文字 → 仍按文本处理。
- monorepo → 先定位主要子包，再分析。

## 产出模板
```
项目：{full_name}
一句话：{one_liner}
技术栈：{tech_stack}
目录布局要点：{top_dirs}
入口：{entry_points}
运行方式：{how_to_run}
值得先看的 3 个文件：{key_files}
```
