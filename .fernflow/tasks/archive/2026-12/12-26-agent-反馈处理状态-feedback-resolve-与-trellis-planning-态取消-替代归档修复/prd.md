# Agent 反馈处理状态（feedback resolve）与 Trellis planning 态取消/替代归档修复

## Goal

1. 在 FernFlow 中引入只追加事件式（Event Sourcing）的 Agent 反馈处理状态契约与 `task feedback resolve` 命令，升级 `task feedback list` 支持状态展示、过滤和未处理优先排序；
2. 修复真实反馈 `1b9cbabc11454a23a7bdc07e22e73a8c`：放宽旧 Trellis 任务在 `planning` 态以 `--resolution superseded|cancelled` 归档时的 `branch == base_branch` / `branch == null` 误拦。

## Requirements

### 1. Trellis planning 态取消/替代归档修复（`trellis_guard.py` + `engine.py`）
- `trellis_guard.guard(cfg, name, action, record, *, resolution=None)` 在 `action == 'archive'` 时：
  - 若 `record.get('status') == 'planning'` 且 `resolution in ('cancelled', 'superseded')`，跳过 `branch` / `base_branch` 检查（未开工的旧 Trellis 任务通常仅遗留 `base_branch="main"` 且 `branch=null`）。
  - 对 `in_progress` / `completed` 态任务或未传 `resolution` 的正常交付归档，仍严格保留 `base_branch and (not branch or branch == base_branch)` 护栏。
  - 会话占用检查（`.current-task` 与 `.runtime/sessions/*.json`）与 `.version` 校验对所有归档均保持强制生效。

### 2. Feedback 状态契约与 `task feedback resolve`（`telemetry.py` + `task.py` + `SKILL.md`）
- 定义状态枚举：`FEEDBACK_STATUSES = ('open', 'resolved', 'wontfix')`（无状态事件时默认 `open`）。
- 新增子命令：`task feedback resolve <target_id> [--status resolved|wontfix|open] [--note <text>]`
  - `<target_id>` 支持完整 `event_id` 或唯一前缀（如前 6–8 位）；匹配 0 条或命中多条时明确报错并提示候选短 ID。
  - 扫描全量历史（`days=0`）查找 `ok=True` 的 `feedback add` 目标事件，支持跨月解决历史反馈。
  - `--status` 默认 `resolved`；`--note` 可选（≤300 字符），复用 `_sanitize_feedback_text` 做脱敏与敏感凭据拦截。
  - 通过现有 `record_invocation` 单一真源机制落盘一条 `action='feedback', subaction='resolve'` 事件，payload 包含 `target_event_id`、`status` 和可选 `note`；在 `telemetry.enabled=false` 或 `.runtime` 不可用时安全降级 `status='skipped'` 且不落盘。
- 升级 `task feedback list`：
  - 新增 `--status {open,resolved,wontfix,all}`（默认 `all`）。
  - 跨月折叠全量 `feedback resolve` 事件（不受 `--days` 或 `--host` 限制）得到每条反馈的最新状态：`event_id`、`status`、`resolved_at`（回退 `open` 时为 `None`）、`resolution_note`（回退 `open` 时为 `None`）。
  - 返回汇总补充 `open_count`、`resolved_count`、`wontfix_count`；条目排序固定为 **未处理（`open`）优先，已处理/已忽略沉底**，同组按时间倒序。
  - `text` 与 `md` 视图展示 8 位短 `event_id`、状态标记与处理备注，并提示未处理数量。
- `task stats` 的 `workflow_friction` 同步补充 `feedback_open_count`（基于全量 resolve 折叠计算），并在 text/md 报表体现待处理数。
- 同步更新 `skills/fern-flow/SKILL.md` 相关说明。

## Verification Strategy

- 运行完整测试套件：`npm test`（覆盖 `skills/fern-flow/tests` 和 `scripts` 下全部 Python `unittest`）。
- 补齐单元测试：
  - `test_guards.py`：验证 `planning` + `cancelled`/`superseded` 放宽 `base_branch` 检查，而 `in_progress`/`completed` 仍拒绝，且会话占用始终拒绝；
  - `test_telemetry.py`：验证 `feedback resolve`（完整 ID、唯一前缀、未知/歧义 ID、脱敏拦截、重开 `open`、跨月折叠、禁用遥测降级）以及 `feedback list` 状态筛选、未处理优先排序、多格式输出与 `stats` 待处理计数。

## Acceptance Criteria

- [x] 旧 Trellis 任务在 `planning` 态且 `base_branch="main"`、`branch=null` 时，可通过 `--resolution cancelled|superseded` 正常归档；`in_progress` / `completed` 及会话占用保护保持不变。
- [x] `task feedback resolve <id|prefix> [--status resolved|wontfix|open] [--note ...]` 按单一真源追加状态事件，支持前缀匹配、脱敏校验与关闭遥测安全降级。
- [x] `task feedback list` 返回 `event_id`、`status`、`resolved_at`、`resolution_note` 与各状态计数，支持 `--status` 筛选并按未处理优先、时间倒序排列。
- [x] `npm test` 全部测试通过。

## Delivery & Verification Record

- **核心交付**：
  - `skills/fern-flow/scripts/trellis_guard.py`、`engine.py`：`guard()` 接收 `resolution` 参数，对 `planning` 态 `cancelled`/`superseded` 非交付归档放宽 `branch`/`base_branch` 校验，保留 `in_progress`/`completed` 护栏及会话占用检查。
  - `skills/fern-flow/scripts/telemetry.py`、`task.py`、`SKILL.md`：新增 `FEEDBACK_STATUSES = ('open', 'resolved', 'wontfix')`、跨月状态折叠 `_fold_feedback_resolutions`、`resolve_feedback` 与 `task feedback resolve` 子命令；升级 `query_feedback` / `format_feedback_text` / `format_feedback_markdown` 支持 `event_id`、`status`、`resolved_at`、`resolution_note`、`open_count`/`resolved_count`/`wontfix_count`、`--status` 筛选及未处理优先排序；`task stats` 补充 `feedback_open_count`。
  - `skills/fern-flow/tests/test_guards.py`、`test_telemetry.py`：补齐 Trellis `planning` 态归档护栏与 `feedback resolve` 全流程单元测试。
- **验证证据**：
  - `npm test`：`skills/fern-flow/tests` 180 passed（4 skipped，因未设 `FERNFLOW_TRELLIS_SCRIPTS`），`scripts` 12 passed，总计 0 failed。
- **规范**：无需更新 — `agents/fern-flow` 未初始化 `.fernflow/spec/`，本次反馈状态事件契约与 Trellis 归档护栏均已由单元测试覆盖。
