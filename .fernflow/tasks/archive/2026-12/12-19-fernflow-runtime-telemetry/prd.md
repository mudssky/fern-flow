# FernFlow 运行期全量调用记录与统计底座

> 兄弟协同：`12-19-fernflow-spec-hygiene`（可选消费本模块产出的 Spec 召回热度、僵尸 Spec 榜单与易碎 Spec 趋势）  
> 下游消费：任意框架无关的外部工作台或可视化工具（消费本模块产出的 JSONL 事件日志与 `task stats --format json` 协议）  
> 约束基线：Python 3.10+ 纯标准库、零外部依赖、非 Git 运行态严格隔离。

## Goal

在 `<root>/.runtime/`（不入 Git）建立纯 Python、零依赖的**“全量原始调用事件日志 + 可随时重算的统计聚合 + CLI/Markdown 报表协议”**底座：

1. 每次 `task.py` 调用自动留存轻量、脱敏的原始事件记录，确保未来新增统计维度时可直接回溯历史重算；
2. 基于原始事件输出 Spec 召回热度/僵尸排行、Spec 健康与熵增趋势、上下文截断瓶颈、Skill/工作流摩擦热点，直接反哺 Spec 清洗与 Skill 迭代；
3. 输出稳定的 JSON / Markdown / 终端摘要协议，既方便终端快速查看与 Agent 消费，也为外部独立交互式工作台提供唯一数据契约。

## Requirements

### 1. 存储位置与 Git 隔离边界

1. **存储路径**：统一放在 `<root>/.runtime/`（默认 `.fernflow/.runtime/`；复用 `.trellis/` 时落在 `.trellis/.runtime/fernflow/` 或 `.trellis/.runtime/` 独立子目录，绝不干扰 Trellis 原生 `sessions`）。
2. **自动忽略（不入 Git）**：
   - 在 `distribution.py` 维护 `<root>/.gitignore` 时自动写入 `/.runtime/`；
   - 首次写入 `.runtime/` 前亦确保忽略规则存在；
   - 在 `config.py` 的 `_has_fernflow()` 空任务库判定中排除 `.runtime`，避免仅有 `.gitignore` + 升级备份 + `.runtime/` 时被误判为独立任务库。
3. **非阻塞与隐私红线**：
   - 采集严格为 best-effort（权限不足、磁盘满、只读挂载等异常绝不中断主命令执行，也不污染 stdout JSON，仅可选在调试模式下输出提示）；
   - 绝不记录文档正文、Git diff、环境变量或含凭据的命令行参数；仅记录脱敏相对路径、动作名、参数标志摘要、状态码、耗时与结构化统计摘要。
4. **生命周期防膨胀**：按月滚动保存（`events-YYYY-MM.jsonl`），默认永久保留（`telemetry.retentionDays = 0`），绝不在后台静默删除历史日志；支持显式配置正数保留天数或手动执行 `task stats --prune [--days N] [--apply]` 按月预览并清理过期日志。

### 2. 第一层：全量调用原始事件日志（Event Sourcing 底座）

在 `task.py` 的统一分发入口拦截**所有**子命令调用（包括只读命令 `list` / `context` / `config` / `validate` / `plan` / `spec match` / `spec audit` / `stats` 与写命令 `create` / `update` / `link` / `verify` / `commit` / `push` / `archive` / `restore` / `migrate` / `spec archive`），单条事件以 JSONL 追加写入：

- **统一信封字段（Envelope）**：
  - `schema_version`（整数，如 `1`）
  - `event_id`（唯一 ID）、`ts`（ISO-8601 UTC 时间戳）
  - `action`、`subaction`（如 `spec` + `match`、`migrate` + `trellis`）
  - `duration_ms`、`ok`（bool）、`exit_code`
  - `error_type`、`error_code`（脱敏后的错误分类，便于聚合摩擦热点）
  - `host`（可选运行宿主探测，如 `claude` / `codex` / `omp` / `cli`，便于跨宿主对比）
  - `cwd_rel`（相对工作区根路径）、`scope`、`repos`、`task_id`（可定位时填充）
  - `args_summary`（脱敏后的标志位与目标摘要，如 `--tree`、`--git-diff`、`--scope <domain>`）
- **分命令结构化 `payload`（核心分析数据源）**：
  - `context`：`phase`、`level`、`doc_chars`、`references_count`、`spec_refs[]`、`truncated`（bool）、`warning_kinds[]`
  - `spec match`：`matched_specs[]`、`matched_by_map`、`candidate_files_count`、`fallback_used`（bool）、`zero_hit`（bool）
  - `spec audit`：`counts`（active/archived/deprecated/superseded）、`total_bytes`、`oversized_count`、`stale_paths_count`、`stale_paths_by_spec`、`broken_links_count`、`unverified_count`、`duplicate_count`
  - `spec archive`：`target_rel`、`reason`、`superseded_by`
  - `verify`：`commands_total`、`passed`、`failed`、`failed_commands[]`、`ci_mode`
  - `review` / `stageHooks`：`fired_skills[]`、`mode`、`changed_files_count`
  - `create` / `update` / `archive`：`from_status`、`to_status`、`resolution`

