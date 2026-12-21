# Roadmap 路线图与外部 Issue/Milestone 关联机制

## 1. 背景与定位

当前 FernFlow 已具备完整的单任务与任务树执行底座：

- `task.py create` / `link`：支持 `parent` / `children`、`depends_on`、`scope` 与 `repos`；
- `task.py plan`：能够基于 `depends_on` 依赖图自动计算无冲突并行执行批次；
- `task.py verify --ci --pr`：能够在任务验收时记录 CI 与 PR/MR 证据。

在此基础上，本任务补齐**任务之上的「Roadmap / 里程碑」组织层**与**对外标准关联契约（GitHub / GitLab / Gitea）**，支撑两种高频工作流：

1. **路线图驱动的连续施工流**：先定路线图与分期（MVP / 大版本）→ 批量拆出任务与依赖 → 按灵活配置的检查点（单任务 / MVP / 大版本）让 Agent 借助 `task.py plan` 分批连续开发、到点停下验收。
2. **与外部平台低摩擦联动**：复用 GitHub / GitLab 原生的 Issues、Milestones、Epics 与 Roadmaps，做到单向拉取、单一事实源（SSoT）、PR 合并原生关单，以及与外部多源任务看板自动去重聚合。

### Roadmap 与现有 `parent` 任务的边界区分

- **`parent` / `children` 任务树**：面向**单个内聚功能**的工程拆解（父任务协调与联验，子任务各自交付代码模块）。
- **Roadmap / Milestone**：面向**跨功能的阶段与版本节奏**（例如 M1 MVP、M2 正式发布），可同时编排多个独立任务和父子任务树，并挂载阶段目标、外部 Milestone/Epic 引用与人工验收检查点。

---

## 2. 已确认的核心决策

1. **1 Issue ↔ 1 Task 的清晰映射**：
   - 默认一个外部 Issue 对应一个 FernFlow Task（或父任务）；大需求在 FernFlow 内部直接通过既有的 `parent` / `children` 拆子任务承接，不引入复杂的 N:M 跨平台状态映射。
   - 一个 Roadmap / Milestone 同样可按 1:1 可选绑定外部平台的 Milestone / Epic / Project Roadmap。
2. **单向拉取 + 单一事实来源（SSoT），不做重型双向同步**：
   - **外部平台**：负责团队讨论、排期、对外进度与最终关单状态；
   - **本地 `.fernflow/`**：负责工程级 PRD、子任务拆解、`depends_on` 调度图与本地验证证据；
   - 第一期仅支持**单向拉取起草**（借助本机 `gh` / `glab` CLI 读取 Issue/Milestone 生成本地记录）与**Git 原生关单回链**（`commit` / PR 模板自动带上 `Closes #N` 或 `Refs #N`），不做后台双向同步守护进程，也不主动反推创建远端 Issue。
3. **灵活可配的验收检查点（Checkpoints）**：
   - 支持按项目节奏灵活配置验收节点，覆盖三类天然粒度：
     - **Task 级**：单个关键任务（如 UI 原型确认、核心架构改造）完成后暂停验收；
     - **Milestone / MVP 级（推荐默认）**：阶段内多个任务按依赖图连续施工，MVP 收口时统一集成验收；
     - **Release / 大版本级**：跨越多个子阶段，在大版本发布前做总验收。
   - 检查点信息通过 `task.py plan --roadmap <id>` 结构化输出，供 Agent Skill 或 HITL 工作台（如 `agent-bench`）读取并在对应节点发起人工验收。
4. **保持 FernFlow 零第三方依赖与向后兼容**：
   - 核心协议与校验逻辑继续 100% 基于 Python 3.10+ 标准库；
   - 新增字段均落在 `meta.fernflow` 与独立的 `.fernflow/roadmaps/` 下，不破坏既有 `task.json` 契约与归档路径。

---

## 3. 平台概念映射

