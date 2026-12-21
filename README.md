# Dreamem

Shared user memory for Claude Code, Codex, Antigravity and OpenCode V2.
Markdown files, local Git history and six MCP tools. No extra API key, model service or daemon.

**无需额外 API Key。** 把“请用中文回复”“先给最小复现步骤”这样的长期偏好存进一份本地记忆。四个客户端启动时只载入索引，需要细节再读取主题。仓库规则和当前任务留给各端的项目记忆。

## 从对话到可复用的记忆

设计参考 Anthropic 的 [The components of agent memory](https://www.anthropic.com/research/components-of-agent-memory)。一条记忆用于帮助下一次决策。记录可复用的结论和依据，环境变化时再核实。四层共享同一份长期笔记。

| 层次 | 保存或生成的内容 | 如何使用 |
| --- | --- | --- |
| 会话证据 | 待整理的脱敏用户发言，以及客户端自己保存的会话记录 | 本机 `dreamem replay` 按需回查。完整会话不会写入长期库 |
| 长期笔记 | Markdown 主题、条目 ID、依据和本机 Git 历史 | 区分用户明确表达、已验证结论和推断，按原 ID 修正 |
| 主题导航 | 从显式链接、反向链接和共享标签即时生成关联 | `search` 找原文，`review` 查关联和矛盾，无需再维护一套 Wiki |
| 启动上下文 | 从索引提取文件名、置顶状态和简短描述 | 四种 Hook 共享 4096 字节正文预算，超出时提示按需检索 |

### 查询、复核和修正

```sh
dreamem search "回复 中文" --limit 3
dreamem search "输出 文件类型" --mode related --alternatives 2
dreamem review --guide               # 给当前 Agent 的只读复核任务和检查建议
dreamem review                       # 活跃主题的重复、冲突、推断和失效链接
dreamem review "回复"                # 聚焦匹配主题及其近邻
dreamem replay "回复"                # 尚未清理的收件箱，按新到旧查找
dreamem dream --force --dry-run      # 预览整理，不写入
```

- 检索忽略大小写，要求所有词都出现在同一主题。每个主题返回最佳片段，保留原文件名和来源。其他命中用 `other_matches` 计数，`related_entries` 默认再给两段，用 `--alternatives 0` 可以只看数量，最大值为 5。`passage` 表示同一条目、置顶块或手写段命中，`mixed` 表示命中分散，`topic` 只命中主题信息。遇到 `mixed` 时读原文核对。活跃主题排在冷归档前。CLI 默认返回 5 个结果。
- 在笔记里写 `[[workflow_tools]]` 或 `[工具](workflow_tools.md)` 建立关联。导航最多推荐三个活跃主题，链接优先于标签。关联只帮助查找。复核列出失效主题链接、重复内容、待验证条目及能明确识别的回复偏好冲突。
- 新条目可带 `basis` 和一行不超过 240 字符的 `evidence`。`user` 表示用户明确表达，`verified` 需要填写简短的核验依据，`inferred` 表示推断。程序检查字段格式，依据真实性由记录者核实。旧笔记显示 `unknown`，不会自动补写可信度。正文、适用范围或例外更改时，未重新提交的依据和来源失效。
- 修正前用 `umem_search` 找到条目，再把 `entry_id` 与返回的 `revision` 分别传入 `umem_save` 的 `entry_id` 和 `expected_revision`。若内容已变化，重新读取后再判断。删除单条也支持版本检查。旧客户端省略该字段时仍按原接口写入。同一主题重复追加正文、范围和例外均相同的条目会返回原 ID，修改依据时请显式更新原条目。
- 本机可运行 `dreamem replay "关键词" --client codex --transcript "$FILE"` 回查明确指定的 JSONL。仅允许 Claude、Codex、Antigravity 各自的会话目录，读取末尾 2 MB，默认只查用户发言。也可用离线偏好附带的 `turn:…` 内容指纹匹配仍存在的原话。相同文本指纹相同，无法据此确定唯一会话。收件箱已清理且源记录不可用时无法恢复原话。回放结果只在本地命令行显示，使用时注意终端隐私。

### 从候选到纠正

1. 优先用 `umem_search(keyword=...)` 精确查找。需要换说法时传 `mode="related"`，它增加中文相邻双字、英文词、少量中英文别名和 BM25 排序。检索在内存完成，无需维护索引服务。`match="related"` 仅为候选。使用前核对原文中的否定、范围、例外、日期及来源。
2. 发现 `review_required` 时，调用 `umem_list(focus="关键词或 review_id", guide=true)`。聚焦复核会查找相关候选及邻近主题，检查同范围的不同默认值、重复、推断、失效链接和待核验条目。不同值可能都有适用场景。`compare_values` 是有限句式的比较提示，不会自动合并。失效链接附相近文件名建议，修正原文后导航即时重建。
3. 写入前可在 `umem_save` 的正常参数上加 `preview=true`，查看跨主题候选和拟写入条目 `#@proposal` 与现有笔记之间的潜在问题。预览不写文件，不保留版本锁。当前 Agent 负责判断是否需要新增、纠正、补充例外或维持现状。没有足够依据时保留争议。
4. 已确认的回复语言或详略与新发言冲突时，Dream 将规范化选项、条目引用和证据指纹写入 `.dream.review.json`。每个维度一项，后续批次仍可见。启动只显示通用复核提醒。`dreamem status` 的 `pending_reviews` 是当前数量，`last_result` 记录上批结果。旧版通知文件保留为历史，升级不会把历史通知全部重新打开。
5. 确认更新时，用下例将修正和关闭争议放在同一笔提交中。条目版本或复核编号过期时应重新查证。修改受保护内容仍需人工操作。如果核实后保留现状，可以执行 `dreamem dismiss "$REVIEW_ID"`，拒绝的旧偏好也会受到重放截止时间保护。没有旧条目的同批冲突可在新增全局用户偏好时附相应编号。处理后再次复核。

```python
umem_save(
    filename=hit["filename"], type="feedback", description=hit["description"],
    entry_id=hit["entry_id"], expected_revision=hit["revision"],
    entry_content="默认用英文回复。", basis="user",
    resolve_review=issue["review_id"],
)
```

**长期经验的使用条件**　`scope` 和 `exceptions` 各限单行 160 字。更新时省略会保留旧值，传空串清除。离线规则不会把有条件的偏好当成全局规则。`verified` 写入时默认使用当天作为 `last_verified`，历史核验请传实际日期 `YYYY-MM-DD`。工作流和参考资料超过或达到 90 天，其他类型达到 180 天，复核会提示重新核验，旧版缺日期时参考条目更新时间。时间只触发提示。具有至少三条不同来源引用的已确认工作流可触发 `consider_skill` 建议，Agent 还须核实来源是否独立和流程能否复用。系统不会自动创建或安装 Skill。

### 在本机回查来源

支持 `sources` 关联最多八个 `turn:` 指纹或 `src:` 引用。客户端提供获准目录内的 JSONL 时，Hook 会为离线规则可识别的明确偏好保留本机定位信息。相同的发言出现在不同文件或位置时可区分。只提供消息数组或最后一条输入的客户端无法自动生成文件定位。普通工作流的证据可通过下面的本机命令显式关联。

```sh
dreamem replay "核验" --client codex --transcript "$FILE"
# 从上一步选定唯一的 src: 引用，并使用搜索得到的条目 ID 和版本
dreamem replay "$SOURCE" --client codex --transcript "$FILE" \
  --cite "workflow_tools.md#$ENTRY_ID" --expected-revision "$REVISION"
dreamem replay "$SOURCE"
```

工具结果只能在本机显式添加 `--tools` 后查找、关联或回放。它仅提取支持的文本结果，仍执行脱敏，终端可能出现敏感内容。默认 Hook 不采集工具结果，MCP 不提供会话回放。手填引用不会自动注册文件或证明结论真实。

定位表与临时定位文件位于 `~/.local/state/dreamem-sources/<目录指纹>/`，包含客户端、文件路径、事件位置、时间及指纹，不保存原文。Git 和共享笔记只接收不透明引用。请保持该状态目录本机私有。原文件移动、被改写、事件超出读取窗口、其他设备不存在定位表或来源被删除时，按引用回放返回 `unavailable`。重新查证后可用新引用替换。删除条目或显式归档主题会移除相应来源关联，最后一个引用消失后清理本机定位。自动冷归档仍保留来源。客户端原文件和旧 Git 提交不会随之擦除。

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
| `umem_list(review?, focus?, guide?, max_bytes?)` | 默认读取活跃索引。传 review=true 只读复核，传 focus 聚焦主题 |
| `umem_read(filenames)` | 读取全文并更新 hits 和 last_used，读取不产生提交 |
| `umem_save(filename, type, description, entry_content, entry_id?, tags?, basis?, evidence?, expected_revision?, scope?, exceptions?, last_verified?, sources?, preview?, resolve_review?)` | 追加或按 ID 更新，返回条目 ID、版本和归档状态 |
| `umem_delete(filename, entry_id?, expected_revision?)` | 删除可变条目，省略 ID 时归档整个主题 |
| `umem_search(keyword, include_archive=true, limit?, mode?, alternatives?, max_bytes?)` | 返回匹配片段、条目依据和关联主题，可限制为 1 至 100 条 |
| `umem_restore(filename, entry_id?)` | 从冷归档恢复主题或条目 |

搜索和复核的 MCP 返回数据默认上限为 16 KiB，可用 `max_bytes` 在 4096 到 65536 字节之间调整。预览固定为 16 KiB。按 UTF-8 JSON 正文计量，超出时优先保留完整候选及争议提示，用 `truncated` 标记。可缩小查询范围或按 ID 再查。完整文件读取和协议封装另计。

## 记忆如何写入和整理

**对话中**，当前 Agent 判断哪些信息适用于其他项目，并通过 `umem_save` 保存或更新。个人环境、开发习惯、工作流和常用资料都可以这样记录；`umem_save` 会自动拦截常见密钥或私钥文本。是否调用工具取决于客户端及其授权。Dreamem 无需单独登录，也不会读取客户端凭据、启动第二个 Agent 或额外请求模型。

**会话结束后**，Hook 将脱敏发言独立写入本地收件箱，无需等待主题读写或 Git 提交。主锁忙时跳过状态文件的计数刷新，`dreamem status` 和自动整理均按实际收件箱计数。累计 5 份且距上次成功整理满 24 小时后（若积压满 50 份，冷却缩短为 10 分钟），启动一次短时本地整理。首次无时间限制，每批最多处理 25 份，完成后进程退出。异常信息会脱敏记录在 `.dream.error.log`，可通过 `dreamem status` 查看最近错误。

- 离线 Dream 只补录明确表达长期意图的中英文回复语言和详略偏好，例如“以后用中文回复”和“I prefer short answers”。它跨活跃主题查重。只有单一、明确的用户偏好能修正唯一对应的未置顶推断。已确认或来源不明的冲突保留原文，写入 `.dream_notices.md` 并在整理报告中提供定位信息。其他自由文本的语义判断由会话中的 Agent 完成。
- 用 `umem_delete` 删除条目或归档整份主题时，Dreamem 将可识别偏好的哈希和删除时间写入 `.dream.deletions.json`。整理时跳过删除前已入箱的同一偏好，保留同批其他偏好。重放 JSONL 时，还会跳过删除前或没有有效时间戳的同一偏好。之后可以重新明确表达偏好或直接用 `umem_save` 保存。
- 普通主题最近使用与更新均已满 120 天且 hits 少于 3 次，或最近使用与更新均已满 180 天，移入冷区。含置顶块的主题不会整份自动归档。profile 两档各延长 60 天。超过 70 行的热文件移出 180 天未更新的普通条目。
- 提交前检查并发修改，重建索引、记录状态并提交本地 Git。成功后清理本批收件箱，**包括没有匹配规则的发言**。整理失败时保留本批消息。升级前若有需要留存的旧版收件箱，请先备份。

默认目录为 `~/.user-memory`。环境变量 `USER_MEM_DIR` 可指定项目之外的独立目录。四端应使用相同的真实路径。

若已有记忆库需要将 Git 历史单独留在本机，可在退出客户端、移动目录并将原 `.git` 移到独立位置后，写入本机 `~/.config/dreamem/storage.json`。例如：

```json
{"root":"~/Documents/Agent/dreamem","git_dir":"~/Developer/dreamem-history.git"}
```

`root` 须有 `MEMORY.md`，`git_dir` 须有原库的 `dreamem` 标记和 `HEAD`。路径不可用时不会另建空库。环境变量优先于配置的默认目录。迁移后重启已运行的 MCP 会话。分离模式下可用 `git --git-dir="$HOME/Developer/dreamem-history.git" --work-tree="$HOME/Documents/Agent/dreamem" log -p` 查看示例库的历史。

分离模式下，新收件箱位于本机 `~/.local/state/dreamem/<目录指纹>/`。已有的 `.inbox/` 会原地参与下一次整理。同步目录里的旧消息、记忆、状态和日志仍可能上传。保持整个目录已下载，避免多台设备同时写入。文件锁只在本机生效，云端同步也会传播删除操作。

```sh
dreamem status
dreamem dream --force --dry-run   # 离线预览，无写入
dreamem dream --force             # 立即整理，跳过时间和数量门槛
dreamem dream --force --drain     # 连续按 25 份/批清空全部待整理收件箱
dreamem inspect feedback_style.md
dreamem inspect --archive feedback_style.md
git -C "${USER_MEM_DIR:-$HOME/.user-memory}" log -p   # 仅适用于内置 .git 的目录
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

- 人工修改后用 `dreamem init` 刷新索引。索引最多 100 行和 12 KiB，描述最多 140 字，置顶优先，其次按最近使用或更新日期、读取次数排序。
- `pinned: true` 保护整文件免于自动编辑和归档。普通文件里的 pin 按原始字节计算 SHA256，写回前核对完整有序列表。需要修改置顶信息时请直接编辑 Markdown。
- 活跃文件超过 100 行时，按更新时间从旧到新归档普通条目，目标为 85 行。受保护内容无法容纳时保留原文件并提示人工处理。归档文件不计入活跃额度。同名归档会合并历史。
- `umem_restore` 会保留本次指定的全部内容，必要时将已有的普通条目移到冷区。若仍超过 100 行，恢复会报错，活跃文件和归档保持原样。整份主题放不下时，可以按条目 ID 恢复。
- 收件箱只提取用户文本，限 4,000 字符。只读取客户端明确传入且在指定客户端会话目录中的 JSONL，最多读取末尾 2 MB。不会搜索业务项目。Git 历史可保留已删除的记忆，请勿公开记忆目录。
- 回退前先查看 `git log -p`，再用 `git restore --source=<commit> -- <topic.md>` 在记忆目录恢复所需文件。手动编辑与恢复可自行提交，再运行 `dreamem init`。

## 开发

```sh
uv sync --locked
uv run pytest -v
PYTHONPATH=src uv run python benchmarks/memory.py
uv build
```

测试隔离 HOME、CODEX_HOME 和 USER_MEM_DIR，使用临时 Git 仓库、真实 MCP stdio 子进程和禁用网络的 Dream 测试。

[MIT License](LICENSE)

[本地行为评测](benchmarks/memory.py) 在临时目录创建 12 组人工构造的默认值，每组检查精确命中、换一种表达时的前三名召回、无关查询、两个候选及提示、按版本修正，另测冲突能否跨批次持续可见。脚本还报告搜索延迟、返回字节数和启动上下文大小。可用不同版本的 src 目录作为 PYTHONPATH 对照。这个评测不调用模型，结果只反映检索和复核接口行为，未测量真实任务正确率或模型 Token 开销。
