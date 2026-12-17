# FernFlow 升级备份跟随生效数据根目录并默认防止误提交

## Goal

参照 Trellis 的工作目录级 .gitignore，将成功换版后的旧副本保存到 FernFlow 实际生效的数据根目录下并默认忽略，保留任务归档可追踪性和升级失败恢复能力。

## Current behavior

- 本任务和安装器均由 FernFlow 独立仓维护。改动源码，不直接修改项目内已安装的技能副本或外部注册表。
- `skills/fern-flow/scripts/distribution.py::_stage` 成功换版后将旧技能留在 `.agents/.fern-flow.backup-<时间戳>`。README 要求各项目手工忽略，新接入项目容易漏配。Trellis 用 `.trellis/.gitignore` 在工作目录内忽略 `.backup-*`。
- 区分换版成功后的持久备份、中断恢复用的 `.agents/skills/.fern-flow.backup` 和正式的任务归档。仅第一项改变保存位置。

## Proposed change

- 按最终确认的范围，保留原文件名，改存 `<root>/.fern-flow.backup-<时间戳>/`，由可提交的 `<root>/.gitignore` 使用根锚定目录规则 `/.fern-flow.backup-*/` 忽略。首次安装建立规则，已有项目换版前幂等补齐，保留用户规则、注释和换行，不要求改项目根 `.gitignore`。
- 复用现有配置解析：默认 `.fernflow/`，复用 Trellis 时为 `.trellis/`，显式配置的自定义 root 同样生效。不以 paths.tasks 或 paths.spec 推断根目录。保持原中转目录和失败回滚流程，拒绝链接逃逸、路径冲突；无法安全落盘时不留下半升级状态。
- 同步本仓 README 和安装器测试。说明旧版内置更新器首次换版可能仍按旧路径写入；不自动移动、删除历史备份或修改 Git 索引。不忽略 `tasks/archive/`、任务正文、规范、项目配置或迁移记录。

## Acceptance Criteria

- [x] 验证默认、复用 Trellis、用户配置的嵌套数据根目录及本次调用的覆盖；备份与忽略文件同属生效 root，不额外创建默认目录。
- [x] 在临时 Git 项目验证首次安装、已有自定义忽略规则的项目升级及重复安装：规则不重复、不覆盖用户内容，无换版不生成备份。
- [x] 手动 install 换版、update 和自动更新成功后，旧副本可核对、报告的路径准确。用 `git check-ignore -v`、`git status --untracked-files=all` 和 `git add --dry-run .` 验证备份内容不会误入提交，正常任务归档、规范与配置仍可追踪。
- [x] 覆盖复用 Trellis、嵌套安装、符号链接、冲突与写入失败；原安装可用，中断恢复和旧备份不受损。
- [x] 在仓库根目录跑两组 unittest（`python3 -B -m unittest discover -s skills/fern-flow/tests -v` 和 `python3 -B -m unittest discover -s scripts -v`），用本地打包的两个版本复验升级路径。按后续授权发布 npm，不升级实际项目。

## Verification

- 首轮 `cbc4f27` 已覆盖 Git 忽略、冲突与失败回滚，但将目录固定为 `.fernflow`。用户澄清后重新验收：安装与换版复用配置解析器的生效 `root`，支持默认目录、Trellis 复用以及用户、项目、环境和单次参数覆盖。自动换版沿用任务参数，跨项目借用脚本时不自动切换副本。
- Trellis 接入策略未决时允许先安装以便执行迁移，不预设数据目录；实际换版前须明确策略。保留原技能目录旁中断恢复机制，不迁移历史备份。已验证链接逃逸、安装目录重叠、备份重名及写入失败不会丢失旧副本。
- 在三个临时 Git 项目使用公共 npm 0.2.0 升级到本地 0.2.1 候选包；旧版及忽略文件分别位于 `.fernflow/`、`.trellis/`、`docs/process/`，后两者未生成额外的默认目录。核对 `git check-ignore -v`、`git add --dry-run .` 和同版本重装。集成测试另覆盖 `git status -uall`、正常任务归档/规范/配置仍可提交，以及 CRLF 和原始自定义规则保留。
- 133 项工作流测试（含 4 项真实 Trellis CLI 互操作）与 5 项离线打包测试全部通过。两个本地测试包验证自动升级、手动回退及指定目录再次升级。仅有安装器忽略文件与备份的子目录不会遮蔽父仓任务库。
- 规范：无需新增 — 本仓无匹配规范；已在 README、配置参考和测试中记录根目录选择与安全边界。
