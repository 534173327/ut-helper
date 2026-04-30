# ADR-001：工具哲学与 v0.5.0 迁移计划

- **状态**：已接受（accepted）
- **决策日期**：2026-04-30
- **决策人**：没天赋
- **相关版本**：v0.3.0（提出）→ v0.5.0（实施）

## 背景

ut-helper 的 Agent 核心派生自 [GenericAgent](https://github.com/lsdefine/GenericAgent)（下称 GA）。
GA 的一条核心设计哲学是：**用极少的原子工具（9 个）+ 运行时能力生长（`code_run`）+ 分层记忆 + 自进化**
，换取"越用越强"的自主 Agent。

截至 v0.3.0，我们的工具数量变成：

| 工具 | 来源 |
|------|------|
| `github_get_repo_info` | v0.1 |
| `github_get_tree` | v0.1 |
| `github_get_file` | v0.1 |
| `github_get_readme` | v0.1 |
| `write_output` | v0.1（含路径沙箱）|
| `github_prepare_local` | v0.3 |
| `local_list_tree` | v0.3 |
| `local_read_file` | v0.3 |
| `local_grep` | v0.3 |

**9 个**。和 GA 数量相同，但哲学背离：GA 的 9 个里**有 `code_run` 这个能力生长的根**，而我们全是
"预制+结构化返回值"的专用工具。这意味着：

- **优点**：每个工具的参数和输出都受控，安全性高，调用稳定性高，返回结构化易于 LLM 消化。
- **缺点**：
  1. 任何没预见到的需求（例如分析一个 Rust Cargo workspace 的依赖树、读一个 Makefile 的变量替换结果、
     针对某种非主流项目布局做定位）都会触发"再加一个工具"的冲动，长期会工具膨胀。
  2. Agent 失去了 GA 的**自进化特质**——它没法在运行时自己写脚本、自己摸索、把经验沉淀为 L3 Skill。
  3. 我们做的那些预制抽象可能和真实需求对不齐，LLM 只能"屈就"我们给的接口。

## 决策

**走折中路线（路线 C）：v0.5.0 引入带沙箱的 `code_run`，同时简化当前工具集。**

### 目标工具集（v0.5.0 达到）

| 工具 | 保留理由 |
|------|---------|
| `code_run` | **新增**。带沙箱的任意代码执行，接管 ls/cat/grep/find/git 等 shell 需求 |
| `github_prepare_local` | 保留。有业务含义（解析 URL、维护 TTL 缓存、失败分类），不是 shell 能直接替代的 |
| `github_get_repo_info` | 保留。结构化 API 封装（返回 stars/topics/default_branch），比让 LLM 解析 `curl` 输出更稳 |
| `github_get_tree` | 保留但降优先级。少数走 API 比 clone 更快的场景仍有用 |
| `github_get_file` | 保留但降优先级。同上 |
| `github_get_readme` | 保留。README 是一等公民，值得有快捷方式 |
| `write_output` | 保留。写入路径需要沙箱校验（不能让 `code_run` 乱写 `~/.ssh/authorized_keys`） |
| `local_list_tree` | **废弃** |
| `local_read_file` | **废弃** |
| `local_grep` | **废弃** |

最终：**7 个工具**，比 GA 少 2 个（因为产品场景用不到 `web_scan` / `web_execute_js` / `ask_user` / 独立的记忆工具）。

### 为什么不现在就做

`code_run` 的沙箱实现是**独立较重**的工程：

1. macOS / Linux / Windows 三平台的受限 shell 实现方式不同
   - macOS：`sandbox-exec` 或自己用 `seatbelt` 规则文件
   - Linux：`firejail` / `bubblewrap` / `unshare` / cgroups，都是可选项，每个都要单独测
   - Windows：WSL / AppContainer，更复杂
2. 需要设计出站网络白名单（只允许 `github.com` / `raw.githubusercontent.com` / `api.github.com` / 用户配置的 LLM API / Gitee / PyPI）
3. 需要防 CPU / 内存 / 磁盘炸弹：wall-clock timeout、`ulimit`、tmpfs 挂载
4. 需要对"LLM 写了个 bug 命令"的失败路径做大量容错（超时、非零退出、乱码、二进制泄漏到 stdout）

把这个扔到同一个 PR / 同一个 release 里做，会拖慢 /doc 和 /learn 等核心体验的迭代，并且
风险集中爆发。把它单独作为 **v0.5.0 的发布主题** 比较合适。

## v0.5.0 实施计划（待做）

### 第一阶段（v0.5.0-alpha）：沙箱基础设施

- [ ] 新增 `ut_helper/sandbox/`：封装平台抽象层，接口为 `run(cmd, cwd, env, timeout) -> CompletedProcess`
- [ ] macOS 实现：`sandbox-exec -f profile.sb`，profile 至少禁止：
  - 写 `~/.ssh`、`~/.aws`、`~/.config` 等敏感路径
  - 访问非白名单网络目标
  - 提权（禁 sudo / setuid）
- [ ] Linux 实现：优先 `bwrap`（bubblewrap），无则退化到 `firejail`，再无则**拒绝启用 code_run**（明确报错而不是默默降级）
- [ ] Windows 实现：先**不启用 code_run**，向用户说明受限原因，保留 v0.3.0 的 `local_*` 工具作为 Windows 过渡方案
- [ ] 单元测试：注入恶意命令（`rm -rf ~`、`curl http://evil.com`、`:(){ :|:& };:` fork bomb）验证沙箱拒绝

### 第二阶段（v0.5.0-beta）：接入 Agent

- [ ] 新增 `code_run` 原子工具，默认注册
- [ ] 更新 SOP：`project_analyze.md` 的"读文件"改为首选 `code_run("cat ...")` / `code_run("grep -nE ...")`
- [ ] 更新 L0 rules：明确 `code_run` 是首选方式
- [ ] 把 `local_list_tree` / `local_read_file` / `local_grep` 的 description 前缀加 `[DEPRECATED]`，保留一版给用户过渡

### 第三阶段（v0.6.0）：收尾

- [ ] 删除 `local_*` 三个工具
- [ ] 删除 `ut_helper/tools/local_fs.py`
- [ ] 最终工具集定格在 7 个
- [ ] 在 README 里把"工具哲学"作为一节单独介绍

## 红线

在 v0.5.0 完成之前，**严禁再新增新的预制工具**。如果遇到需要"再加一个工具"的冲动：

- 先问：能不能让 LLM 用现有 `local_*` 组合解决？
- 再问：这是不是等 v0.5.0 有了 `code_run` 就自然解决的？
- 如果两个答案都是"是"，就**不加**，把需求记到 `docs/adr/001-tool-philosophy.md` 的"v0.5.0 前延迟需求"清单里。

### v0.5.0 前延迟需求清单（占位）

（尚无。后续遇到就追加在这里。）

## 参考

- GenericAgent 原项目：<https://github.com/lsdefine/GenericAgent>
- GenericAgent arXiv 技术报告（2026-04-21）：关于 "Contextual Information Density Maximization" 的论述
- 本项目 NOTICE：关于派生关系的声明
