# 修复 commits 忽略前缀误判并落地归档容错与路线图 draft 状态

## Goal

1. **修复 Agent 反馈 `1399207ae3fd4ce19f44db0d0f806c97`**：`commits.py` 中 `git status --ignored` 在存在同前缀忽略目录（如 `/modules/`）时误报目标文件（如 `modules-sync.yaml`）被忽略；
2. **历史归档容错隔离（方案 A2）**：不新增跨仓 `parent` 字段，保持 `parent`/`children` 强同仓双向图与活跃任务严格 fail-closed；但加载非目标的历史归档（`archive/`）时对单条损坏记录做容错隔离（记入 `errors`/告警，不瘫痪整仓活跃任务操作），并优化 `--parent` 遇到跨仓路径时的报错引导；
3. **Roadmap 新增 `draft` 状态（方案 B1）**：将 `VALID_ROADMAP_STATUSES` 扩展为 `('draft', 'active', 'completed', 'archived')`，用于承载「暂定 / 草案、待机触发」的储备路线图（默认仍为 `active`，100% 向后兼容）。

## Scope & Design Decisions

### 1. `commits.py` `--ignored` 命中判定修复
- 根因：`skills/fern-flow/scripts/commits.py:115-123` 对 `git status --porcelain=v1 -z --no-renames --ignored --untracked-files=all -- *scope` 返回的任意 `code == '!!'` 行无条件 `raise ValueError`。
- 修复：对 `code == '!!'` 的路径做精确命中校验——仅当忽略路径与 `scope` 中某项完全一致，或忽略路径为目录（含 `/` 尾缀）且 `scope` 中存在该目录下的目标文件时才报错；忽略无关同前缀目录行。
- 回归测试：覆盖 `.gitignore` 忽略 `/modules/` 而提交 `modules-sync.yaml` 放行，以及提交 `modules/foo.txt` 或直接被忽略文件时仍严格拦截。

### 2. 历史归档加载容错隔离（`catalog.py` / `roadmap.py` / `storage.py`）
- **不变红线**：
  - 活跃任务目录（`tasks/<dir>`）读取继续严格 fail-closed；
  - `parent` 字段继续只允许同仓合法任务目录名（不放开跨仓路径、不新增顶层字段）；
  - 当命令行操作**显式指定**某条已损坏的归档任务（如 `restore` / `show` 该损坏任务）时，必须明确报错而不静默跳过。
- **容错范围**：
  - `Catalog.load_history()` 扫描历史归档时，若单条历史记录损坏（如不合法 `parent` 或坏 JSON），记录至 `self.errors[key]` 并跳过载入，不阻断无关活跃任务的 `update` / `archive` / `list` / `roadmap add-milestone`；
  - `roadmap validate`、`list --archived` 等检视输出透出损坏历史记录告警，指引人工修复；
  - 优化 `parent` 校验或 `--parent` 解析遇到含 `/` / `:` 路径时的报错文案，提示“`parent` 仅支持同仓任务目录名，跨仓关联请记入 `notes` 或 `prd.md`”。

### 3. Roadmap 新增 `draft` 状态（`roadmap.py` / `task.py` / `references/roadmap.md`）
- `VALID_ROADMAP_STATUSES = ('draft', 'active', 'completed', 'archived')`；
- `task roadmap create` 新增可选 `--status`（默认 `active`，支持创建即设为 `draft`）；
- `task roadmap update --status`、`task roadmap list --status` 同步支持 `draft`；
- 同步更新 `skills/fern-flow/references/roadmap.md` 说明 `draft`（暂定/草案待触发）与 `active` / `completed` / `archived` 的语义区隔。

## Checklist

- [x] 修复 `commits.py` `--ignored` 路径命中逻辑并补齐回归单测
- [x] 实现 `Catalog.load_history()` 历史归档单条损坏容错隔离、`roadmap validate` / 列表告警透出与跨仓 `parent` 报错提示优化，补齐单测
- [x] 为 Roadmap 新增 `draft` 状态（`roadmap.py`、`task.py` CLI 参数与 `references/roadmap.md` 文档），补齐单测
- [x] 运行 `agents/fern-flow` 全量测试套件验证全绿（205 unit tests + 12 packaging tests 全通过）
- [x] 将根仓反馈 `1399207ae3fd4ce19f44db0d0f806c97` 标记为 `resolved`
