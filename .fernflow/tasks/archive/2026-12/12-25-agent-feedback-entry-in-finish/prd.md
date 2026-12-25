# 设计 Finish 阶段 Agent 使用反馈入口与配置机制

## Goal

补齐 FernFlow 在外部遥测（命令报错率、耗时、输出 Token）之外的“第一人称体验观测”：在任务收尾（`finish`）阶段，按分层配置向执行任务的 Agent 提供极轻量的反馈入口，收集真实工作流中遇到的文档模糊、参数别扭、状态机绕路、流程缺失等主观使用体验，并作为单一真源写入项目 `.runtime/events-YYYY-MM.jsonl`，让 Askify 工作区观测台无需新增扫描源即可自动采集与跨机同步。

## Background & Analysis

### 1. 为什么不复用已有 `stageHooks`？

核对现有源码（`config.py:487-489`、`context.py:309-315`、`review_plan.py:33-56`）后，`stageHooks` 面向项目业务质量且按阶段整段覆盖：用户级配置的 `stageHooks.finish` 会被项目级配置顶掉、没有落盘与查看闭环，且 `context` 触发频率远低于 `update --status completed`。因此采用独立的 `feedback` 配置段与 `task feedback` 子命令。

### 2. 分层配置与单一真源落盘（已确定：方案 1）

- **分层配置**（`config.py:548-559`）：按字段合并优先级为 `内置默认 (off) < 用户级全局 (~/.config/fernflow/config.json 或 %APPDATA%/fernflow/config.json) < 项目共享配置 < 项目本机配置 < 环境变量 FERNFLOW_FEEDBACK`。开发者在用户级全局配置一次 `{"version": 1, "feedback": {"mode": "on-friction"}}` 即可对全机项目生效；外部用户默认 `off`，零打扰。
- **单一真源（方案 1）**：反馈正文仅落盘到项目级 `.runtime/events-YYYY-MM.jsonl`（复用到 `.trellis/` 时为 `.trellis/.runtime/fernflow/events-YYYY-MM.jsonl`），作为一条 `action="feedback", subaction="add"` 的标准运行期事件：
  - **Askify 零改造直采**：Askify（`agents/askify/internal/adapters/workspace/discovery.go:914-948`）继续只扫工作区 `.runtime/events-YYYY-MM.jsonl` 这一个地方，自动同步 `action`/`subaction`/`task_id`/`host`/`payload` 并支持跨机聚合；
  - **零双写与零新文件**：天然复用现有按月轮转、`--prune` 清理、符号链接防护与 `.gitignore` 自忽略，绝不污染业务仓库 Git 状态；
  - **跨工具 `cli-telemetry` 轻量计数**：全局 `~/.local/state/fern-flow/telemetry/events-YYYY-MM.jsonl` 仅顺带记录本次 `cmd="feedback add"` 的调用次数与短标签（`extra: {category, severity}`），不重复存正文。

## Requirements

### 1. 分层配置（`config.py`）
- 新增顶级配置段 `feedback`：
  - `feedback.mode`：`off`（默认）| `on-friction` | `always`
- 支持完整分层合并（默认 `off` → 用户级 `~/.config/fernflow/config.json` → 项目共享配置 → 项目本机配置 → 环境变量 `FERNFLOW_FEEDBACK`），并在 `task config current` 的 `feedback` 与 `sources["feedback.mode"]` 中暴露生效值与来源。
- 非法值或未知键严格报错（遵循既有 fail-closed 策略）。

