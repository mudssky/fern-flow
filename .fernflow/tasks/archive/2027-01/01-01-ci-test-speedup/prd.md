# fern-flow CI（Unit & Packaging Tests）剖析与提速

## Baseline（2027-01-01）

### 1. GitHub Actions 历史基线

- **CI（`53031158295` / `52237690148`）**：中位 **156s**（2m36s），全部瓶颈集中在单个串行 job `Unit & Packaging Tests`：
  - `Run FernFlow unit tests`（`skills/fern-flow/tests`，202 例）：**137s–142s**（占总耗时 ~88%）
  - `Run packaging and offline install tests`（`scripts`，12 例）：**5s–7s**
  - `Dry-run tarball build`（`scripts/pack.py`）：**1s**
  - `Secret Scan (Betterleaks 2.x)`：**5s**（并行）
- **Release（`52237690236`）**：`publish` job **117s**，其中 `Run FernFlow unit tests` 占 **99s**，`scripts` 占 **5s**。

### 2. 本地基线实测与根因剖析

本地单进程 `unittest discover` 同口径基线（修改前）：

- **单元测试（`skills/fern-flow/tests`，202 例）**：**133.283s**（冷缓存首跑 168.026s；含 3 例既有日期/宿主环境隔离失败，4 skipped）
- **打包/发布测试（`scripts`，12 例）**：**4.484s**（0 failures，其中 `test_pack` 4.467s，`test_release` 0.009s）
- **全量合计（214 例）**：**137.767s**

#### 模块耗时分布（改造前，降序）

| 模块 | 用例数 | 基线耗时 | 改造后耗时 | 变化 |
|---|---:|---:|---:|---:|
| `test_parallel_dag` | 8 | 18.154s | 0.895s | -95.1% |
| `test_telemetry` | 11 | 17.833s | 0.345s | -98.1% |
| `test_engine` | 17 | 17.438s | 0.828s | -95.3% |
| `test_guards` | 12 | 17.220s | 0.386s | -97.8% |
| `test_commit` | 10 | 14.964s | 1.728s | -88.5% |
| `test_git_metadata` | 3 | 9.396s | 0.301s | -96.8% |
| `test_context` | 13 | 7.700s | 2.220s | -71.2% |
| `test_verify` | 6 | 6.085s | 1.472s | -75.8% |
| `test_multi_repo_tasks` | 5 | 4.650s | 0.403s | -91.3% |
| `test_migrate` | 7 | 4.297s | 0.243s | -94.3% |
| `test_spec` | 8 | 3.544s | 0.369s | -89.6% |
| `test_push` | 4 | 3.021s | 1.374s | -54.5% |
| `test_review_and_hooks` | 3 | 2.662s | 0.133s | -95.0% |
| `test_cli_telemetry` | 5 | 2.156s | 0.066s | -96.9% |
| `test_migrate_import` | 4 | 1.822s | 0.199s | -89.1% |
| `test_entry`（保留真实子进程契约） | 3 | 0.921s | 0.968s | +5.1% |
| `test_roadmap` | 7 | 0.601s | 0.491s | -18.3% |
| 其余纯模块单测（8 个模块） | 76 | 0.632s | 0.647s | — |
| `scripts/test_pack` + `test_release`（L2） | 12 | 4.484s | 6.284s（同脚本实测） / 4.153s（`npm test`） | — |

#### 改造前 Top 20 最慢单元测试

