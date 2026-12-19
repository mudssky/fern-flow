# 多项目统一父仓任务与 Spec 治理方案

## Goal

面向单仓、多仓独立项目以及多仓业务域集合并存的研发场景，为 FernFlow 补齐：

1. **具体 Git 仓库优先、可选 `scope` 集合分组的任务模型**：支持在统一父仓中准确绑定任务涉及的具体 Git 仓库（`path` + 脱敏 `remote`），同时以可选顶层 `scope` 表达多仓库集合或纯规划域；
2. **多仓 Spec 归属定位与精准召回**：在 Spec Frontmatter 支持声明归属仓库（`repo` / `repos` / `remote`），打通 `task spec match` 子仓 diff、`task spec audit` 多仓路径与漂移校验、`task context` 按仓库/域精准召回，消除多域目录碰撞与 `limit=10` 误截断；
3. **100% 向后兼容单仓与存量 Trellis/FernFlow 数据**：未配置 `workspace` 且未填写 `scope`/`repos` 时行为与现版完全一致。

## Finalized Decisions（已定稿）

1. **历史任务治理策略（T1）**：原位只读档案 + 仅按需迁入仍在推进的少量活跃任务，不复制数百个历史归档任务或团队共用父仓的活跃任务，避免双写分叉。
2. **Spec 组织形态（S1）**：统一父仓按域/仓分层（`spec/shared/` + `spec/<domain-or-repo>/`）并配合 `spec/index.md` 与 Frontmatter 仓库归属字段；保留单仓独立场景零配置可用。
3. **任务字段分工（具体 Git 仓库优先 + 可选 `scope` 集合）**：
   - 顶层 `scope: string | null`（复用 `task.json` 既有 Trellis 字段）：**可选**，表示多仓库集合/业务域分组（如 `ai`、`portal`）或无具体子仓的规划域（如 `workspace`）；独立单仓任务不必强填 `scope`。
   - `meta.fernflow.repos: list[dict]`（一等公民）：记录任务关联的**具体 Git 仓库**列表，每条为 `{"path": "<相对路径或null>", "remote": "<脱敏origin URL或null>"}`（至少保留一项）；CLI 传入本地路径时自动向上解析到该子仓的 Git 根并抓取脱敏 `origin` URL，拒绝非 Git 普通目录，也支持直接传入 Git URL（兼容未 clone 场景）。
4. **配置形态（`.fernflow/config.json`，全可选）**：
   - 新增可选 `workspace` 配置块，支持 `requireScope`（默认 `false`）、`sharedSpec`（默认 `[]`）、`scopes`（`<name>: {"spec": [...], "repos": [...]}`）。
   - 若配置了 `workspace.scopes` 且任务传入 `--repo` 唯一命中某个集合，创建时自动推导填充 `scope`（显式 `--scope` 优先）。
5. **Spec 多仓能力**：
   - Frontmatter 支持 `repo`（字符串）、`repos`（字符串数组）、`remote`（字符串）；声明了 `repo` 的规范，其 `scope`（路径 glob）和正文代码路径优先按该仓库根目录解析，同时兼容工作区全路径；
   - `task spec match` 支持 `--repo` 与 `--task`，在子仓目录运行 `git status` 收集真实变更文件并精准召回；
   - `task spec audit` 支持多仓代码路径基准修正、Spec 声明仓库的失效/漂移检测，以及 `--repo` / `--scope` 局部体检；
   - `task context <id>` 合并召回 `sharedSpec` + 任务 `scope`/所属集合 `spec` 目录 + Frontmatter 命中任务 `repos` 的 Spec，摆脱全仓 `limit=10` 误截断。
6. **`cwd` 推断与 `task commit` 边界**：
   - 在父仓下的嵌套子仓目录执行 `task create` 时，自动识别当前 Git 子仓并附加到 `repos`（若唯一命中 `workspace.scopes` 则同步推断 `scope`）；显式 `--repo`/`--scope` 优先；
   - `task list` 默认仍展示全量任务，提供 `--scope`（含 `unscoped`）、`--repo`（支持路径/仓库名/规范化 remote 跨协议等价匹配）和 `--here`（按当前所在子仓筛选）；
   - `task commit` 继续严格仅提交父仓任务与 Spec，不越权替子仓提交。

## Requirements

1. **共用 Git 仓库工具模块（`repos.py`）**：
   - 解析本地子仓 Git 根、校验安全相对路径（防链接/越界）、拒绝非 Git 普通目录、解析与脱敏 Git URL（剥离 HTTP/HTTPS 凭据）、跨 SSH/HTTPS/`.git` 规范化仓库标识用于等价匹配、检测本地路径缺失与 `origin` 漂移。