### 2. CLI 读写入口与单一真源存储（`task.py`、`telemetry.py`）
- **新增子命令 `task feedback`**：
  - `task feedback add`：
    - `--category`（必选：`cli` | `doc` | `workflow` | `bug` | `idea`）
    - `--severity`（可选，默认 `medium`：`low` | `medium` | `high`）
    - `--summary`（必选，简述具体摩擦点，去除首尾空白后非空，上限 300 字符）
    - `--cmd`（可选，相关子命令名，上限 64 字符）
    - `--suggestion`（可选，改进建议，上限 300 字符）
    - `--task`（可选，关联任务 ID，经 `_safe_token` 校验）
    - 执行结果返回结构化回执（含 `status: "recorded" | "skipped"`、`category`、`severity`、`cmd`、`summary`、`suggestion`、`task_id`、`runtime_dir`）；由 `telemetry.record_invocation()` 写入当前项目 `.runtime/events-YYYY-MM.jsonl`（若项目未初始化数据目录或 `telemetry.enabled=false`，返回 `status: "skipped"` 及原因，不静默建目录、不中断流程）。
  - `task feedback list`：
    - 从当前项目 `.runtime/events-*.jsonl` 读取 `action="feedback", subaction="add"` 事件（按最新在前排序）；
    - 支持 `--days <N>`（默认 90，0 为全部）、`--category`、`--severity`、`--host`、`--limit`（默认 50）、`--format json|text|md`；
    - `task feedback list` 本身不写入 `.runtime` 与 `cli-telemetry` 事件（避免自膨胀，与 `task stats` 一致）。
- **`telemetry.py` 扩展**：
  - `_subaction(args)` 补齐 `feedback` → `feedback_action`；
  - `_extract_payload()` 为 `feedback add` 白名单抽取 `category`、`severity`、`cmd`、`summary`、`suggestion`；
  - `compute_stats()` 在 `workflow_friction` 中补充轻量 `feedback_count`（或 `feedback` 计数摘要），供 `task stats` 顺带感知反馈总量；
  - `task.py` 的 `_populate_cli_extra()` 为 `feedback add` 记录轻量 `category`、`severity` 到 `cli-telemetry` `extra`（不存长正文）。
- **脱敏与安全护栏**：
  - 复用 `cli_telemetry` 的密钥前缀检测（如 `sk-`、`ghp_`、`bearer ` 等）与敏感键/凭据 URL 检查，命中时拒绝写入并提示移除敏感内容；
  - 限制 `summary`/`suggestion` 单条长度（≤ 300 字符）并规整换行，防止大段业务日志被误塞进事件流；
  - 继续复用 `.runtime/` 路径链安全校验与 `O_NOFOLLOW` 防符号链接写入。

### 3. Finish 阶段条件触发提示（`task.py`、`context.py`、`references/finish.md`）
- **仅当生效配置 `feedback.mode != "off"` 时触发**（默认 `off` 下完全不输出额外字段，零 Token 开销）：
  - `task update <ID> --status completed --verified` 成功返回 JSON 中附带极短 `feedback_hint` 字段；
  - `task context <ID> --phase finish`（非 `brief`）返回 JSON 中附带同等 `feedback_hint` 字段；
  - `on-friction` 文案强调“仅本次遇到 FernFlow 命令/文档/流程摩擦时调用 `task feedback add`；顺畅则直接跳过，不写夸奖、不写进业务 PRD”；`always` 文案提示收尾时简短记录体验。
- **文档更新**：
  - `skills/fern-flow/references/finish.md` 增加 1 句条件说明（开启 `feedback` 且遇摩擦时调用 `task feedback add`，顺畅跳过）；
  - `skills/fern-flow/references/configuration.md` 增加 `feedback` 配置段及用户级全局配置示例；
  - `skills/fern-flow/SKILL.md` 按需读取索引补充 `task feedback list`。

### 4. 排除项（本次不做）
- 不新建用户态全局 `feedback-YYYY-MM.jsonl` 文件，不做项目/全局双写；
- 不改动 Askify 源码（Askify 既有的 `.runtime/events-YYYY-MM.jsonl` 扫描器可直接采集）；
- 不修改现有 `stageHooks` 机制。

## Verification Strategy

- `skills/fern-flow/tests/test_config.py`：测试 `feedback.mode` 默认 `off`、用户级 `~/.config/fernflow/config.json` → 项目共享 → 项目本机 → `FERNFLOW_FEEDBACK` 分层覆盖与来源追踪、非法值拒绝。
- `skills/fern-flow/tests/test_telemetry.py` & `test_cli_telemetry.py`：测试 `task feedback add` 写入 `.runtime/events-YYYY-MM.jsonl`（与 Askify `TelemetryEvent` 字段完全兼容）、`task feedback list`（筛选、text/md/json、自排除）、未初始化目录或 `telemetry.enabled=false` 时安全降级 `skipped`、敏感凭据拦截与超长校验、`cli-telemetry` 仅记 `category`/`severity` 不落正文。
- `skills/fern-flow/tests/test_engine.py` & `test_context.py`：测试 `feedback.mode=off` 时 `update --status completed --verified` 与 `context --phase finish` 不含 `feedback_hint`；开启 `on-friction` / `always` 时精准附带 `feedback_hint`。
- 运行全量单测：`python3 -B -m unittest discover -s skills/fern-flow/tests -v` 与 `python3 -B -m unittest discover -s scripts -v`。

