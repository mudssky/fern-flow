# Parallel：全自主 DAG 拆分与多轮并行执行（Wave Loop）

本指南适用于**多任务低阻塞批处理**与**复杂需求全自主并行交付**。脚本负责基于 `depends_on`、`write_scope`、五态状态与 `checkpoint` 确定性算出无冲突波次，宿主 Agent 按自身并发能力调度或按 `fallback` 降级，**不绑定 Roadmap，也不绑定特定运行时**。

## 1. 四种对等入口（不强制绑定 Roadmap）

| 场景 | 命令 | 默认检查点策略 |
|---|---|---|
| **直接粘贴一组任务/路径做 goal** | `task plan --task <id或路径> --task ... --next` | `manual`（仅显式 `--checkpoint review` 停，默认零阻塞跑到底） |
| **单个复杂需求拆出的父子 DAG** | `task plan --parent <父任务> --next` | `manual` |
| **按作用域或子仓清积压任务** | `task plan --scope <域> --next` / `task plan --repo <子仓> --next` | `manual` |
| **路线图 / 里程碑按节奏推进** | `task plan --roadmap <id> [--milestone <mid>] --next` | 沿用 `roadmap.json` 的 `checkpoint_policy`（通常 `milestone`） |

- 单次需要忽略或收紧检查点时，可用 `--checkpoint-policy none|manual|task`（路线图模式还支持 `milestone|release`）覆盖；需要单次调大/调小并发时传 `--max-parallel N`。
- **粘贴路径规则**：同一任务库内的相对/绝对任务目录路径或文档路径（如 `.fernflow/tasks/12-28-foo/prd.md`）会自动归一为任务目录名；若路径归属另一个独立任务库（如嵌套子仓自有 `.fernflow/tasks/`），CLI 会明确报错提示 `--project <子仓根>`。此时主代理应**按所属任务库分组**：跨库 Worker 可并行，各自元数据写入与提交按对应 `--project` 各自串行收口。

## 2. 单需求全自主 DAG 拆分门槛与三段式范式

全自主拿到一个尚未拆分的单需求时，先评估是否值得建子任务 DAG：

- **拆分准入门槛**：仅当需求可拆出 **≥2 个可独立验收、且写边界（`write_scope`）基本互斥的交付单元** 时，将当前任务升格为父任务并建子任务 DAG；否则保持单任务推进，不为了画 DAG 强拆“改表 → 写接口 → 写测试”这类伪并行的串行步骤。
- **三段式 DAG 范式**：
  1. **Wave 0（契约/底座先行）**：共享类型、Schema、公共配置或基础抽象，先串行或极小范围落地，避免后续波次反复改公共文件；
  2. **Wave 1..N（互斥模块/子仓扇出并行）**：按目录、模块或子仓划分互斥交付单元，建项时标明 `--parent`、`--depends-on`、`--write-scope`（多仓同时标 `--repo`）；
  3. **Final Wave（父任务集成收口）**：全部子项验收交付后，在父任务层跑跨模块联调、全量回归与规范沉淀。

## 3. 写边界声明与冲突处理

- **统一坐标系**：`--write-scope <相对路径或glob>` 始终以当前任务库所属 `cfg.project` 为基准（POSIX 风格），禁止指向 `.git` 或任务元数据目录（`.fernflow/`、`.trellis/` 等）。
- **多仓免误报**：父仓统一任务库下，两任务绑定了完全不相交的子仓（`--repo`）且未显式声明越出各自子仓的 `write_scope` 时，天然判定无冲突可并行，不产生 `unscoped_warnings`。
- **同工作树冲突策略**（见 `execution` 配置）：
  - `isolation: "write-scope"` + `conflictPolicy: "split-wave"`（默认）：检测到同波 `write_scope` 重叠时自动拆为相邻子波串行执行，杜绝互相写脏工作树；
  - `conflictPolicy: "warn"`：仅输出 `conflicts` 告警，由主代理手工协调；
  - `isolation: "worktree"`（可选高级模式）：面向支持独立 Git worktree 的宿主，由宿主在各自 worktree/分支并行后按波次合并；派发前由主代理通过 `task update <id> --branch <分支> --worktree-path <目录>` 登记指针（禁止直接手改 `task.json`），`task context <id> --phase worker` 会自动透出到 `worker_contract`。
- **老任务兼容**：未声明 `write_scope` 且无法通过不相交子仓隔离的同波任务会出现在 `unscoped_warnings`，主代理并行前应核对文件边界或用 `task update <id> --write-scope ...` 补齐。

## 4. Wave Loop 6 步闭环协议

进入获准的多任务并行推进后，主代理循环执行以下 6 步，直到 `next_batch` 为空且无待处理阻塞：

1. **动态拉取本波**：运行 `task plan <范围> --next`。
   - 若 `blocked_by_checkpoint` 非空：立即停下向用户汇报 `next_stop` 对应的检查点验收项，绝不越过检查点偷跑后续波次；
   - 若 `next_batch` 为空：核对 `pending_review` 与 `blocked` 后结束本轮或向用户集中报阻塞。
2. **主代理串行领任务与装包**：由主代理依次对 `next_batch` 中处于 `planning` 的任务执行 `task update <id> --status in_progress`，并对每项运行 `task context <id> --phase worker` 获取精简上下文与 `worker_contract`。
3. **并发派发 Worker（或优雅降级）**：
   - `dispatch == "subagent"` 且宿主支持子代理时，同时拉起至多 `execution.maxParallel` 个独立 Worker，向每个 Worker 明确注入其 `worker_contract`（`allowed_repos`、`allowed_write_scope`、`forbidden_paths`、`verify_commands`、`no_task_metadata_write: true`、`no_git_commit: true`）；
   - 宿主不支持子代理时按 `fallback` 降级（`sequential_inline` 在当前会话顺序逐个执行；`block_and_report` 停下报阻塞）。
4. **Wave Barrier（波次收口核验）**：等待本波所有 Worker 返回后，主代理统一核对：
   - 核查 `git status` / `git diff`（多仓按各自子仓核查），确认实际修改未越出各自 `allowed_write_scope` 与 `allowed_repos`；
   - 按需运行 `task verify <id>` 留证，并在命中 `review.mode != "off"` 或 `stageHooks` 时按 [Review](review.md) 执行只读独立审查。
5. **主代理串行落态、分批提交与故障隔离**：
   - **验收通过项**：勾选清单 → 查规范 → `task update <id> --status completed --verified` → 按实际边界 `--file` 精确执行 `task commit`（每波落袋为安）；
   - **失败或遇阻塞项**：保留未越界进展，记录阻塞原因并执行 `task update <id> --status blocked --reason "..."`。**仅依赖该项的下游会在下次 `plan` 自动进入 `blocked`，同波和后续波次里不依赖它的独立分支不受影响继续推进**；
   - **待人工确认项**：标记 `task update <id> --status review --reason "..."`，若该任务带 `--checkpoint review` 则下一轮 `plan --next` 会自动停在检查点。
6. **重算推进下一轮**：回到第 1 步重新运行 `task plan <范围> --next`。由于状态与每波提交均已实时落盘，即便遭遇会话中断或额度重置窗口，新会话直接重跑同一 `task plan <范围> --next` 即可零损耗无缝续跑。