1. `6.473s` `test_parallel_dag.ParallelDagTests.test_five_state_low_blocking_checkpoints_and_next_wave`
2. `5.851s` `test_telemetry.TelemetryTests.test_feedback_single_source_recording_query_sanitization_and_degradation`
3. `5.572s` `test_git_metadata.TaskGitMetadataTests.test_create_update_clear_exposure_and_validation`
4. `3.477s` `test_guards.TestGuards.test_planning_non_delivery_archive_relaxes_branch_but_keeps_session_guard`
5. `3.457s` `test_telemetry.TelemetryTests.test_feedback_resolve_status_folding_priority_and_validation`
6. `3.180s` `test_commit.TestCommit.test_autonomous_units_and_one_archive_preserve_index_and_remote`
7. `3.012s` `test_git_metadata.TaskGitMetadataTests.test_archive_worktree_safety_matrix_never_deletes_disk_files`
8. `2.986s` `test_engine.TestEngine.test_pending_archive_is_derived_not_an_instruction_to_move`
9. `2.814s` `test_guards.TestGuards.test_uncertain_branch_requires_native_archive`
10. `2.310s` `test_multi_repo_tasks.MultiRepoTasksTests.test_workspace_scopes_cwd_inference_update_and_drift_validation`
11. `2.299s` `test_guards.TestGuards.test_restore_cannot_invalidate_in_progress_dependency`
12. `2.298s` `test_commit.TestCommit.test_cancelled_and_superseded_archive_commits_and_invalid_rejects`
13. `2.188s` `test_telemetry.TelemetryTests.test_dag_parallel_telemetry_events_error_codes_and_stats`
14. `2.146s` `test_parallel_dag.ParallelDagTests.test_write_scope_crud_validation_and_schema`
15. `2.008s` `test_parallel_dag.ParallelDagTests.test_roadmap_next_respects_milestone_checkpoint_and_write_scope`
16. `1.954s` `test_commit.TestCommit.test_collaboration_repair_then_defer_and_resume`
17. `1.840s` `test_commit.TestCommit.test_reject_unsafe_scope_staged_files_and_ignored_archive`
18. `1.839s` `test_telemetry.TelemetryTests.test_recording_sanitization_and_stats_self_exclusion`
19. `1.836s` `test_parallel_dag.ParallelDagTests.test_execution_config_extensions_and_validation`
20. `1.799s` `test_parallel_dag.ParallelDagTests.test_multi_repo_disjoint_exemption_and_filters`

#### 根因定位

- `cProfile` 与 `-X importtime` 实测单次 `python3 -B skills/fern-flow/scripts/task.py config` 耗时 **124.5ms**（空 `python -c pass` 仅 13.4ms）：
  - `-B` 禁用 `.pyc` 导致每次启动重复从源码编译与加载 `task` / `config` / `telemetry` / `cli_telemetry` / `repos` / `storage` 等模块：**~106ms**；
  - `task.parser()` 构造 36 个 argparse subparser 与 239 个参数：**~20ms**。
- 测试套件内共有 **600+ 处 `self.invoke()` 静态调用点**（及 `test_telemetry.py` 16 处 `_invoke_raw()`），原 `support.Project.invoke()` 每次都拉起新的 `python3 -B task.py` 子进程，串行累加即产生 **133s–142s** 开销；而 `skills/fern-flow/scripts/` 源码无模块级可变全局状态，已证明可安全进程内复用（如 `test_roadmap.py` 45 次进程内 invoke 仅耗时 0.6s）。
- 额外发现 4 处既有测试确定性/隔离问题：`test_commit.py` 在 `01-01` 当天目录名撞车、`test_updater.py` 硬编码 `'2027-01-01'` 作为次日、`test_roadmap.py` 未隔离宿主环境变量导致注入宿主模型署名、`test_cli_telemetry.py` 的 `BrokenPipeError` 测试未重定向 stdout 导致测试进程 fd 1 被 `dup2` 到 `/dev/null`。

## Scope & Steps

1. **Step 1（`bad11bf`）— 修复既有测试确定性与隔离缺陷**：
   - 修复 `test_commit.py` 的 `01-01` 目录名碰撞、`test_updater.py` 的硬编码次日日期、`test_roadmap.py` 的环境变量隔离与 `test_cli_telemetry.py` 的 stdout fd 泄漏。
   - 验证：4 个模块 31 例 + `scripts` 12 例 + `betterleaks` 全通过。
