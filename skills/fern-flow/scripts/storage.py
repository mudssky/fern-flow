"""FernFlow 任务元数据：只负责单记录协议和文件写入，不推断工作流状态。"""

from __future__ import annotations

import json
import os
import re
import stat
import tempfile
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

UPGRADE_BACKUP_DIR_NAME = '.backup'
UPGRADE_BACKUP_ENTRY_PREFIX = 'fern-flow-'
UPGRADE_BACKUP_PREFIX = '.fern-flow.backup-'
RUNTIME_DIR_NAME = '.runtime'
ARCHIVE_MONTH_RE = re.compile(r'[0-9]{4}-(?:0[1-9]|1[0-2])')
TASK_DIR_RE = re.compile(r'(?:0[1-9]|1[0-2])-(?:0[1-9]|[12][0-9]|3[01])-(.+)')
_FENCE_RE = re.compile(r'`{3,}|~{3,}')
VALID_PROVIDERS = ('github', 'gitlab', 'gitea', 'generic')
VALID_REF_KINDS = ('issue', 'epic', 'milestone')
VALID_CHECKPOINTS = ('review', 'none')
VALID_STATUSES = ('planning', 'in_progress', 'review', 'blocked', 'completed')
VALID_NON_DELIVERY_RESOLUTIONS = ('cancelled', 'superseded', 'deferred')
_DRIVE_PREFIX_RE = re.compile(r'^[A-Za-z]:')
_DEFAULT_FORBIDDEN_WRITE_PREFIXES = ('.fernflow', '.trellis')


def validate_write_scope_pattern(
    raw: object,
    *,
    forbidden_prefixes: tuple[str, ...] = _DEFAULT_FORBIDDEN_WRITE_PREFIXES,
) -> str:
    """校验并规范化单条任务写边界（相对项目根的 POSIX 路径或 glob），拒绝越界与任务元数据目录。"""
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError('write_scope 条目必须为非空字符串')
    text = raw.strip().replace('\\', '/')
    if '\x00' in text:
        raise ValueError(f'write_scope 包含非法空字符：{raw!r}')
    if text.startswith('/') or _DRIVE_PREFIX_RE.match(text):
        raise ValueError(f'write_scope 必须是相对项目根的路径或 glob，不能为绝对路径：{raw!r}')
    while text.startswith('./'):
        text = text[2:]
    text = re.sub(r'/+', '/', text).rstrip('/')
    if not text or text == '.':
        raise ValueError(f'write_scope 不能为空或当前目录 .：{raw!r}')
    parts = text.split('/')
    if any(part in ('', '.', '..') for part in parts):
        raise ValueError(f'write_scope 不能包含 .. 或非法路径段：{raw!r}')
    if any(part.casefold() == '.git' for part in parts):
        raise ValueError(f'write_scope 不能指向 .git 内部：{raw!r}')
    lowered_parts = [part.casefold() for part in parts]
    for prefix in forbidden_prefixes:
        clean_prefix = prefix.strip('/').replace('\\', '/').casefold()
        if not clean_prefix:
            continue
        pref_parts = clean_prefix.split('/')
        if lowered_parts[:len(pref_parts)] == pref_parts:
            raise ValueError(f'write_scope 不能指向任务或工作流元数据目录（{prefix}）：{raw!r}')
    return '/'.join(parts)


def normalize_write_scope(
    values: object,
    *,
    forbidden_prefixes: tuple[str, ...] = _DEFAULT_FORBIDDEN_WRITE_PREFIXES,
) -> list[str]:
    """校验并去重保序规范化任务 write_scope 数组。"""
    if not isinstance(values, list):
        raise ValueError('meta.fernflow.write_scope 必须是字符串数组')
    result: list[str] = []
    seen: set[str] = set()
    for item in values:
        norm = validate_write_scope_pattern(item, forbidden_prefixes=forbidden_prefixes)
        if norm not in seen:
            seen.add(norm)
            result.append(norm)
    return result


