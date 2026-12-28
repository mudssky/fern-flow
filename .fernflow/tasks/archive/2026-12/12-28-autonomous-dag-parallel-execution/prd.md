# 全自主 DAG 任务拆分与多轮并行执行机制

## Goal

为 FernFlow 补齐面向全自主与低阻塞批处理的 DAG 任务拆分与多轮并行闭环：支持独立于 Roadmap 的任意任务集合（含粘贴任务路径）、父子任务树及 Roadmap 里程碑统一按依赖与写边界分波调度，在保护共享工作树安全与检查点边界的前提下最大化每轮并行吞吐。

## Requirements

### 1. 任务写边界字段（`meta.fernflow.write_scope`）

- 在 `task.json` 的 `meta.fernflow` 下新增可选字段 `write_scope: string[]`，同步更新 `spec/task-v1.schema.json`。
- 坐标系与校验：统一以当前生效任务库所属 `cfg.project` 为相对路径基准（POSIX 风格），支持文件/目录相对路径与 glob（`*` / `**` / `?`）；拒绝空串、绝对路径、`..` 越界、`.git` 内部及指向任务目录（`.fernflow/` / `.trellis/`）的路径。
- CLI 维护：
  - `task create ... --write-scope <path-or-glob>`（可重复）
  - `task update <id> --write-scope <path-or-glob>`（可重复，替换）与 `--clear-write-scope`（互斥清空）
- `Catalog.summary()` 与规划输出透出 `write_scope`（未声明时为空数组），完全向后兼容既有 FernFlow 与 Trellis 任务记录。

### 2. `execution` 配置扩展

在 `config.py` 的 `execution` 段下新增以下可选字段（省略均使用默认值，并由 `task config current` 逐字段展示来源）：

```json
"execution": {
  "subagent": "prefer",
  "maxParallel": 4,
  "isolation": "write-scope",
  "conflictPolicy": "split-wave"
}
```

- `maxParallel`：每波最大并发任务数，正整数，默认 `4`；支持 `task plan --max-parallel N` 单次覆盖。
- `isolation`：`write-scope`（默认，同工作树按写边界互斥）或 `worktree`（可选高级模式，按独立分支/worktree 隔离）。
- `conflictPolicy`：`split-wave`（默认，同波写边界冲突自动拆为相邻子波）、`warn`（仅输出冲突告警不拆波）或 `worktree`（提示改用 worktree 隔离）。

### 3. 解耦 Roadmap 的统一 DAG 规划与冲突/状态感知（`task plan`）

`compute_parallel_batches`（`--task` / `--parent` / 全局与筛选）与 `compute_roadmap_plan`（`--roadmap [--milestone]`）共用同一套冲突感知、并发切片与检查点语义：

- **四种对等入口**：
  1. 任意任务集合：`task plan --task <ref> [--task <ref> ...]`（不要求绑定 Roadmap）
  2. 父子任务树：`task plan --parent <ref>`
  3. 活跃任务集与多仓筛选：`task plan [--scope <name|unscoped>] [--repo <path|name|remote>]`
  4. 路线图 / 里程碑：`task plan --roadmap <id> [--milestone <mid>]`
- **任务路径直接解析（多仓安全边界）**：
  - 允许在任务定位（含 `--task`、`--parent` 等 `Catalog.select` 入口）传入当前任务库内的相对/绝对任务目录路径或核心文档路径（如 `.fernflow/tasks/12-28-foo`、`.fernflow/tasks/12-28-foo/prd.md`、`.../task.json`），自动归一为对应任务目录名。
  - 禁止符号链接逃逸；若传入路径指向另一个独立任务库（如嵌套子仓自有 `.fernflow/tasks/`），拒绝静默跨越并明确报错提示使用 `--project <子仓根>` 分别调度。
- **写边界冲突判定与多仓互斥**：
  - 同一波次内，若两任务声明了重叠的 `write_scope`（精确相等、目录包含或 glob 重叠），记录结构化 `conflicts`；在 `isolation == "write-scope"` 且 `conflictPolicy == "split-wave"` 下确定性拆成相邻子波次。
  - 若两任务均绑定了非空 `meta.fernflow.repos` 且按 `path` 与归一化 `remote` 判定**完全不相交**，且各自的 `write_scope` 未显式越出各自子仓范围，则判定为**无冲突可并行**，且不误报 `unscoped_warnings`。
  - 同波次存在未声明 `write_scope` 且无法由不相交子仓隔离的任务时，不破坏旧版并行行为，返回 `unscoped_warnings` 提醒并行前核对边界或补充 `--write-scope`。
