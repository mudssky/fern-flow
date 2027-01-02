"""只处理显式选定的本地提交；任务状态和目录移动由独立命令管理。"""

import os
import stat
import subprocess
from pathlib import Path

from archive import check_complete
from attribution import (
    DEFAULT_EMAIL_DOMAIN,
    DEFAULT_TRAILER_KEY,
    append_trailers,
    detect_host_and_model,
    format_attribution_trailers,
    merge_contributors,
    parse_model_input,
)
from catalog import Catalog
from config import Config
from relations import delivered
from storage import VALID_NON_DELIVERY_RESOLUTIONS, format_close_trailer, is_link
from trellis_guard import guard


def _git(root: Path, *args: str) -> str:
    result = subprocess.run(['git', '--literal-pathspecs', '--no-optional-locks', *args],
                            cwd=root, capture_output=True, stdin=subprocess.DEVNULL)
    if result.returncode:
        detail = os.fsdecode(result.stderr or result.stdout).strip()
        raise ValueError(f'git {args[0]} 失败（{result.returncode}）：{detail}')
    return os.fsdecode(result.stdout)


def _file(root: Path, path: Path) -> str:
    """只允许仓库内的单个文件或已删除文件，不跨链接、目录或子仓。"""
    if (path.anchor or not path.parts or '..' in path.parts
            or any(part.casefold() == '.git' for part in path.parts)):
        raise ValueError(f'需要仓内相对文件路径：{path}')
    target = root / path
    try:
        info = target.lstat()
    except FileNotFoundError:
        info = None
    if info is not None and (is_link(info) or not stat.S_ISREG(info.st_mode)):
        raise ValueError(f'拒绝目录、链接或特殊文件：{path}')
    for parent in path.parents:
        if not parent.parts:
            continue
        parent_path = root / parent
        try:
            parent_info = parent_path.lstat()
        except FileNotFoundError:
            parent_info = None
        if parent_info is not None and is_link(parent_info):
            raise ValueError(f'拒绝目录链接：{path}')
        if (parent_path / '.git').exists():
            raise ValueError(f'请在子仓单独处理：{path}')
    return path.as_posix()


def _closed_without_delivery(record: dict) -> bool:
    """判断归档任务是否为合法的取消、替代或暂缓结局。"""
    meta = record.get('meta', {}).get('fernflow', {})
    reason = meta.get('reason')
    return (record.get('status') == 'completed'
            and meta.get('resolution') in VALID_NON_DELIVERY_RESOLUTIONS
            and isinstance(reason, str) and bool(reason.strip()))


def _scope(cfg: Config, args) -> tuple[list[str], list[dict]]:
    guard(cfg, '', 'check')
    db = Catalog(cfg.tasks, project=cfg.project)
    if args.kind == 'archive':
        if args.file:
            raise ValueError('归档提交仅允许按任务选择，不能附加文件')
        paths = []
        records: list[dict] = []
        for query in args.task:
            # 唯一短 slug 直接由 Catalog.select 消歧放行，重名时由 select 明确要求完整目录名。
            name = db.select(query, history=True)
            record = db.records[name]
            old = cfg.tasks / name
            try:
                old.lstat()
            except FileNotFoundError:
                pass
            else:
                raise ValueError(f'任务目录仍在活跃区，不是唯一归档：{name}')
            if delivered(record):
                check_complete(db.paths[name])
            elif not _closed_without_delivery(record):
                raise ValueError(f'不是合法的正常交付或取消/替代/暂缓归档：{name}')
            # 旧目录可能从未入库；仅按 Git 实际差异提交，不能盲加不存在的路径。
            paths.extend(p.relative_to(cfg.project).as_posix() for p in (old, db.paths[name]))
            records.append(record)
        return paths, records
    if len(args.task) != 1 or not args.file:
        raise ValueError('每次工作提交需要一个已开工任务和明确的 --file 清单')
    name = db.select(args.task[0])
    record = db.records[name]
    if record['status'] == 'planning':
        raise ValueError(
            f'任务尚未进入实施态，请先开工：{name}（若仅需提交未归档的立项/方案文档，请直接按项目原生 Git 流程提交）'
        )
    paths = [_file(cfg.project, Path(value)) for value in args.file]
    if any((cfg.project / path).is_relative_to(cfg.tasks) for path in paths):
        raise ValueError(
            '工作提交不能夹带任务目录；若确需单独提交未归档的立项或进度文档，请直接按项目原生 Git 流程提交（勿与业务代码混提）'
        )
    return paths, [record]


def _ignored_hits_scope(ignored_path: str, scope: list[str], *, archive: bool) -> bool:
    """判断 git status --ignored 输出的忽略路径是否真正命中待提交目标。"""
    norm = ignored_path.rstrip('/')
    if not norm:
        return False
    is_dir = ignored_path.endswith('/')
    for target in scope:
        clean_target = target.rstrip('/')
        if target == ignored_path or clean_target == norm:
            return True
        if is_dir and clean_target.startswith(norm + '/'):
            return True
        if archive and clean_target and norm.startswith(clean_target + '/'):
            return True
    return False