def validate_branch_name(raw: object, *, field: str = 'branch') -> str:
    """校验并规范化 Git 分支名，拒绝空白、控制字符与非法 ref 语法。"""
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError(f'{field} 必须为非空字符串')
    name = raw.strip()
    if (
        any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in name)
        or name.startswith(('-', '/', '.'))
        or name.endswith(('/', '.', '.lock'))
        or '..' in name
        or '//' in name
        or '@{' in name
        or name == '@'
        or any(ch in name for ch in ('~', '^', ':', '?', '*', '[', '\\'))
    ):
        raise ValueError(f'无效的 {field} 分支名：{raw!r}')
    return name


def validate_pr_url(raw: object) -> str:
    """校验并规范化 PR/MR 链接，仅允许无内嵌凭据的 http/https URL。"""
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError('pr_url 必须为非空字符串')
    text = raw.strip()
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in text):
        raise ValueError(f'无效的 pr_url（不能包含空白或控制字符）：{raw!r}')
    parsed = urlsplit(text)
    if parsed.scheme.lower() not in ('http', 'https') or not parsed.hostname:
        raise ValueError(f'pr_url 必须是有效的 http/https URL：{raw!r}')
    if parsed.username is not None or parsed.password is not None:
        raise ValueError('pr_url 不能包含内嵌用户名或密码凭据')
    return text


def validate_worktree_path(raw: object) -> str:
    """校验并规范化任务关联的 worktree_path，拒绝空串、控制字符与 .git 内部路径。"""
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError('worktree_path 必须为非空字符串')
    text = raw.strip()
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        raise ValueError(f'worktree_path 不能包含控制字符或换行：{raw!r}')
    norm = text.replace('\\', '/').rstrip('/')
    if not norm or norm == '.':
        raise ValueError(f'worktree_path 不能为当前目录 .：{raw!r}')
    parts = [part for part in norm.split('/') if part]
    if any(part.casefold() == '.git' for part in parts):
        raise ValueError(f'worktree_path 不能指向 .git 内部：{raw!r}')
    return text


def validate_external_ref(raw: object, *, label: str = 'external_ref') -> dict[str, object]:
    """校验并规范化单个外部追踪器引用对象（Issue / Epic / Milestone）。"""
    if not isinstance(raw, dict):
        raise ValueError(f'{label} 必须为 JSON 对象')
    allowed = {'provider', 'kind', 'ref', 'url', 'close_on_merge'}
    extra = sorted(set(raw) - allowed)
    if extra:
        raise ValueError(f'{label} 包含未知字段：{", ".join(extra)}')
    provider = raw.get('provider')
    if not isinstance(provider, str) or provider not in VALID_PROVIDERS:
        raise ValueError(f'{label}.provider 必须为 {", ".join(VALID_PROVIDERS)} 之一')
    kind = raw.get('kind')
    if not isinstance(kind, str) or kind not in VALID_REF_KINDS:
        raise ValueError(f'{label}.kind 必须为 {", ".join(VALID_REF_KINDS)} 之一')
    ref = raw.get('ref')
    if not isinstance(ref, str) or not ref.strip():
        raise ValueError(f'{label}.ref 必须为非空字符串')
    result: dict[str, object] = {
        'provider': provider,
        'kind': kind,
        'ref': ref.strip(),
    }
    url = raw.get('url')
    if url is not None:
        if not isinstance(url, str) or not url.strip() or any(ch.isspace() for ch in url.strip()):
            raise ValueError(f'{label}.url 必须为不含空白的非空字符串')
        result['url'] = url.strip()
    close_on_merge = raw.get('close_on_merge')
    if close_on_merge is not None:
        if not isinstance(close_on_merge, bool):
            raise ValueError(f'{label}.close_on_merge 必须为布尔值')
        result['close_on_merge'] = close_on_merge
    elif kind == 'issue':
        result['close_on_merge'] = True
    return result