- **并发度切片**：每波按生效 `maxParallel` 切片为不超过并发上限的子波。
- **五态低阻塞感知**：
  - `status == "blocked"` 的任务自动归入 `blocked` 队列并级联阻塞其下游依赖，但**不阻塞同波或后续波次中不依赖它的独立任务**。
  - `status == "review"` 的任务标记在 `pending_review`（不重复派发实施 Worker），且在未完成交付前其下游保持等待。
- **统一 Checkpoint 消费与最少阻塞默认**：
  - 非 Roadmap 模式的 `task plan` 同样读取任务级 `meta.fernflow.checkpoint`，默认策略为 `manual`（未显式标注 `--checkpoint review` 即零阻塞连续跑到底），并支持 `--checkpoint-policy none|manual|task` 单次覆盖，输出统一的 `execution_steps` 与 `next_stop`。
  - Roadmap 模式沿用 `roadmap.json` 的 `checkpoint_policy`（同样支持 `--checkpoint-policy` 单次覆盖），并严格遵守里程碑与任务检查点。
- **单波次动态拉取（`--next`）**：
  - `task plan ... --next` 返回 `next_batch`（当前立即可派发波次，含每项的 `write_scope`、`repos`、`isolation`、`worker_context_cmd`）及 `next_stop` / `blocked_by_checkpoint` 提示，供主代理每完成一波后重算推进，且绝不越过尚未收口的 checkpoint 偷跑后续波次。

### 4. Worker 精简交接包（`task context <id> --phase worker`）

- `task context` 扩展支持 `--phase worker`（不影响既有状态到默认阶段的映射）。
- 输出精简聚焦当前任务目标、验收清单、父级共享约束与上游已交付依赖摘要，并附加结构化 `worker_contract`：
  - `allowed_repos` 与 `allowed_write_scope`
  - `forbidden_paths`（明确禁止修改任务目录元数据与执行 `git commit`）
  - `isolation` 与 `verify_commands` 摘要
  - `required_report_fields`（实际修改文件、验证证据、风险/阻塞项）

### 5. 全自主 DAG 拆分与 Wave Loop 协议文档

- 新增 `skills/fern-flow/references/parallel.md`，并在 `SKILL.md`、`brainstorm.md`、`implement.md`、`hierarchy.md`、`roadmap.md`、`review.md`、`configuration.md` 补充简洁入口：
  - **拆分准入门槛**：全自主下仅当单任务可拆出 ≥2 个可独立验收且写边界互斥的交付单元时，升格为父任务建子任务 DAG；否则保持单任务顺序推进，不强行制造碎片。
  - **三段式 DAG 范式**：Wave 0（共享契约/底座先行）→ Wave 1..N（互斥模块/子仓扇出并行）→ Final Wave（集成联调与跨项验收）。
  - **Wave Loop 6 步闭环**：`plan --next` → 主代理批量 `in_progress` + `context --phase worker` → 并发派发 Worker（无子代理能力按 `fallback` 降级）→ Wave Barrier 核查实际 diff 是否越界 + 汇总验证/Review → 主代理串行 `completed --verified` + 精确 `--file` 分批 `task commit`（失败项标 `blocked` 隔离下游）→ 重跑 `plan --next` 推进下一轮（跨独立任务库时按 `--project` 分组并行与各自串行收口）。

### 6. 排除项（本次不做）

- 不新增后台常驻调度守护进程或由 Python 脚本直接拉起外部 CLI 子进程（保持“脚本算确定性计划、宿主 Agent 按协议调度”）。
- 不自动执行 Git worktree 创建/合并/清理脚本（`isolation: "worktree"` 先作为配置、规划判定与宿主协议约定）。
- 不在本任务内发版（`v0.9.0`）或自动覆盖外层工作区 `.claude/skills/fern-flow`。

## Verification Strategy

- 运行全量标准库单元测试：`python3 -B -m unittest discover -s skills/fern-flow/tests -v`
- 新增/扩展单元测试覆盖：
  - `write_scope` 校验边界（合法 glob/路径、拒绝 `..`/绝对路径/任务目录/空串）与 `create`/`update`/`--clear-write-scope` CRUD；
  - 路径/glob 冲突判定（精确重合、父子目录包含、glob 重叠、多仓不相交互斥、同仓未标注 `unscoped_warnings`）；
  - `split-wave` / `warn` / `worktree` 冲突策略与 `maxParallel`（配置与 `--max-parallel`）切片；
  - `blocked` 级联阻塞不拖累无关分支、`review` 态不重复派发；
  - 非 Roadmap `task plan` 的任务级 `checkpoint` 消费（默认 `manual`、`--checkpoint-policy none|task`）与 Roadmap `--next` 不越过 `next_stop`；
  - 粘贴任务路径/文档路径解析（同库归一成功、symlink 逃逸拒绝、跨独立任务库明确报错）；
  - `task context --phase worker` 返回 `worker_contract` 及 `spec/task-v1.schema.json` 与代码校验一致。