| 抽象层级 | FernFlow 本地模型 | GitHub 原生对应 | GitLab 原生对应 | 数据流向 |
| :--- | :--- | :--- | :--- | :--- |
| **路线图 / 阶段** | `.fernflow/roadmaps/<slug>/`（含 `milestones[]`） | Milestone / Projects v2 Roadmap | Milestone / Epic / Group Roadmap | 可选单向拉取 + 静态引用 |
| **需求 / 任务** | Task 或 Parent Task（`task.json` + `prd.md`） | Issue（1:1 绑定） | Issue / Work Item（1:1 绑定） | 可选单向拉取起草 + `external_ref` |
| **工程子拆解** | Child Tasks + `depends_on` + `task.py plan` | 可选（不强绑） | 可选（不强绑） | 本地 SSoT，离线零依赖 |
| **交付闭环** | `branch` / `commit` / `pr_url` | PR（自动附 `Closes #N`） | MR（自动附 `Closes #N`） | 合并时由平台原生关单与更新进度 |

---

## 4. 数据契约设计

### 4.1 任务级外部关联（`task.json`）

在 `meta.fernflow` 中新增可选字段 `roadmap` 与 `external_ref`（单主关联，契合 1 Issue ↔ 1 Task，同时允许可选 `related_refs` 放辅助参考链接）：

```json
{
  "meta": {
    "fernflow": {
      "depends_on": [],
      "repos": [],
      "roadmap": "v0.3-workbench",
      "milestone": "m1-mvp",
      "checkpoint": null,
      "external_ref": {
        "provider": "gitlab",
        "kind": "issue",
        "ref": "group/project#128",
        "url": "https://gitlab.example.com/group/project/-/issues/128",
        "close_on_merge": true
      }
    }
  }
}
```

字段说明：
- `external_ref.provider`：`github` | `gitlab` | `gitea` | `generic`
- `external_ref.kind`：`issue` | `epic` | `milestone`
- `external_ref.ref`：规范短引用（如 `owner/repo#42`、`group/proj#128`），供 CLI 输出、PR 模板与多源看板去重键使用；
- `external_ref.url`：可选完整访问链接；
- `external_ref.close_on_merge`：布尔值（默认 `true`），决定生成 PR/MR 描述时使用 `Closes <ref>` 还是 `Refs <ref>`；
- `checkpoint`：任务级可选覆盖值（`null` 继承所属 Milestone/Roadmap 策略，`"review"` 强制在该任务完成后暂停验收，`"none"` 跳过任务级暂停）。

### 4.2 路线图目录与元数据（`.fernflow/roadmaps/<slug>/`）

与 `.fernflow/tasks/<dir>/` 保持一致的「JSON 元数据 + Markdown 说明文档」双文件风格：

- `.fernflow/roadmaps/<slug>/roadmap.json`：结构化分期、任务引用、检查点策略与外部关联；
- `.fernflow/roadmaps/<slug>/roadmap.md`：人类可读的愿景、非目标、阶段验收标准与风险记录。

`roadmap.json` 示例：

```json
{
  "id": "v0.3-workbench",
  "title": "V0.3 工作台体验升级路线图",
  "status": "active",
  "checkpoint_policy": "milestone",
  "external_ref": {
    "provider": "github",
    "kind": "milestone",
    "ref": "owner/repo%v0.3",
    "url": "https://github.com/owner/repo/milestone/3"
  },
  "milestones": [
    {
      "id": "m1-mvp",
      "title": "M1：MVP 核心闭环",
      "checkpoint": "review",
      "acceptance": "统一产物中心与图片画框批注跑通端到端验收",
      "tasks": [
        "12-21-unified-artifact-library",
        "12-21-image-annotation-boxes"
      ]
    },
    {
      "id": "m2-release",
      "title": "M2：正式发布",
      "checkpoint": "review",
      "acceptance": "macOS 真机验证与开源发布清单全部勾清",
      "tasks": [
        "12-21-macos-verification-and-oss-launch"
      ]
    }
  ]
}
```

### 4.3 派生进度与归档兼容