def format_close_trailer(external_ref: object) -> str | None:
    """根据外部引用生成 Git/PR 原生关单或关联标记（Closes/Refs）。"""
    if not isinstance(external_ref, dict):
        return None
    ref = external_ref.get('ref')
    kind = external_ref.get('kind')
    if not isinstance(ref, str) or not ref.strip():
        return None
    if kind == 'issue' and external_ref.get('close_on_merge', True) is not False:
        return f'Closes {ref.strip()}'
    return f'Refs {ref.strip()}'


def is_link(info: os.stat_result) -> bool:
    """判断 lstat 结果是否为符号链接或 Windows 重解析点。"""
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, 'st_reparse_tag', 0))


def step_fence(stripped: str, fence: str) -> tuple[str, bool]:
    """推进 Markdown 代码围栏状态；返回 (新围栏, 当前行是否位于围栏边界或围栏内)。"""
    if fence:
        if stripped.startswith(fence) and not stripped.strip(fence[0]):
            return '', True
        return fence, True
    opening = _FENCE_RE.match(stripped)
    if opening:
        return opening[0], True
    return '', False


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
    if data.get('status') not in VALID_STATUSES:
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
        raw_parent = data['parent']
        try:
            check_name(raw_parent)
        except ValueError as exc:
            if isinstance(raw_parent, str) and any(ch in raw_parent for ch in (':', '/', '\\')):
                raise ValueError(
                    f'{exc}（parent 仅支持同仓任务目录名，不支持跨仓路径；跨仓关联请记入 notes 或 prd.md）'
                ) from exc
            raise
    if data.get('children') is None:
        data['children'] = []
    _references(data['children'], 'children')
    meta = data.get('meta', {})
    if not isinstance(meta, dict) or not isinstance(meta.get('fernflow', {}), dict):
        raise ValueError('meta 和 meta.fernflow 必须为对象')
    ff_meta = meta.get('fernflow', {})
    _references(ff_meta.get('depends_on', []), 'meta.fernflow.depends_on')
    if 'write_scope' in ff_meta:
        ff_meta['write_scope'] = normalize_write_scope(ff_meta['write_scope'])
    if 'repos' in ff_meta:
        raw_repos = ff_meta['repos']
        if not isinstance(raw_repos, list):
            raise ValueError('meta.fernflow.repos 必须是仓库对象数组')
        from repos import dedupe_repos
        ff_meta['repos'] = dedupe_repos(raw_repos)
    for key in ('roadmap', 'milestone'):
        val = ff_meta.get(key)
        if val is not None:
            check_name(val)
    cp = ff_meta.get('checkpoint')
    if cp is not None and cp not in VALID_CHECKPOINTS:
        raise ValueError(f'meta.fernflow.checkpoint 必须为 {", ".join(VALID_CHECKPOINTS)} 或 null')
    ext_ref = ff_meta.get('external_ref')
    if ext_ref is not None:
        ff_meta['external_ref'] = validate_external_ref(ext_ref, label='meta.fernflow.external_ref')
    hold_reason = ff_meta.get('hold_reason')
    if hold_reason is not None and (not isinstance(hold_reason, str) or not hold_reason.strip()):
        raise ValueError('meta.fernflow.hold_reason 必须为非空字符串或 null')
    if 'contributors' in ff_meta:
        raw_contributors = ff_meta['contributors']
        if not isinstance(raw_contributors, list):
            raise ValueError('meta.fernflow.contributors 必须是贡献者对象数组')
        from attribution import merge_contributors
        ff_meta['contributors'] = merge_contributors([], raw_contributors)
    return data


def validate_record(record: dict) -> dict:
    """校验并返回规范化后的单条任务记录（供迁移导入等模块复用协议检查）。"""
    return _validated(record)