## Acceptance Criteria

- [x] `config.py` 支持 `feedback.mode`（默认 `off`，支持 `off` / `on-friction` / `always`）及完整分层配置与 `FERNFLOW_FEEDBACK` 环境变量覆盖。
- [x] `task feedback add` 实现脱敏与长度校验并单一真源写入项目 `.runtime/events-YYYY-MM.jsonl`（兼容 Askify 自动采集），`task feedback list` 支持筛选与 `json|text|md` 输出且不自写遥测事件。
- [x] `feedback.mode != "off"` 时，`task update --status completed --verified` 与 `task context --phase finish` 返回轻量 `feedback_hint`；`off` 时不输出该字段。
- [x] `references/finish.md`、`references/configuration.md` 与 `SKILL.md` 同步更新。
- [x] 新增与全量单元测试（`skills/fern-flow/tests` 与 `scripts`）全部通过。

## Delivery & Verification Results

- **实际交付**：
  - `skills/fern-flow/scripts/config.py`：新增顶级配置段 `feedback`（`mode`: `off` | `on-friction` | `always`，默认 `off`），支持 `默认 → ~/.config/fernflow/config.json → 项目共享 → 项目本机 → FERNFLOW_FEEDBACK` 逐字段合并与严格校验，并新增 `feedback_hint(cfg)` 辅助函数。
  - `skills/fern-flow/scripts/telemetry.py` & `task.py`：新增 `task feedback add` / `task feedback list` 子命令与脱敏/长度护栏（≤300 字符、拦截密钥前缀与凭据 URL），单一真源落盘到项目 `.runtime/events-YYYY-MM.jsonl`（`action="feedback", subaction="add"`，兼容 Askify 零改造直采）；`task stats` 汇总 `feedback_count`；`task feedback list` 自排除不写遥测；`cli-telemetry` 仅记录轻量 `category`/`severity` 不落正文。
  - `skills/fern-flow/scripts/engine.py` & `context.py`：仅在 `feedback.mode != "off"` 时于 `update --status completed --verified` 与 `context --phase finish`（非 `brief`）返回中附带简短 `feedback_hint`。
  - `skills/fern-flow/SKILL.md`、`references/finish.md`、`references/configuration.md`：同步更新命令入口、收尾条件触发说明与分层配置文档。
  - 单元测试：在 `test_config.py`、`test_telemetry.py`、`test_cli_telemetry.py`、`test_engine.py`、`test_context.py` 补齐 5 组回归用例。
  - 父仓配置：在 `/home/mudssky/projects/dev-workspace/.fernflow/config.json` 启用 `{"version": 1, "feedback": {"mode": "on-friction"}}`。
- **验证证据**：
  - `python3 -B -m unittest discover -s skills/fern-flow/tests -v`：178 passed, 4 skipped（未设 `FERNFLOW_TRELLIS_SCRIPTS` 的 Trellis 互操作用例）。
  - `python3 -B -m unittest discover -s scripts -v`：12 passed。
  - `task validate`：`valid: true`，`warnings: []`。
- **方案差异与遗留事项**：
  - 按确认的方案 1 采用单一真源落项目 `.runtime/events-YYYY-MM.jsonl`，不额外建用户态 `feedback-*.jsonl` 文件；父仓当前安装的 `.agents/skills/fern-flow` 仍为 `0.6.0`，需随下次升版同步后在各设备上生效。
- **规范**：无需更新 — 当前仓库未初始化 `.fernflow/spec/`，本次反馈配置、脱敏护栏与条件提示行为已由 5 组新增单元测试直接兜底。
