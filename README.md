# Dreamem

Shared user memory for Claude Code, Codex, Antigravity and OpenCode V2.
Markdown files, local Git history and six MCP tools. No extra API key, model service or daemon.

**无需额外 API Key。** 把“请用中文回复”“先给最小复现步骤”这样的长期偏好存进一份本地记忆。四个客户端启动时只载入索引，需要细节再读取主题。仓库规则和当前任务留给各端的项目记忆。

## 安装与试用

需要 macOS 或 Linux、Python 3.11+、Git 和 [uv](https://docs.astral.sh/uv/)。文件锁依赖 POSIX `flock`。

```sh
git clone https://github.com/providcc/dreamem.git
cd dreamem
uv tool install --editable .
dreamem attach --client claude
```

把 `claude` 换成你使用的客户端，按命令输出启用插件。首次写入自动初始化。可以试着对 Agent 说“请记住，我习惯先看最小复现，再看修复方案”，然后用 `dreamem inspect` 查看主题索引。

可执行文件目录可用 `uv tool dir --bin` 查看，默认通常为 `~/.local/bin`。如果命令不在当前 PATH，使用 `"$(uv tool dir --bin)/dreamem"`。可编辑安装需要保留源码目录。

**隐私提示**　启用插件后，会话结束或空闲时可能将用户发言写到本机明文收件箱。长代码块和常见密钥会被过滤，正则无法覆盖所有敏感信息。若只需要手动管理，用下方 MCP 配置即可，无需安装 Hook。Dreamem 不向外部服务上传收件箱。索引与 MCP 返回的内容会进入当前 Agent 的上下文，适用该客户端的数据处理设置。

## 连接客户端

```sh
dreamem attach --client all
# 也可以单独选 claude、codex、antigravity 或 opencode
# 卸载时执行 dreamem detach --client all
```

`attach` 在用户目录生成插件，输出后续启用步骤。Hook 和 MCP 使用安装时的绝对路径，无需通过 shell 查找命令。Hook 绕过 Typer 和第三方依赖，有 230 ms 的进程内超时，异常时静默放行。解释器启动、操作系统调度与宿主排队时间不受进程内计时器控制。

| 客户端 | 启用方式与冲突检查 |
| --- | --- |
| [Claude Code](https://code.claude.com/docs/en/hooks) | `claude --plugin-dir "$HOME/.claude/plugins/dreamem"`。需要长期启用时，执行 `claude plugin marketplace add "$HOME/.claude/plugins/dreamem" --scope user` 和 `claude plugin install dreamem@dreamem-local --scope user`，之后无需再传 `--plugin-dir`。保留原生项目 Auto Memory。SessionStart 注入索引，PreCompact 通过 stdout 提供摘要指引，SessionEnd 采集发言。 |
| [Codex](https://developers.openai.com/plugins/build/plugins) | `codex plugin marketplace add "$HOME/.codex/plugins/dreamem-local"`，再执行 `codex plugin add dreamem@dreamem-local`，按宿主提示信任 Hook。检查 `~/.codex/config.toml` 的 `[features]` 下是否为 `memories = false`，避免全局双写。[压缩后重新触发 SessionStart](https://developers.openai.com/codex/hooks) 时刷新上下文。 |
| [Antigravity](https://antigravity.google/docs/hooks/) | `~/.gemini/config/plugins/dreamem/`，重启后检查启用状态。使用 SessionStart 的 injectSteps 和 Stop 的 lastUserInput。当前协议没有独立的 PreCompact 事件。 |
| [OpenCode V2](https://opencode.ai/docs/build/plugins/migrate-v1/) | `~/.config/opencode/plugins/dreamem/index.ts`。通过 prompt、context、compaction 与 session.idle 处理发言和索引。使用 attach 输出的 opencode mcp add 命令注册 MCP，重启后检查。 |

只有主动执行宿主的安装命令才会更改宿主设置。Dreamem 自身不写全局 settings、hooks 或 config。移除时请先在宿主里停用插件并移除手动添加的 MCP 配置，Codex 还需移除已安装的插件和本地市场。再执行 `dreamem detach`，最后可运行 `uv tool uninstall dreamem`。卸载保留记忆和手改过的模板。更换安装位置前先 detach。

使用 MCP 的通用 stdio 配置示例，替换为实际可执行文件的绝对路径。已内置 MCP 的客户端无需重复配置。

```json
{"mcpServers":{"dreamem":{"command":"/absolute/path/to/dreamem","args":["mcp"]}}}
```

OpenCode V2 可运行 `opencode mcp add --global dreamem -- /absolute/path/to/dreamem mcp`。若客户端没有注入索引，Agent 可用 `umem_list` 按需读取。

| MCP 工具 | 用途 |
| --- | --- |
| `umem_list()` | 读取活跃索引 |
| `umem_read(filenames)` | 读取全文并更新 hits 和 last_used，读取不产生提交 |
| `umem_save(filename, type, description, entry_content, entry_id?, tags?)` | 追加或按 ID 更新，返回条目 ID 和是否已溢出 |
| `umem_delete(filename, entry_id?)` | 删除可变条目，省略 ID 时归档整个主题 |
| `umem_search(keyword, include_archive=true)` | 同文件内匹配全部关键词，忽略大小写 |
| `umem_restore(filename, entry_id?)` | 从冷归档恢复主题或条目 |

## 记忆如何写入和整理

**对话中**，当前 Agent 判断哪些信息适用于其他项目，并通过 `umem_save` 保存或更新。个人环境、开发习惯、工作流和常用资料都可以这样记录；`umem_save` 会自动拦截常见密钥或私钥文本。是否调用工具取决于客户端及其授权。Dreamem 无需单独登录，也不会读取客户端凭据、启动第二个 Agent 或额外请求模型。

**会话结束后**，Hook 将脱敏发言独立写入本地收件箱，无需等待主题读写或 Git 提交。主锁忙时跳过状态文件的计数刷新，`dreamem status` 和自动整理均按实际收件箱计数。累计 5 份且距上次成功整理满 24 小时后（若积压满 50 份，冷却缩短为 10 分钟），启动一次短时本地整理。首次无时间限制，每批最多处理 25 份，完成后进程退出。异常信息会脱敏记录在 `.dream.error.log`，可通过 `dreamem status` 查看最近错误。

- 离线 Dream 只补录明确表达长期意图的中英文回复语言和详略偏好，例如“以后用中文回复”和“I prefer short answers”。它跳过可识别的重复项，遇到置顶内容或相互矛盾的选项时写入 `.dream_notices.md`。其他自由文本的语义判断由会话中的 Agent 完成。
- 用 `umem_delete` 删除条目或归档整份主题时，Dreamem 将可识别偏好的哈希和删除时间写入 `.dream.deletions.json`。整理时跳过删除前已入箱的同一偏好，保留同批其他偏好。重放 JSONL 时，还会跳过删除前或没有有效时间戳的同一偏好。之后可以重新明确表达偏好或直接用 `umem_save` 保存。
- 普通主题最近使用与更新均已满 120 天且 hits 少于 3 次，或 180 天未使用，移入冷区。profile 两档各延长 60 天。超过 70 行的热文件移出 180 天未更新的普通条目。
- 提交前检查并发修改，重建索引、记录状态并提交本地 Git。成功后清理本批收件箱，**包括没有匹配规则的发言**。整理失败时保留本批消息。升级前若有需要留存的旧版收件箱，请先备份。

默认目录为 `~/.user-memory`。唯一可选设置 `USER_MEM_DIR` 可指定项目之外的独立目录。四端应使用相同路径。

```sh
dreamem status
dreamem dream --force --dry-run   # 离线预览，无写入
dreamem dream --force             # 立即整理，跳过时间和数量门槛
dreamem dream --force --drain     # 连续按 25 份/批清空全部待整理收件箱
dreamem inspect feedback_style.md
dreamem inspect --archive feedback_style.md
git -C "${USER_MEM_DIR:-$HOME/.user-memory}" log -p
```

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
- `umem_restore` 会保留本次指定的全部内容，必要时将已有的普通条目移到冷区。若仍超过 100 行，恢复会报错，活跃文件和归档保持原样。整份主题放不下时，可以按条目 ID 恢复。
- 收件箱只提取用户文本，限 4,000 字符。只读取客户端明确传入且在指定客户端会话目录中的 JSONL，最多读取末尾 2 MB。不会搜索业务项目。Git 历史可保留已删除的记忆，请勿公开记忆目录。
- 回退前先查看 `git log -p`，再用 `git restore --source=<commit> -- <topic.md>` 在记忆目录恢复所需文件。手动编辑与恢复可自行提交，再运行 `dreamem init`。

## 开发

```sh
uv sync --locked
uv run pytest -v
uv build
```

测试隔离 HOME、CODEX_HOME 和 USER_MEM_DIR，使用临时 Git 仓库、真实 MCP stdio 子进程和禁用网络的 Dream 测试。

[MIT License](LICENSE)