def new_task(title: str, slug: str, description: str, *, parent: str | None = None,
             priority: str = 'P2', creator: str = 'fernflow',
             scope: str | None = None,
             repos: list[dict[str, str | None]] | None = None,
             write_scope: list[str] | None = None,
             branch: str | None = None,
             base_branch: str | None = None,
             worktree_path: str | None = None,
             pr_url: str | None = None,
             external_ref: dict[str, object] | None = None,
             roadmap: str | None = None,
             milestone: str | None = None,
             checkpoint: str | None = None,
             contributors: list[dict[str, str]] | None = None) -> dict:
    """按 Trellis 字段协议创建内存中的规划任务，不读取 Git 或写入文件。"""
    creator = _text(creator, 'creator').strip()
    meta: dict[str, object] = {}
    ff: dict[str, object] = {}
    if repos:
        ff['repos'] = repos
    if write_scope:
        ff['write_scope'] = write_scope
    if external_ref is not None:
        ff['external_ref'] = external_ref
    if roadmap is not None:
        ff['roadmap'] = roadmap
    if milestone is not None:
        ff['milestone'] = milestone
    if checkpoint is not None:
        ff['checkpoint'] = checkpoint
    if contributors:
        ff['contributors'] = contributors
    if ff:
        meta['fernflow'] = ff
    return _validated({
        'id': slug, 'name': slug, 'title': _text(title, 'title').strip(),
        'description': _text(description, 'description').strip(), 'status': 'planning',
        'dev_type': None, 'scope': scope, 'package': None, 'priority': priority,
        'creator': creator, 'assignee': creator, 'createdAt': date.today().isoformat(),
        'completedAt': None, 'branch': branch, 'base_branch': base_branch, 'worktree_path': worktree_path,
        'commit': None, 'pr_url': pr_url, 'subtasks': [], 'children': [], 'parent': parent,
        'relatedFiles': [], 'notes': '', 'meta': meta,
    })


def _task_path(folder: Path) -> Path:
    check_name(folder.name)
    if '..' in folder.parts:
        raise ValueError(f'任务路径包含上级目录：{folder}')
    folder = folder.absolute()
    # 不先 resolve，避免隐藏任务目录或祖先目录中的符号链接。
    for part in (*reversed(folder.parents), folder):
        info = part.lstat()
        if not stat.S_ISDIR(info.st_mode) or is_link(info):
            raise ValueError(f'任务路径不允许链接或非目录：{part}')
    path = folder / 'task.json'
    try:
        info = path.lstat()
    except FileNotFoundError:
        return path
    if not stat.S_ISREG(info.st_mode) or is_link(info):
        raise ValueError(f'任务文件不允许链接或非普通文件：{path}')
    return path


def _unique_object(pairs: list[tuple[str, object]]) -> dict:
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError('JSON 对象存在重复字段')
    return data


def _invalid_constant(value: str) -> None:
    raise ValueError(f'非法 JSON 常量：{value}')


def load_strict_json(text: str) -> object:
    """严格解析 JSON，拒绝重复键与 NaN/Infinity 等非标准常量。"""
    return json.loads(text, object_pairs_hook=_unique_object, parse_constant=_invalid_constant)


def _decode(raw: bytes, path: Path) -> dict:
    try:
        data = load_strict_json(raw.decode('utf-8'))
        # 除 NaN、Infinity 外，过大指数也可能被解码成无穷值，不能写回。
        json.dumps(data, allow_nan=False, ensure_ascii=False).encode('utf-8')
        return _validated(data)
    except (ValueError, RecursionError) as exc:
        raise ValueError(f'{path} 任务数据无效：{exc}') from exc


def read_task(folder: Path) -> dict:
    """严格读取任务，保留扩展字段，仅在内存补齐旧版缺省的父子关系。"""
    path = _task_path(folder)
    return _decode(path.read_bytes(), path)


def atomic_replace(path: Path, content: bytes, mode: int | None = None) -> None:
    """在同一目录通过临时文件原子替换目标文件，失败时清理临时文件。"""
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


_replace = atomic_replace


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
