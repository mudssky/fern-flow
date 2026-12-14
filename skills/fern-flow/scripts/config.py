"""FernFlow 配置发现；所有入口只读，不创建项目或数据目录。"""

import os
from dataclasses import asdict, dataclass
from pathlib import Path

from storage import is_link, load_strict_json


TRELLIS_CONFIG = ".trellis/fernflow.json"
SHARED_CONFIGS = (".agents/fernflow.json", ".agents/fernflow/config.json",
                  ".fernflow.json", TRELLIS_CONFIG, ".fernflow/config.json")
_SHARED = SHARED_CONFIGS
_LOCAL = (".agents/fernflow.local.json", ".trellis/fernflow.local.json", ".fernflow/config.local.json")
COMMIT_GROUPS = ("collaborative", "autonomous", "archive")
_SPEC_DEFAULTS = {"collaborative": "ask", "autonomous": "auto"}
_POLICIES = ("ask", "reuse", "spec-only", "ignore")


@dataclass
class Config:
    """生效配置，路径均为绝对路径；sources 标明各字段的来源。"""

    project: Path
    root: Path
    tasks: Path
    spec: Path
    trellis: str
    language: str
    commits: dict[str, bool]
    update_spec: dict[str, str]
    sources: dict[str, str]
    warnings: list[str]

    def as_dict(self) -> dict:
        """返回可直接序列化为 JSON 的配置快照。"""
        result = asdict(self)
        for key, enabled in result.pop("commits").items():
            result[key] = {"commit": enabled}
        for mode, policy in result.pop("update_spec").items():
            result[mode]["updateSpec"] = policy
        return {k: str(v) if isinstance(v, Path) else v for k, v in result.items()}


def _user_config() -> Path:
    if os.name == "nt":
        base = os.environ.get("APPDATA") or Path.home() / "AppData/Roaming"
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / "fernflow/config.json"


def _has_trellis(project: Path) -> bool:
    base = project / ".trellis"
    return ((base / "tasks").is_dir() or (base / "spec").is_dir()
            or (base / ".version").is_file() or (project / TRELLIS_CONFIG).is_file())


def _discover(cwd: Path) -> Path:
    home = Path.home().resolve()
    git_root = None
    found = None
    for directory in (cwd, *cwd.parents):
        if directory == home:
            break
        if git_root is None and (directory / ".git").exists():
            git_root = directory
        # 子仓的 Git 边界不一定是父仓统一管理任务的边界。
        if ((directory / ".fernflow").exists() or _has_trellis(directory)
                or any((directory / key).exists() for key in (*_LOCAL, *_SHARED))):
            if found is not None:
                raise ValueError(f"发现多个项目 {found}、{directory}，请用 --project 指定")
            found = directory
    if cwd == home:
        raise ValueError("不能将用户主目录作为项目，请用 --project 指定")
    return found or git_root or cwd


def _inside(project: Path, value: str, *, write: bool = False) -> Path:
    path = Path(value)
    if path.anchor or ".." in path.parts or not path.parts:
        raise ValueError(f"路径必须是项目内的相对路径：{value}")
    # 先核对原始路径，再 resolve；否则仓内链接会掩盖 Trellis 数据源的身份。
    if write:
        part = project
        for segment in path.parts:
            part /= segment
            try:
                info = part.lstat()
            except FileNotFoundError:
                break
            if is_link(info):
                raise ValueError(f'拒绝通过目录链接写入：{part}')
    try:
        target = (project / path).resolve()
    except RuntimeError as exc:
        raise ValueError(f"符号链接循环：{value}") from exc
    if project not in target.parents:
        raise ValueError(f"路径超出项目范围：{value}")
    return target


