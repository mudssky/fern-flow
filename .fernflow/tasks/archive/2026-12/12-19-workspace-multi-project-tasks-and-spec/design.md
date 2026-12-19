# Design: 多项目统一父仓任务与 Spec 作用域架构（定稿）

## 一、总体架构：具体 Git 仓库优先 + 可选 `scope` 集合

在统一多仓工作区中，存在三种常态：
1. **单仓项目**：零配置，`scope: null`，`repos: []`，行为与现版 100% 一致；
2. **多仓里的独立单仓任务（高频）**：只需记录具体的 Git 仓库 `meta.fernflow.repos: [{"path": "...", "remote": "..."}]`，无需硬凑 `scope`；
3. **多仓里的仓库集合 / 业务域任务**：用顶层 `scope` 标识集合名（如 `ai`、`portal`、`workspace`），配合可选 `workspace.scopes` 配置路由域级 Spec 与聚合筛选。

## 二、核心模块设计

### 1. 新增共用模块：`skills/fern-flow/scripts/repos.py`

集中承载所有与多仓 Git 定位、URL 脱敏和漂移检测相关的纯标准库逻辑，供 `storage.py`、`engine.py`、`catalog.py`、`spec_ops.py`、`context.py` 复用：

- `is_remote_url(raw: str) -> bool`：识别 `https://`、`http://`、`ssh://`、`git@host:path`、`git://` 等 Git 远端地址。
- `sanitize_remote(url: str) -> str`：去除 HTTP/HTTPS URL 中可能内嵌的 `user:pass@` 或 `token@` 凭据，防止凭据写入 `task.json` 或 Spec。
- `canonical_remote(url: str) -> str | None`：将不同协议的同一仓库地址归一化为 `host/path`（小写 host、去掉 `.git` 后缀、统一 `git@host:org/repo` 与 `https://host/org/repo` 与 `ssh://git@host:port/org/repo`），用于跨机器/跨协议等价匹配和漂移比对。
- `validate_repo_relpath(path: str) -> str`：校验仓库相对路径为 POSIX 格式、非绝对路径、不含 `..`、不指向 `.git` 内部（`.` 仅在显式指向项目根本身时允许）。
- `find_git_root_within(project: Path, target: Path, *, allow_project_root: bool = False) -> Path | None`：从 `target` 向上查找包含 `.git`（目录或 worktree/submodule 文件）的仓库根，遇符号链接拒绝；默认不越过也不退化到父仓 `project` 本身（除非 `allow_project_root=True`）。
- `read_git_remote(repo_root: Path) -> str | None`：通过 `git --no-optional-locks remote get-url origin`（无 `origin` 时回退首个配置的 remote）获取并脱敏远端 URL。
- `resolve_repo_input(project: Path, raw: str) -> dict[str, str | None]`：
  - 若 `raw` 为 Git URL：返回 `{"path": None, "remote": sanitize_remote(raw)}`；
  - 若 `raw` 为本地路径：解析为项目内真实路径，拒绝符号链接越界，定位到具体 Git 仓库根并读取 `origin`，返回 `{"path": rel_posix, "remote": remote}`；若路径不存在或不是独立 Git 仓库，抛出清晰 `ValueError`。
- `match_repo_query(entry: dict, query: str) -> bool`：支持按相对路径（精确匹配）、目录末段仓库名（basename）或规范化 `remote`（完全 URL 或 `host/org/repo`）匹配。
- `check_repo_drift(project: Path, entry: dict) -> str | None`：
  - `path` 不存在 → 返回缺失告警（附带 `remote` 方便迁移重绑）；
  - `path` 存在但非 Git 仓库 → 返回非 Git 仓库告警；
  - `path` 与 `remote` 均存在，且本地实时 `origin` 与记录的 `remote` 规范化后不一致 → 返回漂移告警。

### 2. 配置模型扩展：`config.py`

在 `Config` dataclass 新增 `workspace: dict[str, object]`（默认 `{"requireScope": False, "sharedSpec": [], "scopes": {}}`），支持来自本机/共享/用户配置的逐段合并：

```json
{
  "workspace": {
    "requireScope": false,
    "sharedSpec": ["shared"],
    "scopes": {
      "ai": {
        "spec": ["ai"],
        "repos": ["apps/ai/*"]
      }
    }
  }
}
```

- 校验规则：`requireScope` 必须是布尔值；`sharedSpec` 与 `scopes.<name>.spec` 必须是安全相对路径数组（相对 `cfg.spec`）；`scopes.<name>.repos` 必须是安全相对路径/glob 数组；`scope` 名称遵循安全标识符规则（非空、无斜杠/空白、不为保留字 `unscoped`）。

### 3. 任务元数据、CLI 与推断：`storage.py` / `catalog.py` / `engine.py` / `task.py`