- 路线图与每个 Milestone 的完成度**不手写持久化**，由 CLI/读取器按 `tasks[]` 实时扫描活跃目录与 `tasks/archive/YYYY-MM/` 派生统计（`planning` / `in_progress` / `completed` / `archived`）。
- 已归档任务在路线图中展示为「已完成（已归档）」，不会因为归档触发断链报错。

---

## 5. CLI 能力规划与分期落地

### 阶段一（MVP：本地 Roadmap + 静态外部引用 + 灵活检查点规划）

1. **Schema 与校验扩展**（`storage.py` / `roadmap.py`）：
   - 支持 `.fernflow/roadmaps/<slug>/roadmap.json` + `roadmap.md` 的创建、读取、列表与 `validate`；
   - 校验任务级 `meta.fernflow.external_ref`、`roadmap`、`milestone`、`checkpoint` 字段合法性及引用一致性（兼容已归档任务）。
2. **Roadmap 子命令**（`task.py` 或同级入口）：
   - `roadmap create <title> [--slug] [--checkpoint-policy task|milestone|release|manual] [--external-ref ...]`
   - `roadmap list` / `roadmap show <id>`（展示各 Milestone 派生进度、任务状态与关联的外部 Issue/Milestone）；
   - `roadmap add-task <roadmap_id> <milestone_id> <task_dir>`（双向维护任务与里程碑绑定）。
3. **带检查点的批量调度规划**：
   - 扩展 `task.py plan --roadmap <id> [--milestone <m_id>]`：
     - 按 Milestone 顺序与任务间 `depends_on` 生成分批执行序列；
     - 按 `checkpoint_policy` 与任务/里程碑级 `checkpoint` 覆盖值，在计划输出中显式标注 `gate`（例如 `after_task`、`after_milestone`、`after_release`），告知 Agent 何时连续推进、何时停下来等待人工验收。
4. **PR/Commit 关单引用联动**：
   - `task.py create` / `task.py link` 支持 `--external-ref`（解析 `provider:kind:ref` 或 URL）；
   - `verify` / `commit` 辅助输出中提供规范化的 `Closes <ref>` / `Refs <ref>` 片段，零侵入对接 GitHub/GitLab 自动关单。

### 阶段二（单向拉取适配器 + Skill 流程打通）

1. **单向拉取起草（依赖本机已鉴权的 `gh` / `glab` CLI，可选能力）**：
   - `task.py create --from-issue <url|ref>`：单向读取标题、摘要、标签与所属 Milestone，生成本地 `planning` 任务并自动填充 `external_ref`；
   - `roadmap create --from-milestone <url|ref>`：单向拉取远端 Milestone 下的 Issue 列表，快速搭好本地 Roadmap 骨架。
2. **FernFlow Skill 引导更新**：
   - 在 Skill 流程中补充「先定 Roadmap → 批量拆 Task → 按 `plan --roadmap` 跑至下一个 Checkpoint 停下汇报验收」的标准引导。

### 阶段三（生态协同：只读工作台去重聚合，外部仓库侧演进）

- 外部多源任务看板（如 `agent-bench`）读取 `meta.fernflow.external_ref.ref` 后，自动将本地 FernFlow Task 与远端 GitHub/GitLab Issue 合并为同一张卡片，消除重复项。

---

## 6. 验收标准

1. **协议与校验**：新建/编辑 Roadmap 与带 `external_ref` 的 Task 均通过 `task.py validate`；任务归档后 Roadmap 进度统计仍准确且无断链警告。
2. **向后兼容**：既有不含 `external_ref`、不含 `roadmaps/` 目录的仓库，所有现有命令与单测零回归。
3. **检查点调度**：`task.py plan --roadmap <id>` 在 `task`、`milestone`、`release` 三种策略及单任务覆盖下，均能准确输出依赖拓扑批次与暂停验收节点（`gate`）。
4. **单向拉取容错**：未安装 `gh`/`glab` 或离线环境下，所有核心命令正常工作；调用 `--from-issue` 时给出清晰降级提示。
5. **代码与测试 hygiene**：保持纯 Python 3.10+ 标准库、补充完整单元测试覆盖，不引入任何内网地址或私有路径。
