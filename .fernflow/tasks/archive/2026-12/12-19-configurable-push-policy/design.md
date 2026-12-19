# Design: 可配置分支推送策略与一键 task push

## 一、设计原则

1. **一次调用、明确决策**：Agent 在提交完成后只需调用 `task push`，脚本负责确定性判断「能不能推」：
   - 允许 → 直接执行安全推送并返回 `pushed` / `up_to_date`；
   - 不允许 → 返回 `blocked` / `disabled` 及明确的 `reason` 与 `next_action`，不让 Agent 靠猜。
2. **默认安全、按需放行**：
   - 默认 `mode: "feature-only"`，兼顾效率（需求分支免确认直推，顺滑触发 PR/CI）与安全（主分支、远端默认分支、受保护分支、detached HEAD 一律拦截）；
   - 任何配置与覆盖下都只做普通 fast-forward 推送，绝不执行 `--force`、`--tags` 或删远端分支。
3. **不耦合 `task commit`**：本地提交与远端推送职责解耦，避免修改既有 `task commit` 契约与现有测试。

## 二、模块划分

1. **`config.py`**：
   - 新增 `_PUSH_MODES = ("off", "feature-only", "all")` 与 `_PUSH_DEFAULTS = {"mode": "feature-only", "protectedBranches": ["main", "master"], "remote": "origin", "setUpstream": True}`；
   - `Config` 新增 `push: dict[str, object]`，支持本机/共享/用户级逐字段覆盖并写入 `sources["push.*"]`。
2. **新增 `push_ops.py`**：
   - `match_branch_pattern(branch: str, pattern: str) -> bool`：支持 `*`/`?`/`**` 通配匹配分支名（复用 `spec_ops.glob_match`）。
   - `_detect_default_branch(repo: Path, remote: str) -> str | None`：通过 `git symbolic-ref --quiet --short refs/remotes/<remote>/HEAD` 识别远端默认分支名（去掉 `<remote>/` 前缀）。
   - `run_push(cfg: Config, *, repo: str | None = None, remote: str | None = None, dry_run: bool = False, override: bool | None = None) -> dict`：
     - 解析目标 Git 仓库根（默认 `cfg.project`，传入 `--repo` 时复用 `repos.py` 安全定位子仓根）；
     - 检查是否 Git 仓、当前分支（`symbolic-ref --quiet --short HEAD`；空则 detached HEAD）、远端是否存在；
     - 结合 `cfg.push`、`override`（`--push`/`--no-push`）、`protectedBranches` 及远端默认分支判定决策；
     - 拦截时返回结构化结果：
       ```json
       {
         "status": "blocked",
         "reason": "protected_branch",
         "branch": "main",
         "remote": "origin",
         "mode": "feature-only",
         "protected_by": "main",
         "next_action": "keep_local_or_ask_user",
         "message": "当前分支 main 受保护（命中规则 main），未自动推送；请保持本地交付或在用户明确授权后使用 --push 推送"
       }
       ```
     - 允许时：
       - 检查当前是否已有 upstream（`rev-parse --abbrev-ref --symbolic-full-name @{u}`）；
       - 检查 `HEAD` 与远端目标分支是否已同步（已有 upstream 且 `rev-list --count @{u}..HEAD == 0` 时直接返回 `up_to_date`）；
       - `--dry-run` 返回 `status: "preview"` 及拟执行命令（不推送）；
       - 否则执行 `git push [-u] <remote> HEAD:refs/heads/<branch>`（不使用 `--force`），成功返回 `status: "pushed"`、`commit`、`upstream_set`、`next_action: "none"`。
3. **`task.py`**：
   - 新增 `push` 子命令：`--repo`、`--remote`、`--dry-run`、互斥 `--push` / `--no-push`。

## 三、测试计划

- `test_push.py`（新增）：用临时本地 bare remote Git 仓库端到端验证：
  - `config` 默认值、字段覆盖、非法配置拒绝；
  - `main` / `master` / `release/*` / 自定义远端默认分支（如 `trunk`） / detached HEAD 拦截返回 `blocked` 与明确 `next_action`；
  - 需求分支 `feat/demo` 首次自动 `-u` 推送成功返回 `pushed`，重复调用返回 `up_to_date`；
  - `mode: "off"` 与 `--no-push` 返回 `disabled`；`--dry-run` 返回 `preview` 且远端无提交；
  - 用户显式 `--push` 可推送受保护分支或突破 `off`；
  - 远端领先导致 non-fast-forward 时安全失败、绝不强推；
  - 多仓场景下 `--repo apps/sub` 精准推送子仓。
