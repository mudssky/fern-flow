# FernFlow 多父仓历史任务与 Spec 合并迁移命令

> 定位：为 FernFlow 补充内置的跨父仓任务导入/合并能力（如 `task migrate import`），服务于将多个历史分散的 Trellis/FernFlow 父仓收敛到统一多仓工作区的场景。  
> 排期建议：属于迁移工具沉淀，可排在 `12-19-fernflow-runtime-telemetry` 与 `12-19-fernflow-spec-hygiene` 之后或按需并行推进。

## Goal

基于真实多仓团队工作区从多个历史父仓收敛到统一 FernFlow 总工作区的实战经验，为 FernFlow 上游补充内置的跨父仓任务导入/合并命令（如 `task migrate import`），解决「多源无损合入单目标 + 自动打标 `scope`/`repos` + 旧 Trellis 协议差异清洗」问题，避免每个多仓工作区反复手工编写一次性迁移脚本。

## Requirements

### 1. 背景与现状缺口

FernFlow v0.3.0 现有的 `task migrate trellis` 只解决**单仓原地切换**（把当前仓的 Trellis 脚手架迁到 FernFlow 并原地复用 `.trellis/tasks/`）。当用户从多个历史 Trellis/FernFlow 父仓（每个父仓包含数十至数百条活跃/归档任务）收敛到一个统一总工作区时，缺乏内置工具完成安全合并、作用域归属打标与脏数据清洗。

### 2. 实战暴露的 6 类真实边界（必须覆盖）

在多父仓（数百条活跃与归档任务）实测合并过程中，暴露出以下典型脏数据与边界问题，内置命令必须完整覆盖：

1. **同名模板任务碰撞**：各旧父仓常包含同名引导空壳（如 `00-bootstrap-guidelines`，活跃或归档均可能存在），默认应识别跳过（支持可配置跳过清单），避免污染目标库或触发假碰撞。
2. **旧 Trellis 自由文本 `scope` 与白名单冲突**：大量历史任务的 `scope` 为自由文本（如 `frontend,backend`、分号拼接多模块名、中文描述或旧子项目名），直接导入会触发 `validate_scope_name` 报错或 `workspace.scopes` 白名单告警。
   - **要求**：迁移时无损将原 `scope` 转存至 `meta.legacy_trellis_scope`（并写 `meta.migrated_from` 记录来源父仓路径），再将顶层 `scope` 设为目标工作区合法域值。
3. **跨仓关联仓库自动推导（`meta.fernflow.repos`）**：支持基于任务 `package`、`pr_url`（Git 平台仓库路径段）、旧 `scope` 字段以及可选的仓库别名映射文件（或工作区子仓自动扫描）高置信度推导关联子仓，并复用 `repos.py` 的 `sanitize_remote()` 自动补齐脱敏后的 `{path, remote}` 数组（不覆盖任务已有的 `repos` 声明）。
4. **早期 Trellis 畸形字段兼容修复**：
   - 旧状态值（如 `done` / `finished` / `closed` → `completed`，`active` / `wip` → `in_progress`，`todo` / `draft` → `planning`）自动归一化；
   - 缺失 `id` / `name` / `title`（如早期迁移工具生成的历史任务）按目录 slug 补齐；
   - 非字符串数组 `subtasks`（如对象数组）原文备份至 `meta.legacy_subtasks` 并转为字符串数组；
   - `archive/` 根目录下散落的非月份文件、以及缺失 `task.json` 的空壳目录自动跳过并在报告中列出原因。
5. **父子引用完整性保持**：在跨父仓目录名无冲突的前提下，默认**保留原任务目录名与 `archive/YYYY-MM/` 层级**，确保大量 `parent` / `children` / `depends_on` 无需重写；仅在确实发生同名碰撞时，按显式配置的冲突策略处理（`skip` / `prefix` / `abort`）。
6. **只读预览、安全边界与幂等保护**：
   - 源目录严格只读拷贝，绝不修改或删除源父仓；拒绝跟随符号链接（防止越界拷贝）；
   - 默认 `--dry-run` 输出结构化 JSON 报告（按来源统计 `active` / `archived` / `skipped` / `repaired` / `repos_inferred` / `collisions`），仅显式传入 `--apply` 才落盘；
   - 目标已存在同名目录时默认跳过不覆盖，确保可安全重复运行；
   - 迁移完成后可联动 `Catalog` 全量（含 `archive/`）验证零解析错误与零意外告警。

