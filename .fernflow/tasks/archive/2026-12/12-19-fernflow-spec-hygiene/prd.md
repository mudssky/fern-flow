# FernFlow Spec 清洗与长期防腐化增强

> 兄弟协同：`12-19-fernflow-runtime-telemetry`（本任务的 `audit` 与 `Spec Clean` 流程预留可选消费其僵尸/易碎 Spec 统计结果，但不强依赖 `.runtime/` 存在）  
> 定位：在 FernFlow 上游补齐 Spec 长期演进中的防膨胀与批量清洗能力，支撑中大型单仓与多仓工作区的持续防腐化治理。

## Goal

补齐 FernFlow v0.3.0 在 Spec 长期防腐化与批量清洗上的缺口，建立「日常 `update-spec` 局部微清洗 + 独立 `Spec Clean` 批量清洗」双轨治理机制，解决单篇无限膨胀、空壳模板滞留、未标 `last_verified` 逃逸检测、内容重复冲突及归档索引手工维护等问题。

## Requirements

### 1. 现状缺口（对照现行 `scripts/spec_ops.py` 核实）

1. `task spec audit` 只查目录文件数（`overcrowded_dirs`），不查单篇膨胀（多仓/长周期项目中常见数十至上百 KB 的巨型规范文档，单次加载即消耗大量上下文窗口）。
2. 未写 `last_verified` 的存量文档直接逃逸过期检查；空壳模板、跨目录重复文档、已标 `deprecated`/`superseded` 却滞留活跃区的文档均无检出。
3. `task spec match --git-diff` 仅返回命中路径与匹配原因，不附带命中文档的健康信号，导致日常 `update-spec` 容易“只增不删”。
4. `task spec archive` 一次仅归档单篇，且仅返回 `index_references` 提示，不联动更新 `index.md`。
5. 缺少“机械预筛（脚本）→ 语义审计与裁剪（Agent 对照源码）→ 确认落盘”的标准化清洗流水线文档。

### 2. 双轨清洗设计（已确认方向）

#### 轨道 A：日常 `update-spec` 童子军微清洗（只碰本次命中的 1–3 篇）
- **脚本增强 `task spec match`**：返回命中 Spec 时附带精简健康摘要（`size_bytes`、`line_count`、是否超阈值、`stale_paths_count`、`last_verified` 缺失或超期、`status` 异常等），让 Agent 在复核时立刻看到清洗线索。
- **“先减后增”审查顺序（更新 `references/update-spec.md`）**：
  1. 先查本次代码改动是否推翻/替代命中 Spec 中的既有条款；
  2. 顺手核对脚本提示的失效路径或明显过时段落并瘦身清理；
  3. 对本次实际核验过且仍有效的 Spec，同步刷新其 `last_verified` 为当日（禁止盲目全仓刷日期）。
- **权限与策略边界（沿用现有 `updateSpec` 策略）**：
  - 遵循现有 `collaborative.updateSpec`（默认 `ask`：列删改建议确认后再写）与 `autonomous.updateSpec`（默认 `auto`：获准范围内允许局部修订与删旧）；
  - **整篇归档或删除始终需要用户显式确认**；
  - 严格限定只碰本次命中的 Spec，不跨范围把无关大扫除混入功能提交。

#### 轨道 B：独立 `Spec Clean` 批量清洗 / 迁移前大扫除
- **升级 `task spec audit` 新增 5 项机械检测**：
  1. `oversized_docs`：单篇行数或字节数超过阈值（如默认 > 400 行或 > 20 KB，支持命令行参数与配置覆盖）；
  2. `template_stubs`：正文极短或含明显模板占位词（如 `TODO` / `[fill in]` / 空章节骨架）的空壳文档；
  3. `unverified_docs`：活跃文档中缺失 `last_verified` 的清单（与已有 `stale_verified` 明确区分）；
  4. `duplicate_candidates`：基于规范化标题/正文指纹识别跨目录重复或高度重叠的规范候选；
  5. `pending_archive_specs`：Frontmatter 已标 `deprecated` / `superseded` 却仍留在活跃目录的文档。
- **归档联动增强**：`task spec archive` 支持可选 `--update-index`（预览待移除的 `index.md` 链接行与 diff，传 `--apply` 后原子同步更新，不误伤无关链接），并评估批量预览归档能力。
- **标准化语义清洗指引**（新增 `references/clean-spec.md` 或在 `references/update-spec.md` 增设专节）：
  - 明确 4 步闭环：**限定 `--scope`/`--repo` → 脚本输出机械体检清单 → Agent 分批对照当前源码做语义判定（事实漂移/规则冲突/流水账噪声/拆分或合并）→ 产出结构化清洗方案获准后执行并复跑 `audit` 验收**。

### 3. 与兄弟任务的协同接口

- 运行期数据采集与统计报表由 `12-19-fernflow-runtime-telemetry` 提供；
- 本任务的 `task spec audit` 与 `Spec Clean` 流程预留可选消费其统计结果（如 N 天零命中僵尸 Spec、高频触发 `stale_paths` 的易碎 Spec）以辅助清洗优先级排序，但不强依赖 `.runtime/` 目录存在。

### 4. 已拍板决策（2026-12-19）

- [x] **统一阈值配置**：在 `config.json` 增加可选 `spec` 配置段（默认 `{ maxLines: 400, maxBytes: 20480, staleDays: 180, maxPerDir: 20 }`），同时允许 `task spec audit` / `match` 通过 CLI 参数单次覆盖，保证两条轨道的 `oversized` 与 `stale` 口径完全一致。
- [x] **批量归档能力**：`task spec archive` 兼容单篇，并支持一次传入多个目标路径；严格保持默认仅预览完整清单与 `index.md` 变更 diff，须用户显式确认后才允许加 `--apply` 落盘。
- [x] **与 Telemetry 松耦合联动**：`task spec audit` 保持默认纯静态可执行；当 `<root>/.runtime/` 存在可用事件日志时自动探测并附带精简可选字段 `telemetry_hints`（僵尸 Spec 与高频易碎 Spec），目录不存在时直接省略、零报错零噪声。
- [x] **发版排期**：与 `12-19-fernflow-runtime-telemetry` 联动开发，一同作为 FernFlow v0.4.0 发布。

## Acceptance Criteria

- [x] `task spec match` 支持输出命中 Spec 的健康摘要信号，且保持原字段 100% 向后兼容。
- [x] `task spec audit` 新增 `oversized_docs`、`template_stubs`、`unverified_docs`、`duplicate_candidates`、`pending_archive_specs` 五类检测及总字节统计，并附带完整单元测试。
- [x] `task spec archive --update-index` 支持预览与安全同步更新 `index.md`，不误伤无关链接或代码块中的示例链接。
- [x] `references/update-spec.md`（及清洗参考文档）补齐“先减后增”微清洗规则与独立 `Spec Clean` 流水线，遵循现有 `updateSpec` 策略与整篇归档强确认红线。
- [x] 全程仅使用 Python 3.10+ 标准库，兼容存量单仓与多仓 Spec 目录结构，无破坏性变更。
