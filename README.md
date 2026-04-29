# ut-helper

> 一款 CLI 形态的开源项目学习 Agent。给它一个 GitHub 地址，它帮你把项目讲明白。

## 能做什么

- 自动分析开源项目，生成傻瓜级介绍文档（Markdown / HTML）
- 多轮对话问答，带项目上下文
- 给学习路径 / 优化建议 / 二开建议
- 跨会话记忆，越用越懂你（基于分层记忆 + 自进化）

## 安装

```bash
pip install ut-helper
```

## 快速上手

```bash
# 首次使用先配置 LLM API
ut-helper config

# 进入对话
ut-helper
> https://github.com/pallets/flask
> /doc
> 这个项目的核心架构是什么？
```

## 命令

| 命令 | 说明 |
|------|------|
| `/doc [--html]` | 生成项目文档 |
| `/learn` | 学习路径建议 |
| `/optimize` | 优化建议 |
| `/extend` | 二开建议 |
| `/switch <url>` | 切换项目 |
| `/clear` | 清除当前上下文 |
| `/config` | 查看/修改配置 |
| `/help` | 帮助 |
| `/exit` | 退出 |

## 配置

配置文件：`~/.ut-helper/config.toml`

```toml
[llm]
provider = "openai"
base_url = "https://api.openai.com/v1"
api_key = "sk-..."
model = "gpt-4o-mini"

[github]
token = ""   # 可选，触发限流时建议配置

[ui]
language = "auto"
output_dir = "~/.ut-helper/output"   # 默认值；可改成任意绝对/相对路径
```

## 致谢

本项目核心 Agent 运行时派生自 [GenericAgent](https://github.com/lsdefine/GenericAgent)（MIT License），见 [NOTICE](./NOTICE)。

## License

MIT