2. **配置解析扩展（`config.py`）**：
   - 解析并校验可选 `workspace` 配置段（`requireScope`、`sharedSpec`、`scopes`），纳入 `sources` 溯源与 `task config current` 输出。
3. **任务元数据与 CLI（`storage.py`、`catalog.py`、`engine.py`、`task.py`）**：
   - `storage.py` 校验 `meta.fernflow.repos`（允许 `{"path", "remote"}` 对象数组，校验相对路径安全与去重）；
   - `task create` 支持 `--scope`、`--repo`（可重复），并在嵌套子仓 `cwd` 下自动推断；
   - `task update` 支持 `--scope` / `--clear-scope`、`--repo`（替换）/ `--clear-repos`；
   - `task list` 支持 `--scope`（含 `unscoped`）、`--repo`、`--here`，输出摘要包含 `scope` 与 `repos`；
   - `task validate` 校验 `scope` 白名单、`repos` 合法性，并在 `warnings` 中报告路径缺失、远端漂移或 `requireScope` 下存量未标项。
4. **Spec 多仓能力与上下文召回（`spec_ops.py`、`context.py`）**：
   - `parse_frontmatter` / `render_frontmatter` 支持 `repo`、`repos`、`remote`；
   - `match_specs` 支持 `repos` / `task` 参数，扫描对应子仓 `git status` 并支持按仓库归属 + 双口径路径 glob 召回；
   - `audit_specs` 支持按 Spec 归属仓库校验代码路径、输出 `drifted_repos`，并支持 `--repo` / `--scope` 局部过滤；
   - `build_context` 在存在 `workspace` 配置或任务 `scope`/`repos` 时按作用域与仓库精准召回 Spec 索引。
5. **文档与测试**：
   - 更新 `references/configuration.md`、`references/update-spec.md`、`references/brainstorm.md` 及相关文档；
   - 补齐覆盖全部新增行为与单仓回归的单元测试。

## Acceptance Criteria

- [x] 单仓与不含 `scope`/`repos`/`workspace` 的历史任务与配置全部通过既有回归测试，零破坏性变更。
- [x] `task create` / `update` 可绑定具体 Git 仓库（自动定位 Git 根并抓取脱敏 `remote`）和可选 `scope`，拒绝非 Git 普通目录。
- [x] `task list --scope`（含 `unscoped`）、`--repo`（路径/仓名/SSH 与 HTTPS 远端跨协议匹配）、`--here` 返回精准筛选结果。
- [x] `task validate` 检出非法 `scope` / 越界路径，并对路径缺失或 `origin` 漂移给出清晰告警（附带 `remote` 便于迁移重绑）。
- [x] Spec Frontmatter 支持 `repo` / `repos` / `remote`；`task spec match --repo/--task` 能读子仓 diff 并双口径召回；`task spec audit` 正确校验子仓内代码路径并检测 Spec 仓库漂移。
- [x] `task context <id>` 按 `sharedSpec` + `scope`/集合目录 + `repos` 精准召回相关规范，不混入无关业务域。
- [x] `python3 -B -m unittest discover -s skills/fern-flow/tests -v` 与 `scripts` 测试全部通过。

## Delivery & Verification

- **交付文件**：
  - 新增 `skills/fern-flow/scripts/repos.py`（Git 根定位、URL 脱敏、跨协议归一化匹配、`cwd` 推断与漂移检测）
  - 更新 `skills/fern-flow/scripts/config.py`、`storage.py`、`catalog.py`、`engine.py`、`spec_ops.py`、`context.py`、`task.py` 与 `scripts/pack.py`
  - 更新 `skills/fern-flow/references/configuration.md`、`update-spec.md`、`brainstorm.md`
  - 新增 `skills/fern-flow/tests/test_multi_repo_tasks.py`，扩展 `skills/fern-flow/tests/test_spec.py`
- **验证证据**：
  - `python3 -B -m unittest discover -s skills/fern-flow/tests -q` → 143 passed (4 skipped)
  - `python3 -B -m unittest discover -s scripts -v` → 12 passed（含离线打包与敏感词扫描）
- **规范**：已有覆盖 — 本仓未启用独立 `.fernflow/spec/`，多仓配置、任务绑定与 Spec 治理约定已同步沉淀至 `skills/fern-flow/references/configuration.md`、`update-spec.md` 与 `brainstorm.md`。
