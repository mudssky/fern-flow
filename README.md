# FernFlow

FernFlow 为编程 Agent 提供轻量的任务工作流。你可以记录需求、拆分任务、继续上一轮工作，并在验收后归档。任务与规范默认保存在各项目的 `.fernflow/` 目录。

## 项目安装

准备 Python 3.10+ 和带有 npx 的 Node.js。在项目根运行以下命令。

```sh
npx fern-flow@latest install
python3 -B .agents/skills/fern-flow/scripts/task.py list
```

Windows 可将 `python3` 换为 `py -3`。安装器写入项目的 `.agents/skills/fern-flow/`，无需创建 package.json。使用支持此目录的 Agent 打开项目，尝试“用 FernFlow 列出当前任务”。执行任务只需 Python 标准库。

在 monorepo 或 Git 子模块中，用 `install --project /path/to/project` 明确选择安装位置。任务库可单独通过 `task.py --project /path/to/project list` 指定。不要让两套工作流同时写入同一任务库。

## 检查与更新

```sh
npx fern-flow@latest check
npx fern-flow@latest update
npx fern-flow@latest auto-update on
npx fern-flow@latest auto-update off
```

受管副本每天首次运行任务命令时访问 registry.npmjs.org 检查版本，默认仅提示。日常检查使用已安装的 Python 脚本，无需执行 npx。只读查询不会替换文件，网络故障不会阻止任务命令。

自动更新开关按本机用户和项目安装路径保存。开启后，在创建、修改、关联、归档或恢复任务成功退出后尝试换版，下次调用生效。只自动升级同一主版本的稳定版，0.x 还要求次版本相同。多人共享同一工作目录时建议保留手动更新。

需要升级或回退到指定版本时使用 `update --version X.Y.Z`，将版本号换成目标稳定版。成功回退会关闭自动更新。以上命令默认使用当前目录，可加 `--project /path/to/project`。

已有旧版时也可直接执行 `npx fern-flow@latest install`。它使用当前 npm 包升级，重复安装同一版本只会补齐缺失的备份忽略规则，不替换技能或生成备份。回退请用 `update --version`。`update` 从公共 registry 获取目标版本。

手动 `install` 和 `update` 会识别完整匹配的历史 FernFlow 副本。`check` 对这类未记录版本的副本返回 `legacy`。无法识别的目录、本地修改及链接均不会被覆盖。与当前安装包完全一致的未受管副本仍可用 `install --adopt` 接管。

实际换版时，旧技能副本保存在安装项目的 `.fernflow/.fern-flow.backup-<时间戳>/`，手动命令返回 `backup` 路径。即使任务库复用 Trellis，备份位置也不变。安装和换版会在 `.fernflow/.gitignore` 中补齐 `/.fern-flow.backup-*/`，建议提交这份忽略文件。该规则不影响 `tasks/archive/`、规范或项目配置。

旧版内置更新器首次换版时仍可能把备份留在 `.agents/.fern-flow.backup-<时间戳>/`。不会自动迁移或删除这些目录；若仍保留旧备份，请继续在项目根 `.gitignore` 中忽略 `/.agents/.fern-flow.backup-*/`。

## 可选的 npm 依赖模式

已使用 npm 管理依赖的项目也可选用以下方式。每个项目只选一种安装方式。

```sh
npm install --save-dev fern-flow skills
npx skills sync
npm outdated fern-flow
```

这种方式由包管理器和项目锁文件控制版本。升级依赖后按需重新运行 `npx skills sync`，不要用副本更新命令替换依赖链接。

## 许可

MIT，完整条款见包内 `LICENSE`。
