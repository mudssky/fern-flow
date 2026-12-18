# 完善 FernFlow 开源发布流程：更新日志、GitHub Releases 与 Skills 安装验证

## Goal

以 CHANGELOG.md 为唯一版本说明来源，保留 npm 官方安装升级渠道，自动同步 GitHub Release 和可校验的离线包，补齐历史发布与 README 使用指引，验证原生 Skills 安装路径。

## Current behavior

- 公共 npm 的稳定版为 0.1.0～0.1.3、0.2.0、0.2.1。独立仓有 `v0.2.0`、`v0.2.1` 标签，建项时无 GitHub Release，也没有根目录 CHANGELOG。
- `.github/workflows/release.yml` 已在稳定标签触发测试、`scripts/pack.py --check-tag` 和 npm OIDC 发布。打包器与受管更新器严格校验包内容；不要为分发说明随意扩展运行文件白名单。

## Scope

1. **更新日志**：根目录采用 Keep a Changelog 风格，维护 `Unreleased` 和按版本倒序的日期、用户可见变化、兼容性及必要迁移说明。按 npm 发布时间、实际包与提交核实稳定版历史；不把预发布占位包当稳定版，也不为缺失的历史标签猜测提交。
2. **自动发布**：复用现有工作流。发布前校验标签、包版本及唯一且非空的对应日志段；npm 成功后用该段生成 GitHub Release，附同一份 `.tgz` 和 `SHA256SUMS`。仅创建 Release 的步骤或作业获得所需写权限，保留 npm OIDC 与 provenance。支持 npm 已成功后单独重试 GitHub 部分，不覆盖不一致的资产。
3. **补发历史**：只针对已有 `v0.2.0`、`v0.2.1`，从公共 npm 取对应原始 tarball，校验 registry 完整性后生成 SHA-256；使用已核实的历史说明，不移动标签、不重新发布 npm、不让旧版本成为 Latest。远程补发需另行授权。
4. **Skills 兼容**：在隔离 HOME 与临时项目验证 `npx skills add mudssky/fern-flow --skill fern-flow` 的发现、安装形态与只读任务调用。区分原生 Skills 管理与 npm 受管安装的检查、更新及回退边界；CLI 安装成功不能等同于 skills.sh 已收录。
5. **README**：增加版本、CI、npm、许可证徽章与更新日志、GitHub Releases 入口；明确推荐安装方式、替代方式和离线包校验步骤。npm 页面使用可访问的绝对链接。

不引入 Changesets、semantic-release 或额外包管理渠道；不修改其他仓库、用户全局技能或现有项目安装。

## Acceptance Criteria

- [x] 6 个稳定版历史条目可追溯；测试覆盖准确提取单版、缺失、空白、重复及版本不匹配时在发布前停止。
- [x] 本地跑两组 unittest 和带标签校验的离线打包，演练生成说明、校验和及失败重试；验证发布包与现有更新器兼容。
- [x] 在隔离项目记录原生 Skills 命令、实际结果及限制，核对 README 徽章、链接、安装与更新说明。
- [x] 经授权后核验两条历史 GitHub Release 的标签指向、正文和附件摘要与 npm 原包一致，npm 版本不变。
- [ ] 在下一次获授权的正式发版核对 Actions、npm provenance、GitHub Release 和下载校验；未实发前区分本地演练与线上验收，不为测试单独发版。

## Verification

在独立仓根目录运行 `python3 -B -m unittest discover -s skills/fern-flow/tests -v`、`python3 -B -m unittest discover -s scripts -v`，以及 `python3 -B scripts/pack.py --check-tag v<版本> <临时目录>`。另用隔离的 Git、npm、Skills 环境验证安装，远程写入前先预览标签、说明与附件清单。

### 2026-12-17 本地检查点

- 以 npm registry 的 time、6 份按 dist.integrity 验证的稳定包及仓库记录核对变更，排除 0.0.0-stage。6 段说明可独立提取；两条历史补发说明与当前日志一致。
- 指定 FERNFLOW_TRELLIS_SCRIPTS 运行主套件 133 项通过，scripts 套件 11 项通过。actionlint v1.7.9 和 git diff --check 通过。模拟 GitHub 草稿上传中断、断点补齐、已发布重试、冲突拒绝和 Latest 保护；这些测试不写 GitHub。
- 在临时目录用 release.py prepare v0.2.1 调用带标签校验的打包器，SHA-256 通过。按 README 使用 npm 离线全新安装成功，并从 npm 0.2.0 原包安装后调用受管更新器升级到本地候选，确认版本和数据根备份。候选仅用于演练，禁止上传作历史附件。
- 在隔离 HOME、Git、XDG、npm cache 的临时项目中禁用遥测，运行 `npx --yes skills@1.11.0 add mudssky/fern-flow --skill fern-flow --agent codex --yes`。发现 1 个技能，项目下生成 .agents/skills/fern-flow 和 skills-lock.json，无受管 .fern-flow.json；运行 `python3 -B .agents/skills/fern-flow/scripts/task.py list` 返回空列表。不代表 skills.sh 已收录。
- README 四个徽章均返回 200 SVG，CI、许可证、Releases 页面返回 200。CHANGELOG 链接待推送后复查（当前 404）；npm 网页对 curl 返回 403，公共 registry 已确认包名与 latest=0.2.1。
- `task spec match --git-diff` 未匹配现有规范。发版维护步骤集中在 .github/RELEASING.md，不另建重复规范。

### 历史补发清单

已核对远端标签。dist-release/history 下两份 npm 原包通过 registry SHA-512 及 SHA256SUMS 校验，逐版附件为对应 tgz 和 SHA256SUMS，notes.md 仅用作正文。

| 标签 | 远端提交 | tgz SHA-256 |
| --- | --- | --- |
| v0.2.0 | `61084ed411d9edc89d4b78487ec47dc1fcc7e52c` | `5ad83de187b39728ff9a768bf6413277364aeb1c164731d5ace8b26bdb71693c` |
| v0.2.1 | `e5e221cf0eb20eefe350c86a8f50c2a8c3dd98ca` | `e906e7b1de46fa445ff166d84202f933deaf58e0cc9bead5adff517043e34f92` |

### 2026-12-17 线上补发验收

- 已推送 93761ad、5648330，main 的 CI 49968282220、49968665741 均通过。CHANGELOG.md 网页返回 200，远端 blob 与本地一致。
- v0.2.0 首次创建草稿后立即查询未匹配，停下核对确认标题、说明无误，重试补齐附件。增加写后有限等待及回归测试（scripts 共 12 项通过），仅重读不重写；v0.2.1 成功。
- [v0.2.0](https://github.com/mudssky/fern-flow/releases/tag/v0.2.0) 和 [v0.2.1](https://github.com/mudssky/fern-flow/releases/tag/v0.2.1) 均已公开。复查标签 SHA 和正文，逐版下载两个附件，与本地经 registry 校验的历史文件逐字节相同，API digest 与 sha256sum -c 通过。Latest 指向 v0.2.1，npm latest 仍为 0.2.1，未推新标签、未重复发布 npm。
- 尚待下次获授权的正式版本验证新标签工作流及 provenance；本次补发不代替该验收。
