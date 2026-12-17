# Dreamem

Shared user memory for Claude Code, Codex, Antigravity and OpenCode V2.
Markdown files, local Git history, six MCP tools and optional model-assisted consolidation.

把“请用中文回复”“先给最小复现步骤”这样的长期偏好存进一份本地记忆。四个客户端启动时只载入索引，需要细节再读取主题。仓库规则和当前任务留给各端的项目记忆。

## 安装与试用

需要 macOS 或 Linux、Python 3.11+、Git 和 [uv](https://docs.astral.sh/uv/)。文件锁依赖 POSIX `flock`。

```sh
git clone https://github.com/providcc/dreamem.git
cd dreamem
uv tool install --editable .
dreamem init
dreamem status
dreamem inspect
```

可执行文件目录可用 `uv tool dir --bin` 查看，默认通常为 `~/.local/bin`。如果命令不在当前 PATH，使用 `"$(uv tool dir --bin)/dreamem"`。可编辑安装需要保留源码目录。兼容命令名 `user-mem`。

**隐私提示**　启用插件后，会话结束或空闲时可能将用户发言写到本机明文收件箱。长代码块和常见密钥会被过滤，正则无法覆盖所有敏感信息。若只需要手动管理，用下方 MCP 配置即可，无需安装 Hook。默认没有模型地址。配置模型后，自动整理和满足门槛的预览都可能将文本发送给该服务。请先确认服务可信及数据使用权限。

## 连接客户端

```sh
dreamem attach --client all
# 也可以单独选 claude、codex、antigravity 或 opencode
dreamem detach --client all
```

`attach` 在用户目录生成插件，输出后续启用步骤。Hook 和 MCP 使用安装时的绝对路径，无需通过 shell 查找命令。Hook 绕过 Typer 和第三方依赖，有 230 ms 的进程内超时，异常时静默放行。解释器启动、操作系统调度与宿主排队时间不受进程内计时器控制。

| 客户端 | 启用方式与冲突检查 |
| --- | --- |
| [Claude Code](https://code.claude.com/docs/en/hooks) | `claude --plugin-dir "$HOME/.claude/plugins/dreamem"`。保留原生项目 Auto Memory。SessionStart 注入索引，PreCompact 通过 stdout 提供摘要指引，SessionEnd 采集发言。 |
| [Codex](https://developers.openai.com/plugins/build/plugins) | `codex plugin marketplace add "$HOME/.codex/plugins/dreamem-local"`，再执行 `codex plugin add dreamem@dreamem-local`，按宿主提示信任 Hook。检查 `~/.codex/config.toml` 的 `[features]` 下是否为 `memories = false`，避免全局双写。[压缩后重新触发 SessionStart](https://developers.openai.com/codex/hooks) 时刷新上下文。 |
| [Antigravity](https://antigravity.google/docs/hooks/) | `~/.gemini/config/plugins/dreamem/`，重启后检查启用状态。使用 SessionStart 的 injectSteps 和 Stop 的 lastUserInput。当前协议没有独立的 PreCompact 事件。 |
| [OpenCode V2](https://opencode.ai/docs/build/plugins/migrate-v1/) | `~/.config/opencode/plugins/dreamem/index.ts`。通过 prompt、context、compaction 与 session.idle 处理发言和索引。把 attach 输出的 MCP 片段合并到客户端配置，重启后检查。 |

只有主动执行宿主的安装命令才会更改宿主设置。Dreamem 自身不写全局 settings、hooks 或 config。移除时请先在宿主里停用插件并移除手动添加的 MCP 配置，Codex 还需移除已安装的插件和本地市场。再执行 `dreamem detach`，最后可运行 `uv tool uninstall dreamem`。卸载保留记忆和手改过的模板。更换安装位置前先 detach。

使用 MCP 的通用 stdio 配置示例，替换为实际可执行文件的绝对路径。已内置 MCP 的客户端无需重复配置。

```json
{"mcpServers":{"dreamem":{"command":"/absolute/path/to/dreamem","args":["mcp"]}}}
```

OpenCode 的对应格式为 `{"mcp":{"dreamem":{"type":"local","command":["/absolute/path/to/dreamem","mcp"]}}}`。

| MCP 工具 | 用途 |
| --- | --- |
| `umem_list()` | 读取活跃索引 |
| `umem_read(filenames)` | 读取全文并更新 hits 和 last_used，读取不产生提交 |
| `umem_save(filename, type, description, entry_content, entry_id?, tags?)` | 追加或按 ID 更新，返回条目 ID 和是否已溢出 |
| `umem_delete(filename, entry_id?)` | 删除可变条目，省略 ID 时归档整个主题 |
| `umem_search(keyword, include_archive=true)` | 同文件内匹配全部关键词，忽略大小写 |
| `umem_restore(filename, entry_id?)` | 从冷归档恢复主题或条目 |

## 离线整理与模型边界

| 环境变量 | 说明 |
| --- | --- |
| `USER_MEM_DIR` | 默认 `~/.user-memory`。指定项目之外的独立绝对路径，所有客户端共用。 |
| `USER_MEM_LLM_BASE_URL` | OpenAI 兼容服务根地址，通常以 `/v1` 结尾，客户端追加 `/chat/completions`。 |
| `USER_MEM_LLM_MODEL` | 支持 JSON object 输出的模型名 |
| `USER_MEM_LLM_API_KEY` | 从密钥管理器注入，避免写入插件或 Git |

让启动 Agent 的进程继承这些变量。模型可以运行在本地。未配置时 MCP、索引和收件箱仍可用。若有待处理消息但缺少模型设置，预览仅报告规则归档和跳过原因，正式整理保留消息。

```sh
dreamem dream --force --dry-run
dreamem dream --force
dreamem inspect feedback_style.md
dreamem inspect --archive feedback_style.md
git -C "${USER_MEM_DIR:-$HOME/.user-memory}" log -p
```

1. 收件箱达到 5 份且距上次成功整理满 24 小时，Hook 异步启动 Dream。首次无时间限制。`--force` 跳过门槛，独占锁避免重复运行。每批最多处理最早的 25 份消息。
2. 在内存中计算冷归档。普通主题最近使用与更新均已满 120 天且 hits 少于 3 次，或 180 天未使用，移入冷区。profile 两档各延长 60 天。超过 70 行的热文件移出 180 天未更新的普通条目。
3. 首轮模型仅接收索引和已清洗的消息。代码过滤项目专属或置信度低于 0.75 的信号。新主题与现有主题标签及描述的词集 Jaccard 相似度达到 0.5 时合并，满 25 个槽位时也选最相近主题。
4. 第二轮只向模型提供命中主题的信号、只读块和可变条目。只接受 ADD、UPDATE、RETIRE、NOOP，忽略越权 ID。冲突记录在 `.dream_notices.md`。人工段落不会发给第二轮模型。项目归属的语义判断依赖模型和调用者，请定期复核。
5. 提交前检查并发修改，按文件原子替换，重建索引，记录状态并提交本地 Git。提交后只删除本批已消费消息。模型失败时保留收件箱。`--dry-run` 不落盘，仍可能调用已配置的模型。

## 直接编辑 Markdown

默认目录包含自动生成的 `MEMORY.md`、活跃主题、`_archive/`、`.dream_notices.md`、`.dream.state.json` 和 Git 忽略的 `.inbox/`。主题名采用 `<type>_<slug>.md`，类型为 profile、feedback、workflow、reference。以下是 `feedback_style.md` 的示例。

```markdown
---
name: feedback_style
description: 跨项目表达偏好
type: feedback
tags: [language]
pinned: false
hits: 0
last_used: 2026-12-16
updated: 2026-12-16
---
<!-- pin:p01 -->
默认使用中文。
<!-- /pin:p01 -->

这里可以直接添加手写说明。

<!-- entry:e01 created:2026-12-16 updated:2026-12-16 -->
给出复现步骤和已验证的结果。
<!-- /entry:e01 -->
```

- 人工修改后用 `dreamem init` 刷新索引。索引最多 100 行和 12 KiB，描述最多 140 字，置顶优先，其次按最近使用排序。
- `pinned: true` 保护整文件免于自动编辑和归档。普通文件里的 pin 按原始字节计算 SHA256，写回前核对完整有序列表。需要修改置顶信息时请直接编辑 Markdown。
- 活跃文件超过 100 行时，按更新时间从旧到新归档普通条目，目标为 85 行。受保护内容无法容纳时保留原文件并提示人工处理。归档文件不计入活跃额度。同名归档会合并历史。
- 收件箱只提取用户文本，限 4,000 字符。只读取客户端明确传入且在指定客户端会话目录中的 JSONL，最多读取末尾 2 MB。不会搜索业务项目。Git 历史可保留已删除的记忆，请勿公开记忆目录。
- 回退前先查看 `git log -p`，再用 `git restore --source=<commit> -- <topic.md>` 在记忆目录恢复所需文件。手动编辑与恢复可自行提交，再运行 `dreamem init`。

## 开发

```sh
uv sync --locked
uv run pytest -v
uv build
```

测试隔离 HOME、CODEX_HOME 和 USER_MEM_DIR，使用临时 Git 仓库、真实 MCP stdio 子进程、模拟模型及本机回环 HTTP 服务。无需真实 API 密钥。

[MIT License](LICENSE)
