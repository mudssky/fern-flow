"""任务变更：先确定唯一目标并校验关系，只在显式命令中触碰任务数据。"""

import re
import stat
import subprocess
from contextlib import contextmanager
from datetime import date
from pathlib import Path

import archive
import relations
from attribution import detect_host_and_model, merge_contributors, parse_model_input
from catalog import Catalog
from config import Config, feedback_hint
from repos import (dedupe_repos, detect_cwd_repo, infer_scope_from_repos,
                   resolve_repo_input, validate_scope_name)
from storage import (
    TASK_DIR_RE,
    VALID_NON_DELIVERY_RESOLUTIONS,
    check_name,
    is_link,
    new_task,
    normalize_write_scope,
    save_tasks,
    validate_branch_name,
    validate_pr_url,
    validate_worktree_path,
)
from trellis_guard import guard


def _collect_contributors(
    cfg: Config,
    args,
    *,
    auto_probe: bool,
) -> list[dict[str, str]]:
    """解析显式 --model 参数或按 attribution 配置自动探测当前宿主与模型。"""
    raw_models = list(getattr(args, 'model', None) or [])
    detected = detect_host_and_model(cwd=cfg.project) if (auto_probe or raw_models) else {'model': '', 'host': ''}
    if raw_models:
        parsed = [parse_model_input(item, default_host=detected.get('host', '')) for item in raw_models]
        return merge_contributors([], parsed)
    if auto_probe and str(cfg.attribution.get('mode', 'off')) != 'off' and detected.get('model'):
        entry: dict[str, str] = {'model': detected['model']}
        if detected.get('host'):
            entry['host'] = detected['host']
        return [entry]
    return []


def _cleanup_empty_ff_meta(record: dict) -> None:
    """清理空的 meta.fernflow 壳，避免污染 Trellis 兼容记录。"""
    meta = record.get('meta')
    if isinstance(meta, dict):
        ff = meta.get('fernflow')
        if isinstance(ff, dict) and not ff:
            meta.pop('fernflow', None)


def _merge_record_contributors(record: dict, additions: list[dict[str, str]]) -> None:
    """将新贡献者合并去重写入 task.json 的 meta.fernflow.contributors。"""
    if not additions:
        return
    ff_meta = record.setdefault('meta', {}).setdefault('fernflow', {})
    existing = ff_meta.get('contributors') if isinstance(ff_meta.get('contributors'), list) else []
    merged = merge_contributors(existing, additions)
    if merged:
        ff_meta['contributors'] = merged


@contextmanager
def writing(tasks: Path, *, create: bool):
    """串行化同一任务库内的 FernFlow 写操作，绝不抢占残留锁。"""
    if create:
        tasks.mkdir(parents=True, exist_ok=True)
    marker = tasks / '.fernflow-write.lock'
    try:
        marker.mkdir()
    except FileExistsError as exc:
        raise ValueError(f'写入被锁定，请确认没有其他写入并检查未完成变更：{marker}') from exc
    try:
        yield
    finally:
        marker.rmdir()


def _require_task(folder: Path) -> None:
    # 自定义任务根可能指向源码目录。仅有同名 JSON 不能证明目录归任务引擎管理。
    if not TASK_DIR_RE.fullmatch(folder.name):
        raise ValueError(f'任务目录名必须为 MM-DD-名称：{folder}')
    doc = folder / 'prd.md'
    info = doc.lstat()
    if not stat.S_ISREG(info.st_mode) or is_link(info):
        raise ValueError(f'任务必须包含非链接的普通 prd.md：{folder}')


