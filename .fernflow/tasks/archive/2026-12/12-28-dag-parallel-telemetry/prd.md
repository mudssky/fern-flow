# 修复 DAG 并行规划遥测 Bug 并补齐并行指标统计

## Goal

修复 `task plan` 在领域遥测（`telemetry.py`）与跨工具 CLI 遥测（`task.py`）中误读 `batches`（实际键为 `parallel_batches`）导致波次数恒为 `0` 的 Bug，并补齐 DAG 任务拆分、写边界冲突、检查点拦截与 Worker 交接的结构化脱敏遥测及 `task stats` 汇总统计。

## Requirements

1. **修复键名不匹配 Bug**
   - `telemetry.py:_extract_payload` 与 `task.py:_populate_cli_extra` 优先读取 `parallel_batches`（兼容旧 `batches`），使 `batches_count` 与跨工具 `item_count` 准确记录实际波次数。
2. **补齐脱敏参数白名单与错误码分类（`telemetry.py`）**
   - `_summarize_args` 补充 `--next`、`--clear-write-scope`、`--checkpoint-policy=<val>`、`--max-parallel=<N>`、`--write-scope=<count>`、`--depends-on=<count>`、`--task=<count>` 及存在标记 `--parent` / `--roadmap` / `--milestone`（绝不记录自由路径或正文）。
   - `_classify_error` 补充 `cross_store_path`（跨独立任务库路径报错）与 `invalid_write_scope`（非法写边界报错）。
3. **补齐 DAG 并行载荷与跨工具轻量指标**
   - `telemetry.py:_extract_payload`：
     - `plan`：记录 `mode`（`roadmap` / `parent` / `targets` / `all`）、`only_next`、`batches_count`、`total_tasks`、`max_batch_width`、`next_batch_size`、`conflicts_count`、`unscoped_warnings_count`、`blocked_count`、`pending_review_count`、`blocked_by_checkpoint`、`has_next_stop`、`checkpoint_policy`、`isolation`、`conflict_policy`、`max_parallel`。
     - `create` / `update`：在原有状态字段基础上补充 `has_parent`、`depends_on_count`、`write_scope_count`。
     - `context`：当 `phase == 'worker'` 时补充 `worker_has_write_scope` 与 `worker_repos_count`。
   - `task.py:_populate_cli_extra`：对 `plan` 记录轻量 `item_count`（`parallel_batches` 长度）、`plan_mode`、`only_next`、`next_batch_size`、`conflicts_count`、`blocked_by_checkpoint`，保持纯脱敏标量。
4. **`task stats` 聚合与渲染（`telemetry.py`）**
   - `compute_stats` 返回新增 `parallel_dag` 汇总段：`plan_calls`、`next_calls`、`plan_modes`、`total_batches`、`avg_batch_width`、`max_batch_width`、`conflict_calls`、`total_conflicts`、`conflict_rate`、`unscoped_warning_calls`、`checkpoint_blocks`、`worker_context_calls`、`dag_tasks_created`、`write_scope_tasks_created`。
   - `format_stats_text` 与 `format_stats_markdown` 在存在 DAG/并行活动（`plan_calls` / `worker_context_calls` / `dag_tasks_created` / `write_scope_tasks_created` 任一非零）时清晰渲染并行调度摘要，零活动时不增加无用噪音。

## Verification Strategy

- 在 `tests/test_telemetry.py` 与 `tests/test_cli_telemetry.py` 补齐双轨遥测单元测试，验证 `plan` 波次/冲突/检查点/模式统计、脱敏边界（不泄露 `write_scope` 原始路径或自由文本）、`create`/`update`/`context --phase worker` 载荷、错误分类及 `task stats --format json|text|md` 输出。
- 运行全量单元测试 `XDG_CONFIG_HOME=/tmp/ff-test-empty-xdg python3 -B -m unittest discover -s skills/fern-flow/tests -v` 与打包测试 `python3 -B -m unittest discover -s scripts -v`。

## Acceptance Criteria

- [x] `task plan` 领域遥测 `payload.batches_count` 与跨工具 CLI 遥测 `extra.item_count` 准确反映 `parallel_batches` 数量，不再恒为 `0`。
- [x] `telemetry.py` 完整记录 `plan` 的入口模式、波宽、冲突、未标写边界告警、阻塞/待审、检查点拦截与执行策略，以及 `create`/`update` 的 DAG 结构计数与 `context --phase worker` 契约标记，且不泄露敏感文本或路径正文。
- [x] `_classify_error` 准确区分 `cross_store_path` 与 `invalid_write_scope`。
- [x] `task stats`（`json` / `text` / `md`）准确输出 `parallel_dag` 统计指标。
- [x] 全量单元测试与打包测试全部通过。

## Delivery Notes

- **实际交付**：
  - `skills/fern-flow/scripts/telemetry.py`：修复 `plan` 遥测键名不匹配（优先读 `parallel_batches` 兼容 `batches`），补齐 `plan`/`create`/`update`/`context --phase worker` 结构化脱敏载荷、`_summarize_args` 参数白名单、`_classify_error` 细分错误码（`cross_store_path` / `invalid_write_scope`），并在 `compute_stats` / `format_stats_text` / `format_stats_markdown` 新增 `parallel_dag` 聚合统计与按需渲染。
  - `skills/fern-flow/scripts/task.py`：修复 `_populate_cli_extra` 优先读 `parallel_batches` 准确写入 `item_count`，并补充 `plan_mode`、`only_next`、`next_batch_size`、`conflicts_count`、`blocked_by_checkpoint` 轻量标量。
  - `skills/fern-flow/tests/test_telemetry.py` 与 `skills/fern-flow/tests/test_cli_telemetry.py`：新增双轨遥测测试覆盖 `plan` 波次/冲突/检查点/模式/脱敏边界、`worker` 上下文、错误码分类与 `stats` 全格式渲染。
- **验证证据**：
  - 全量单元测试：`XDG_CONFIG_HOME=/tmp/ff-test-empty-xdg python3 -B -m unittest discover -s skills/fern-flow/tests -q` → `Ran 199 tests ... OK (skipped=4)`。
  - 打包与发布测试：`XDG_CONFIG_HOME=/tmp/ff-test-empty-xdg python3 -B -m unittest discover -s scripts -v` → `Ran 12 tests ... OK`。
- **规范**：无需更新 — 当前项目 `.fernflow/spec` 尚未初始化（`active_spec_count: 0`），本次遥测键名与脱敏边界已由双轨单测完整覆盖。
