# ut-helper 项目规约（AI 协作约束）

> 本文件用于约束 AI 助手（CodeBuddy / Claude / 其他）在本项目中的工作方式。
> 每次在本仓库内开始工作前应读一遍。

## 提交（commit）规范

1. **全部使用简体中文**撰写 commit message，subject 与 body 都不许用英文句子。
   - 允许的英文：代码符号（`write_output`、`Flask`）、专有名词（GitHub、PyPI、SOP）、
     简短技术术语（token、CLI、README）。
2. 格式沿用 **Conventional Commits** 的 `type(scope): subject`：
   - 常用 type：`feat` / `fix` / `docs` / `refactor` / `test` / `chore` / `perf` / `style`
   - subject 不超过 72 字符，不以句号结尾，祈使/概括语气
3. 重要变更必须附 **body**，用分段小标题 + bullet 说明动机、做了什么、影响范围、测试情况。
4. body 里引用文件路径、函数名时用反引号包起来。
5. 不混合多个无关主题到同一个 commit。

### 示例
```
feat(doc): 重构 /doc 命令，产出真正适合小白阅读的教程文档

背景
- 旧版 /doc 输出约等于加长版 README，没达到"小白读完也能看懂"的承诺

做了什么
- 重写 `sops/doc_generate.md`：固定 6 章模板 + 硬约束
- 新增 `/doc --deep` 四阶段流水线

测试
- 新增 `tests/test_session_helpers.py`
- 全量：50 passed
```

## 推送规范

- 远端：`origin` → Gitee，`github` → GitHub。每次提交完成后**双推**：
  ```
  git push origin main && git push github main
  ```
- 不要在 `.git/config` 里持久化密码/PAT。需要时临时内嵌凭据做一次性推送，
  推送完立刻把 remote URL 改回不含凭据的版本。

### 🚨 不得 force push 已发布 main（源自 v0.3.0 /update 踩坑）

已经推送到 `origin/main` 或 `github/main` 的 commit **视为已发布**。对它们：

- **禁止** `filter-branch` / `rebase -i` 改写 hash 再 force push
- **禁止** `git push --force` / `--force-with-lease` 到 main 分支
- **禁止** 删除已发布 tag 后用新内容重建

要撤回一个已发布的变更，唯一正确方式是：

```
git revert <bad-sha>        # 产生一个反向 commit
git push origin main && git push github main
```

这样保证**老用户本地的 main** 和**远端 main** 永远有共同祖先，`/update` 才能 fast-forward。
一旦违反，所有老用户的 `/update` 都会进入"历史分叉"路径需要 `git reset --hard`，
这种体验对用户是灾难。

唯一的例外：**commit 还只在本地没推过**的情况下，可以随便 rebase/amend。
推送之后就进入"已发布"红线。

## 代码规范

- Python ≥ 3.10，使用现代类型提示（`list[str] | None` 而非 `Optional[List[str]]`）。
- 零 lint 错误为准入条件。
- 新增能力须补单元测试；测试全绿才能提交。
- 变更后运行：
  ```
  .venv/bin/python -m pytest -q
  ```

## 测试集

- 位置：`tests/`，pytest 框架，离线 mock（不联网）。
- 禁止在测试里引入真实 API Key / token / 密码。

## SOP / Skill

- 所有 SOP 存放于 `ut_helper/sops/*.md`。
- 修改 SOP 等于修改 Agent 的行为，视同代码变更，需在 commit message 里讲清楚动机与约束。
- L3 自进化产物存放于 `~/.ut-helper/memory/l3_skills/`，不入库。

## 工具膨胀红线（源自 ADR-001）

在 v0.5.0 引入带沙箱的 `code_run` 之前，**严禁再新增新的预制工具**。遇到需要新工具的冲动时：

1. 先问：能不能让 LLM 用现有 `local_*` / `github_*` / `write_output` 组合解决？
2. 再问：这是不是 v0.5.0 有了 `code_run` 就会自然解决的？
3. 如果两个回答都是"是"，**不要加工具**，而是把需求追加到 `docs/adr/001-tool-philosophy.md`
   的 "v0.5.0 前延迟需求清单" 里。

背景见 [docs/adr/001-tool-philosophy.md](../docs/adr/001-tool-philosophy.md)：我们选择了"v0.5.0 引入
带沙箱的 code_run，同时废弃 `local_*` 预制工具"的折中路线，回归 GenericAgent 的原子工具哲学。

## 架构决策记录（ADR）

改变设计哲学、跨模块抽象、向前兼容性、安全/隐私权衡——这些关键决策必须在 `docs/adr/` 下写一份
ADR。详见 [docs/adr/README.md](../docs/adr/README.md)。

## 发版流程

每次希望用户通过 `/update` 感知到新版本时，**必须完整走完这三步**：

1. **同步版本号**：
   - `pyproject.toml` 里 `[project].version` 升版（遵循 SemVer：break → major，feat → minor，fix → patch）
   - `ut_helper/__init__.py` 里 `__version__` 同步为相同字符串
2. **打 Git tag**：
   ```bash
   git tag -a vX.Y.Z -m "vX.Y.Z: 简短发版说明（中文）"
   ```
   - tag 名必须以小写 `v` 开头，如 `v0.1.1`、`v0.2.0`
   - 带注解（`-a`）的 tag，message 用中文写本次版本要点
3. **推送 main 与 tag 到两个远端**：
   ```bash
   git push origin main && git push origin vX.Y.Z
   git push github main && git push github vX.Y.Z
   ```

发版后验证：
- 在任意装有 ut-helper 的机器执行 `/version` 应看到 "有新版本"
- 执行 `/update` 能完成升级（editable 走 git pull，pip 安装走 `pip install -U`）