def _save_links(db: Catalog, args, name: str, *, create: bool):
    current = db.records[name]
    parent = current['parent']
    if args.parent:
        parent = db.select(args.parent)
    elif not create and args.detach:
        parent = None
    required = relations.deps(current)
    if args.depends_on:
        # 前置任务可以已经归档；载入它的完整引用链再校验。
        required = [db.select(d, either=True) for d in args.depends_on]
        if any(d in db.archived for d in required):
            db.load_history()
    elif not create and args.clear_deps:
        required = []
    changes = relations.relink(db.records, db.archived, name, parent=parent, depends_on=required)
    if current['status'] == 'in_progress':
        # 变更前置项不能令已开工任务绕过启动时的依赖检查。
        relations.ready(db.records | changes, name, finishing=False)
    # 新建关联、重挂、解除都可能改写父级，落盘前同时核实新旧父任务。
    for key in changes:
        if key != name:
            _require_task(db.paths[key])
    folder = db.tasks / name
    if create:
        folder.mkdir()
        try:
            with (folder / 'prd.md').open('x', encoding='utf-8') as doc:
                doc.write(f"# {current['title']}\n\n## Goal\n\n{current['description']}\n")
            save_tasks({db.tasks / k: v for k, v in changes.items()})
        except Exception:
            # 只撤销本次创建的文件，不递归删除任何未知资料。
            if not (folder / 'task.json').exists():
                (folder / 'prd.md').unlink(missing_ok=True)
                folder.rmdir()
            raise
    else:
        save_tasks({db.tasks / k: v for k, v in changes.items()})
    db.records.update(changes)


def _forbidden_write_prefixes(cfg: Config) -> tuple[str, ...]:
    """返回当前项目禁止写入的任务与工作流元数据目录前缀集合。"""
    prefixes = ['.fernflow', '.trellis']
    project_root = cfg.project.resolve()
    for path in (cfg.root, cfg.tasks):
        try:
            rel = path.resolve().relative_to(project_root).as_posix().strip('/')
        except ValueError:
            continue
        if rel and rel not in prefixes:
            prefixes.append(rel)
    return tuple(prefixes)


def _validate_scope_against_config(cfg: Config, scope: str) -> str:
    clean = validate_scope_name(scope)
    configured = cfg.workspace.get('scopes', {}) if isinstance(cfg.workspace, dict) else {}
    if configured and clean not in configured:
        choices = ', '.join(sorted(configured))
        raise ValueError(f'未知 scope：{clean}（可用：{choices}）')
    return clean


def _create(cfg: Config, db: Catalog, args) -> str:
    from_issue = getattr(args, 'from_issue', None)
    raw_ext_ref = getattr(args, 'external_ref', None)
    no_close = bool(getattr(args, 'no_close_on_merge', False))
    checkpoint = getattr(args, 'checkpoint', None)
    if from_issue and raw_ext_ref:
        raise ValueError('--from-issue 与 --external-ref 不能同时指定')

    title = args.title
    description = args.description
    external_ref = None
    if from_issue:
        from roadmap import fetch_external_issue
        fetched = fetch_external_issue(
            from_issue,
            cwd=cfg.project,
            close_on_merge=False if no_close else None,
        )
        title = title or str(fetched['title'])
        description = description or str(fetched['description'])
        external_ref = fetched['external_ref']
    elif raw_ext_ref:
        from roadmap import parse_external_ref_input
        external_ref = parse_external_ref_input(
            raw_ext_ref,
            default_kind='issue',
            close_on_merge=False if no_close else None,
        )

    if not title or not str(title).strip():
        raise ValueError('创建任务需要提供 title（或使用 --from-issue 自动拉取）')
    if not description or not str(description).strip():
        raise ValueError('创建任务需要提供 --description/-d（或使用 --from-issue 自动拉取）')

    slug = args.slug if args.slug is not None else re.sub(r'[^\w-]+', '-', title.lower()).strip('-')
    check_name(slug)
    name = check_name(date.today().strftime('%m-%d-') + slug)
    if name in db.records or name in db.history or (db.tasks / name).exists():
        raise ValueError(f'任务名已占用：{name}')

    raw_repos = getattr(args, 'repo', None) or []
    repo_entries = dedupe_repos([resolve_repo_input(cfg.project, item) for item in raw_repos])
    if not repo_entries:
        detected = detect_cwd_repo(cfg.project, Path.cwd())
        if detected is not None:
            repo_entries = [detected]

    raw_scope = getattr(args, 'scope', None)
    if raw_scope is not None:
        scope = _validate_scope_against_config(cfg, raw_scope)
    else:
        scope = infer_scope_from_repos(cfg.workspace, repo_entries)
    if scope is None and cfg.workspace.get('requireScope'):
        configured = cfg.workspace.get('scopes', {}) if isinstance(cfg.workspace, dict) else {}
        hint = f"（可选：{', '.join(sorted(configured))}）" if configured else ''
        raise ValueError(f'当前工作区已开启 workspace.requireScope，创建任务必须指定 --scope{hint}')

    raw_write_scope = getattr(args, 'write_scope', None) or []
    write_scope = (
        normalize_write_scope(list(raw_write_scope), forbidden_prefixes=_forbidden_write_prefixes(cfg))
        if raw_write_scope else None
    )
    raw_branch = getattr(args, 'branch', None)
    branch = validate_branch_name(raw_branch, field='branch') if raw_branch is not None else None
    raw_base_branch = getattr(args, 'base_branch', None)
    base_branch = validate_branch_name(raw_base_branch, field='base_branch') if raw_base_branch is not None else None
    raw_worktree = getattr(args, 'worktree_path', None)
    worktree_path = validate_worktree_path(raw_worktree) if raw_worktree is not None else None
    raw_pr_url = getattr(args, 'pr_url', None)
    pr_url = validate_pr_url(raw_pr_url) if raw_pr_url is not None else None
    contributors = _collect_contributors(cfg, args, auto_probe=True)
    db.records[name] = new_task(title, slug, description, priority=args.priority,
                                creator=args.creator, scope=scope, repos=repo_entries or None,
                                write_scope=write_scope,
                                branch=branch, base_branch=base_branch,
                                worktree_path=worktree_path, pr_url=pr_url,
                                external_ref=external_ref, checkpoint=checkpoint,
                                contributors=contributors or None)
    _save_links(db, args, name, create=True)
    db.paths[name] = db.tasks / name
    return name


