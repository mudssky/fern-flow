"""FernSpec 任务元数据：只负责单记录协议和文件写入，不推断工作流状态。"""

from __future__ import annotations

import json
import os
import re
import stat
import tempfile
from datetime import date
from pathlib import Path


def check_name(name: str) -> str:
    """验证任务目录名或引用是跨平台安全的单一路径片段，原样返回。"""
    if (
        not isinstance(name, str)
        or not name
        or name != name.strip()
        or name.startswith(('.', '-'))
        or name.endswith('.')
        or name.casefold() == 'archive'
        or re.search(r'[\x00-\x1f\x7f<>:"/\\|?*]', name)
        or re.fullmatch(r'CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[1-9¹²³]',
                        name.partition('.')[0].rstrip(), re.I)
        or len(name.encode('utf-8')) > 255
    ):
        raise ValueError(f'无效的任务目录名：{name!r}')
    return name


def _text(value: object, key: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f'{key} 必须为非空字符串')
    return value


def _references(values: object, key: str) -> None:
    if not isinstance(values, list):
        raise ValueError(f'{key} 必须是任务目录名数组')
    for name in values:
        check_name(name)
    if len(set(values)) != len(values):
        raise ValueError(f'{key} 含重复引用')


def _validated(record: dict) -> dict:
    if not isinstance(record, dict) or not record:
        raise ValueError('任务记录必须是非空 JSON 对象')
    data = record.copy()
    check_name(data.get('id'))
    if 'name' in data:
        check_name(data['name'])
    _text(data.get('title'), 'title')
    if data.get('status') not in ('planning', 'in_progress', 'completed'):
        raise ValueError(f"未知任务状态 status：{data.get('status')!r}")
    if 'priority' in data and data['priority'] not in ('P0', 'P1', 'P2', 'P3'):
        raise ValueError('priority 必须为 P0 到 P3')
    for key in ('description', 'creator', 'assignee', 'createdAt', 'notes'):
        if key in data and not isinstance(data[key], str):
            raise ValueError(f'{key} 必须为字符串')
    for key in ('dev_type', 'scope', 'package', 'completedAt', 'branch', 'base_branch',
                'worktree_path', 'commit', 'pr_url'):
        if data.get(key) is not None and not isinstance(data[key], str):
            raise ValueError(f'{key} 必须为字符串或 null')
    for key in ('subtasks', 'relatedFiles'):
        values = data.get(key, [])
        if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
            raise ValueError(f'{key} 必须是字符串数组')

    if data.setdefault('parent', None) is not None:
        check_name(data['parent'])
    if data.get('children') is None:
        data['children'] = []
    _references(data['children'], 'children')
    meta = data.get('meta', {})
    if not isinstance(meta, dict) or not isinstance(meta.get('fernspec', {}), dict):
        raise ValueError('meta 和 meta.fernspec 必须为对象')
    _references(meta.get('fernspec', {}).get('depends_on', []), 'meta.fernspec.depends_on')
    return data


def new_task(title: str, slug: str, description: str, *, parent: str | None = None,
             priority: str = 'P2', creator: str = 'fernspec') -> dict:
    """按 Trellis 字段协议创建内存中的规划任务，不读取 Git 或写入文件。"""
    creator = _text(creator, 'creator').strip()
    return _validated({
        'id': slug, 'name': slug, 'title': _text(title, 'title').strip(),
        'description': _text(description, 'description').strip(), 'status': 'planning',
        'dev_type': None, 'scope': None, 'package': None, 'priority': priority,
        'creator': creator, 'assignee': creator, 'createdAt': date.today().isoformat(),
        'completedAt': None, 'branch': None, 'base_branch': None, 'worktree_path': None,
        'commit': None, 'pr_url': None, 'subtasks': [], 'children': [], 'parent': parent,
        'relatedFiles': [], 'notes': '', 'meta': {},
    })


def _task_path(folder: Path) -> Path:
    check_name(folder.name)
    if '..' in folder.parts:
        raise ValueError(f'任务路径包含上级目录：{folder}')
    folder = folder.absolute()
    # 不先 resolve，避免隐藏任务目录或祖先目录中的符号链接。
    for part in (*reversed(folder.parents), folder):
        info = part.lstat()
        if not stat.S_ISDIR(info.st_mode) or getattr(info, 'st_reparse_tag', 0):
            raise ValueError(f'任务路径不允许链接或非目录：{part}')
    path = folder / 'task.json'
    try:
        info = path.lstat()
    except FileNotFoundError:
        return path
    if not stat.S_ISREG(info.st_mode) or getattr(info, 'st_reparse_tag', 0):
        raise ValueError(f'任务文件不允许链接或非普通文件：{path}')
    return path


def _unique_object(pairs: list[tuple[str, object]]) -> dict:
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError('JSON 对象存在重复字段')
    return data


def _decode(raw: bytes, path: Path) -> dict:
    try:
        data = json.loads(raw.decode('utf-8'), object_pairs_hook=_unique_object)
        # 除 NaN、Infinity 外，过大指数也可能被解码成无穷值，不能写回。
        json.dumps(data, allow_nan=False, ensure_ascii=False).encode('utf-8')
        return _validated(data)
    except (ValueError, RecursionError) as exc:
        raise ValueError(f'{path} 任务数据无效：{exc}') from exc


def read_task(folder: Path) -> dict:
    """严格读取任务，保留扩展字段，仅在内存补齐旧版缺省的父子关系。"""
    path = _task_path(folder)
    return _decode(path.read_bytes(), path)


def _replace(path: Path, content: bytes, mode: int | None) -> None:
    temp = tempfile.NamedTemporaryFile(dir=path.parent, prefix='.task-', delete=False)
    try:
        with temp:
            temp.write(content)
        if mode is not None:
            os.chmod(temp.name, mode)
        os.replace(temp.name, path)
    except Exception:
        Path(temp.name).unlink(missing_ok=True)
        raise


def save_tasks(changes: dict[Path, dict]) -> None:
    """在已有目录保存完整任务记录。调用方负责互斥；普通异常按原字节逆序回退。"""
    pending = {}
    originals = {}
    for folder, record in changes.items():
        path = _task_path(folder)
        if path in pending:
            raise ValueError(f'重复的任务文件：{path}')
        try:
            old = path.read_bytes()
        except FileNotFoundError:
            originals[path] = (None, None)
        else:
            _decode(old, path)
            originals[path] = (old, stat.S_IMODE(path.stat().st_mode))
        try:
            text = json.dumps(_validated(record), ensure_ascii=False, allow_nan=False, indent=2)
            pending[path] = (text + '\n').encode('utf-8')
        except (TypeError, ValueError, RecursionError) as exc:
            raise ValueError(f'{path} 待写入的任务数据无效：{exc}') from exc

    # 整批检查完毕才开始替换；回退恢复原始字节，不把旧版数据规范化写回。
    written = []
    try:
        for path, content in pending.items():
            _replace(path, content, originals[path][1])
            written.append(path)
    except Exception as exc:
        failures = []
        for target in reversed(written):
            old, mode = originals[target]
            try:
                if old is None:
                    target.unlink()
                else:
                    _replace(target, old, mode)
            except Exception as rollback_error:
                failures.append(f'{target}: {rollback_error}')
        if failures:
            raise OSError(f'写入 {path} 失败：{exc}；回滚失败：' + '；'.join(failures)) from exc
        raise
