# 优化 Spec 召回统计口径与 Verify/StageHooks 定位评估

## Goal

针对 2026-12-20 ~ 12-24 真实调用统计中的两项低优先级信号完成方案收敛与落地（留待下一轮实施）：

1. 修复 `spec match` 在无 `.fernflow/spec/`（或活跃 Spec 为 0）项目中的 100% 失真零命中统计，以及 `--git-diff` 被 `.fernflow/` / `.trellis/` 自身任务目录变更污染的问题；
2. 记录 `task verify` 与 `stageHooks` 零使用率的已确认结论（保持按需配置的进阶门禁定位，不改代码）。

## Requirements

### 1. `spec match` 统计口径与噪点过滤（实施范围）
- **`--git-diff` 过滤自身数据目录**：`spec_ops.py` 收集 git 变更文件时，默认忽略 FernFlow / Trellis 自身运行与任务目录（`.fernflow/tasks/`、`.fernflow/roadmaps/`、`.fernflow/.runtime/`、`.fernflow/.backup/`、`.trellis/tasks/`、`.trellis/.runtime/`），避免 `zero_hit_dirs` 被内部目录污染；显式通过 `--file` 传入的路径仍保持原样参与匹配。
- **区分「无活跃 Spec」与「有 Spec 但未命中」**：
  - `match_specs()` 返回补充 `active_spec_count`（活跃非 `index.md` Spec 篇数）；
  - `telemetry.py` 在 `spec match` 事件载荷中记录 `active_spec_count` 与 `no_active_specs`（`active_spec_count == 0`），并在 `compute_stats()` / 报表输出中单独展示无活跃 Spec 调用数，`zero_hit_rate` 仅在存在活跃 Spec 的调用上计算（避免无 `spec/` 仓把零命中率拉成失真的 `100.0%`）。
- **文档指引补充**：在 `skills/fern-flow/references/finish.md` 补充说明——当项目未初始化 `spec/` 目录时无需空跑 `task spec match --git-diff`，直接记录「规范：结论 — 理由」即可。

### 2. `task verify` 与 `stageHooks` 零使用率评估（已确认不做代码改动）
- **决策结论**：二者定位为“默认零配置、大仓/高风险仓按需开启的进阶门禁”，950 次调用中未触发属正常现象，不做代码调整，也不强推额外探测逻辑。

## Verification Strategy

- 在 `skills/fern-flow/tests/test_spec.py` 补充 `--git-diff` 忽略 `.fernflow/` 任务目录、显式 `--file` 仍生效及 `active_spec_count` 返回单测。
- 在 `skills/fern-flow/tests/test_telemetry.py` 补充无活跃 Spec 场景不计入失真零命中率、且有活跃 Spec 未命中仍正常计入的单测。
- 运行全量单测：`python3 -B -m unittest discover -s skills/fern-flow/tests -v` 与 `python3 -B -m unittest discover -s scripts -v`。

## Acceptance Criteria

- [x] `spec match --git-diff` 默认忽略 `.fernflow/` 与 `.trellis/` 自身任务/运行目录变更，不再污染 `zero_hit_dirs`，且显式 `--file` 行为不变。
- [x] `match_specs()` 返回 `active_spec_count`，`task stats` 将「无活跃 Spec」与「有 Spec 但未命中」拆开统计，不再把无 `spec/` 仓计成 100% 零命中。
- [x] `skills/fern-flow/references/finish.md` 补齐无 `spec/` 目录时跳过 `spec match` 的简短指引。
- [x] 新增与全量单元测试（`skills/fern-flow/tests` 与 `scripts`）全部通过。

## Delivery & Verification Results

- **实际交付**：
  - `skills/fern-flow/scripts/spec_ops.py`：新增 `_workflow_internal_prefixes()` / `_norm_rel_path()` / `_is_workflow_internal_path()`，在 `match_specs()` 收集 git diff 变更文件时过滤 FernFlow/Trellis 自身任务、路线图、运行期与备份目录（保留显式 `--file` 输入，并修复 `lstrip('./')` 误剥点目录前缀问题）；返回字段补充 `active_spec_count`。
  - `skills/fern-flow/scripts/telemetry.py`：`spec match` 事件载荷记录 `active_spec_count` 与 `no_active_specs`；`compute_stats()` 新增 `no_spec_count` 并仅按存在活跃 Spec 的调用计算 `zero_hit_rate`，同步更新 `text`/`md` 报表输出并修复 `_candidate_dir_prefixes()` 的点目录前缀剥离问题。
  - `skills/fern-flow/references/finish.md`：补充尚未初始化 `spec/` 目录时无需空跑 `task spec match --git-diff` 的指引。
  - `skills/fern-flow/tests/test_spec.py` 与 `skills/fern-flow/tests/test_telemetry.py`：新增过滤与无 Spec 统计口径回归测试，同时补齐 `test_telemetry.py` 单独运行时的 `scripts/` 路径导入。
- **验证证据**：
  - `python3 -B -m unittest discover -s skills/fern-flow/tests -p "test_telemetry.py" -v`：8 passed。
  - `python3 -B -m unittest discover -s skills/fern-flow/tests -q`：173 passed, 4 skipped（未设 `FERNFLOW_TRELLIS_SCRIPTS` 的 Trellis 互操作用例）。
  - `python3 -B -m unittest discover -s scripts -q`：12 passed。
  - `task validate`：`valid: true`，`warnings: []`。
- **方案差异与遗留事项**：
  - `task verify` 与 `stageHooks` 经确认保持“默认零配置、大仓按需开启”的进阶门禁定位，未改代码；无遗留项。
- **规范**：无需更新 — 当前仓库未初始化 `.fernflow/spec/`，本次 `spec match` 过滤与统计口径约束已由新增单元测试直接兜底。