2. **Step 2（`4397d21`）— 单元测试默认进程内直调 CLI 并复用只读解析器**：
   - 在 `skills/fern-flow/tests/support.py` 中惰性加载 `task` 模块与只读 `argparse` 解析器，进程内执行 `task.main(parsed)` 并严格隔离 `cwd`、`os.environ`、`stdout`/`stderr`；
   - 对替换 `self.script`、`PYTHONPATH` 启动钩子注入（如 `test_context.py` 的 `sitecustomize.py` 审计钩子）或显式 `use_subprocess=True` 自动回退真实子进程；
   - `test_entry.py` 显式保留 `use_subprocess = True` 作为 CLI 入口契约冒烟；`test_telemetry.py` 委托 `self.invoke_raw()`、`test_roadmap.py` 复用缓存解析器。
   - 验证（同口径实测）：
     - 单元测试（202 例）：**133.283s → 13.068s（-90.2%，10.2x 提速）**，最慢单用例 **6.473s → 0.833s**（202 例全部 < 1s）；
     - `npm test`（214 例）：**137.767s → 13.691s**，`scripts/pack.py` 干跑打包与 `betterleaks` 全通过。
3. **Step 3（`c24333b`）— 测试分层命令入口与 CI 并行化**：
   - `package.json` 新增 `test:unit`（L1 快速单测）与 `test:packaging`（L2 打包与离线安装冒烟），`test` 串联全量；同步更新 `scripts/pack.py` 模板脚本白名单（发布产物仍剔除 `scripts` 且继续严格阻断 `install` 等 lifecycle hook）；
   - `.github/workflows/ci.yml` 将串行 `Unit & Packaging Tests` 拆分为并行的 `Unit Tests (L1)`（仅装 Python，省去 `setup-node`）与 `Packaging & Offline Install (L2)`，`Secret Scan (Betterleaks 2.x)` 保持不变；`.github/workflows/release.yml` 保持原有发布校验链不削弱，自动受益于单元测试提速。
   - 验证实测：
     - `npm run test:unit`（L1，202 例）：**15.142s**（`unittest` 14.668s，≤ 60s 红线与 ≤ 30s 健康区）
     - `npm run test:packaging`（L2，12 例）：**7.311s**（`unittest` 6.853s）
     - `npm test`（全量 214 例）：**17.332s**
     - `python3 -B scripts/pack.py <tmp>`：**1.505s**
     - `betterleaks git`：0 leaks。

## 前后对比汇总

| 维度 | 改造前 | 改造后 | 变化 |
|---|---:|---:|---:|
| 本地 L1 单元测试（202 例，同口径） | 133.283s（3 fail） | 13.068s（0 fail） | **-90.2%（10.2x）** |
| 本地 L1 最慢单用例 | 6.473s | 0.833s | **-87.1%（全量 < 1s）** |
| 本地 L2 打包/发布测试（12 例） | 4.484s | 4.153s–6.853s | 保持完整离线打包/安装验证 |
| 本地全量 `npm test`（214 例） | ~138s | 13.7s–17.3s | **-87% ~ -90%** |
| GitHub `CI` 端到端（预期，推送后实测） | 156s（串行单 job） | 预计 ~15s–25s（L1/L2/Secret 三路并行） | 预计 **-85%+**（待推送后实测核对） |
| GitHub `Release` `publish`（预期，发版时实测） | 117s（单测占 99s） | 预计 ~25s–30s | 预计 **-75%+**（待下次发版核对） |

## Commits（本地，未推送）

- `bad11bf` — `fix(tests): 修复元旦日期碰撞、宿主环境变量泄漏与 stdout fd 污染`
- `4397d21` — `perf(tests): 单元测试默认进程内直调 CLI 并复用只读解析器`
- `c24333b` — `ci(tests): 拆分 L1 快速单测与 L2 打包安装冒烟入口并并行化 CI`

## Acceptance Criteria

- [x] 完整记录本地测试与 GitHub CI 耗时根因基线。
- [x] 完成提速与分层改造，日常单测压至 ≤ 60s（实测 13.1s–15.1s，全用例 < 1s）。
- [x] 完整本地门禁与打包测试全绿（`npm test`、`npm run test:unit`、`npm run test:packaging`、`scripts/pack.py` 干跑、`betterleaks` 全通过）。
