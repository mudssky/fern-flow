# 更新日志

按 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/) 组织用户可见的变化。日期采用 npm 稳定版发布时间（UTC），版本号链接到对应的公开包。

## [Unreleased]

## [0.11.0] - 2027-01-02

### 新增

- **路线图 `draft`（暂定草案）状态**：
  - `VALID_ROADMAP_STATUSES` 扩展为 `draft` / `active` / `completed` / `archived`，用于区分尚未启动的储备蓝图与推进中主线或历史归档。
  - `task roadmap create` 新增可选 `--status`（默认 `active`，支持创建时直接设为 `draft`），`roadmap list` / `roadmap update` 同步支持 `draft` 筛选与状态切换。
- **历史归档单条损坏容错隔离**：
  - `Catalog.load_history()` 默认对历史归档启用单条损坏隔离（记录至 `errors` 而不阻断无关活跃任务的更新、归档或路线图维护），同时在 `task roadmap validate` 告警中透出受隔离记录；显式指定操作该损坏归档（如 `restore`）或导入校验（`migrate import`）仍严格报错。
  - 优化 `task.json` 的 `parent` 含跨仓路径字符（`:` / `/` / `\`）时的报错引导文案。

### 修复

- **修复 `commits.py` `--ignored` 同前缀目录误判**：
  - 当 `.gitignore` 忽略目录（如 `/modules/`）而本次提交同前缀文件（如 `modules-sync.yaml`）时，仅在忽略路径真实命中待提交范围时拦截，避免误报被忽略。
- 同步 `cli-telemetry` v0.3.0 单文件 SDK，保留 FernFlow 的宿主模型探测。自定义遥测目录不再被改写权限，并发登记时保留其他 CLI 的记录。
- 优化单元测试速度（进程内直调 CLI 并拆分 L1 快速单测与 L2 打包安装冒烟入口），修复元旦日期碰撞、宿主环境变量泄漏与 stdout fd 污染。

## [0.10.0] - 2026-12-28

### 新增

- **任务 Git 分支、Worktree 与 PR 元数据 CLI 维护（`branch` / `base_branch` / `worktree_path` / `pr_url`）**：
  - `task create` 与 `task update` 新增 `--branch`、`--base-branch`、`--worktree-path`、`--pr-url` 及对应互斥 `--clear-*` 参数，复用 `task.json` 顶层 Trellis 兼容字段，严格校验 Git 分支名、拒绝内嵌凭据的 PR URL 与非法 worktree 路径（同时保持对历史 Trellis 记录的读取兼容）。
  - `task list`、`task plan` 与 `task context <id> --phase worker`（`worker_contract`）全链路透出分支、worktree 与 PR 信息。
  - 领域遥测白名单仅记录标志存在、绝不落盘路径/分支/URL 原文，并新增 `dirty_worktree`、`invalid_pr_url`、`invalid_branch` 细分错误码。
- **归档前 `worktree_path` 安全防误清护栏**：
  - `task archive` 绝不删除磁盘上的任何目录或文件；在自动清空 `task.json` 中的临时 `worktree_path` 指针（防止本机绝对路径随归档提交泄露）前，先核验磁盘目录状态：仅当目录已不存在、为空非 Git 目录或 Git 工作树完全干净（`git status --porcelain` 为空）时放行清空，并保留 `branch` / `base_branch` / `pr_url` 供追溯。
  - 若目录仍存在未提交修改、未跟踪文件、非空非 Git 内容、符号链接或无法核验状态，直接拦截归档；确需跳过核验仅解绑元数据指针时可显式传入 `--force-clear-worktree-path`（同样绝不删盘）。

## [0.9.1] - 2026-12-28

### 修复

- **修复 `task plan` 双轨遥测波次数恒为 `0` 的键名不匹配 Bug**：
  - `telemetry.py` 与 `task.py` 优先读取 `parallel_batches`（兼容旧 `batches`），使领域遥测 `payload.batches_count` 与跨工具 CLI 遥测 `extra.item_count` 准确反映实际并行波次数。

### 新增

- **DAG 并行调度与写边界遥测指标及 `task stats` 聚合报表**：
  - 领域遥测（`.runtime/events-YYYY-MM.jsonl`）补齐 `plan` 的入口模式、波宽、`--next`、写边界冲突/未标告警、阻塞/待审、检查点拦截与执行策略载荷，`create`/`update` 的 DAG 结构与 `write_scope` 计数，以及 `context --phase worker` 契约标记；同步扩充脱敏参数白名单（不落盘具体路径正文）与细分错误码（`cross_store_path` / `invalid_write_scope`）。
  - 跨工具 CLI 遥测补充 `plan_mode`、`only_next`、`next_batch_size`、`conflicts_count`、`blocked_by_checkpoint` 轻量标量。
  - `task stats`（`json` / `text` / `md`）新增 `parallel_dag` 汇总段，并在存在并行/DAG 活动时自动渲染调度统计摘要。

## [0.9.0] - 2026-12-28

### 新增

- **任务写边界声明（`meta.fernflow.write_scope`）与 Schema 扩展**：
  - `task create` / `task update` 支持 `--write-scope <相对路径或glob>`（可重复）与 `--clear-write-scope`，统一以当前任务库所属项目根为 POSIX 坐标系，自动规范化去重并拒绝越界、绝对路径、`.git` 及任务元数据目录；同步更新 `spec/task-v1.schema.json`，完全向后兼容既有 FernFlow 与 Trellis 任务。
- **解耦 Roadmap 的写边界冲突感知 DAG 多轮并行调度（`task plan`）**：
  - 支持四种对等入口：任意任务集合（`--task`）、父子任务树（`--parent`）、活跃任务多仓筛选（`--scope` / `--repo`）与路线图/里程碑（`--roadmap [--milestone]`）。
  - `execution` 配置新增 `maxParallel`（默认 `4`，支持 `--max-parallel N` 单次覆盖）、`isolation`（默认 `write-scope`，预留 `worktree`）与 `conflictPolicy`（默认 `split-wave`，可选 `warn` / `worktree`）。
  - 同波次基于 `write_scope` 确定性检测路径与 glob 重叠并按策略自动拆波；多仓场景下绑定完全不相交子仓且未越界的任务天然豁免冲突与未标注告警。
  - 五态低阻塞感知：`blocked` 仅级联阻塞其下游而不拖累无关独立分支；`review` 归入 `pending_review` 不重复派发实施。
  - 统一 `checkpoint` / `next_stop` 消费与 `--next` 单波次动态拉取：非 Roadmap 模式默认 `checkpoint_policy = manual`（零阻塞跑到底，仅显式 `--checkpoint review` 停），支持 `--checkpoint-policy none|manual|task` 单次覆盖，且 `--next` 绝不越过未收口的检查点。
- **多仓安全任务路径解析**：
  - `Catalog.select`（覆盖 `plan --task`、`context`、`update`、`commit` 等入口）支持直接传入当前任务库内的相对/绝对任务目录路径或 `prd.md`/`task.json` 路径；严格拦截符号链接逃逸，对跨独立任务库路径明确报错指引 `--project`。
- **Worker 精简交接包与 Wave Loop 协议**：
  - `task context <id> --phase worker` 聚焦当前目标、验收清单、父级共享约束与上游依赖摘要，并附带结构化 `worker_contract`（含 `allowed_repos`、`allowed_write_scope`、`forbidden_paths`、`verify_commands` 与禁止写元数据/提交声明）。
  - 新增 `references/parallel.md` 沉淀单需求全自主 DAG 拆分门槛、三段式范式与 Wave Loop 6 步闭环协议，并在核心参考文档中建立交叉引用。

## [0.8.0] - 2026-12-27

### 新增

- **五态任务状态机（兼容 Trellis 与 Askify）**：
  - 扩展合法任务状态为 `planning` / `in_progress` / `review` / `blocked` / `completed`，`task update` 支持 `--reason` 记录 `review` / `blocked` 状态的 `meta.fernflow.hold_reason`（切回 `in_progress` 或 `completed` 时自动清理），保留 `planning`/`blocked` 不可直接结项等流转护栏；同步更新 `spec/task-v1.schema.json`。
- **长期搁置归档结局（`--resolution deferred`）**：
  - `task archive` 与 `task commit archive` 新增 `--resolution deferred --reason "<原因/重启条件>"`，将长期预计不启动的任务移出活跃区保持整洁，不计作已交付依赖，日后可随时通过 `task restore` 恢复回 `planning` 并保留 `previous_resolution`。
- **可配置多模型署名与多宿主零配置探针（`attribution`）**：
  - 新增 `attribution` 分层配置（默认 `mode: "off"`，支持 `off` / `trailer` / `co-author`、`trailerKey`、`includeHost`、`emailDomain` 与 `FERNFLOW_ATTRIBUTION` 覆盖）。
  - `task create` / `update` / `archive` 支持通过 `--model`（可重复）或自动探针将多模型贡献者合并去重写入 `task.json` 的 `meta.fernflow.contributors`（支持 `--clear-contributors`）；`task commit` 自动合并任务贡献者与当前宿主模型追加多条标准 Git trailer（支持 `--model` 覆盖与 `--no-attribution` 单次跳过）。
  - 新增纯标准库只读探针 `attribution.py` 与接入文档 `references/attribution.md`，内置支持 **Claude Code**、**Codex**、**Pi**、**OMP** 与 `AGENT_CLI_MODEL`，并同步接入 `cli_telemetry.py`。

### 变更

- **解耦工作提交与任务结项，并统一短 slug 归档提交**：
  - `task commit collaborative|autonomous` 不再强绑 `completed --verified` 与清单全勾完，允许 `in_progress` / `review` / `blocked` / `completed` 状态按显式 `--file` 清单分阶段安全提交（仅拦截未开工的 `planning` 态），并在报错与 `references/commits.md` 中明确未归档立项/进度文档可按项目原生 Git 流程单独提交。
  - `task commit archive` 移除多余的完整目录名硬拦截，唯一短 slug 与 `task archive` 保持一致（重名时仍要求完整目录名）。

### 修复

- **修复旧 Trellis 纯协调父任务与无分支已验收任务的守卫误拦（`trellis_guard.py`）**：
  - 对无独立 `worktree_path` 的纯协调型父任务放行空占位 `implement.jsonl` / `check.jsonl` 开工检查与无分支归档；
  - 对从未建立独立分支或 worktree、直接经 FernFlow 交付的已验收旧 Trellis 任务放行归档分支检查，同时保留 `worktree_path`、`branch == base_branch` 与会话占用保护。

## [0.7.1] - 2026-12-26

### 新增

- **Agent 反馈处理状态契约与 `task feedback resolve`**：
  - 新增 `task feedback resolve <event_id或唯一前缀> [--status resolved|wontfix|open] [--note "..."]`，以只追加 `feedback resolve` 事件的方式记录处理状态与备注，支持前缀匹配消歧、敏感凭据拦截及关闭遥测安全降级，可随时切回 `open` 重开。
  - 升级 `task feedback list`：跨全量月份日志折叠每条反馈的最新状态，输出补齐 `event_id`、`status`、`resolved_at`、`resolution_note` 与 `open_count` / `resolved_count` / `wontfix_count`，新增 `--status open|resolved|wontfix|all` 筛选，并按**未处理（`open`）优先 + 同组时间倒序**排列。
  - `task stats` 的 `workflow_friction` 同步增加 `feedback_open_count`，终端文本与 Markdown 报表一并提示待处理反馈数。

### 修复

- **修复旧 Trellis 任务 `planning` 态取消/替代归档误拦（`trellis_guard.py`）**：
  - 对处于 `planning` 态且以 `--resolution cancelled` / `--resolution superseded` 执行非交付归档的旧 Trellis 任务，放宽 `branch == base_branch` / `branch == null` 检查，同时严格保留 `in_progress` / `completed` 任务的分支校验与全场景会话占用保护。

## [0.7.0] - 2026-12-25

### 新增

- **Finish 阶段 Agent 使用反馈入口与分层配置（`task feedback`）**：
  - 新增 `feedback.mode` 分层配置（支持 `off` 默认 / `on-friction` / `always`，按默认 → 用户级 `~/.config/fernflow/config.json` → 项目共享 → 项目本机 → `FERNFLOW_FEEDBACK` 合并），仅在非 `off` 时于 `task update --status completed --verified` 与 `task context --phase finish`（非 `brief`）返回轻量 `feedback_hint`。
  - 新增 `task feedback add / list` 子命令，支持脱敏与 300 字符长度护栏，单一真源写入项目 `.runtime/events-YYYY-MM.jsonl`（兼容 Askify 观测台零改造直采），`task stats` 同步汇总 `feedback_count`，`task feedback list` 自排除不写遥测。
- **嵌套多仓与归档列表参数增强**：
  - 支持 `FERNFLOW_PROJECT` 环境变量（优先级低于 `--project`、高于自动发现），在保留多项目 fail-closed 安全边界的同时于报错中给出可直接复制的 `--project` 指引。
  - `task list` 新增 `--limit`、`--all` 与 `--month YYYY-MM`；`task list --archived` 超过 50 条时默认按最新归档倒序返回前 50 条并在 `stderr` 给出总数与展开提示。

### 变更

- **治理大输出 Token 膨胀与优化上下文截断预算**：
  - `roadmap` 写操作（`update` / `add-milestone` / `add-task` / `move-task` / `remove-task`）默认返回精简视图（`detailed=False`，`tasks` 返回目录名列表），完整任务详情统一通过 `task roadmap show` 查看。
  - `task context` 在 `standard` 模式下保持 10000 总预算与 3000 字免筛选阈值，将已选章节单篇/单节上限放宽至 4500 / 3000 字符；`full` 模式下关联任务不再受 900 字小预算截断，遥测区分主文档截断（`truncated`）与关联任务截断（`related_truncated`）。
- **收尾状态机报错指引增强**：
  - `task update --status completed` 明确区分“尚未进入 `in_progress`”与“漏传 `--verified`”，`check_complete` 汇总多处未勾清单项与 TBD 行号，减少连续重试摩擦。

### 修复

- **修复双轨遥测 5 处埋点与错误分类缺陷**：
  - 跨工具 `cli-telemetry` 补齐 `app_version`、复用 `_classify_error()` 记录细分 `error_kind`、失败路径保留 `workspace_hash`，并将下游管道关闭导致的 `BrokenPipeError` 静默退出为 `0` 不记失败。
  - 项目级 `telemetry.py` 补齐 `roadmap` 子命令拆分统计，并收紧 `invalid_repo` 匹配规则，避免仓库路径含 `repo`（如 `agent-repos`）误伤清单/状态错误。
- **修复 `spec match` 内部目录污染与无 Spec 统计失真**：
  - `task spec match --git-diff` 默认过滤 FernFlow / Trellis 自身任务、路线图、运行期与备份目录（保留显式 `--file` 输入），并修复 `./` 前缀剥离误伤点目录的问题。
  - `match_specs()` 返回补充 `active_spec_count`，`task stats` 拆出 `no_spec_count` 并在计算 `zero_hit_rate` 时剔除无活跃 Spec 的项目调用。

### 升级提示

- 0.x 系列不会自动跨次版本换版。从 0.6.x 及更早版本升级请手动运行 `npx fern-flow@latest install` 或 `npx fern-flow@latest update`。

## [0.6.0] - 2026-12-23

### 新增

- **Roadmap 路线图、外部 Issue / Milestone 关联与检查点批次规划**：
  - 新增 `task roadmap create / list / show / add-milestone / add-task / move-task / remove-task / validate`，按「Roadmap（产品主线）→ Milestone（中版本迭代）→ Task（功能交付）」三层管理多能力排期，支持只读挂载已归档历史基线任务与 `version` / `cycle` / `release` / `custom` 四种内置命名模式校验。
  - 新增 `task create --external-ref <URL>` 离线静态绑定与 `task create --from-issue <URL>`（复用本机 `gh` / `glab` CLI 单向拉取起草），并在 `task list` / `show` / `commit` 中生成原生关单 trailer（`Closes ...` / `Refs ...`）。
  - `task plan --roadmap <id> [--milestone <id>]` 支持结合跨里程碑依赖与 `checkpoint_policy`（`task` / `milestone` / `release` / `manual`）以及单任务 `--checkpoint review|none` 输出无冲突并行批次与 `next_stop` 验收暂停点；同步新增 `references/roadmap.md` 与 `spec/roadmap-v1.schema.json`、`spec/task-v1.schema.json` 一致性契约。

### 变更

- **Spec 沉淀与清洗新增“代码检查/测试/lint/format 兜底优先”原则**：
  - 在 `SKILL.md`、`references/update-spec.md` 与 `references/finish.md` 中确立前置判断：凡是能通过静态检查、类型检查、lint、format、自动化测试或 Git hooks / CI 门禁稳定兜底的约束，优先落入工具配置或测试，不再单独沉淀为文字规则；Finish 日常微清洗同步清理已被工具/测试覆盖的冗余条款。
  - 在 `references/clean-spec.md` 的批量清洗语义判定中扩展对照范围至代码检查与 lint/format 配置，新增「下沉到工具/测试」动作并区分“已有覆盖直接剔除/归档”与“待补齐检查/测试的迁移待办”，避免未经确认将代码或工具配置改动混入纯 Spec 清洗提交。

### 升级提示

- 0.x 系列不会自动跨次版本换版。从 0.5.x 升级请手动运行 `npx fern-flow@latest install` 或 `npx fern-flow@latest update`。

## [0.5.2] - 2026-12-20

### 变更

- **升级备份统一收口至 `<root>/.backup/` 目录并启用双层 `.gitignore`**：
  - 实际换版产生的旧技能副本统一保存至 `<root>/.backup/fern-flow-<旧版本>-<时间戳>/`（复用 `.trellis` 时为 `.trellis/.backup/`），避免数据根下平铺堆积备份目录；全新安装或同版重复安装时不提前建空 `.backup/`。
  - 安装与换版自动在数据根 `.gitignore` 中补齐 `/.backup/`（同时保留 `/.fern-flow.backup-*/` 兼容历史旧备份）与 `/.runtime/`，并在首次产生备份时于 `<root>/.backup/.gitignore` 写入 `*` 实现自忽略；拒绝 `.backup` 或其 `.gitignore` 为符号链接。
  - 子仓空目录探测同步忽略 `.backup/`，避免仅含 `.gitignore`、`.backup/` 和 `.runtime/` 的子仓 `.fernflow/` 遮蔽父仓统一任务库。

## [0.5.1] - 2026-12-20

### 新增

- **跨 CLI 通用本地遥测双轨接入（`cli-telemetry`）**：
  - 在 `skills/fern-flow/scripts/cli_telemetry.py` 内置零第三方依赖的单文件 Python SDK（仅用标准库），按月写入脱敏后的通用命令行调用事件（耗时、退出码、输出字节与估算 Token、Agent 宿主/模型归因、仅记录参数名），与项目内 `.fernflow/.runtime/` 领域遥测双轨并行、互不干扰。
  - 自动在遥测目录维护声明式 `dashboard.json` 插件清单并在首次写入时登记至用户级 `registry.json`，可直接被 `cli-telemetry serve` 统一本地看板零配置发现与展示。
  - 支持 `--no-telemetry`、`DO_NOT_TRACK=1`、`CLI_TELEMETRY_DISABLED=1`、`FERN_FLOW_TELEMETRY_DISABLED=1` 关闭上报，以及通过 `FERN_FLOW_TELEMETRY_DIR` 自定义落盘目录；写入失败时静默降级，不阻塞主命令。

## [0.5.0] - 2026-12-20

### 新增

- **多父仓历史任务无损合并导入（`task migrate import`）**：
  - 新增 `task migrate import --from <源目录> [--from <源目录> ...] [--scope <目标scope>] [--repo-map <旧标识=子仓路径>] [--active-only] [--on-collision abort|skip] [--apply]`，支持将多个历史 Trellis/FernFlow 父仓（支持直接传入父仓根、`.trellis`/`.fernflow` 或 `tasks` 目录）的活跃与归档任务（`archive/<YYYY-MM>/`）合并入统一多仓工作区。
  - **两阶段安全契约**：默认只读预演（不写目标盘、不改源目录），输出结构化汇总报告（`planned`/`skipped`/`repaired`/`collisions`/`warnings`）；显式传入 `--apply` 后以临时目录写入并原子落盘，执行后通过 `Catalog` 全量校验任务树。
  - **6 类实战边界内置处理**：自动跳过模板任务目录（如 `00-bootstrap-guidelines`）；旧 `scope` 原样无损留存至 `meta.imported_from.original_scope`；支持自动扫描工作区子仓或经 `--repo-map` 推导合法 `repos`（跳过无法定位的非 Git 项并告警）；自动兼容修复畸形历史字段（如非字典 `meta`、非法 `status`、缺失 `title`/`createdAt`）；完整保持 `parent`/`children`/`depends_on` 引用与同批次重名碰撞检测（默认 `abort` 阻断，可选 `skip` 跳过）；拒绝源目录与目标目录中的符号链接、拒绝自导入与目标覆盖（幂等安全）。
- **辅助能力**：
  - `repos.discover_workspace_repos()` 支持递归扫描工作区子仓并脱敏 `origin` 远端用于迁移自动匹配；
  - `telemetry` 事件参数解析补充 `--active-only` 布尔标志支持；`references/migrate-trellis.md` 同步补充多父仓合并导入指南。

### 升级提示

- 0.x 系列不会自动跨次版本换版。从 0.4.x 升级请手动运行 `npx fern-flow@latest install` 或 `npx fern-flow@latest update`。

## [0.4.0] - 2026-12-19

### 新增

- **运行期全量调用记录与可重算统计底座**：
  - 在 `<root>/.runtime/events-YYYY-MM.jsonl`（复用 `.trellis` 时隔离在 `.trellis/.runtime/fernflow/`）以 best-effort 方式按月记录脱敏后的全量 `task.py` 调用事件，自动受 `.gitignore` 忽略不入库、写入失败不中断主命令、未初始化目录不创建 `.runtime/`，且不落盘自由正文或凭据。
  - 新增 `task stats [--days 90] [--scope SCOPE] [--repo REPO] [--host HOST] [--format json|text|md]`：从原始事件确定性全量重算 4 类核心统计（Spec 召回热度/僵尸榜/零命中目录/高 token 消耗榜、Spec 健康趋势/易碎榜、上下文截断信号、命令/错误/宿主/验证/任务流转摩擦），默认输出带 `schema_version: 1` 的 JSON 契约供外部工作台消费，且 `task stats` 自身不记入事件日志。
  - 支持 `task stats --events [--action ...] [--limit N]` 下钻翻阅脱敏原始事件，以及 `task stats --prune [--days N] [--apply]` 按月预览并清理过期日志。
  - 新增可选 `telemetry` 配置段（默认 `enabled: true`、`retentionDays: 0` 永久保留）。
- **Spec 清洗与长期防腐化双轨治理**：
  - `task spec match` 命中结果内嵌精简 `health` 健康摘要（`size_bytes`、`line_count`、`oversized`、`stale_paths_count`、`stale_paths`、`verified_status`），配合更新后的 `references/update-spec.md` 支持“先减后增”日常微清洗。
  - `task spec audit` 新增 5 项机械检测（`oversized_docs`、`template_stubs`、`unverified_docs`、`duplicate_candidates`、`pending_archive_specs`）及 `summary.total_bytes`，当存在 `.runtime/` 调用日志时自动附带可选 `telemetry_hints`（僵尸/易碎 Spec）。
  - `task spec archive` 支持单篇或多目标批量预览/归档，新增 `--update-index` 安全预览并原子清理 `index.md` 中独立的列表或表格链接行（跳过代码围栏，混排段落标记 `manual_review_required` 交由人工复核）。
  - 新增可选 `spec` 配置段（默认 `maxLines: 400`、`maxBytes: 20480`、`staleDays: 180`、`maxPerDir: 20`）与独立清洗指南 `references/clean-spec.md`。

### 变更

- 安装与换版维护数据根 `.gitignore` 时同步补齐 `/.runtime/` 忽略规则；仅含 `.gitignore`、升级备份和 `.runtime/` 的子仓 `.fernflow/` 目录不遮蔽父仓任务库。

### 升级提示

- 0.x 系列不会自动跨次版本换版。从 0.3.x 升级请手动运行 `npx fern-flow@latest install` 或 `npx fern-flow@latest update`。

## [0.3.0] - 2026-12-19

### 新增

- **多仓具体 Git 仓库绑定与可选 `scope` 集合**：
  - `task create` / `update` 支持 `--repo <子仓路径或远端 URL>`（自动定位子仓 Git 根、抓取并脱敏 `origin` 远端，拒绝非 Git 普通目录）与可选 `--scope`；在嵌套子仓目录建项时自动推断当前子仓，命中唯一 `workspace.scopes` 集合时自动填充 `scope`。
  - `task list` 支持 `--repo`（路径、仓名或跨协议规范化远端等价匹配）、`--scope`（含 `unscoped`）与 `--here`；`task validate` 校验白名单并在 `warnings` 报告本地缺失路径或远端漂移。
  - 新增可选 `workspace` 配置块（`requireScope`、`sharedSpec`、`scopes`），`task context` 按 `sharedSpec` + `scope`/集合目录 + 命中任务 `repos` 的规范精准召回，不再受全仓 `limit=10` 截断。
- **多仓 Spec 归属定位与体检增强**：
  - Spec Frontmatter 支持 `repo`、`repos`、`remote`；`task spec match` 支持 `--repo` 与 `--task` 读取子仓 `git status` 并双口径匹配 `scope`；`task spec audit` 支持按归属子仓校验代码路径、检测 `drifted_repos` 及 `--repo` / `--scope` 局部体检。
- **可配置分支推送策略与一键 `task push`**：
  - 新增 `push` 配置段（默认 `mode: "feature-only"`、`protectedBranches: ["main", "master"]`、`remote: "origin"`、`setUpstream: true`），自动识别 `<remote>/HEAD` 远端默认分支纳入保护。
  - 新增 `task push [--repo PATH] [--remote NAME] [--dry-run] [--push | --no-push]`：需求分支命中允许规则直接安全推送（首次自动 `-u`）；受保护分支、默认分支、detached HEAD 或 `mode: "off"` 拦截并返回结构化 `next_action` 指引，严禁自动强推、推标签或删远端分支。
- 提供稳定版更新日志、离线包校验步骤和原生 Skills CLI 安装说明。

### 升级提示

- 0.x 系列不会自动跨次版本换版。从 0.2.x 升级请手动运行 `npx fern-flow@latest install` 或 `npx fern-flow@latest update`。

## [0.2.1] - 2026-12-17

### 变更

- 升级或回退时，旧技能副本保存在生效数据根的 `.fern-flow.backup-<时间戳>/`。默认使用 `.fernflow/`，复用 Trellis 时使用 `.trellis/`，也支持自定义目录。安装器在同一目录补齐 Git 忽略规则，不影响正常任务归档。
- `install` 和 `update` 支持单次指定 `--root` 或 `--trellis`。跨项目借用技能时跳过自动换版。

### 修复

- 仅含安装器忽略文件和升级备份的子目录不再遮蔽父仓的任务库。

### 升级提示

- 建议提交数据根下的 `.gitignore`。旧版更新器仍可能把首次换版备份留在 `.agents/`，历史备份不会自动迁移或删除。

## [0.2.0] - 2026-12-16

### 新增

- `task.py verify` 可按项目配置执行验证命令、记录证据，并检查业务文件在验收后是否变化。支持等待远程 CI 结果。
- 增加独立审查阶段、`stageHooks` 和多任务并行批次规划。
- 规范支持按改动范围匹配、只读体检和归档。

### 升级提示

- 0.x 系列不会自动跨次版本换版。从 0.1.x 升级请手动运行 `npx fern-flow@latest install`。

## [0.1.3] - 2026-12-16

### 修复

- 明确推送、打标签和发布的授权边界，继续同一任务时沿用已确认的执行范围；普通“继续”不会扩大权限。

## [0.1.2] - 2026-12-14

### 变更

- 手动安装和更新可识别与已知历史快照完全一致的旧副本。实际换版保留带时间戳的备份并返回路径；本地修改不会被直接覆盖。

## [0.1.1] - 2026-12-14

### 修复

- 复用 Trellis 任务库时，新建的共享配置随任务库保存在 `.trellis/fernflow.json`，避免另建独立配置目录。

## [0.1.0] - 2026-12-14

### 新增

- 首个 npm 稳定版，支持按项目安装技能、检查版本、手动升级与回退。每日版本检查默认仅提示，自动升级需要显式开启。
- 提供任务规划、父子关系、验收与归档，支持复用 Trellis 数据和迁移恢复。

[Unreleased]: https://github.com/mudssky/fern-flow/compare/v0.11.0...main
[0.11.0]: https://www.npmjs.com/package/fern-flow/v/0.11.0
[0.10.0]: https://www.npmjs.com/package/fern-flow/v/0.10.0
[0.9.1]: https://www.npmjs.com/package/fern-flow/v/0.9.1
[0.9.0]: https://www.npmjs.com/package/fern-flow/v/0.9.0
[0.8.0]: https://www.npmjs.com/package/fern-flow/v/0.8.0
[0.7.1]: https://www.npmjs.com/package/fern-flow/v/0.7.1
[0.7.0]: https://www.npmjs.com/package/fern-flow/v/0.7.0
[0.6.0]: https://www.npmjs.com/package/fern-flow/v/0.6.0
[0.5.2]: https://www.npmjs.com/package/fern-flow/v/0.5.2
[0.5.1]: https://www.npmjs.com/package/fern-flow/v/0.5.1
[0.5.0]: https://www.npmjs.com/package/fern-flow/v/0.5.0
[0.4.0]: https://www.npmjs.com/package/fern-flow/v/0.4.0
[0.3.0]: https://www.npmjs.com/package/fern-flow/v/0.3.0
[0.2.1]: https://www.npmjs.com/package/fern-flow/v/0.2.1
[0.2.0]: https://www.npmjs.com/package/fern-flow/v/0.2.0
[0.1.3]: https://www.npmjs.com/package/fern-flow/v/0.1.3
[0.1.2]: https://www.npmjs.com/package/fern-flow/v/0.1.2
[0.1.1]: https://www.npmjs.com/package/fern-flow/v/0.1.1
[0.1.0]: https://www.npmjs.com/package/fern-flow/v/0.1.0
