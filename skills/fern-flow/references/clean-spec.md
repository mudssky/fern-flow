# Spec Clean：批量清洗与长期防腐化流水线

适用于多仓规范合并前的大扫除、周期性 Spec 瘦身治理，或 `task spec audit` 暴露出较多膨胀、空壳、重复与失效文档时。**须独立于日常功能开发执行，避免把大范围规范清洗混入业务提交。**

## 安全红线

- **先体检后动手**：只读体检与归档预览不改任何文件。
- **整篇归档或删除强确认**：任何整篇归档（`task spec archive --apply`）或删除操作，无论协作模式还是全自主模式，都必须先列出清单与理由并获用户显式确认。
- **禁止盲刷日期**：仅对实际对照当前源码复核过的规范更新 `last_verified`，禁止全目录批量改写核验日期。
- **保持单一真源**：外部团队维护的规范真源不直接拷贝制造双写，在对应 `index.md` 建立清晰引用指引即可。

## 四步清洗闭环

### 第一步：限定清洗范围

按业务域或仓库缩小批次，避免一次性在上下文中塞入全库规范：

```bash
task spec audit --scope <域>
# 或按具体子仓体检
task spec audit --repo <子仓路径或远端>
# 如有运行期调用数据，可结合统计报表定位僵尸与高 token 消耗规范
task stats --days 90 --scope <域> --format text
```

### 第二步：读取机械体检清单并排优先级

重点关注 `task spec audit` 输出的机械信号（按投入产出比从高到低处理）：

1. **`template_stubs`（空壳模板）与 `pending_archive_specs`（已标 `deprecated`/`superseded` 滞留文档）**：噪声最高、最容易判定，优先打包归档。
2. **`broken_links`（死链）与 `orphans`（未入索引孤儿）**：补齐索引或确认废弃归档。
3. **`stale_paths`（失效代码路径）与 `drifted_repos`（仓库漂移）**：核对源码真实路径后修订或淘汰。
4. **`duplicate_candidates`（重复/高度重叠候选）**：比对差异后确定唯一真源并归档重复副本。
5. **`oversized_docs`（单篇超长/超体积）**：识别流水账、过时变更记录或应按职责拆分的巨型文档。
6. **`unverified_docs` / `stale_verified` 与可选 `telemetry_hints`**：结合 `zombie_specs`（长期零命中）与 `fragile_specs`（反复触发失效路径）决定留存、精简还是归档。

### 第三步：Agent 分批对照源码做语义判定

按每批 3–8 篇规范，逐篇对照当前仓库源码与测试进行语义核验，归类为四类动作并产出结构化清洗方案：

- **直接归档**：空壳模板、已被替代或描述已下线模块的规范（准备 `task spec archive ... --update-index` 预览）。
- **合并/去重**：两篇重叠规范明确主文档与合并内容，被合并方标记 `--superseded-by` 归档。
- **瘦身/拆分**：剔除工单流水账、可从源码直接读取的清单与已失效条款，对仍有效的超长规范按职责拆分为主题清晰的子文档。
- **核验保活**：确认条款与当前源码一致，修正失效路径并更新 `last_verified` 与 Frontmatter（`repo`/`remote`/`scope`）。

### 第四步：获准执行与复跑验收

1. 向用户展示清洗方案，并对待归档目标先运行预览：
   ```bash
   task spec archive <path1> <path2> --reason "空壳模板清理" --update-index
   ```
2. 确认返回的 `items` 与 `index_updates`（含 `manual_review_required` 提示）无误并获得用户批准后，追加 `--apply` 执行归档与索引同步更新。
3. 完成修订、拆分与索引整理后，复跑 `task spec audit` 核验死链、孤儿、空壳与失效路径清零情况，并汇报清洗前后对比（篇数、总字节 `summary.total_bytes` 与剩余人工关注项）。