def _update(cfg: Config, db: Catalog, args, name: str):
    record = db.records[name]
    raw_scope = getattr(args, 'scope', None)
    clear_scope = bool(getattr(args, 'clear_scope', False))
    raw_repos = getattr(args, 'repo', None) or []
    clear_repos = bool(getattr(args, 'clear_repos', False))
    raw_write_scope = getattr(args, 'write_scope', None) or []
    clear_write_scope = bool(getattr(args, 'clear_write_scope', False))
    raw_branch = getattr(args, 'branch', None)
    clear_branch = bool(getattr(args, 'clear_branch', False))
    raw_base_branch = getattr(args, 'base_branch', None)
    clear_base_branch = bool(getattr(args, 'clear_base_branch', False))
    raw_worktree = getattr(args, 'worktree_path', None)
    clear_worktree = bool(getattr(args, 'clear_worktree_path', False))
    raw_pr_url = getattr(args, 'pr_url', None)
    clear_pr_url = bool(getattr(args, 'clear_pr_url', False))
    raw_ext_ref = getattr(args, 'external_ref', None)
    clear_ext_ref = bool(getattr(args, 'clear_external_ref', False))
    no_close = bool(getattr(args, 'no_close_on_merge', False))
    checkpoint = getattr(args, 'checkpoint', None)
    clear_checkpoint = bool(getattr(args, 'clear_checkpoint', False))
    hold_reason = getattr(args, 'reason', None)
    raw_models = list(getattr(args, 'model', None) or [])
    clear_contributors = bool(getattr(args, 'clear_contributors', False))
    if not any([args.status, args.title, args.description, args.priority,
                raw_scope is not None, clear_scope, raw_repos, clear_repos,
                raw_write_scope, clear_write_scope,
                raw_branch is not None, clear_branch,
                raw_base_branch is not None, clear_base_branch,
                raw_worktree is not None, clear_worktree,
                raw_pr_url is not None, clear_pr_url,
                raw_ext_ref is not None, clear_ext_ref,
                checkpoint is not None, clear_checkpoint,
                hold_reason is not None, raw_models, clear_contributors]):
        raise ValueError('没有需要更新的字段')
    if getattr(args, 'waive_verify', None) is not None and (args.status != 'completed' or not args.verified):
        raise ValueError('--waive-verify 仅可与 --status completed --verified 一同使用')
    if record['status'] == 'completed':
        raise ValueError('已完成的任务不可直接修改；请先归档并恢复，或创建后续任务')
    target_status = args.status or record['status']
    if hold_reason is not None:
        if not hold_reason.strip():
            raise ValueError('--reason 不能为空')
        if target_status not in ('review', 'blocked'):
            raise ValueError('--reason 仅适用于 review 或 blocked 状态')
    for key in ('title', 'description', 'priority'):
        value = getattr(args, key)
        if value is not None:
            if not value.strip():
                raise ValueError(f'{key} 不能为空')
            record[key] = value.strip()
    if clear_scope:
        if cfg.workspace.get('requireScope'):
            raise ValueError('当前工作区已开启 workspace.requireScope，不能清除 scope')
        record['scope'] = None
    elif raw_scope is not None:
        record['scope'] = _validate_scope_against_config(cfg, raw_scope)
    if clear_repos:
        ff_meta = record.get('meta', {}).get('fernflow', {})
        if isinstance(ff_meta, dict):
            ff_meta.pop('repos', None)
            _cleanup_empty_ff_meta(record)
    elif raw_repos:
        resolved_repos = dedupe_repos([resolve_repo_input(cfg.project, item) for item in raw_repos])
        record.setdefault('meta', {}).setdefault('fernflow', {})['repos'] = resolved_repos
        if record.get('scope') is None and not clear_scope and raw_scope is None:
            inferred = infer_scope_from_repos(cfg.workspace, resolved_repos)
            if inferred is not None:
                record['scope'] = inferred
    if clear_write_scope:
        ff_meta = record.get('meta', {}).get('fernflow', {})
        if isinstance(ff_meta, dict):
            ff_meta.pop('write_scope', None)
            _cleanup_empty_ff_meta(record)
    elif raw_write_scope:
        norm_ws = normalize_write_scope(
            list(raw_write_scope),
            forbidden_prefixes=_forbidden_write_prefixes(cfg),
        )
        record.setdefault('meta', {}).setdefault('fernflow', {})['write_scope'] = norm_ws
    if clear_branch:
        record['branch'] = None
    elif raw_branch is not None:
        record['branch'] = validate_branch_name(raw_branch, field='branch')
    if clear_base_branch:
        record['base_branch'] = None
    elif raw_base_branch is not None:
        record['base_branch'] = validate_branch_name(raw_base_branch, field='base_branch')
    if clear_worktree:
        record['worktree_path'] = None
    elif raw_worktree is not None:
        record['worktree_path'] = validate_worktree_path(raw_worktree)
    if clear_pr_url:
        record['pr_url'] = None
    elif raw_pr_url is not None:
        record['pr_url'] = validate_pr_url(raw_pr_url)
    if clear_ext_ref:
        ff_meta = record.get('meta', {}).get('fernflow', {})
        if isinstance(ff_meta, dict):
            ff_meta.pop('external_ref', None)
            _cleanup_empty_ff_meta(record)
    elif raw_ext_ref is not None:
        from roadmap import parse_external_ref_input
        parsed_ref = parse_external_ref_input(
            raw_ext_ref,
            default_kind='issue',
            close_on_merge=False if no_close else None,
        )
        record.setdefault('meta', {}).setdefault('fernflow', {})['external_ref'] = parsed_ref
    if clear_checkpoint:
        ff_meta = record.get('meta', {}).get('fernflow', {})
        if isinstance(ff_meta, dict):
            ff_meta.pop('checkpoint', None)
            _cleanup_empty_ff_meta(record)
    elif checkpoint is not None:
        record.setdefault('meta', {}).setdefault('fernflow', {})['checkpoint'] = checkpoint
    if clear_contributors:
        ff_meta = record.get('meta', {}).get('fernflow', {})
        if isinstance(ff_meta, dict):
            ff_meta.pop('contributors', None)
            _cleanup_empty_ff_meta(record)
    else:
        additions = _collect_contributors(cfg, args, auto_probe=bool(args.status))
        _merge_record_contributors(record, additions)
    if args.status == 'completed':
        if record['status'] not in ('in_progress', 'review'):
            raise ValueError(
                f"任务当前状态为 {record['status']}，完成任务需要先进入实施态或待审态："
                f"task update {name} --status in_progress"
            )
        if not args.verified:
            raise ValueError(
                f"完成任务须先完成实际验收并显式提供 --verified："
                f"task update {name} --status completed --verified"
            )
        relations.ready(db.records, name, finishing=True)
        archive.check_complete(db.paths[name])
        from verify import check_verify_gate
        waiver = check_verify_gate(cfg, db.paths[name], waive_reason=getattr(args, 'waive_verify', None))
        if waiver:
            record.setdefault('meta', {}).setdefault('fernflow', {})['verify_waiver'] = waiver
        record['completedAt'] = date.today().isoformat()
    elif args.status == 'review':
        if record['status'] == 'planning':
            raise ValueError(
                f"任务当前状态为 planning，进入待审态前须先进入实施态："
                f"task update {name} --status in_progress"
            )
    elif args.status == 'in_progress':
        relations.ready(db.records, name, finishing=False)
    if args.status:
        record['status'] = args.status
    if target_status in ('review', 'blocked'):
        if hold_reason is not None:
            record.setdefault('meta', {}).setdefault('fernflow', {})['hold_reason'] = hold_reason.strip()
    elif args.status in ('planning', 'in_progress', 'completed'):
        ff_meta = record.get('meta', {}).get('fernflow', {})
        if isinstance(ff_meta, dict) and 'hold_reason' in ff_meta:
            ff_meta.pop('hold_reason', None)
            _cleanup_empty_ff_meta(record)
    save_tasks({db.paths[name]: record})


