# 可配置的分支推送策略与一键 task push

## Goal

为 FernFlow 增加可配置的分支推送策略（`push`）与确定性的一键执行命令 `task push`：
1. 默认策略为 `feature-only`：主分支、远端默认分支（`origin/HEAD`）、受保护分支及 detached HEAD 不自动推送；个人/需求分支在本地提交完成后可直接安全推送（首次自动设置 upstream），顺滑衔接 PR 与 `verify.ci`；
2. Agent 调用一次 `task push` 即可由脚本完成策略判定与执行：命中允许规则直接执行普通推送并返回成功回执；命中保护或关闭规则则不推送，并返回结构化的原因与下一步操作指引（如提示保持本地或向用户确认）。

## Requirements

1. **配置支持（`config.py`，逐字段合并，支持本机/共享/用户级配置）**：
   - 新增顶层配置块 `push`：
     - `mode`：`feature-only`（默认）| `off` | `all`
     - `protectedBranches`：分支 glob 数组，默认 `["main", "master"]`
     - `remote`：默认推送远端名，默认 `"origin"`
     - `setUpstream`：布尔值，首次推送分支时是否加 `-u`，默认 `true`
   - 在 `task config current` 及 `sources` 中清晰展示各字段生效值与来源。
2. **确定性一键命令 `task push`（新增 `push_ops.py` + `task.py` 接入）**：
   - 支持选项：
     - `--repo <path>`：可选，多仓场景下显式指定要评估/推送的子仓路径（省略时默认针对 `cfg.project`）；
     - `--remote <name>`：单次覆盖推送远端；
     - `--dry-run`：仅输出策略判定与将执行的动作，不实际执行 `git push`；
     - `--push` / `--no-push`（互斥单次覆盖）：`--no-push` 强制跳过；`--push` 仅在用户本次显式授权时允许突破 `off` 或受保护分支限制（仍严禁 `--force` / `--tags`）。
   - 判定与执行行为：
     - 自动检测当前分支、是否 detached HEAD、远端 `remote` 是否存在、`<remote>/HEAD` 指向的默认分支（即使未写入 `protectedBranches` 也视为受保护分支）；
     - 命中拦截/关闭策略（`mode == "off"`、受保护分支、默认分支、detached HEAD、无对应 remote、单次 `--no-push`）：**不执行推送**，以退出码 0 返回结构化 JSON（包含 `status: "blocked" | "disabled"`、`reason`、`branch`、`protected_by`、`next_action`、`message`），明确告知 Agent 下一步该怎么做；
     - 命中允许策略（且非 `--dry-run`）：直接执行普通安全 `git push`（若无 upstream 且 `setUpstream=true` 则带 `-u`），返回 `status: "pushed"` 或 `status: "up_to_date"`、`branch`、`remote`、`commit`、`upstream_set`、`next_action: "none"`；
     - 实际推送报错（如非 fast-forward 被拒、网络/鉴权失败）：返回非零退出码并给出清晰错误信息，绝不自动 `--force`。
3. **安全硬红线**：
   - 任何模式下均禁止自动 `--force`、`--force-with-lease`、`--tags` 或删除远端分支；
   - 保持 `task commit` 职责纯洁（只做本地提交，不偷偷顺带推送）；推送通过独立的 `task push` 显式调用。
4. **文档与测试**：
   - 更新 `SKILL.md`、`references/commits.md`、`references/configuration.md`、`references/finish.md`；
   - 补齐覆盖配置解析、受保护分支/默认分支拦截、需求分支自动推送、已有 upstream/首次 `-u`、`--dry-run`、`--no-push`/`--push` 覆盖、非 fast-forward 失败及多仓 `--repo` 推送的单元测试。

## Acceptance Criteria

- [x] `config.py` 正确解析并校验 `push` 配置，默认值 `mode: "feature-only"`、`protectedBranches: ["main", "master"]`、`remote: "origin"`、`setUpstream: true`，`task config current` 显示来源。
- [x] 在 `main`、`master`、远端默认分支（如 `trunk`）、命中 `protectedBranches` glob（如 `release/*`）或 detached HEAD 上运行 `task push` 时，不推送并返回明确的 `blocked` 状态和 `next_action` 指引。
- [x] 在普通需求分支（如 `feat/xxx`）上运行 `task push` 时，直接安全推送至远端并返回 `pushed`（再次运行无新提交时返回 `up_to_date`）。
- [x] `push.mode = "off"` 或 `--no-push` 时返回 `disabled`，不执行任何远程写入；`--dry-run` 返回 `preview`，不执行任何远程写入。
- [x] 远端存在分叉（非 fast-forward）时拒绝强推并清晰报错。
- [x] 全部单元测试与 `scripts` 测试通过。

## Delivery & Verification

- **交付文件**：
  - 新增 `skills/fern-flow/scripts/push_ops.py`（确定性分支保护/默认分支判定与一键安全推送）
  - 更新 `skills/fern-flow/scripts/config.py`、`task.py` 与 `scripts/pack.py`
  - 更新 `skills/fern-flow/SKILL.md`、`references/commits.md`、`references/configuration.md`、`references/finish.md`
  - 新增 `skills/fern-flow/tests/test_push.py`
- **验证证据**：
  - `python3 -B -m unittest discover -s skills/fern-flow/tests -p 'test_push.py' -v` → 4 passed
  - `python3 -B -m unittest discover -s skills/fern-flow/tests -q` → 143 passed (4 skipped)
  - `python3 -B -m unittest discover -s scripts -v` → 12 passed
- **规范**：已有覆盖 — 本仓未启用独立 `.fernflow/spec/`，推送策略与远程操作边界已同步写入 `skills/fern-flow/SKILL.md`、`references/commits.md`、`references/configuration.md` 与 `references/finish.md`。