def _changes(root: Path, scope: list[str], archive: bool) -> dict[str, str]:
    # 固定机器可读格式；关闭重命名检测，避免路径成对出现或越过已审查的范围。
    raw = _git(root, 'status', '--porcelain=v1', '-z', '--no-renames', '--ignored',
               '--untracked-files=all', '--', *scope)
    changes = {}
    for row in raw.split('\0'):
        if not row:
            continue
        code, path = row[:2], row[3:]
        if code == '!!':
            if not _ignored_hits_scope(path, scope, archive=archive):
                continue
            raise ValueError(f'目标被 Git 忽略，未提交：{path}')
        if code not in ('??', ' M', ' D', ' A'):
            raise ValueError(f'目标已有暂存、冲突或类型变化，请先核对：{path}')
        if not archive and path not in scope:
            raise ValueError(f'文件范围不明确：{path}')
        changes[_file(root, Path(path))] = code
    # 子模块被移除后磁盘上已无 .git，仍须检查索引中的 gitlink 类型。
    if any(code == ' D' for code in changes.values()):
        entries = _git(root, 'ls-files', '--stage', '-z', '--', *scope)
        if any(row.startswith('160000 ') for row in entries.split('\0')):
            raise ValueError('不得在任务交付中顺带删除子仓指针')
    for path in scope:
        if not archive and path not in changes and not (root / path).is_file():
            raise ValueError(f'文件不存在且未跟踪：{path}')
    return changes


def _resolve_commit_attribution(
    cfg: Config,
    args,
    records: list[dict],
    message: str,
) -> tuple[str, dict[str, object] | None]:
    """按配置与 --model 参数解析多模型署名并追加标准 Git trailer；关闭时返回 (message, None)。"""
    attr_cfg = cfg.attribution
    cfg_mode = str(attr_cfg.get('mode', 'off'))
    explicit_models = list(getattr(args, 'model', None) or [])
    if getattr(args, 'no_attribution', False):
        if cfg_mode != 'off' or explicit_models:
            return message, {'mode': cfg_mode, 'status': 'skipped', 'contributors': [], 'trailers': []}
        return message, None
    if cfg_mode == 'off' and not explicit_models:
        return message, None

    effective_mode = cfg_mode if cfg_mode != 'off' else 'trailer'
    detected = detect_host_and_model(cwd=cfg.project)
    if explicit_models:
        contributors = merge_contributors(
            [],
            [parse_model_input(item, default_host=detected.get('host', '')) for item in explicit_models],
        )
    else:
        recorded: list[dict[str, str]] = []
        for rec in records:
            raw_list = rec.get('meta', {}).get('fernflow', {}).get('contributors', [])
            if isinstance(raw_list, list):
                recorded.extend(raw_list)
        live: list[dict[str, str]] = []
        if detected.get('model'):
            entry: dict[str, str] = {'model': detected['model']}
            if detected.get('host'):
                entry['host'] = detected['host']
            live.append(entry)
        contributors = merge_contributors(recorded, live)

    if not contributors:
        return message, {'mode': effective_mode, 'status': 'unavailable', 'contributors': [], 'trailers': []}

    trailers = format_attribution_trailers(
        contributors,
        mode=effective_mode,
        trailer_key=str(attr_cfg.get('trailerKey', DEFAULT_TRAILER_KEY)),
        include_host=bool(attr_cfg.get('includeHost', True)),
        email_domain=str(attr_cfg.get('emailDomain', DEFAULT_EMAIL_DOMAIN)),
    )
    final_message, added = append_trailers(message, trailers)
    status = 'applied' if added else 'already_present'
    return final_message, {
        'mode': effective_mode,
        'status': status,
        'contributors': contributors,
        'trailers': added,
    }


def commit(cfg: Config, args) -> dict:
    """按模式和单次覆盖预览或提交；不推送，不恢复索引，不隐式更改任务。"""
    enabled = cfg.commits[args.kind] if args.override is None else args.override
    source = cfg.sources[f'{args.kind}.commit'] if args.override is None else 'override'
    result: dict[str, object] = {'kind': args.kind, 'source': source, 'paths': []}
    if args.kind != 'archive' and len(args.task) == 1:
        try:
            _db = Catalog(cfg.tasks, project=cfg.project)
            _tname = _db.select(args.task[0])
            _trailer = format_close_trailer(
                _db.records[_tname].get('meta', {}).get('fernflow', {}).get('external_ref')
            )
            if _trailer:
                result['suggested_trailers'] = [_trailer]
        except ValueError:
            pass
    if not enabled:
        return dict(result, status='disabled')
    if not args.message.strip():
        raise ValueError('提交说明不能为空')
    if any(key in os.environ for key in ('GIT_DIR', 'GIT_WORK_TREE', 'GIT_INDEX_FILE')):
        raise ValueError('Git 目录或索引被覆盖，无法确认提交边界')
    root = cfg.project
    if Path(_git(root, 'rev-parse', '--show-toplevel').rstrip('\n')).resolve() != root:
        raise ValueError('项目不是 Git 仓库根，请核对 --project')
    scope, records = _scope(cfg, args)
    changes = _changes(root, scope, args.kind == 'archive')
    if not changes:
        return dict(result, status='unchanged')
    result['paths'] = sorted(changes)
    final_message, attr_info = _resolve_commit_attribution(cfg, args, records, args.message)
    if attr_info is not None:
        result['attribution'] = attr_info
    if not args.apply:
        return dict(result, status='preview')
    # --only 排除他人的暂存。新文件只登记意向；钩子拒绝后保留意向，复核后可重试。
    new = [path for path, code in changes.items() if code == '??']
    if new:
        _git(root, 'add', '--intent-to-add', '--', *new)
    _git(root, 'commit', '--only', '-m', final_message, '--', *result['paths'])
    return dict(result, status='committed', commit=_git(root, 'rev-parse', 'HEAD').strip())