def _check_worktree_before_clear(cfg: Config, raw_path: str) -> None:
    """在归档清空 task.json 的 worktree_path 指针前核验磁盘目录状态，绝不删除任何磁盘文件。"""
    text = raw_path.strip()
    if not text:
        return
    raw_obj = Path(text)
    target = raw_obj if raw_obj.is_absolute() else (cfg.project / raw_obj)
    try:
        info = target.lstat()
    except FileNotFoundError:
        return
    except OSError as exc:
        raise ValueError(
            f'无法核验 worktree_path 目录状态，拒绝归档并清空指针（绝不删除磁盘文件）：{text}（{exc}）'
        ) from exc

    if is_link(info):
        raise ValueError(
            f'worktree_path 指向符号链接，拒绝归档并清空指针（绝不删除磁盘文件）：{text}；'
            '请先核对目标后使用 --force-clear-worktree-path 仅解绑元数据'
        )
    if not stat.S_ISDIR(info.st_mode):
        raise ValueError(
            f'worktree_path 指向非目录文件，拒绝归档并清空指针（绝不删除磁盘文件）：{text}；'
            '请先核对内容后使用 --force-clear-worktree-path 仅解绑元数据'
        )

    git_marker = target / '.git'
    is_git_wt = False
    try:
        ginfo = git_marker.lstat()
    except FileNotFoundError:
        ginfo = None
    except OSError as exc:
        raise ValueError(
            f'无法核验 worktree 内 .git 状态，拒绝归档并清空指针：{text}（{exc}）'
        ) from exc
    if ginfo is not None:
        if is_link(ginfo):
            raise ValueError(f'worktree 内 .git 为符号链接，拒绝归档并清空指针：{text}')
        is_git_wt = stat.S_ISREG(ginfo.st_mode) or stat.S_ISDIR(ginfo.st_mode)

    if is_git_wt:
        try:
            proc = subprocess.run(
                ['git', '-C', str(target), 'status', '--porcelain', '--untracked-files=normal'],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise ValueError(
                f'无法运行 git 核验 worktree_path 工作树状态，拒绝归档并清空指针：{text}（{exc}）；'
                '请手工确认无未保存改动后加 --force-clear-worktree-path 仅解绑元数据'
            ) from exc
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or '').strip().splitlines()
            detail = err[0] if err else f'exit={proc.returncode}'
            raise ValueError(
                f'worktree_path 的 git status 核验失败，拒绝归档并清空指针：{text}（{detail}）；'
                '请手工核对后加 --force-clear-worktree-path 仅解绑元数据'
            )
        dirty_lines = [line for line in proc.stdout.splitlines() if line.strip()]
        if dirty_lines:
            sample = dirty_lines[0].strip()[:80]
            raise ValueError(
                f'关联 worktree 仍存在 {len(dirty_lines)} 处未提交改动或未跟踪文件（首项：{sample}），'
                f'拒绝归档并清空 worktree_path（绝不删除磁盘目录：{text}）；'
                '请先提交/清理该目录内容，或在确认无须保留后加 --force-clear-worktree-path 仅解绑元数据'
            )
        return

    try:
        entries = list(target.iterdir())
    except OSError as exc:
        raise ValueError(
            f'无法列出 worktree_path 目录内容，拒绝归档并清空指针：{text}（{exc}）'
        ) from exc
    if entries:
        raise ValueError(
            f'关联 worktree_path 指向非 Git 目录且仍含 {len(entries)} 项内容，'
            f'拒绝归档并清空指针（绝不删除磁盘目录：{text}）；'
            '请先核对/清理目录内容，或确认无须保留后加 --force-clear-worktree-path 仅解绑元数据'
        )


