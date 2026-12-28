# Technical Design: 全自主 DAG 任务拆分与多轮并行执行机制

## Approach and Constraints

### 1. 数据契约与元数据校验（`storage.py` / `engine.py` / `catalog.py` / `spec/task-v1.schema.json`）

- **字段位置**：`task.json` 的 `meta.fernflow.write_scope`（可选 `list[str]`，去重保序，空时清理空 `meta.fernflow` 壳以兼容 Trellis）。
- **路径标准化与校验函数**（放入 `storage.py` 或 `repos.py` 复用）：
  - 统一 `\` → `/`，剥离前导 `./` 与尾部 `/`；
  - 拒绝空串、绝对路径（含驱动器盘符）、`..` 片段、包含 `.git` 片段，以及匹配任务数据目录（由 `cfg.tasks` / `.fernflow` / `.trellis` 相对路径校验）的模式；
  - 在 `storage.read_task()` 校验类型为字符串数组，确保 Schema 与运行期一致。

### 2. 任务路径安全解析（`catalog.py` / `task.py`）

- 扩展 `Catalog.select(query, *, project: Path | None = None, ...)` 或独立归一化 helper `_normalize_task_query(cfg, query)`：
  - 若 `query` 不含 `/` 且不含 `\`，直接走原 `check_name(query)` + 目录名/唯一 slug 匹配，零性能损耗、零行为变化。
  - 若含路径分隔符：
    1. 按 `Path(query)`（相对路径先后对照 `Path.cwd()` 与 `cfg.project`）定位，沿途检测并拒绝符号链接；
    2. 检查规范化后的路径是否位于 `cfg.tasks.resolve()` 之下（支持 `<tasks>/<dir>`、`<tasks>/<dir>/<file>` 以及归档定位时的 `<tasks>/archive/YYYY-MM/<dir>`）；
    3. 若不在 `cfg.tasks` 之下，向上探测是否命中另一个 `.fernflow/tasks/` 或 `.trellis/tasks/`，命中则给出明确跨库报错（提示使用 `--project <目标根>`），否则报普通无效路径错误。

### 3. 冲突检测与多仓互斥算法（`review_plan.py`）

- **多仓不相交快速路径**：
  - 提取两任务的 `repos`（`path` 与 `canonical_remote`）。若双方均非空、仓库集合无任何交集（`path` 与 `canonical_remote` 均不重合），且每个任务的 `write_scope`（若非空）均完全落在其自身绑定仓库路径前缀之内，则直接返回“无冲突、免告警”。
- **路径/Glob 重叠判定（纯标准库、保守不漏判）**：
  - 对两条规范化后的 pattern `a`、`b`：
    1. 精确相等 → 冲突；
    2. 若均无通配符：一方是另一方的目录前缀（`a + '/'` 是 `b` 前缀或反之）→ 冲突；
    3. 含通配符（`*` / `**` / `?`）：取各自的静态目录前缀 `prefix(p)`（第一个通配片段之前的所有确定路径段），再结合 `glob_match(a, b)` / `glob_match(b, a)`；若静态前缀存在包含关系（例如 `src/**` 与 `src/auth/login.py`，或 `src/*.py` 与 `src/a.py`，或两者均位于同一目录层且通配可能重叠）→ 判定冲突；若静态前缀分叉（如 `src/auth/**` 与 `src/billing/**`）→ 确定无冲突。
  - 该判定偏保守（宁可把模糊重叠拆波，不把真冲突放进同波写脏工作树），纯 Python 标准库实现且确定性可测。
- **冲突拆波与并发度切片**：
  - Kahn 拓扑排序得出逻辑波次后，对每一波按贪心着色/顺序分桶：
    - 仅在 `isolation == "write-scope"` 且 `conflictPolicy == "split-wave"` 时将与当前桶存在 `write_scope` 冲突的任务延后到下一子桶；
    - 每个无冲突桶再按 `maxParallel` 切片为最终执行批次；
    - 完整记录 `conflicts`（任务对、重叠规则、处理方式 `split_wave | warn | worktree`）与 `unscoped_warnings`（同波次未声明 `write_scope` 且未被不同子仓隔离的任务清单）。

### 4. 五态低阻塞与统一 Checkpoint / `--next`（`review_plan.py`）

- **状态分流**：
  - `delivered(rec)`（已完成正常交付）→ `skipped_completed`（`--include-completed` 可覆盖）；
  - `status == "blocked"` → 直接进入 `blocked`（附 `reason: hold_reason`），并沿既有级联循环阻塞所有依赖它的下游任务；同波无关分支不受影响；
  - `status == "review"` → 归入 `pending_review`，不进入待实施 `parallel_batches`，其下游因上游尚未 `delivered` 而等待（提示等待审查收口而非失败）。
- **Checkpoint 统一模型**：
  - 抽取共用波次构建逻辑，使普通 `compute_parallel_batches` 与 `compute_roadmap_plan` 都生成 `execution_steps` 与 `next_stop`：
    - 非 Roadmap 默认 `checkpoint_policy = "manual"`（仅当任务 `checkpoint == "review"` 时在该波次后生成 `after_task` gate）；支持 `--checkpoint-policy none|manual|task`；
    - Roadmap 默认沿用 `roadmap.json` 的 `checkpoint_policy`，同样允许 `--checkpoint-policy` 单次覆盖。
  - `--next` 语义：
    - 定位 `execution_steps` 中位于首个未通过 `checkpoint` 之前的第一条 `batch` 作为 `next_batch`；
    - 若当前已有处于 `pending_review` 且带 `checkpoint == "review"` 的前置门禁，或首个 step 本身就是待确认 checkpoint，则 `next_batch` 为空并设置 `blocked_by_checkpoint` 指向该检查点，杜绝越过检查点偷跑。

### 5. Worker 交接包（`context.py`）

- `_VALID_PHASES` 扩展为 `('brainstorm', 'implement', 'review', 'finish', 'worker')`；`_TOPICS['worker']` 复用 `implement` 的契约/验收/边界关键词权重，收紧无关章节噪音。
- 当 `phase == 'worker'` 时，额外附带 `worker_contract`：
  - `allowed_repos`、`allowed_write_scope`
  - `forbidden_paths`（含当前 `cfg.tasks` 相对路径与明确禁止 `git commit` 声明）
  - `isolation`（来自 `cfg.execution['isolation']`）
  - `verify_commands`（从 `cfg.verify['commands']` 抽取名称、命令、`cwd` 与 `required`）
  - `required_report_fields`：`["changed_files", "verification_evidence", "risks_or_blockers"]`

## Key Decisions

1. **默认同工作树 + `write_scope` 冲突拆波，而非默认 Git worktree 隔离**
   - **理由**：零分支合并冲突成本、跨宿主通用（Claude / Codex / 任意 CLI 均可按同一协议执行）、与现有 `task commit --file` 精确分批提交天然契合；`worktree` 保留为 `execution.isolation` 的可选高级模式供支持 worktree 的宿主（如 Claude `isolation: "worktree"` 或 Orca）按需启用。
2. **DAG 多轮并行引擎以“任意任务集合”为一等公民，与 Roadmap 解耦**
   - **理由**：高频场景之一是直接复制多个 task 路径交给 Agent 当 goal 推进，或单需求拆父子任务，不一定挂在 Roadmap 下。Roadmap 仅作为任务集合与里程碑/默认检查点策略的提供方，避免为了并行被迫建 Roadmap。
3. **非 Roadmap `task plan` 默认 `checkpoint_policy = manual`**
   - **理由**：兼顾“最少阻塞”与安全可控——常规任务零中断多轮并行跑到完，高风险节点通过 `task update <id> --checkpoint review` 精准插入停顿点。
4. **老任务未标 `write_scope` 时仅告警不强行串行化**
   - **理由**：保证 `v0.8.0` 及更早任务和既有单元测试 100% 向后兼容；同时通过 `unscoped_warnings` 明确提示并行风险，鼓励全自主拆分阶段写入 `--write-scope`。
5. **跨独立任务库路径明确报错而非隐式合并**
   - **理由**：不同 `.fernflow/tasks/` 拥有独立写锁、独立 `task.json` 索引与独立 Git 仓，隐式跨库合并会破坏写锁与 `depends_on` 完整性；通过清晰报错指引 `--project` 并在 `parallel.md` 约定跨库分组并发 + 各自串行收口更安全可靠。
