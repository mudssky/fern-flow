# 修复遥测缺陷、大输出 Token 膨胀与高频流程摩擦

## Goal

根据 2026-12-20 ~ 12-24 真实调用统计（全局 950 次 / 11 仓 `.runtime` 893 次），系统性修复已暴露的高/中优先级缺陷：

1. 修复双轨遥测 5 处埋点与错误分类 Bug，保证统计数据真实可定位；
2. 治理 `list --archived`（单次最高 113k tokens）与 `roadmap` 写操作（平均 2.5k tokens）的输出膨胀；
3. 修正 `context` 在 `--level full` 下的关联项截断误报与 `standard` 单篇预算偏紧问题；
4. 缓解嵌套多仓自动发现（支持 `FERNFLOW_PROJECT` 与清晰消歧指引）和任务收尾状态机报错摩擦（明确区分缺 `in_progress`、缺 `--verified` 与未勾清单明细，并强化 Skill 文档提示）。

## Requirements

### 1. 双轨遥测 5 处缺陷修复（`task.py`、`telemetry.py`）
- `task.py`：`main()` 调用 `cli_telemetry.track_command` 时传入当前版本 `app_version`（从托管 `.fern-flow.json` 或仓库 `package.json` 轻量读取，读不到时回退为空字符串且不影响主命令）。
- `task.py`：命令执行抛出 `(ValueError, OSError)` 时，复用 `telemetry._classify_error(exc)` 写入 `sess.error_kind`（不再硬编码 `'runtime'`），且未传 `--project` 时回退 `os.getcwd()` 填充 `sess.workspace_path` 以保留 `workspace_hash`。
- `task.py`：下游管道关闭导致的 `BrokenPipeError`（如 `| head`）静默收口返回 `0` 且不记为命令失败事件。
- `telemetry.py`：`_subaction(args)` 补齐 `roadmap` → `roadmap_action`，让 `task stats` 按具体子命令（`roadmap add-task`、`roadmap show` 等）分别统计。
- `telemetry.py`：`_classify_error(exc)` 修复路径名误伤，避免仓库绝对路径包含 `repo`（如 `agent-repos`）时把清单未勾选或状态错误误归类为 `invalid_repo`；优先匹配更具体的错误语义（清单、验证门禁、状态、缺失目标、歧义匹配等），并将 `invalid_repo` 限制在真实仓库语义短语。

### 2. 大输出 Token 爆炸治理（`task.py`、`catalog.py`、`roadmap.py`）
- `task list` 新增 `--limit <N>`（非负整数，`0` 表示不限）、`--all`（与 `--limit` 互斥，全量返回）、`--month YYYY-MM`（配合 `--archived` 按归档月过滤）。
- `task list --archived` 在未显式指定 `--limit`、`--all`、`--month` 且归档数超过默认阈值 `50` 时，按最新归档优先（归档月倒序、目录名倒序）返回最近 `50` 条，并向 `stderr` 打印截断提示（含总数与 `--limit` / `--all` / `--month` 用法）；`<= 50` 条时保持原有顺序与输出完全兼容。
- `roadmap` 写操作（`update`、`add-milestone`、`add-task`、`move-task`、`remove-task`）默认返回精简视图（`detailed=False`，`milestones[*].tasks` 为任务目录名列表，保留派生 `progress`/`status`/`archived_count`/`missing_count`），不再重复吐出全量任务详情对象；查看完整详情走 `roadmap show`。

### 3. `context` 截断口径与预算优化（`context.py`、`telemetry.py`）
- `standard` 模式下保持总预算 `10000` 字符上限不变，将单篇主文档上限从 `3000` 放宽至 `4500` 字符、单节上限从 `2000` 放宽至 `3000` 字符，降低单文档任务误截断率。
- `full` 模式下不再以 `900`/`600` 的小预算强行截断关联任务（`parent`/`dependency`），避免主文档未截断却触发 `truncated` 警告。
- `telemetry.py` 统计 `context` 截断时区分主文档截断与关联项截断，确保 `full` 模式主文档完整加载不被计入主文档截断。

### 4. 多仓发现与收尾状态机摩擦优化（`config.py`、`engine.py`、`archive.py`、`SKILL.md`、`references/`）
- 保持既有安全边界：嵌套双 `.fernflow` 仓库在未显式指定项目时仍然 fail-closed 不静默猜选；同时支持 `FERNFLOW_PROJECT` 环境变量（优先级低于 `--project`、高于自动发现），并改进多项目冲突提示为可直接复制的 `--project <路径>` 建议。
- `engine.py`：`update --status completed` 失败时明确区分「任务尚未进入 `in_progress`」与「已处于 `in_progress` 但漏传 `--verified`」，给出下一步精确命令。
- `archive.py`：`check_complete` 发现未勾清单项时，汇总未完成项总数与首处及后续行号列表（最多展示前 5 处），便于一次修完。
- 同步更新 `SKILL.md`、`references/configuration.md`、`references/finish.md`、`references/roadmap.md` 的简要提示，覆盖 `--project`/`FERNFLOW_PROJECT`、`list --archived` 分页/月份过滤与收尾前置顺序。