### 3. 建议命令形态（待细化拍板）

```bash
# 预演将外部 Trellis/FernFlow 父仓任务导入当前总工作区并统一打标 scope
task migrate import --from hubs/domain-a-trellis --scope domain-a [--active-only] [--repo-map map.json]

# 支持单次命令批量导入多个来源，确认预演无碰撞/无异常后再落盘
task migrate import \
  --from hubs/domain-a-trellis=domain-a \
  --from hubs/domain-b-trellis=domain-b \
  --on-collision skip \
  --apply
```

- 可选远期扩展：在 Spec 清洗能力（`12-19-fernflow-spec-hygiene`）落地后，评估支持可选 `--with-spec`（结合空模板过滤、相对链接处理与 Frontmatter `repo`/`remote` 补写）。

### 4. 已拍板决策与待细化项（2026-12-19）

- [x] **命令命名**：定为 `task migrate import`，与现有 `migrate trellis` / `migrate restore` 并列。
- [x] **首版碰撞策略**：支持 `abort`（默认阻断）与 `skip`（跳过碰撞），首版不做自动加前缀改名，避免强行改写历史 `parent`/`children`/`depends_on` 引入隐蔽坏链。
- [x] **迭代排期**：排在 v0.4.0（`runtime-telemetry` + `spec-hygiene`）之后作为后续独立迭代（v0.4.x / v0.5.0）推进。
- [x] **批量声明格式**：首版以可重复 `--from <path>[=<scope>]` + `--repo-map <json>` + `--skip-dir` 覆盖全部多源批量导入场景，暂不额外引入 `--manifest`，保持 CLI 参数面精简。

## Acceptance Criteria

- [x] 定稿跨父仓导入命令的 CLI 参数、冲突策略、`repos` 推导规则与元数据保留规范。
- [x] 支持默认只读预演与 `--apply` 落盘，不修改源目录，拒绝符号链接，不覆盖目标已有任务（幂等安全）。
- [x] 覆盖上述全部 6 类实战边界（模板跳过、旧 `scope` 无损留存、`repos` 自动推导、旧字段兼容修复、父子引用保持、结构化预演报告）并具备完整单元测试。
- [x] 导入后的任务库经 `task validate` 及全量归档加载零报错、零意外告警。
- [x] 全程仅使用 Python 3.10+ 标准库，复用 FernFlow 现有 `repos.py` / `storage.py` / `catalog.py` 能力。

## Delivery & Verification Record（2026-12-20）

- **新增/更新文件**：
  - `skills/fern-flow/scripts/migrate_import.py`：两阶段 `build_import_plan` -> `apply_import_plan` 跨父仓合并导入引擎。
  - `skills/fern-flow/scripts/repos.py`：新增 `discover_workspace_repos()` 只读扫描工作区嵌套 Git 子仓并复用 `read_git_remote()` 脱敏。
  - `skills/fern-flow/scripts/storage.py`：暴露 `validate_record()` 复用单记录协议校验。
  - `skills/fern-flow/scripts/task.py` & `telemetry.py`：接入 `task migrate import` 子命令与 `--active-only` 脱敏统计标志。
  - `scripts/pack.py`：将 `scripts/migrate_import.py` 纳入受审公开运行文件白名单 `PUBLIC`。
  - `skills/fern-flow/references/migrate-trellis.md`：补充 `task migrate import` 使用与安全护栏说明。
  - `skills/fern-flow/tests/test_migrate_import.py`：覆盖全部 6 类实战边界、幂等重跑、`abort`/`skip` 碰撞策略、`--active-only`、白名单校验与符号链接/自导入防护。
- **验证结果**：
  - `python3 -B -m unittest discover -s skills/fern-flow/tests -v`：156 个测试全部通过（4 个 Trellis 外部互操作测试跳过）。
  - `python3 -B -m unittest discover -s scripts -v`：12 个测试全部通过（含离线打包、文件集合校验与敏感信息扫描）。
- **规范回检**：规范无需更新（`task.py spec match --git-diff` 返回 `matched: []`）。

