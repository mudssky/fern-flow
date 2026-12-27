# 模型署名与多宿主自动探测

FernFlow 支持在任务记录（`task.json` 的 `meta.fernflow.contributors`）与本地提交（`task commit` Git trailer）中记录参与协作的模型署名，支持单模型与多模型接力署名。默认关闭（`attribution.mode = "off"`），按需在用户级或项目级开启。

## 配置方式

```json
{
  "attribution": {
    "mode": "trailer",
    "trailerKey": "Assisted-By",
    "includeHost": true,
    "emailDomain": "users.noreply.local"
  }
}
```

- `attribution.mode`：
  - `off`（默认）：不自动记录也不追加提交 trailer；单次显式传 `--model` 仍按 `trailer` 生效。
  - `trailer`（推荐）：追加标准 Git trailer，如 `Assisted-By: <model> (<host>)`；可用 `git log --format='%(trailers)'` 结构化统计，不污染仓库贡献者头像与 CLA 校验。
  - `co-author`：追加 `Co-Authored-By: <model> (<host>) <<slug>@<emailDomain>>`。
- `attribution.trailerKey`：自定义 trailer 键名（默认 `Assisted-By`，仅 `trailer` 模式使用）。
- `attribution.includeHost`：是否在模型名后附带宿主括号标注（默认 `true`）。
- `attribution.emailDomain`：`co-author` 模式的占位域名（默认 `users.noreply.local`）。
- 环境变量单次覆盖：`FERNFLOW_ATTRIBUTION=off|trailer|co-author`。

建议在个人机器的用户级配置 `$XDG_CONFIG_HOME/fernflow/config.json`（通常为 `~/.config/fernflow/config.json`）全局开启，对需要隐藏署名的特定仓库在 `.fernflow/config.json` 或 `.fernflow/config.local.json` 中单独覆盖为 `{"attribution": {"mode": "off"}}`。

## 多模型接力与任务留痕

1. **任务级记录（`meta.fernflow.contributors`）**：开启 `attribution.mode != "off"` 后，`task create`、`task update --status ...`、`task archive` 在写 `task.json` 时会自动把当前探测到的 `(model, host)` 合并去重追加到 `meta.fernflow.contributors`。也支持随时用 `--model <model>`（可重复）显式补录，或用 `task update <id> --clear-contributors` 清空。
2. **提交级署名（`task commit`）**：
   - 未传 `--model` 时：自动合并关联任务 `task.json` 中已记录的 `contributors` 与当前运行期探测到的模型，按出现顺序去重并生成多条 Git trailer（不隐式修改 `task.json`）；
   - 显式传入一个或多个 `--model`（支持 `model` 或 `"model (host)"`）时：以显式参数为准；
   - 传入 `--no-attribution`：单次跳过署名；
   - 若提交说明 `-m` 末尾已包含相同 trailer，自动去重不重复追加。

## 各 Agent 宿主获取当前模型的机制

解析优先级从高到低：

1. **显式 CLI 参数**：`--model <name>`（支持多次传入）。
2. **标准环境变量**：`FERNFLOW_MODEL` → `AGENT_CLI_MODEL` → `CLAUDE_MODEL` / `ANTHROPIC_MODEL` / `OPENAI_MODEL` / `GEMINI_MODEL`。
3. **内置只读宿主探针**（纯 Python 标准库，无需在项目或宿主中安装额外扩展或配置文件）：

| Agent 宿主 | 识别依据 | 探针读取位置与策略 | 额外配置 |
| --- | --- | --- | --- |
| **Claude Code** | `CLAUDECODE` / `CLAUDE_CODE_ENTRYPOINT` / `CLAUDE_SESSION_ID` | 优先取 `CLAUDE_SESSION_ID`，否则沿父进程 PID 链匹配 `~/.claude/sessions/<pid>.json` 取精确 `sessionId`，再从 `~/.claude/projects/*/<sessionId>.jsonl` 尾部读取最新 `message.model` | 无需配置 |
| **Codex** | `CODEX_THREAD_ID` / `CODEX_CI` / `CODEX_SANDBOX` | 优先按 `CODEX_THREAD_ID` 匹配 `~/.codex/sessions/**/*<id>*.jsonl` 尾部最新 `payload.model`；无命中时回退 `~/.codex/config.toml` 顶层 `model` | 无需配置 |
| **Pi** | `PI_SESSION_ID` / `PI_CODING_AGENT_DIR` | 优先按 `PI_SESSION_ID` 匹配 `~/.pi/agent/sessions/**/*<id>*.jsonl`，否则按当前目录编码匹配近 2 小时内活跃日志，取尾部最新 `model_change.modelId` / `message.model` | 无需配置 |
| **OMP** | `OMP_SESSION` / `OH_MY_PI` | 优先按 `OMP_SESSION` 匹配 `~/.omp/agent/sessions/**/*<id>*.jsonl`，否则按当前目录编码匹配近 2 小时内活跃日志，取尾部最新 `model_usage.model` / `message.model` | 无需配置 |
| **DSH / 其他宿主** | 会话日志压缩或私有格式 | 在宿主的**全局**插件/钩子层向子进程注入标准环境变量 `AGENT_CLI_MODEL`（与可选 `AGENT_CLI_HARNESS`），所有工具统一复用；严禁往具体业务项目目录写入宿主配置 | 仅宿主全局插件 |

> **宁缺毋滥原则**：若无法可靠确认当前模型，探针返回空值且不伪造署名；`task commit` 的 JSON 返回中会通过 `attribution.status = "unavailable"` 如实告知，需要时再以 `--model` 显式补充即可。