- **`task.json`**：
  - 顶层 `scope: str | None`（已有字段，增加合法性检查）；
  - `meta.fernflow.repos: list[dict[str, str | None]]`（每项仅含 `path` / `remote`，至少一个非空，按规范化标识去重）。
- **自动推断（仅 `task create`）**：
  1. 当当前 `cwd` 位于 `cfg.project` 下的某个嵌套 Git 子仓内，且未显式传 `--repo` 时，自动附带该子仓 `{path, remote}`；
  2. 当未显式传 `--scope`，且已收集到的 `repos` 唯一命中 `workspace.scopes` 中的某个集合时，自动填充该 `scope`；
  3. 若 `workspace.requireScope` 为 `true` 且最终仍无 `scope`，阻止创建并提示可用 scopes。
- **`task update`**：新增 `--scope` / `--clear-scope`（互斥）、`--repo`（可重复，替换列表）/ `--clear-repos`（互斥）。
- **`task list`**：新增 `--scope <name|unscoped>`、`--repo <query>`、`--here`（按当前所在子仓过滤）；`summary()` 补充输出 `scope` 和 `repos`。
- **`task validate`**：
  - 校验 `scope`（若 `workspace.scopes` 非空，不在白名单内报错）与 `repos` 结构/路径安全；
  - 检测每个 `repo` 的本地存在性与 `origin` 漂移，以及 `requireScope: true` 时存量缺失 `scope` 的活跃任务，通过返回结果的 `warnings` 列表清晰上报（不阻断存量迁移）。

### 4. Spec 多仓优化：`spec_ops.py` 与 `context.py`

- **Frontmatter 扩展**：
  - 新增 `repo`（单字符串）、`repos`（字符串数组）、`remote`（字符串，读取时支持脱敏/规范化比对）；
  - `render_frontmatter` 将 `repo`、`repos`、`remote` 排在 `status` 之后、`scope` 之前。
- **`match_specs(cfg, files=..., git_diff=..., repos=..., task_name=...)`**：
  - 收集目标仓库集合：来自 `--repo`、`--task`（读取任务 `repos`），或未传参数且 `cwd` 位于子仓时的当前子仓；
  - 若存在目标子仓且启用 `git_diff` 或未显式传 `files`，到每个本地子仓运行 `git_changed_files(repo_root)`，生成「仓内相对路径」与「工作区相对路径」双口径候选文件；
  - 匹配逻辑：
    - 若 Spec 声明了 `repo`/`repos`/`remote`：首先确认归属仓库匹配；有变更文件时按 `scope` glob（双口径）匹配，若 Spec 未写 `scope` 或仅按 `--repo`/`--task` 做仓库级召回（无具体文件差异）时也按仓库归属直接命中；
    - 无仓库声明的通用 Spec 仍按原逻辑匹配工作区路径。
- **`audit_specs(cfg, ..., repo=..., scope=...)`**：
  - 支持按 `repo` 或 `scope` 过滤待检 Spec；
  - 校验正文反引号代码路径时，若 Spec 声明了唯一本地 `repo`，优先以该子仓目录为基准检查（并兼容工作区全路径）；
  - 新增 `drifted_repos` 报告字段，汇报 Spec 声明的 `repo`/`remote` 路径缺失或远端漂移。
- **`build_context()` 精准召回**：
  - 当任务有 `scope` 或 `repos`（或项目配置了 `workspace.sharedSpec` / `workspace.scopes`）时：
    1. 收集 `workspace.sharedSpec` 对应子目录；
    2. 收集任务 `scope` 与任务 `repos` 命中的 `workspace.scopes` 对应 `spec` 子目录；
    3. 收集所有 Frontmatter `repo`/`repos`/`remote` 命中任务 `repos` 或 Frontmatter `scope` 匹配 `repos[*].path` 的活跃 Spec；
    4. 按作用域集合枚举索引，不再盲扫无关域，也不受全仓 `limit=10` 误截断。
  - 若任务无 `scope` 也无 `repos`（单仓或完全未分类任务），完全沿用既有 `cfg.spec` 扫描逻辑。

## 三、测试与回归计划

- `test_repos.py`（新增）：覆盖 URL 脱敏、SSH/HTTPS 归一化、子仓 Git 根定位、拒绝非 Git 目录、漂移检测。
- `test_multi_repo_tasks.py`（新增）：覆盖 `workspace` 配置、独立单仓 `--repo`、域集合 `--scope` + 自动推导、`cwd` 推断、`list --scope/--repo/--here`、`update` 清理/替换、`validate` 白名单与漂移告警、`context` 精准召回与单仓零回归。
- `test_spec.py`（扩展）：覆盖 Frontmatter `repo`/`repos`/`remote`、`spec match --repo/--task` 读取子仓 diff、`spec audit` 子仓代码路径与 `drifted_repos` 检测。
