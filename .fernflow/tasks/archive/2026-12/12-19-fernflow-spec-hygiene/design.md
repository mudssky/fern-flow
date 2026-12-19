# Design: FernFlow Spec 清洗与长期防腐化增强

> 状态：`planning`（核心设计已拍板，计划与 `12-19-fernflow-runtime-telemetry` 一同作为 v0.4.0 发布）  
> 基线核对：对照 `skills/fern-flow/scripts/spec_ops.py` 与 `skills/fern-flow/references/update-spec.md` 现状设计。

## 一、对照现行 `spec_ops.py` 的精准切入点

核对 `skills/fern-flow/scripts/spec_ops.py`（v0.3.0）发现现有结构已经非常利于平滑扩展：

1. **`match_specs()`（L370–530）**：
   - 已经对每篇候选活跃 Spec 执行了 `doc.read_text()`、`parse_frontmatter(text)` 和 `extract_spec_repos(meta)`。
   - **增量扩展**：在命中分支中调用一个轻量的 `_spec_health_summary(cfg, doc, text, meta, body, ...)`，向每条命中对象追加可选字段 `health`：
     ```json
     {
       "size_bytes": 24510,
       "line_count": 512,
       "oversized": true,
       "stale_paths_count": 2,
       "last_verified": null,
       "verified_status": "missing",
       "status": "active"
     }
     ```
   - 性能注意：`match_specs()` 只对**最终命中的少数文档**（通常 1–5 篇）执行 `stale_paths` 代码路径抽查，不对全库未命中文档做文件系统探测，保持毫秒级响应。

2. **`audit_specs()`（L535–686）**：
   - 现有返回字段：`spec_root`、`summary`、`broken_links`、`orphans`、`overcrowded_dirs`、`stale_verified`、`stale_paths`、`drifted_repos`、`invalid_frontmatter`、`warnings`。
   - **增量新增 5 类检测字段**（完全向后兼容）：
     - `oversized_docs`: `[{'path', 'size_bytes', 'line_count', 'limits'}]`
     - `template_stubs`: `[{'path', 'reasons', 'body_chars'}]`
     - `unverified_docs`: `['rel/path.md', ...]`（`last_verified` 缺失，且不含已出现在 `stale_verified` 的项）
     - `duplicate_candidates`: `[{'paths': [...], 'reason': 'exact_hash|title_match|high_similarity', 'score': 0.92}]`
     - `pending_archive_specs`: `[{'path', 'status', 'superseded_by'}]`（活跃目录中 `status in ('deprecated', 'superseded')`）
   - 在 `summary` 中顺带补充 `total_bytes`，方便 `telemetry` 采集熵增趋势。

3. **`archive_spec()`（L722–775）**：
   - 现有代码（L745–757）已遍历未归档的 `index.md` 并收集了 `index_references`。
   - **增量扩展 `--update-index`**：
     - 定位每个引用 `index.md` 中指向 `source` 的列表项/表格行（跳过围栏代码块 `_strip_fences` 区间，防止误改示例）；
     - 预览模式（不带 `--apply`）在返回 JSON 中增加 `index_updates: [{'index', 'removed_lines': [...], 'skipped_reason'?}]`；
     - 若链接嵌入在复杂段落正文而非独立列表/表格行，宁可标记 `manual_review_required` 也不做盲目整行删除；
     - `--apply` 时用 `storage.atomic_replace()` 原子写回修改后的 `index.md`。

## 二、5 项机械检测的误报控制策略

| 检测项 | 判定逻辑草案 | 防误报措施 |
| --- | --- | --- |
| `oversized_docs` | `line_count > max_lines`（默认 400）或 `size_bytes > max_bytes`（默认 20480） | 跳过 `index.md` 与已归档文档；支持 `--max-lines` / `--max-bytes` 覆盖 |
| `template_stubs` | 去除 frontmatter、标题行与空行后有效字符数 `< 120`，或命中高置信占位模式（`TODO:` / `[fill in]` / `<!-- template -->` / 全部章节为空） | 不把简短但有实质约束的“单条铁律文档”误判为模板：仅当“极短 + 无代码/命令/列表”或“显式占位词占比高”时标出，并输出 `reasons` 供人工确认 |
| `unverified_docs` | 活跃非 `index.md` 文档缺少 `last_verified` 字段 | 与 `stale_verified` 拆分为两个独立字段，避免存量未标日期项目一上来报成“全部过期” |
| `duplicate_candidates` | 1. 去空白正文 SHA-256 精确重复；<br>2. 归一化一级标题 + 正文行级/词级 n-gram Jaccard 相似度 >= 阈值（如 0.75） | 跳过已标记为 `template_stubs` 的空壳（否则空模板两两之间全报重复）；结果按相似度降序输出 |
| `pending_archive_specs` | 活跃目录中 `meta.status in ('deprecated', 'superseded')` | `audit_specs()` 原循环中已经统计了 `counts['deprecated']` 和 `counts['superseded']`，直接顺手记录路径与 `superseded_by` 即可 |

## 三、与 `fernflow-runtime-telemetry` 的松耦合衔接

- 在 `audit_specs()` 或 `Spec Clean` 流程中，可选检查 `<root>/.runtime/` 是否已有可用的 `events-*.jsonl`：
  - **存在时**：可附加可选摘要字段（如 `telemetry_hints: {'zombie_specs': [...], 'fragile_specs': [...]}`）或在 `Spec Clean` 指南中引导先跑 `task stats --format json` 结合 `audit` 排序；
  - **不存在时**：`audit_specs()` 100% 独立运行，不报错、不输出噪声告警。

## 四、文档与指引更新范围

- `skills/fern-flow/references/update-spec.md`：
  - 将复核流程升级为“先减后增”3 步微清洗；
  - 明确读取 `task spec match` 的 `health` 字段，优先处理失效路径与过时条款，并仅对实际核验过的文档更新 `last_verified`。
- `skills/fern-flow/references/clean-spec.md`（新增，并在 `SKILL.md` / `update-spec.md` 索引）：
  - 固化独立 `Spec Clean` 4 步语义清洗闭环与安全边界（严禁未获用户确认批量归档或删除整篇规范）。
