# Roadmap 路线图与外部 Issue/Milestone 关联机制

## 1. 背景与定位

当前 FernFlow 已具备完整的单任务与任务树执行底座：

- `task.py create` / `link`：支持 `parent` / `children`、`depends_on`、`scope` 与 `repos`；
- `task.py plan`：能够基于 `depends_on` 依赖图自动计算无冲突并行执行批次；
- `task.py verify --ci --pr`：能够在任务验收时记录 CI 与 PR/MR 证据。

在此基础上，本任务补齐**任务之上的「Roadmap / 里程碑」组织层**与**对外标准关联契约（GitHub / GitLab / Gitea）**，支撑三类高频工作流：

1. **路线图驱动的连续施工流**：先定路线图与分期（MVP / 中版本 / 大版本）→ 批量拆出任务与依赖 → 按灵活配置的检查点（单任务 / 里程碑 / 大版本）让 Agent 借助 `task.py plan --roadmap` 分批连续开发、到点停下验收。
2. **与外部平台低摩擦联动**：复用 GitHub / GitLab 原生的 Issues、Milestones、Epics 与 Roadmaps，做到单向拉取、单一事实源（SSoT）、PR 合并原生关单。
3. **跨工具只读消费与去重聚合**：通过公开、版本化的 JSON Schema（`schema: 1`）与一致性样例，让上层多源观测台（如 Go/TS 编写的工作台）无需共享重型多语言写侧 SDK，即可零歧义消费 `.fernflow/roadmaps/` 并与远端 Issue/Milestone 关联去重。

### 三层组织边界

- **Roadmap（大版本时代 / 产品演进主线）**：一个项目通常只维护 1 份当前活跃主路线图（如 `v0-workbench`、`v1-platform`），大阶段收口后归档再开下一份。
- **Milestone（中版本 / 主题迭代）**：位于 Roadmap 内部（如 `v0.1-baseline`、`v0.2-desktop-ask`、`v0.3-artifacts`），支持可选 `target_version`、`external_ref` 与 `checkpoint`；需求排期调整时可直接跨里程碑移动任务。
- **Task / `parent`-`children`（功能级任务树）**：`parent` 负责单个内聚功能的工程拆解与联验；日常修 bug、小重构与补丁版本（`v0.2.x`）保持 `roadmap: null`，不强绑路线图。

---

## 2. 已确认的核心决策

1. **存储形态（非运行配置，而是同构数据 + 文档）**：
   - `.fernflow/roadmaps/<slug>/roadmap.json` + `roadmap.md`，与 `.fernflow/tasks/<dir>/task.json` + `prd.md` 同构，零 YAML 解析依赖。
2. **Schema-First（暂不开独立多语言 SDK 库）**：
   - FernFlow（Python）作为唯一写侧引擎，外部工作台（Go/TS）作为只读投影消费者；
   - 在 `spec/` 下发布权威版本化契约 `roadmap-v1.schema.json`、`task-v1.schema.json` 与 `conformance/roadmap-v1.fixtures.json`，为未来跨语言读取与必要时演进成独立库打好契约基础。
3. **1 Issue ↔ 1 Task，单向拉取 + 单一事实源（SSoT）**：
   - 默认 1 个外部 Issue 对应 1 个 FernFlow 主任务（大需求内部拆子任务）；
   - 入向支持可选 `gh` / `glab` 单向拉取起草（`--from-issue`），出向依靠 PR/MR 的 `Closes <ref>` / `Refs <ref>` 原生关单，不做重型双向同步守护进程。
4. **灵活验收检查点（Checkpoints）**：
   - 路线图支持默认 `checkpoint_policy`（`task` / `milestone` / `release` / `manual`），里程碑与单任务均可覆盖 `checkpoint`（`review` / `none`）。
   - `task.py plan --roadmap <id>` 输出拓扑批次、跨里程碑依赖顺序、显式 `gate` 暂停点与 `next_stop`。
5. **支持挂载历史已归档任务**：
   - 路线图里程碑允许只读挂载 `.fernflow/tasks/archive/YYYY-MM/` 中的已归档任务（不改写已归档 `task.json`），自动统计为已完成，方便项目从零补齐“已交付基线里程碑”形成全景视野。

---

## 3. 契约与核心模块

- `spec/roadmap-v1.schema.json`：Roadmap v1 通用 JSON Schema（draft 2020-12，含 `schema: 1`、`target_version`、`checkpoint_policy`、`external_ref`、`milestones[]`）。
- `spec/task-v1.schema.json`：Task v1 通用 JSON Schema（覆盖既有字段及 `meta.fernflow.external_ref / roadmap / milestone / checkpoint`）。
- `spec/conformance/roadmap-v1.fixtures.json`：跨语言一致性测试样例（有效/无效用例与预期派生统计）。
- `skills/fern-flow/scripts/roadmap.py`：外部引用解析、路线图存储校验、派生进度、增删改挪任务与 `gh`/`glab` 单向拉取。
- `skills/fern-flow/scripts/storage.py`、`catalog.py`、`engine.py`、`commits.py`、`review_plan.py`、`task.py`：任务级扩展字段校验、`list --roadmap`、`plan --roadmap`（含检查点与 `next_stop`）、`roadmap` 全套子命令、`validate` 联动及 commit 关单 trailer 提示。
- `skills/fern-flow/references/roadmap.md` & `skills/fern-flow/SKILL.md`：Agent 工作流引导更新。

---

## 4. 验收标准

- [x] **Schema 与一致性**：`spec/` 契约文件完整且与运行期校验逻辑一致，通过 conformance fixtures 单测。
- [x] **向后兼容**：既有不含 `external_ref`、不含 `roadmaps/` 的仓库全部既有单测（158 项）零回归，新增 7 项路线图测试全部通过。
- [x] **归档兼容与历史基线**：路线图挂载已归档任务后不修改归档文件，`roadmap show` / `validate` 准确派生完成数且零警告。
- [x] **内置命名模式**：支持 `version` / `cycle` / `release` / `custom`（默认 `version`）并在 `validate` 温和提示偏离项。
- [x] **检查点与跨里程碑规划**：`task.py plan --roadmap <id>` 正确处理跨里程碑前置依赖、依赖环检测、三种检查点策略及单任务/里程碑级覆盖，并准确输出 `execution_steps` 与 `next_stop`。
- [x] **单向拉取与降级**：`--from-issue` 在 mock `gh`/`glab` 下正确起草任务并填充 `external_ref`；未安装 CLI 时给出清晰降级提示，不影响离线核心命令。
- [x] **打包与开源卫生**：`scripts/pack.py` 白名单已同步，12 项打包与发布测试全绿，纯 Python 3.10+ 标准库，无内网域名或私有路径。

## 5. Verification

- `python3 -B -m unittest discover -s skills/fern-flow/tests -v`：164 tests OK (skipped=4) + 新增 `test_builtin_naming_modes_and_validation_warnings` 共 7 项路线图单测全绿。
- `python3 -B -m unittest discover -s scripts -v`：12 tests OK（含离线打包与敏感词扫描）。
- `python3 -B skills/fern-flow/scripts/task.py --project . --no-telemetry validate`：`valid: true`, `warnings: []`。
