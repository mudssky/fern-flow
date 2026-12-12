"""在共享任务库写入前检查 Trellis 原生约束，不执行其脚本或改动会话。"""

import json
import os
import stat
from pathlib import Path

from config import Config


def _present(path: Path, *, directory: bool = False) -> bool:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    if not expected(info.st_mode) or getattr(info, 'st_reparse_tag', 0):
        raise ValueError(f'无法安全核实 Trellis 路径，拒绝链接或异常类型：{path}')
    return True


def _unique(pairs: list[tuple]) -> dict:
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError('重复的 JSON 字段')
    return data


def _invalid_constant(value: str) -> None:
    raise ValueError(f'非法 JSON 常量：{value}')


def _check_pointer(path: Path, tasks: Path, name: str, *, legacy: bool = False) -> None:
    if not _present(path):
        return
    try:
        text = path.read_text(encoding='utf-8-sig')
        if legacy:
            ref = text.strip()
        else:
            session = json.loads(text, object_pairs_hook=_unique, parse_constant=_invalid_constant)
            if not isinstance(session, dict):
                raise ValueError('会话必须是 JSON 对象')
            ref = session.get('current_task')
        if ref is None or ref == '':
            return
        if not isinstance(ref, str) or not ref.strip() or '\x00' in ref:
            raise ValueError('current_task 不是有效路径')
    except (ValueError, RecursionError) as exc:
        raise ValueError(f'无法核实 Trellis 会话 {path}：{exc}') from exc

    # 旧指针可只存目录名；现代记录一般使用项目相对路径。不可对子串做匹配。
    current = Path(os.path.normpath(ref.strip().replace('\\', '/')))
    if current in (Path(name), Path('tasks') / name, Path('.trellis/tasks') / name, tasks / name):
        raise ValueError(f'请先通过 Trellis 释放关联会话：{path.name}')


def guard(cfg: Config, name: str, action: str, record: dict | None = None) -> None:
    """校验共享库版本、开工清单或归档条件；无法判定时交还原项目工作流。"""
    base = cfg.project / '.trellis'
    if cfg.tasks != base / 'tasks':
        return
    version = base / '.version'
    if _present(version) and version.read_text(encoding='utf-8').strip() != '0.6.17':
        raise ValueError('未验证的 Trellis 模板版本，请使用原项目工作流')
    if action == 'start':
        for kind in ('implement', 'check'):
            manifest = cfg.tasks / name / f'{kind}.jsonl'
            if _present(manifest):
                rows = [json.loads(s) for s in manifest.read_text(encoding='utf-8').splitlines() if s.strip()]
                if not rows or not all(isinstance(row, dict) and all(
                        isinstance(row.get(key), str) and row[key].strip() for key in ('file', 'reason')
                ) for row in rows):
                    raise ValueError(f'先用 Trellis 补充上下文：{manifest}')
    if action != 'archive':
        return
    if record is None:
        raise ValueError('缺少 Trellis 归档元数据')
    branch = (record.get('branch') or '').strip()
    base_branch = (record.get('base_branch') or '').strip()
    if base_branch and (not branch or branch == base_branch):
        raise ValueError('无法核实 branch 与 base_branch 的归档条件，请通过 Trellis 原生流程归档')
    _check_pointer(base / '.current-task', cfg.tasks, name, legacy=True)
    runtime = base / '.runtime'
    sessions = runtime / 'sessions'
    if _present(runtime, directory=True) and _present(sessions, directory=True):
        # 不用 glob：无权限枚举时不能把会话目录当作空目录。
        for path in sessions.iterdir():
            if path.suffix.lower() == '.json':
                _check_pointer(path, cfg.tasks, name)
