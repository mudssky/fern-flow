# 支持任务 Git 分支、Worktree 与 PR 元数据 CLI 维护及安全归档清理

## Goal

复用 `task.json` 既有 Trellis 兼容顶层字段（`branch`、`base_branch`、`worktree_path`、`pr_url`），提供受写锁保护的 CLI 登记/清空参数、全链路摘要与 Worker 契约透出，并在 `task archive` 自动清空临时 `worktree_path` 指针前核验工作树现场，防止误清仍有未提交改动或非空内容的 worktree 关联。

## Requirements

### 1. 输入校验与模型兼容（`storage.py`）

- 新增纯标准库 CLI 输入校验函数（不改变 `read_task` / `_validated` 对旧 Trellis 历史数据的宽容兼容）：
  - `validate_branch_name(raw, field=...)`：拒绝空串、空白/控制字符、前导 `-`/`/`/`.`、尾随 `/`/`.`/`.lock`、`..`、`//`、`@{` 及 `~ ^ : ? * [ \`。
  - `validate_pr_url(raw)`：仅允许 `http://` 或 `https://` 且带非空主机名、不含空白/控制字符，**严格拒绝 URL 内嵌凭据（username/password）**。
  - `validate_worktree_path(raw)`：拒绝空串、控制字符/换行、单纯 `.` 及指向 `.git` 目录本身；允许相对路径或绝对路径（兼容 `git worktree` / Claude worktree / Orca worktree）。
- `new_task(...)` 扩展可选参数 `branch`、`base_branch`、`worktree_path`、`pr_url`（默认全为 `None`，与旧行为 100% 兼容）。

### 2. CLI 维护入口（`task.py` + `engine.py`）

- `task create` 新增可选参数：`--branch`、`--base-branch`、`--worktree-path`、`--pr-url`。
- `task update` 新增 4 组互斥参数：
  - `--branch` / `--clear-branch`
  - `--base-branch` / `--clear-base-branch`
  - `--worktree-path` / `--clear-worktree-path`
  - `--pr-url` / `--clear-pr-url`
- `task archive` 新增可选参数：`--force-clear-worktree-path`（用户明确确认后，仅解绑 `task.json` 中的 `worktree_path` 字段，绝不删除磁盘目录或文件）。

### 3. 归档安全清理 `worktree_path` 护栏（`engine.py`）

当 `task archive` 归档一个带有非空 `worktree_path` 的任务时：

- **铁律**：FernFlow **绝不删除磁盘上的任何目录或文件**，只负责决定是否允许归档并把 `task.json` 内的 `worktree_path` 置为 `null`（避免本机绝对路径随归档提交泄露进公开仓库）。
- 除非显式传入 `--force-clear-worktree-path`，否则必须先检查 `worktree_path` 指向的目标（绝对路径直接检查，相对路径相对 `cfg.project`）：
  1. **目录不存在** → 安全放行，自动将 `record['worktree_path'] = None`。
  2. **符号链接或非目录文件** → Fail-closed 拒绝归档。
  3. **存在且为 Git 仓库 / worktree（含 `.git` 文件或目录）**：
     - 运行 `git -C <target> status --porcelain --untracked-files=normal` 核验；
     - 存在未提交改动/未跟踪文件，或 git 核验失败 → **拒绝归档**，明确报出未提交条目数与样本，并提示先提交/清理（或确认无须保留后用 `--force-clear-worktree-path` 仅解绑元数据）。
     - 工作树完全干净（输出为空、退出码 0）→ 安全放行，自动将 `record['worktree_path'] = None`（`branch` / `base_branch` / `pr_url` 原样保留供追溯）。
  4. **存在且为非 Git 普通目录**：
     - 空目录 → 安全放行，自动将 `record['worktree_path'] = None`。
     - **非空目录（仍有文件或子目录）** → **拒绝归档**，防止遗失目录内未保存内容。
- `branch`、`base_branch`、`pr_url` 归档时原样保留，不清空。

### 4. 摘要、调度、Worker 契约与遥测脱敏

- `Catalog.summary()`（覆盖 `task list`、`create`/`update`/`archive` 回执及 `task context`）透出 `branch`、`base_branch`、`worktree_path`、`pr_url`。
- `review_plan.py`（`_batch_item`）透出 `branch`、`worktree_path`。
- `context.py`（`--phase worker` 的 `worker_contract`）透出 `branch`、`base_branch`、`worktree_path`。
- `telemetry.py`：
  - `_summarize_args` 白名单仅记录标志存在（`--branch`、`--base-branch`、`--worktree-path`、`--pr-url` 及对应 `--clear-*` / `--force-clear-worktree-path`），**绝不记录路径或 URL 原文**；
  - `_classify_error` 补充 `dirty_worktree`、`invalid_pr_url`、`invalid_branch`。

