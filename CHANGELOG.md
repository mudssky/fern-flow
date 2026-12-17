# 更新日志

按 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/) 组织用户可见的变化。日期采用 npm 稳定版发布时间（UTC），版本号链接到对应的公开包。

## [Unreleased]

### 新增

- 提供稳定版更新日志、离线包校验步骤和原生 Skills CLI 安装说明。

## [0.2.1] - 2026-12-17

### 变更

- 升级或回退时，旧技能副本保存在生效数据根的 `.fern-flow.backup-<时间戳>/`。默认使用 `.fernflow/`，复用 Trellis 时使用 `.trellis/`，也支持自定义目录。安装器在同一目录补齐 Git 忽略规则，不影响正常任务归档。
- `install` 和 `update` 支持单次指定 `--root` 或 `--trellis`。跨项目借用技能时跳过自动换版。

### 修复

- 仅含安装器忽略文件和升级备份的子目录不再遮蔽父仓的任务库。

### 升级提示

- 建议提交数据根下的 `.gitignore`。旧版更新器仍可能把首次换版备份留在 `.agents/`，历史备份不会自动迁移或删除。

## [0.2.0] - 2026-12-16

### 新增

- `task.py verify` 可按项目配置执行验证命令、记录证据，并检查业务文件在验收后是否变化。支持等待远程 CI 结果。
- 增加独立审查阶段、`stageHooks` 和多任务并行批次规划。
- 规范支持按改动范围匹配、只读体检和归档。

### 升级提示

- 0.x 系列不会自动跨次版本换版。从 0.1.x 升级请手动运行 `npx fern-flow@latest install`。

## [0.1.3] - 2026-12-16

### 修复

- 明确推送、打标签和发布的授权边界，继续同一任务时沿用已确认的执行范围；普通“继续”不会扩大权限。

## [0.1.2] - 2026-12-14

### 变更

- 手动安装和更新可识别与已知历史快照完全一致的旧副本。实际换版保留带时间戳的备份并返回路径；本地修改不会被直接覆盖。

## [0.1.1] - 2026-12-14

### 修复

- 复用 Trellis 任务库时，新建的共享配置随任务库保存在 `.trellis/fernflow.json`，避免另建独立配置目录。

## [0.1.0] - 2026-12-14

### 新增

- 首个 npm 稳定版，支持按项目安装技能、检查版本、手动升级与回退。每日版本检查默认仅提示，自动升级需要显式开启。
- 提供任务规划、父子关系、验收与归档，支持复用 Trellis 数据和迁移恢复。

[Unreleased]: https://github.com/mudssky/fern-flow/compare/v0.2.1...main
[0.2.1]: https://www.npmjs.com/package/fern-flow/v/0.2.1
[0.2.0]: https://www.npmjs.com/package/fern-flow/v/0.2.0
[0.1.3]: https://www.npmjs.com/package/fern-flow/v/0.1.3
[0.1.2]: https://www.npmjs.com/package/fern-flow/v/0.1.2
[0.1.1]: https://www.npmjs.com/package/fern-flow/v/0.1.1
[0.1.0]: https://www.npmjs.com/package/fern-flow/v/0.1.0