def _read(path: Path, warnings: list[str]) -> dict[str, str | bool]:
    try:
        data = load_strict_json(path.read_text(encoding="utf-8-sig"))
    except (ValueError, RecursionError) as exc:
        raise ValueError(f"无法解析配置 {path}：{exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("paths", {}), dict):
        raise ValueError(f"配置及 paths 必须是 JSON 对象：{path}")
    if data.get("version", 1) != 1:
        raise ValueError(f"不支持的配置版本：{path}")
    paths = data.get("paths", {})
    unknown = data.keys() - {"version", "root", "language", "trellis", "paths", *COMMIT_GROUPS}
    unknown.update(f"paths.{key}" for key in paths.keys() - {"tasks", "spec"})
    if unknown:
        warnings.append(f"{path} 忽略未知字段：{', '.join(sorted(unknown))}")
    values = {k: data[k] for k in ("root", "language", "trellis") if k in data}
    values.update({k: paths[k] for k in ("tasks", "spec") if k in paths})
    for group in COMMIT_GROUPS:
        options = data.get(group, {})
        allowed = {"commit", "updateSpec"} if group in _SPEC_DEFAULTS else {"commit"}
        if not isinstance(options, dict) or options.keys() - allowed:
            raise ValueError(f"{path} 的 {group} 必须是仅支持 {', '.join(sorted(allowed))} 的 JSON 对象")
        values.update({f"{group}.{key}": value for key, value in options.items()})
    return values


def resolve(cwd: Path, *, project: Path | None = None, root: str | None = None,
            trellis: str | None = None, write: bool = False) -> Config:
    """从 cwd 或指定项目解析配置。write 只检查写入前置条件，绝不落盘。"""
    explicit = project is not None
    try:
        base = (cwd / project if project is not None else cwd).resolve(strict=True)
    except RuntimeError as exc:
        raise ValueError("项目路径存在符号链接循环") from exc
    if not base.is_dir():
        raise NotADirectoryError(str(base))
    project = base if explicit else _discover(base)
    warnings: list[str] = []
    values = {"trellis": "ask", "language": "auto"}
    sources = {"project": "--project" if explicit else "discovery",
               "trellis": "default", "language": "default"}

    commits = dict.fromkeys(COMMIT_GROUPS, True)
    update_spec = _SPEC_DEFAULTS.copy()
    sources.update({f"{group}.commit": "default" for group in commits})
    sources.update({f"{mode}.updateSpec": "default" for mode in update_spec})

    def apply(fields: dict, source: str) -> None:
        for key, value in fields.items():
            if key.endswith(".commit"):
                if not isinstance(value, bool):
                    raise ValueError(f"{source} 的 {key} 必须是布尔值")
                commits[key.removesuffix(".commit")] = value
            elif key.endswith(".updateSpec"):
                if value not in ("ask", "auto"):
                    raise ValueError(f"{source} 的 {key} 必须是 ask 或 auto")
                update_spec[key.removesuffix(".updateSpec")] = value
            else:
                if not isinstance(value, str) or not value.strip():
                    raise ValueError(f"{source} 的 {key} 必须是非空字符串")
                if key == "trellis" and value not in _POLICIES:
                    raise ValueError(f"{source} 的 trellis 策略无效：{value}")
                values[key] = value
            sources[key] = source

    shared = [k for k in _SHARED if (project / k).exists() or (project / k).is_symlink()]
    if len(shared) > 1:
        warnings.append(f"使用 {shared[0]}，忽略重复配置：{', '.join(shared[1:])}")
    local = [k for k in _LOCAL if (project / k).exists() or (project / k).is_symlink()]
    if len(local) > 1:
        warnings.append(f"使用 {local[0]}，忽略重复本机配置：{', '.join(local[1:])}")
    user = _user_config()
    if user.exists() or user.is_symlink():
        apply(_read(user, warnings), str(user))
    for key in (*shared[:1], *local[:1]):
        path = _inside(project, key)
        apply(_read(path, warnings), str(path))
    for key, arg in (("root", root), ("trellis", trellis)):
        env = f"FERNFLOW_{key.upper()}"
        if env in os.environ:
            apply({key: os.environ[env]}, env)
        if arg is not None:
            apply({key: arg}, f"--{key}")

    policy = values["trellis"]
    existing = _has_trellis(project)
    # 两套任务同时存在时，全局偏好不足以代表本项目的数据源选择。
    dual = (project / ".fernflow/tasks").is_dir() and (project / ".trellis/tasks").is_dir()
    chosen = any(sources.get(k) not in (None, "default", str(user))
                 for k in ("root", "tasks", "trellis"))
    if (dual and not chosen) or (existing and policy == "ask" and "root" not in values):
        message = "发现已有 .trellis，请先通过 --trellis 选择接入策略或用 --root 指定数据目录"
        if write:
            raise ValueError(message)
        warnings.append(message)
    if "root" not in values:
        if existing and policy == "reuse":
            apply({"root": ".trellis"}, sources["trellis"])
        else:
            apply({"root": ".fernflow"}, "default")
    if existing and policy == "spec-only" and "spec" not in values:
        apply({"spec": ".trellis/spec"}, sources["trellis"])

    # 即使没有路径覆盖，也要检查 tasks、spec 自身是否为指向项目外的链接。
    dirs = {}
    for key in ("root", "tasks", "spec"):
        path = _inside(project, values.get(key, f"{values['root']}/{key}"), write=write)
        if path.exists() and not path.is_dir():
            raise NotADirectoryError(str(path))
        dirs[key] = path
        sources.setdefault(key, sources["root"])
    tasks, spec = dirs["tasks"], dirs["spec"]
    if any(part.casefold() == '.git' for path in dirs.values() for part in path.parts):
        raise ValueError('不能将 Git 内部目录作为数据源')
    if write and any(part.casefold() == '.trellis' for part in tasks.parts):
        if tasks != project / '.trellis/tasks' or any(part.casefold() == '.trellis' for part in project.parts):
            raise ValueError('任务写入只支持当前项目的 .trellis/tasks，请用 --project 选择对应仓库')
    if tasks.is_relative_to(project / '.trellis'):
        if policy in ('ignore', 'spec-only') or tasks != project / '.trellis/tasks':
            raise ValueError('任务路径与 Trellis 接入策略冲突，请检查 root 和 paths.tasks')
    if tasks.is_relative_to(spec) or spec.is_relative_to(tasks):
        raise ValueError(f"任务和规范目录不可重叠：{tasks}、{spec}")
    return Config(project, dirs["root"], tasks, spec, policy, values["language"],
                  commits, update_spec, sources, warnings)