### 5. 文档轻指引

- 在 `references/implement.md`、`references/parallel.md`、`references/finish.md` 补充简洁指引：仅当使用独立分支、独立 worktree 或 PR 时通过 `task update` 登记（禁止直接手改 `task.json`）；提示复用 `.trellis/` 时勿单独只填 `--base-branch` 而不填 `--branch`；说明归档绝不删盘且会在清空 `worktree_path` 前核验目录内容。

### 6. 排除项

- 不由 FernFlow 脚本执行 `git worktree add/remove/prune`、`git checkout -b` 或删除磁盘目录。
- 不在本任务内发版或覆盖外层父仓 `.agents/skills/fern-flow`。

## Verification Strategy

- 新增/扩展单元测试覆盖：
  - `create` / `update` 对 `branch`、`base_branch`、`worktree_path`、`pr_url` 的合法写入、清空及非法输入拦截（非法分支名、含凭据 PR URL、非法 worktree 路径）；
  - `list`、`plan`、`context --phase worker` 透出对应字段；
  - `archive` 安全清理 `worktree_path` 矩阵：目录不存在自动清、空非 Git 目录自动清、干净 Git worktree 自动清（磁盘目录仍完好）、脏 Git worktree 拦截（含未提交修改与未跟踪文件）、非空非 Git 目录拦截、符号链接拦截、`--force-clear-worktree-path` 仅解绑元数据且保留磁盘目录内容；
  - 遥测日志不泄露 `worktree_path` 路径与 `pr_url` 原文，错误码正确分类 `dirty_worktree` / `invalid_pr_url` / `invalid_branch`。
- 运行全量单元测试与打包测试。

## Acceptance Criteria

- [x] `task create` / `task update` 支持 `branch`、`base_branch`、`worktree_path`、`pr_url` 的校验维护与互斥清空，拒绝非法分支名、含凭据 URL 及非法路径，并保持既有 Trellis 记录兼容。
- [x] `task list`、`task plan` 与 `task context --phase worker` 透出上述字段。
- [x] `task archive` 在清空 `worktree_path` 前核验目录状态：不存在/空目录/干净 Git worktree 时安全清空字段且保留磁盘目录；存在未提交改动、未跟踪文件、非空非 Git 目录或符号链接时拒绝归档；`--force-clear-worktree-path` 仅解绑字段不删磁盘文件。
- [x] 领域遥测不泄露 `worktree_path` 与 `pr_url` 原文，并准确分类 `dirty_worktree`、`invalid_pr_url`、`invalid_branch`。
- [x] `implement.md`、`parallel.md`、`finish.md` 补齐轻指引。
- [x] 全量单元测试与打包测试全部通过。

## Delivery Notes

- **实际交付**：
  - `skills/fern-flow/scripts/storage.py`：新增 `validate_branch_name`、`validate_pr_url`（拒绝 URL 内嵌凭据）与 `validate_worktree_path`，并扩展 `new_task` 可选入参，保持既有 Trellis 记录读取兼容。
  - `skills/fern-flow/scripts/engine.py` & `task.py`：`create`/`update` 新增 `--branch`、`--base-branch`、`--worktree-path`、`--pr-url` 及互斥 `--clear-*` 参数；`archive` 新增 `_check_worktree_before_clear` 安全核验（绝不删除磁盘目录或文件，拦截脏 Git worktree、非空非 Git 目录、符号链接及无法核验状态）与 `--force-clear-worktree-path` 显式解绑开关。
  - `skills/fern-flow/scripts/catalog.py`、`review_plan.py`、`context.py`：在任务摘要、并行批次项与 `worker_contract` 中透出分支、worktree 与 PR 信息。
  - `skills/fern-flow/scripts/telemetry.py`：参数白名单仅记录标志存在（绝不落盘路径、分支或 URL 原文），错误码新增 `dirty_worktree`、`invalid_pr_url`、`invalid_branch`。
  - `skills/fern-flow/references/implement.md`、`parallel.md`、`finish.md` 与 `skills/fern-flow/tests/test_git_metadata.py`：补齐文档轻指引与 3 组专项测试（含真实 `git worktree` 脏/净现场测试）。
- **验证证据**：
  - 全量单元测试：`XDG_CONFIG_HOME=/tmp/ff-test-empty-xdg python3 -B -m unittest discover -s skills/fern-flow/tests -q` → `Ran 202 tests ... OK (skipped=4)`。
  - 打包与发布测试：`XDG_CONFIG_HOME=/tmp/ff-test-empty-xdg python3 -B -m unittest discover -s scripts -v` → `Ran 12 tests ... OK`。
- **规范**：无需更新 — 当前项目 `.fernflow/spec` 尚未初始化（`active_spec_count: 0`），校验规则、归档防误清护栏与遥测脱敏边界均已由单元测试兜底。
