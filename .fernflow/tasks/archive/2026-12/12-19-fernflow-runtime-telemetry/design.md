# Design: FernFlow 运行期调用记录与统计底座

> 状态：`planning`（核心设计已拍板，准备进入实施；计划与 `12-19-fernflow-spec-hygiene` 一同作为 v0.4.0 发布）  
> 基线核对：对照 `skills/fern-flow/scripts/` 现行 v0.3.0 代码梳理切入点。

## 一、模块切分与代码切入点（对照现代码）

| 模块 / 文件 | 现有职责 | 本任务改动切入点 |
| --- | --- | --- |
| `scripts/telemetry.py`（新增） | — | 负责运行期目录/忽略规则兜底、脱敏信封构造、分命令 `payload` 提取器、按月 JSONL 追加写入（含文件锁/降级保护）、以及 `stats` 聚合重算与 `text/json/md` 格式化 |
| `scripts/task.py` | `main()`（约 L227）与 `execute()`（约 L147）统一分发全部子命令 | 在 `execute()` / `main()` 外层做非侵入拦截：记录开始时间、捕获返回对象与异常类型、调用 `telemetry.record(...)`（包在 `try/except Exception` 内确保永不干扰主流程）；新增 `stats` 子命令 |
| `scripts/config.py` | `_has_fernflow()`（约 L100）判定 `.fernflow/` 是否为非空任务库；`Config` 解析配置项 | 1. `_has_fernflow()` 除 `.gitignore` 和 `UPGRADE_BACKUP_PREFIX` 外，同时忽略 `.runtime`；<br>2. 解析可选 `telemetry.enabled` / `telemetry.retentionDays` 配置并纳入 `config current` 输出 |
| `scripts/distribution.py` | `_prepare_backups()`（约 L144–162）维护 `<root>/.gitignore` 写入备份忽略规则 | 抽离公共 `.gitignore` 行追加 helper，同时保障 `/.fern-flow.backup-*/` 与 `/.runtime/` 两条规则幂等存在 |

## 二、关键技术细节与讨论点

### 1. 失败早期路径与 `cfg` 未就绪场景
- 在 `task.py` 的 `execute()` 中，`cfg = resolve(...)` 如果因路径非法或 Trellis 策略未决抛错，此时还没有拿到合法的 `cfg.root`，无法也**不应**随意创建 `.fernflow/.runtime/`。
- **建议策略**：仅当 `cfg` 成功解析且 `cfg.root` 已存在（或本次为写命令已合法创建）时才追加事件；避免在未初始化目录执行一次只读探针就留下孤立的 `.fernflow/.runtime/` 目录。

### 2. 输出协议兼容（`task.py` 始终向 stdout 输出单一 JSON 还是允许 `text`/`md`？）
- 现行 `task.py main()`（L231）统一 `print(json.dumps(result, ensure_ascii=False, default=str))`。
- 若 `task stats --format text|md` 需要直接打印人类可读文本或 Markdown，需在 `main()` 中对“已格式化纯文本输出”做特判（例如通过轻量包装对象或提前输出分支），同时保持 `--format json` 为默认或与外部工具稳定对接。

### 3. `.trellis` 复用模式下的路径与冲突隔离
- 当项目配置 `trellis: reuse` 时，`cfg.root` 为 `<project>/.trellis`。
- 建议统一落盘在 `cfg.root / '.runtime' / 'fernflow'`（或当 `cfg.root.name == '.trellis'` 时使用 `.runtime/fernflow/`，默认 `.fernflow/.runtime/`），且严格复用 `storage.is_link()` 逐段拒绝符号链接路径，防止越界写入。

### 4. 跨命令 `payload` 提取（避免污染业务函数签名）
- `context.py`、`spec_ops.py`、`verify.py` 等业务函数已经返回结构化 `dict`。
- `telemetry.extract_payload(action, subaction, args, result)` 应直接从各命令返回值中按白名单摘取数值统计与相对路径摘要，尽量少改动甚至零改动原业务返回结构；仅在个别缺字段处（例如 `spec audit` 的 `total_bytes`）补齐轻量字段。

### 5. 防递归与防膨胀
- `task stats` 命令本身（尤其是被外部工作台定时轮询或手动频繁查看时）建议**默认不写入事件日志**，或单独归类并在聚合中排除，避免产生“观测行为污染观测数据”的自膨胀循环。
- 并发安全：多子 Agent 并行调用 `task.py` 时，单条 JSONL 行（通常 < 1 KB，远小于 POSIX `PIPE_BUF`）以 `O_APPEND` 单次 `os.write` 写入并配合短超时退避/忽略，保证日志行不交错且不阻塞主命令。

### 6. 脱敏规则清单
- `args_summary`：仅记录白名单标志名与脱敏目标（如 `--tree`、`--git-diff`、`--scope` 值），绝不记录 `-m/--message`、`-d/--description`、`--reason` 或未知自由文本值。
- `error_code` / `error_type`：仅记录异常类名与预定义错误枚举/截断前缀，不落盘可能含本地绝对路径或 Git URL 凭据的原始异常长文本。
- `repos`：统一经 `repos.sanitize_remote()` 处理后再写入。