def _move(cfg: Config, db: Catalog, args, name: str):
    record = db.records[name]
    restore = args.action == 'restore'
    relations.validate(db.records, name)
    if restore:
        parent = record['parent']
        if parent and (parent in db.archived or db.records[parent]['status'] == 'completed'):
            raise ValueError(f'请先恢复父任务：{parent}')
        for key, other in db.records.items():
            if name in relations.deps(other) and (other['status'] in ('in_progress', 'review') or relations.delivered(other)):
                raise ValueError(f'实施中、待审中或已交付的任务 {key} 依赖此项，建议另建后续任务')
        record.update(status='planning', completedAt=None)
        meta = record.get('meta', {}).get('fernflow', {})
        if isinstance(meta, dict):
            meta.pop('hold_reason', None)
            if meta.get('resolution') in VALID_NON_DELIVERY_RESOLUTIONS:
                meta['previous_resolution'] = {k: meta.pop(k) for k in ('resolution', 'reason') if k in meta}
            _cleanup_empty_ff_meta(record)
    elif args.resolution:
        if not args.reason or not args.reason.strip() or record['status'] == 'completed':
            raise ValueError('非交付归档仅适用于未完成任务，必须提供 --reason')
        if any(c not in db.archived for c in record['children']):
            raise ValueError('请先处理未归档的子任务')
        ff_meta = record.setdefault('meta', {}).setdefault('fernflow', {})
        ff_meta.pop('hold_reason', None)
        ff_meta.update(resolution=args.resolution, reason=args.reason.strip())
        _merge_record_contributors(record, _collect_contributors(cfg, args, auto_probe=True))
        record.update(status='completed', completedAt=date.today().isoformat())
    else:
        if not relations.delivered(record) or args.reason:
            raise ValueError('请先验收并完成任务；取消、替代或暂缓须指定 --resolution 和 --reason')
        relations.ready(db.records, name, finishing=True)
        archive.check_complete(db.paths[name])
        _merge_record_contributors(record, _collect_contributors(cfg, args, auto_probe=True))
    if not restore:
        wt_raw = (record.get('worktree_path') or '').strip()
        if wt_raw:
            if not getattr(args, 'force_clear_worktree_path', False):
                _check_worktree_before_clear(cfg, wt_raw)
            record['worktree_path'] = None
    db.paths[name] = archive.relocate(db.tasks, db.paths[name], record, restore=restore)
    if restore:
        db.archived.remove(name)
    else:
        db.archived.add(name)


