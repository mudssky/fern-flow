# 配置与 Trellis 接入

## 先定位，再决定是否配置

运行 `task config current`，读 `project`、`root`、`tasks`、`spec`、`sources`、`warnings`。从调用目录向上找共享或本地配置及数据目录，在用户主目录前停止。子仓可以使用父仓的统一任务库。多处命中须用 `task --project /项目根 config current` 消歧；没有标志则用最近 Git 根或当前目录。显式参数放在动作之前，确认后每次调用沿用同一目标。

无需初始化，也不必创建配置文件。新建共享配置时，复用 `.trellis/` 的项目用 `.trellis/fernflow.json`，独立项目用 `.fernflow/config.json`。首次建项才创建任务目录。路径相对于项目根（不是配置所在目录），不得越界、重叠或指向 Git 内部。普通配置不自动迁移项目资料；用户明确要求停用 Trellis hook 并切到 FernFlow 时，按[迁移指南](migrate-trellis.md)执行。

## 字段来源（从高到低）

1. 单次 `--root`（数据目录）、`--trellis`（接入策略）。
2. `FERNFLOW_ROOT`、`FERNFLOW_TRELLIS`。
3. 本机配置按以下顺序只读取第一个已存在的文件（确认已忽略再保存）：`.agents/fernflow.local.json`、`.trellis/fernflow.local.json`、`.fernflow/config.local.json`。重复本机配置不混合并警告。
4. 共享配置按以下顺序只读取第一个已存在的文件：`.agents/fernflow.json`、`.agents/fernflow/config.json`、`.fernflow.json`、`.trellis/fernflow.json`、`.fernflow/config.json`。重复配置不混合。
5. 用户级 `$XDG_CONFIG_HOME/fernflow/config.json`，默认 `$HOME/.config/fernflow/config.json`；Windows `%APPDATA%/fernflow/config.json`。
6. 项目探测与内置默认。

JSON 按字段覆盖，`paths.tasks` 和 `paths.spec` 独立覆盖根目录推导值。可选 `version` 仅支持数字 1，未知键会警告。`language` 默认 `auto`，由 Agent 按用户与项目语言写正文。不要把凭据写入配置。

## 选择目标

- `ask`（默认）：发现 Trellis 后首次写入前确认，未选时的空列表不代表旧项目没有任务。
- `reuse`：复用已存在的 Trellis，兼容性检查通过后才写入；新项目仍用独立目录。
- `spec-only`：沿用 `.trellis/spec/`，任务独立保存。
- `ignore`：使用独立数据，不取消仓库规则。若同时存在两个任务库，不仅凭全局偏好写入。

例如某项目仅复用规范并指定文档语言：

```json
{"version": 1, "trellis": "spec-only", "language": "zh-CN"}
```

- **显式路径覆盖**：可用 `{"root":".trellis"}` 明确共用已有数据，或用 `{"paths":{"spec":"docs/rules"}}` 引用独立工程文档。切换前核实旧任务和生效路径，冲突先询问，不为同一任务建两份。
- **单流程边界**：只兼容 Trellis 数据，不代替原生开工、分支、上下文和活跃会话检查；选用 FernFlow 后只走这一套流程。
- **冲突即停**：若项目强制其他流程、版本不兼容或任务仍被会话占用，说明具体冲突并停止相应写入；绝不改会话指针，也不另开任务库绕过。

## 收尾策略

可省略的默认值：

```json
{
  "collaborative": {"commit": true, "updateSpec": "ask"},
  "autonomous": {"commit": true, "updateSpec": "auto"},
  "archive": {"commit": true}
}
```

- `commit` 必须是布尔值，独立控制协作工作、全自主工作及归档记录的[本地提交](commits.md)。关闭提交不跳过规范复核。
- `updateSpec` 仅支持 `ask` / `auto`，用于控制有候选时的[写入策略](update-spec.md)；只对 `collaborative`、`autonomous` 有效，`archive` 不接受此字段。例：让全自主也先确认只需设置 `{"autonomous":{"updateSpec":"ask"}}`。
- 组内未知字段或非法值报错。本机、共享、用户、默认逐字段取值，`task config current` 在 `sources` 以 `autonomous.updateSpec` 等标明来源。配置不能切换模式或扩大授权，本次明确要求优先。

## 一次配置

用户要求配置时，先展示解析来源，确认存储策略、语言、规范路径及收尾偏好。个人偏好写用户层。项目已有共享配置时，原位维护当前生效的文件，不另建或迁移；没有共享配置且确需覆盖默认值时，才在任务库所在的数据目录新建共享配置。先预览差异并获准；备份已有文件、保留无关字段、原子替换。重跑 `task config current` 与 `task list`，报告实际来源、跳过项和限制。无差异不创建文件。
