# Design: FernFlow 多父仓历史任务合并迁移命令

> 状态：`planning`（命令名 `task migrate import` 与首版 `abort`/`skip` 冲突策略已拍板，排期在 v0.4.0 之后）  
> 基线核对：对照 `skills/fern-flow/scripts/migrate.py`、`task.py`、`repos.py`、`catalog.py` 与 `storage.py` 现状设计。

## 一、架构定位与模块切分

现有 `task.py` 的 `migrate` 子命令组（L109–123）包含：
- `task migrate trellis`（单仓原地切换）
- `task migrate restore`（从备份恢复）

建议新增平级子命令 **`task migrate import`**，并拆出独立模块 `skills/fern-flow/scripts/migrate_import.py`，避免把单仓脚手架迁移逻辑（`migrate.py` / `migrate_plan.py`）和跨父仓数据汇聚逻辑耦合在一起。

### 复用既有核心模块（保持 DRY）
- **`config.py`**：校验目标工作区 `cfg.tasks`、`workspace.scopes` 白名单与 `validate_scope_name`。
- **`repos.py`**：直接复用 `sanitize_remote()`、`validate_repo_relpath()` 对推导出的仓库路径和远端 URL 做一致的规范化与脱敏。
- **`storage.py`**：复用 `atomic_replace()` 与 `is_link()`，保证落盘原子性与全链路拒绝符号链接。
- **`catalog.py`**：落盘（或内存预检）后可复用 `Catalog` 逻辑核验任务解析零错误。

## 二、核心迁移流水线设计（两阶段 Plan → Apply）

### 阶段 1：只读扫描与规划（`build_import_plan`）

1. **源目录识别**：
   - 支持指向旧 Trellis 父仓（自动探测 `<src>/.trellis/tasks/`）或旧 FernFlow 父仓（`<src>/.fernflow/tasks/`），也允许直接指向具体 `tasks/` 目录。
   - 遍历活跃任务目录及（未传 `--active-only` 时）`archive/YYYY-MM/` 下各月任务目录；自动跳过非 `YYYY-MM` 格式的散落文件与缺失 `task.json` 的空壳目录，并记录 `skip_reason`。
2. **工作区子仓索引构建（零硬编码）**：
   - 自动扫描当前工作区下已知嵌套子仓（结合 `git remote get-url origin` + `sanitize_remote()`）建立 `{repo_basename: rel_path}` 与 `{rel_path: sanitized_remote}` 索引；
   - 可选合并用户传入的 `--repo-map <json>`（例如历史改名仓库或旧别名的映射表）。
3. **冲突与跳过判定**：
   - 模板目录（默认 `{'00-bootstrap-guidelines'}`，支持 `--skip-dir` 扩展）→ `skip_reason = 'boilerplate_skipped'`；
   - 目标目录已存在 → `skip_reason = 'target_already_exists'`（确保幂等）；
   - 同一批次内跨源同名碰撞（区分活跃区与 `(month, dir_name)` 归档区）：
     - `abort`：规划阶段直接标注冲突并在 `--apply` 时阻断落盘；
     - `skip`：保留先出现源，后续碰撞条目跳过并计入 `collisions` 报告；
     - `prefix`（可选评估）：为碰撞目录加 `<scope>-` 前缀（需同步考量同源任务间 `parent`/`children`/`depends_on` 引用重写复杂度）。
4. **单条任务无损规范化（`normalize_task_record`）**：
   - **缺失标识补齐**：按目录名 `MM-DD-<slug>` 提取回退 `slug`，补齐缺失的 `id` / `name` / `title`。
   - **状态归一化**：
     ```text
     done / finished / closed -> completed
     active / wip             -> in_progress
     todo / draft             -> planning
     ```
     其余非法状态默认回退为 `completed`（归档）或 `planning`（活跃）并写入 `repairs` 明细。
   - **畸形 `subtasks` 清洗**：遇到非字符串数组（如旧版对象数组）时，原样保留到 `meta.legacy_subtasks`，顶层 `subtasks` 转为字符串摘要数组。
   - **旧 `scope` 无损转存**：原非空 `scope` 若不等于目标 `target_scope`，写入 `meta.legacy_trellis_scope`；统一写入 `meta.migrated_from = <source_rel>`，顶层 `scope = target_scope`。
   - **高置信 `repos` 推导**：仅在任务未显式声明 `meta.fernflow.repos` 时，按优先级从以下三处线索匹配工作区子仓索引：
     1. `package` 字段（逗号/分号/空白切分，支持 `repo/submodule` 取首段）；
     2. `pr_url` 路径段匹配（过滤长度 `<= 3` 的短别名防止 URL 误命中，按别名长度降序匹配）；
     3. 旧 `scope` 字段中的明确长仓名（长度 `> 3`）。

### 阶段 2：安全落盘（`apply_import_plan`，仅 `--apply` 执行）

- 逐条校验源路径及子文件不含符号链接（拒绝跟随 symlink 拷贝）；
- 复制整个任务目录（保留 `prd.md`、`design.md`、子目录附件等全部历史上下文）至目标活跃区或 `archive/YYYY-MM/`；
- 以 `atomic_replace()` 写入规范化后的 `task.json`；
- 全程绝不修改或删除任何源父仓文件。

## 三、结构化输出报告草案

无论 `--dry-run` 还是 `--apply`，统一输出结构化 JSON 便于审阅与自动化脚本验收：

```json
{
  "mode": "dry-run",
  "total_ready": 120,
  "active_ready": 12,
  "archived_ready": 108,
  "skipped_count": 3,
  "collision_count": 0,
  "repos_inferred_count": 28,
  "legacy_scopes_saved_count": 19,
  "repaired_count": 5,
  "by_source": {
    "hubs/domain-a-trellis": {"scope": "domain-a", "active": 8, "archived": 64, "skipped": 1}
  },
  "collisions": [],
  "repaired": [],
  "skipped": []
}
```

## 四、安全与兼容性考量

- **单仓兼容**：本命令为纯增量入口，不改动任何现有命令的默认行为与数据结构。
- **回滚友好**：因为目标侧遵循“只增不覆盖、源目录只读”，若导入后发现映射有误，根据报告中新增目录列表即可精准清理重来，零数据丢失风险。