### 3. 第二层：可随时重算的聚合统计引擎

所有指标**均由 `events-YYYY-MM.jsonl` 确定性重算**（可选写可丢弃缓存 `stats-cache.json`，后续版本新增指标时无需重新采集即可回溯历史）：

1. **Spec 召回与热度**：Top 高频命中 Spec、N 天零命中“僵尸 Spec”（联动当前活跃 Spec 列表计算）、高频 `zero_hit`/`fallback` 目录（反推 `scope` glob 配置缺陷或规范缺失）、“高频命中 × 超大体积”高 token 消耗 Spec 榜。
2. **Spec 健康与熵增趋势**：按时间序列展示 `audit` 指标走势、反复触发 `stale_paths` 的“易碎 Spec”榜、Spec 修订增删趋势。
3. **上下文预算与截断信号**：各 `phase`/`level` 的截断率、漏识别章节频率、引用列表截断率（直接指导优化 `context.py` 与文档模板）。
4. **流程与 Skill 摩擦统计**：各命令调用量/失败率/错误类型 Top 榜、`stageHooks` 各 Skill 命中与跳过统计、`verify` 耗时与通过率、任务状态流转耗时分布、按 `host` 宿主维度对比。

### 4. 第三层：CLI 报表输出与面向外部工作台的稳定契约

1. **CLI 快速查看与 Markdown 导出**：`task stats [--days 90] [--scope <域>] [--repo <仓>] [--host <宿主>] [--format text|json|md]`，同时支持输出 Markdown 报表方便阅读、粘贴或归档分享。
2. **面向外部工作台的稳定协议边界（已拍板解耦）**：
   - FernFlow Skill 本体**不内置** Web 前端或常驻 HTTP 服务，也不引入 Node 依赖；
   - 交互式图表、多维筛选、SSE 热刷新与多工作区看板统一交由框架无关的外部工作台通过只读协议适配器接入；
   - 本任务负责将 `events-YYYY-MM.jsonl` 的信封/载荷 `schema_version` 与 `task stats --format json` 的输出结构文档化并保持向后兼容。

### 5. 已拍板决策（2026-12-19）

- [x] **配置开关与默认保留策略**：在 `config.json` 提供 `telemetry.enabled`（默认 `true`）与 `telemetry.retentionDays`（默认 `0`，表示永久保留、不静默清理；仅在主动调用 `task stats --prune [--days N]` 且生效天数 `> 0` 时预览/清理旧月份文件）。
- [x] **零污染边界**：仅当 `<root>` 目录已存在（或本次为写命令合法创建）时才落盘 `.runtime/`，避免在未接入 FernFlow 的目录只读探针留下孤立 `.fernflow/.runtime/`。
- [x] **默认输出与防自膨胀**：`task stats` 默认 `--format json`（保持与全部子命令一致的协议契约），传入 `--format text|md` 时输出排版文本；`task stats` 命令本身默认不记入事件日志，防止高频轮询自膨胀。
- [x] **原始事件下钻与导出范围**：V1 内置 `task stats --events [--limit N] [--action ...] [--format json|text]` 方便 CLI 与外部工作台翻阅脱敏原始事件；`--export <file>` 暂缓（现阶段可直接用 `task stats --format json` 重定向平替）。

## Acceptance Criteria

- [x] 任意 `task.py` 命令执行后均会在 `<root>/.runtime/events-YYYY-MM.jsonl` 追加脱敏事件记录，且 `<root>/.gitignore` 自动忽略 `/.runtime/`、不影响 `config.py` 空目录探测。
- [x] 写入失败（如只读权限、符号链接拦截）时主命令退出码与 stdout JSON 输出不受影响。
- [x] `task stats` 支持从历史原始 JSONL 全量重算 4 类核心指标，并稳定输出 `text` / `json` / `md` 三种格式（JSON 含 `schema_version` 供外部工作台消费）。
- [x] 与 `12-19-fernflow-spec-hygiene` 联动验证：能准确标出 N 天零命中的僵尸 Spec 与反复失效的易碎 Spec，辅助 `Spec Clean` 排序清洗。
- [x] 全程仅使用 Python 3.10+ 标准库，无新增第三方依赖，且具备单元测试覆盖脱敏、月度轮转、重算聚合与只读降级。