## Verification Strategy

- 运行全量单元测试：`python3 -B -m unittest discover -s skills/fern-flow/tests -v` 与 `python3 -B -m unittest discover -s scripts -v`。
- 为本次每项修复补充针对性单元测试：
  - `test_cli_telemetry.py`：`app_version`、细分 `error_kind`、失败时保留 `workspace_hash`、`BrokenPipeError` 静默处理；
  - `test_telemetry.py`：`roadmap` 子命令拆分、含 `agent-repos` 路径的清单错误不误判 `invalid_repo`、`context` 主/关联截断区分；
  - `test_engine.py`：`list --archived` 默认 50 条截断、`--limit`/`--all`/`--month`、`update` 拆分错误提示与多未勾清单行号汇总；
  - `test_roadmap.py`：写操作精简返回（`detailed=False`）与 `roadmap show` 完整返回；
  - `test_context.py`：`standard` 单篇预算放宽与 `full` 模式关联文档不再被 900 字误截断；
  - `test_config.py`：`FERNFLOW_PROJECT` 优先级及多项目提示包含 `--project` 指引。

## Acceptance Criteria

- [x] 双轨遥测 5 处 Bug 全部修复并通过新增单测（`app_version` 非空、`error_kind` 细分非硬编码 `runtime`、失败保留 `workspace_hash`、`BrokenPipeError` 不报失败、`roadmap` 子命令拆分、路径含 `repo` 不误判 `invalid_repo`）。
- [x] `task list --archived` 支持 `--limit`/`--all`/`--month` 且超过 50 条时默认截断并输出 stderr 提示；`roadmap` 写操作默认返回精简视图，输出体积显著下降。
- [x] `context` 在 `standard` 下单篇主文档预算放宽至 4500/3000 字符（总预算仍 ≤10000），`full` 模式下关联项不再按 900 字强截断且统计区分主/关联截断。
- [x] 支持 `FERNFLOW_PROJECT` 环境变量且保留嵌套多仓 fail-closed 安全边界；`update --status completed` 与 `check_complete` 报错信息清晰可一次修复；相关 Skill 文档同步更新。
- [x] 仓库全量单测（`skills/fern-flow/tests` 与 `scripts`）全部通过。

## Delivery & Verification Results

- **实际交付**：
  - 遥测修复：`skills/fern-flow/scripts/task.py`（补齐 `app_version`、复用 `_classify_error` 写入 `error_kind`、失败保留 `workspace_hash`、`BrokenPipeError` 静默退出不记错）、`skills/fern-flow/scripts/telemetry.py`（补齐 `roadmap` 子命令拆分、细化错误分类避免路径含 `repo` 误伤、区分主文档与关联任务截断）。
  - Token 膨胀治理：`skills/fern-flow/scripts/catalog.py` 与 `task.py`（`list` 新增 `--limit`/`--all`/`--month`，`--archived` 超 50 条默认按最新倒序截断并提示 stderr）、`skills/fern-flow/scripts/roadmap.py`（写操作返回 `detailed=False` 精简视图）。
  - 上下文预算：`skills/fern-flow/scripts/context.py`（`standard` 保持 10000 总预算与 3000 免筛选阈值，已选章节单篇/单节放宽至 4500/3000；`full` 关联任务预算放宽至 4500/3000 并区分告警前缀）。
  - 多仓与收尾摩擦：`skills/fern-flow/scripts/config.py`（支持 `FERNFLOW_PROJECT` 并提供可执行 `--project` 冲突指引）、`skills/fern-flow/scripts/engine.py`（拆分状态不足与缺 `--verified` 提示）、`skills/fern-flow/scripts/archive.py`（汇总多处未勾清单与 TBD 行号），同步更新 `SKILL.md` 及 `references/{configuration,finish,roadmap}.md`。
- **验证证据**：
  - `python3 -B -m unittest discover -s skills/fern-flow/tests -v`：171 passed, 4 skipped（未设 `FERNFLOW_TRELLIS_SCRIPTS` 的 Trellis 互操作用例）。
  - `python3 -B -m unittest discover -s scripts -v`：12 passed。
  - `task validate`：`valid: true`，`warnings: []`。
- **方案差异与遗留事项**：
  - 低优先级两项（`spec match` 无 `spec/` 目录口径及 `.fernflow/` 变更过滤、`task verify`/`stageHooks` 零使用率评估）已另建规划任务 `12-25-spec-match-noise-and-verify-adoption` 留待明天处理。
- **规范**：无需更新 — 当前仓库未初始化 `.fernflow/spec/`（`task spec match --git-diff` 返回空），本次均为 CLI 缺陷修复与行为加固，约束已由 6 组新增单元测试直接兜底。