## Acceptance Criteria

- [x] `task create` / `task update` 支持 `--write-scope` 与 `--clear-write-scope`，非法越界或任务目录路径被拒绝，既有旧任务与 Trellis 任务完全兼容。
- [x] `config.py` 与 `task config current` 支持 `execution.maxParallel`、`execution.isolation`、`execution.conflictPolicy` 及其校验与来源追踪。
- [x] `task plan` 支持直接传入同库任务目录路径或 `prd.md`/`task.json` 路径；传入跨独立任务库路径时明确报错指引 `--project`。
- [x] `task plan` 对父子 DAG、任意 `--task` 集合、多仓 `--scope`/`--repo` 与 `--roadmap` 均支持 `write_scope` 冲突检测/自动拆波、多仓不相交豁免、`maxParallel` 切片、`blocked`/`review` 低阻塞感知、统一 `checkpoint` / `next_stop` 及 `--next` 单波拉取。
- [x] `task context <id> --phase worker` 返回精简上下文与结构化 `worker_contract`（含 `allowed_repos`、`allowed_write_scope`、`forbidden_paths`、`verify_commands`）。
- [x] `references/parallel.md` 与核心文档交叉引用清晰一致，覆盖 Roadmap、Ad-hoc 任务集合、单需求 DAG 拆分门槛与多仓 Wave Loop 协议。
- [x] 全量单元测试 `python3 -B -m unittest discover -s skills/fern-flow/tests -v` 全部通过。

## Delivery Notes

- **实际交付**：
  - Schema & 元数据：`spec/task-v1.schema.json`、`scripts/storage.py`、`scripts/engine.py`、`scripts/catalog.py`（新增 `meta.fernflow.write_scope` 校验与 CRUD、任务路径安全解析与跨独立任务库拦截）。
  - 配置与调度：`scripts/config.py`（新增 `execution.maxParallel` 默认 `4`、`execution.isolation`、`execution.conflictPolicy`）、`scripts/review_plan.py`（`patterns_overlap` 冲突检测、多仓不相交豁免、`split-wave`/`warn`/`worktree`、`maxParallel` 切片、五态低阻塞感知、非 Roadmap/Roadmap 统一 `checkpoint`/`next_stop`/`--next`）、`scripts/context.py`（`--phase worker` 与 `worker_contract`）、`scripts/task.py` 及 `commits.py`/`spec_ops.py`/`telemetry.py` 的 `Catalog(..., project=cfg.project)` 透传。
  - 文档与测试：新增 `skills/fern-flow/references/parallel.md` 与 `skills/fern-flow/tests/test_parallel_dag.py`，更新 `SKILL.md` 及 `brainstorm.md`/`implement.md`/`hierarchy.md`/`roadmap.md`/`review.md`/`configuration.md`。
- **方案差异**：按用户反馈将 `execution.maxParallel` 默认值从 `3` 调整为 `4`；修复并验证了 `--checkpoint-policy none` 显式忽略所有任务级与里程碑级检查点的边界。
- **验证证据**：
  - 隔离用户级配置运行全量单元测试 `XDG_CONFIG_HOME=/tmp/ff-test-empty-xdg python3 -B -m unittest discover -s skills/fern-flow/tests -v`：`Ran 197 tests ... OK (skipped=4)`（仅跳过需外置 `FERNFLOW_TRELLIS_SCRIPTS` 的 4 项 Trellis 互操作测试）；专项测试 `test_parallel_dag.py` 8/8 通过。
  - 注：若未隔离宿主机 `~/.config/fernflow/config.json`（含 `attribution.mode=trailer`），既有测试 `test_roadmap.py::test_trellis_compatibility_no_extra_top_level_fields` 会受宿主配置影响（属既有测试环境隔离问题，非本次引入）。
- **规范**：无需更新 — 当前项目 `.fernflow/spec` 尚未初始化（`active_spec_count: 0`），本次变更的接口、路径安全与调度不变量均已由 `task-v1.schema.json`、校验代码及 8 项新增单元测试完整兜底，无跨任务隐性规范候选。

