# 扩展任务状态、解耦提交门禁、deferred 归档与可配置模型署名

## Goal

扩展 `review` / `blocked` 活跃状态兼容 Trellis 与 Askify；解耦 `task commit` 与结项状态并放行唯一短 slug 归档提交；新增 `deferred` 归档结局；实现可配置的 commit 模型署名与 Claude Code/Codex/Pi/OMP 自动探针及宿主接入文档。

## Acceptance Criteria

- [x] `storage.py`、`engine.py`、`context.py`、`trellis_guard.py`、`task.py` 与 `spec/task-v1.schema.json` 支持 5 态（`planning` / `in_progress` / `review` / `blocked` / `completed`），补齐状态流转护栏与 `hold_reason` 读写清理。
- [x] `commits.py` 解耦工作提交与结项验收（允许 `in_progress` / `review` / `blocked` / `completed` 按 `--file` 安全提交，仅拦 `planning`），并放行 `task commit archive` 使用唯一短 slug。
- [x] `task archive --resolution deferred --reason "..."`、`relations.py`、`commits.py`、`trellis_guard.py` 支持长期暂缓归档及 `task restore` 复活。
- [x] 新增 `attribution.py` 与 `config.py` `attribution` 配置段（默认 `off`），支持多模型写入 `task.json` 的 `meta.fernflow.contributors`、`task commit` 自动追加多条标准 Git trailer，以及 Claude Code / Codex / Pi / OMP 只读会话探针，并同步接入 `cli_telemetry.py`、`scripts/pack.py` 白名单与 `references/attribution.md`。
- [x] 补齐单测并全量通过 `npm test`。

## Delivery & Verification

- **变更文件**：
  - 核心脚本：`skills/fern-flow/scripts/attribution.py`（新增）、`storage.py`、`relations.py`、`config.py`、`catalog.py`、`context.py`、`engine.py`、`commits.py`、`trellis_guard.py`、`cli_telemetry.py`、`task.py`
  - Schema 与打包：`spec/task-v1.schema.json`、`scripts/pack.py`
  - 文档：`skills/fern-flow/SKILL.md`、`skills/fern-flow/references/attribution.md`（新增）、`commits.md`、`configuration.md`、`finish.md`
  - 测试：`skills/fern-flow/tests/test_attribution.py`（新增）、`test_commit.py`、`test_config.py`、`test_engine.py`、`test_guards.py`
- **验证证据**：
  - `npm test`：189 项功能单测（含新增 `test_attribution.py` 与状态/提交/配置/守卫回归用例）+ 12 项打包与发布校验全部通过（4 项 Trellis 外部互操作测试因未设 `FERNFLOW_TRELLIS_SCRIPTS` 跳过）。
  - 实机探针验证：在 Claude Code 会话中运行 `detect_host_and_model()` 零配置准确识别宿主与当前模型，无需额外项目配置。
- **规范**：无需更新 — 本仓未初始化 `.fernflow/spec/`，规则均已沉淀至 `SKILL.md`、`references/` 与 `spec/task-v1.schema.json`。