def mutate(cfg: Config, args) -> dict:
    """在同一写入锁内重新取快照、校验和落盘；返回任务摘要及真实目录。"""
    create = args.action == 'create'
    guard(cfg, '', 'check')
    with writing(cfg.tasks, create=create):
        db = Catalog(cfg.tasks, project=cfg.project)
        if create:
            name = _create(cfg, db, args)
        else:
            restoring = args.action == 'restore'
            if restoring:
                db.load_history()
            name = db.select(args.name, history=restoring)
            _require_task(db.paths[name])
            if args.action == 'link':
                if not (args.parent or args.detach or args.depends_on or args.clear_deps):
                    raise ValueError('请选择父级或前置关系变更')
                _save_links(db, args, name, create=False)
            elif args.action == 'update':
                if args.status == 'in_progress':
                    guard(cfg, name, 'start', db.records[name])
                _update(cfg, db, args, name)
            else:
                guard(
                    cfg,
                    name,
                    args.action,
                    db.records[name],
                    resolution=getattr(args, 'resolution', None),
                )
                _move(cfg, db, args, name)
        res = dict(db.summary(name), path=str(db.paths[name]))
        if args.action == 'update' and args.status == 'completed':
            hint = feedback_hint(cfg)
            if hint:
                res['feedback_hint'] = hint
        return res
