#!/usr/bin/env python3
"""FernFlow 的内部命令。相对路径基于调用项目，不依赖技能安装位置。"""

import argparse
import json
import os
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True

from config import COMMIT_GROUPS, resolve


def parser() -> argparse.ArgumentParser:
    """构造命令解析器；数据源选项位于动作之前。"""
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument('--project', type=Path, help='显式选择项目根，不向上搜索')
    cli.add_argument('--root', help='数据根，相对于项目')
    cli.add_argument('--trellis', choices=['ask', 'reuse', 'spec-only', 'ignore'])
    cli.add_argument('--no-telemetry', action='store_true', help='本次执行禁用跨工具 CLI 遥测写入')
    commands = cli.add_subparsers(dest='action', required=True)

    def sub(name: str, **kwargs) -> argparse.ArgumentParser:
        return commands.add_parser(name, allow_abbrev=False, **kwargs)

    config = sub('config', help='只读查看配置及来源')
    config.add_argument('query', choices=['current'], nargs='?', default='current')
    commit = sub('commit', help='预览或执行指定任务的本地提交')
    commit.add_argument('kind', choices=COMMIT_GROUPS)
    commit.add_argument('--task', action='append', required=True, help='已验收任务，归档批次可重复')
    commit.add_argument('--file', action='append', default=[], help='工作提交的项目相对文件，可重复')
    commit.add_argument('-m', '--message', required=True)
    override = commit.add_mutually_exclusive_group()
    override.add_argument('--commit', dest='override', action='store_true', default=None)
    override.add_argument('--no-commit', dest='override', action='store_false')
    commit.add_argument('--apply', action='store_true', help='按生效策略执行本地提交')
    push = sub('push', help='按分支推送策略评估并安全推送当前分支（命中受保护分支或关闭策略时仅返回指引）')
    push.add_argument('--repo', help='多仓场景下显式指定要推送的子仓路径（默认当前项目根）')
    push.add_argument('--remote', help='单次覆盖目标远端名称（默认读取 push.remote）')
    push.add_argument('--dry-run', action='store_true', help='仅预览判定结果与推送命令，不执行推送')
    push_override = push.add_mutually_exclusive_group()
    push_override.add_argument('--push', dest='push_override', action='store_true', default=None,
                               help='用户本次显式授权推送，允许覆盖 off 或受保护分支限制（仍禁止强推）')
    push_override.add_argument('--no-push', dest='push_override', action='store_false',
                               help='单次关闭推送，仅返回 disabled')
    listing = sub('list', help='查看任务，不读取正文')
    listing.add_argument('--tree', action='store_true')
    listing.add_argument('--scope', help='按任务 scope 筛选（支持 unscoped 查看未归类任务）')
    repo_filter = listing.add_mutually_exclusive_group()
    repo_filter.add_argument('--repo', help='按具体 Git 仓库筛选（相对路径、仓名或远端地址）')
    repo_filter.add_argument('--here', action='store_true', help='按当前工作目录所在的嵌套子仓筛选')
    scope = listing.add_mutually_exclusive_group()
    scope.add_argument('--archived', action='store_true')
    scope.add_argument('--pending-archive', action='store_true', help='仅看已正常完成、尚未归档的任务')
    sub('validate', help='验证元数据和引用').add_argument('name', nargs='?')
    context = sub('context', help='按工作阶段加载上下文')
    context.add_argument('name')
    context.add_argument('--level', choices=['brief', 'standard', 'full'], default='standard')
    context.add_argument('--phase', choices=['brainstorm', 'implement', 'review', 'finish'])
    plan = sub('plan', help='按 depends_on 依赖图计算无冲突并行执行批次与调度策略')
    plan.add_argument('--parent', help='按指定父任务的直接子项规划批次')
    plan.add_argument('--task', action='append', default=[], help='显式指定要规划的任务名，可重复')
    plan.add_argument('--include-completed', action='store_true', help='包含已完成任务')
    create = sub('create', help='创建规划任务')
    create.add_argument('title')
    create.add_argument('--slug')
    create.add_argument('--description', '-d', required=True)
    create.add_argument('--priority', choices=['P0', 'P1', 'P2', 'P3'], default='P2')
    create.add_argument('--creator', default='fernflow')
    create.add_argument('--scope', help='可选的项目或仓库集合标识')
    create.add_argument('--repo', action='append', default=[], help='关联的具体 Git 仓库（子仓路径或远端地址，可重复）')
    create.add_argument('--parent')
    create.add_argument('--depends-on', action='append')
    link = sub('link', help='重挂或替换前置依赖')
    link.add_argument('name')
    parent = link.add_mutually_exclusive_group()
    parent.add_argument('--parent')
    parent.add_argument('--detach', action='store_true')
    deps = link.add_mutually_exclusive_group()
    deps.add_argument('--depends-on', action='append')
    deps.add_argument('--clear-deps', action='store_true')
    update = sub('update', help='修改元数据或状态')
    update.add_argument('name')
    update.add_argument('--title')
    update.add_argument('--description', '-d')
    update.add_argument('--priority', choices=['P0', 'P1', 'P2', 'P3'])
    update_scope = update.add_mutually_exclusive_group()
    update_scope.add_argument('--scope', help='设置任务所属项目或仓库集合标识')
    update_scope.add_argument('--clear-scope', action='store_true', help='清除任务 scope')
    update_repos = update.add_mutually_exclusive_group()
    update_repos.add_argument('--repo', action='append', default=[], help='替换任务关联的具体 Git 仓库列表，可重复')
    update_repos.add_argument('--clear-repos', action='store_true', help='清除任务关联的仓库列表')
    update.add_argument('--status', choices=['planning', 'in_progress', 'completed'])
    update.add_argument('--verified', action='store_true', help='仅在完成实际验收后提供')
    update.add_argument('--waive-verify', help='用户显式授权豁免验证门禁时的原因说明')
    verify = sub('verify', help='运行项目验证命令留证或等待远端 CI 终态结果')
    verify.add_argument('name', nargs='?', help='目标任务名（本地验证必传；--ci 时可选）')
    verify.add_argument('--only', action='append', default=[], help='仅执行指定的验证命令名，可重复')
    verify.add_argument('--all', dest='run_all', action='store_true', help='运行全部已配置命令（含非必跑项）')
    verify.add_argument('--dry-run', action='store_true', help='仅预览将运行的验证命令或 CI 检查，不执行')
    verify.add_argument('--ci', action='store_true', help='等待当前提交或指定 ref 的远端 CI 终态结果')
    verify.add_argument('--ref', help='CI 检查目标 Git ref（默认 HEAD）')
    verify.add_argument('--pr', help='关联 PR 编号（记录到 CI 证据中）')
    archive = sub('archive', help='按月归档任务')
    archive.add_argument('name')
    archive.add_argument('--resolution', choices=['cancelled', 'superseded'])
    archive.add_argument('--reason')
    sub('restore', help='恢复已归档任务到规划阶段').add_argument('name')
    migrate = sub('migrate', help='从 Trellis 迁移到 FernFlow 或从备份恢复')
    migrate_cmds = migrate.add_subparsers(dest='migrate_action', required=True)
    mig_trellis = migrate_cmds.add_parser('trellis', allow_abbrev=False,
                                          help='预览或执行从 Trellis 迁移（默认归档备份）')
    mig_trellis.add_argument('--mode', choices=['archive', 'clean'], default='archive',
                             help='archive 归档到 .trellis/.fernflow-migrated/（默认），clean 精简删除')
    mig_trellis.add_argument('--trellis', dest='trellis_policy', choices=['reuse', 'spec-only'], default='reuse',
                             help='迁移后写入的 Trellis 接入策略，默认 reuse 原地复用')
    mig_trellis.add_argument('--include-modified', action='store_true',
                             help='一并迁出已手工修改的受管脚本或说明（仍受混合配置与保守配置保护）')
    mig_trellis.add_argument('--apply', action='store_true', help='执行迁移落盘（省略时仅预览）')
    mig_restore = migrate_cmds.add_parser('restore', allow_abbrev=False,
                                          help='预览或从归档备份恢复原 Trellis 配置')
    mig_restore.add_argument('--backup', help='备份目录名（仅有一个备份时可省略）')
    mig_restore.add_argument('--apply', action='store_true', help='执行恢复落盘（省略时仅预览）')
    mig_import = migrate_cmds.add_parser('import', allow_abbrev=False,
                                         help='预览或执行将多个历史 Trellis/FernFlow 父仓任务合并导入当前工作区')
    mig_import.add_argument('--from', dest='sources', action='append', required=True,
                            help='待导入源路径，可重复；支持 <path> 或 <path>=<scope> 形式')
    mig_import.add_argument('--scope', help='默认目标 scope（当 --from 未通过 <path>=<scope> 单独指定时生效）')
    mig_import.add_argument('--active-only', action='store_true', help='仅导入活跃任务，跳过 archive/YYYY-MM/ 历史归档')
    mig_import.add_argument('--repo-map', type=Path,
                            help='可选 JSON 仓库别名映射文件（如 {"old-alias": "apps/new-repo"}），与工作区自动扫描结果合并')
    mig_import.add_argument('--skip-dir', action='append', default=[],
                            help='额外跳过的模板或空壳目录名，可重复（默认跳过 00-bootstrap-guidelines）')
    mig_import.add_argument('--on-collision', choices=['abort', 'skip'], default='abort',
                            help='同批次跨源同名碰撞策略：abort 默认阻断落盘，skip 保留先出现源并跳过后续碰撞项')
    mig_import.add_argument('--apply', action='store_true', help='执行导入落盘（省略时仅只读预演）')
    spec = sub('spec', help='Spec 生命周期治理：按范围召回、只读体检与归档')
    spec_cmds = spec.add_subparsers(dest='spec_action', required=True)
    spec_match = spec_cmds.add_parser('match', allow_abbrev=False,
                                      help='按文件路径、子仓/任务或 git diff 匹配活跃 Spec')
    spec_match.add_argument('--file', action='append', default=[], help='相对项目根或子仓的文件路径，可重复')
    spec_match.add_argument('--git-diff', action='store_true', help='合并当前 Git 变更文件进行匹配')
    spec_match.add_argument('--repo', action='append', default=[], help='按具体 Git 仓库筛选并扫描子仓 diff，可重复')
    spec_match.add_argument('--task', help='按指定任务关联的仓库列表筛选并扫描子仓 diff')
    spec_match.add_argument('--max-lines', type=int, default=None, help='单篇行数超限阈值（默认读 spec.maxLines）')
    spec_match.add_argument('--max-bytes', type=int, default=None, help='单篇字节超限阈值（默认读 spec.maxBytes）')
    spec_match.add_argument('--stale-days', type=int, default=None, help='last_verified 过期天数阈值（默认读 spec.staleDays）')
    spec_audit = spec_cmds.add_parser('audit', allow_abbrev=False,
                                      help='只读体检 Spec 目录（死链、孤儿、失效路径、仓库漂移、膨胀、模板、重复、陈旧核验）')
    spec_audit.add_argument('--max-per-dir', type=int, default=None, help='单目录规范数阈值（默认读 spec.maxPerDir，内置 20）')
    spec_audit.add_argument('--stale-days', type=int, default=None, help='last_verified 过期天数阈值（默认读 spec.staleDays，内置 180）')
    spec_audit.add_argument('--max-lines', type=int, default=None, help='单篇行数阈值（默认读 spec.maxLines，内置 400）')
    spec_audit.add_argument('--max-bytes', type=int, default=None, help='单篇字节阈值（默认读 spec.maxBytes，内置 20480）')
    spec_audit.add_argument('--repo', help='仅体检归属指定 Git 仓库的规范')
    spec_audit.add_argument('--scope', help='仅体检指定 scope 目录下的规范')
    spec_archive = spec_cmds.add_parser('archive', allow_abbrev=False,
                                        help='预览或归档单篇/多篇规范至 spec/_archive/')
    spec_archive.add_argument('target', nargs='+', help='规范相对路径（相对 spec 目录或项目根，可传多个）')
    spec_archive.add_argument('--superseded-by', help='替代该规范的新规范路径')
    spec_archive.add_argument('--reason', help='归档原因说明')
    spec_archive.add_argument('--update-index', action='store_true', help='联动预览/清理 index.md 中对应的列表或表格链接行')
    spec_archive.add_argument('--apply', action='store_true', help='执行归档落盘（省略时仅预览）')
    stats = sub('stats', help='查看运行期全量调用统计报表、原始脱敏事件或清理过期日志')
    stats.add_argument('--days', type=int, default=None, help='统计或清理时间窗口天数（默认统计 90 天，0 表示全部历史）')
    stats.add_argument('--scope', help='按任务/命令 scope 筛选')
    stats.add_argument('--repo', help='按关联仓库路径、仓名或远端地址筛选')
    stats.add_argument('--host', help='按运行宿主筛选（如 claude/codex/omp/cli）')
    stats.add_argument('--format', choices=['json', 'text', 'md'], default='json', help='输出格式，默认 json')
    stats.add_argument('--events', action='store_true', help='列出最近的原始脱敏事件记录')
    stats.add_argument('--action', dest='filter_action', help='配合 --events 按动作名筛选（如 context 或 "spec match"）')
    stats.add_argument('--limit', type=int, default=50, help='配合 --events 限制返回条数，默认 50')
    stats.add_argument('--prune', action='store_true', help='预览或清理超出保留天数的旧月份事件日志')
    stats.add_argument('--apply', action='store_true', help='配合 --prune 执行删除（省略时仅预览）')
    return cli


def _dispatch(cfg, args: argparse.Namespace):
    """按解析后的配置执行单一子命令并返回原始结果对象。"""
    write = args.action in ('create', 'update', 'link', 'archive', 'restore')
    if args.action == 'config':
        return cfg.as_dict()
    if args.action == 'stats':
        from telemetry import run_stats
        return run_stats(cfg, args)
    if args.action == 'migrate':
        if args.migrate_action == 'import':
            from migrate_import import import_tasks
            return import_tasks(cfg, args)
        from migrate import migrate_trellis, restore_trellis
        if args.migrate_action == 'trellis':
            return migrate_trellis(cfg, args)
        return restore_trellis(cfg, args)
    if args.action == 'spec':
        from spec_ops import archive_specs, audit_specs, match_specs
        if args.spec_action == 'match':
            return match_specs(cfg, files=args.file, git_diff=args.git_diff,
                               repos=args.repo, task_name=args.task,
                               max_lines=args.max_lines, max_bytes=args.max_bytes,
                               stale_days=args.stale_days)
        if args.spec_action == 'audit':
            return audit_specs(cfg, max_per_dir=args.max_per_dir, stale_days=args.stale_days,
                               max_lines=args.max_lines, max_bytes=args.max_bytes,
                               repo=args.repo, scope=args.scope)
        return archive_specs(cfg, args.target, superseded_by=args.superseded_by,
                             reason=args.reason, apply=args.apply,
                             update_index=args.update_index)
    if args.action != 'context':
        for warning in cfg.warnings:
            print(f'FernFlow: {warning}', file=sys.stderr)
    if args.action == 'commit':
        from commits import commit
        return commit(cfg, args)
    if args.action == 'push':
        from push_ops import run_push
        return run_push(cfg, repo=args.repo, remote=args.remote,
                        dry_run=args.dry_run, override=args.push_override)
    if args.action == 'verify':
        from verify import run_verify, run_verify_ci
        if args.ci:
            folder, task_name = None, None
            if args.name:
                from catalog import Catalog
                db = Catalog(cfg.tasks)
                task_name = db.select(args.name)
                folder = db.paths[task_name]
            return run_verify_ci(cfg, folder=folder, task_name=task_name,
                                 ref=args.ref, pr=args.pr, dry_run=args.dry_run)
        if not args.name:
            raise ValueError('本地验证需要提供任务名，或使用 --ci 检查远端 CI')
        from catalog import Catalog
        db = Catalog(cfg.tasks)
        return run_verify(cfg, db, args.name, only=args.only or None,
                          run_all=args.run_all, dry_run=args.dry_run)
    if write:
        from engine import mutate
        return mutate(cfg, args)
    from catalog import Catalog
    db = Catalog(cfg.tasks, inspect_only=args.action in ('list', 'context'))
    if args.action == 'list':
        repo_query = args.repo
        if args.here:
            from repos import detect_cwd_repo
            detected = detect_cwd_repo(cfg.project, Path.cwd())
            if detected is None:
                raise ValueError('当前目录不在父仓下的嵌套 Git 子仓内，无法使用 --here')
            repo_query = detected['path'] or detected['remote']
        rows = db.listing(args.archived, args.tree, args.pending_archive,
                          scope=args.scope, repo=repo_query)
        for error in db.errors.values():
            print(f'FernFlow: 列表不完整，{error}', file=sys.stderr)
        return rows
    if args.action == 'validate':
        return db.verify(args.name, cfg=cfg)
    if args.action == 'plan':
        from review_plan import compute_parallel_batches
        return compute_parallel_batches(cfg, db, parent=args.parent,
                                        targets=args.task or None,
                                        include_completed=args.include_completed)
    from context import build_context
    return build_context(cfg, db, db.select(args.name), phase=args.phase, level=args.level,
                         extra_warnings=list(db.errors.values()))


def execute(args: argparse.Namespace):
    """解析本次调用的数据源、执行单一操作并 best-effort 记录运行期事件。"""
    start = time.monotonic()
    write = args.action in ('create', 'update', 'link', 'archive', 'restore')
    verify_write = args.action == 'verify' and not args.dry_run and bool(args.name)
    cfg = None
    from_status = None
    try:
        cfg = resolve(Path.cwd(), project=args.project, root=args.root, trellis=args.trellis,
                      write=write or args.action == 'commit' or verify_write)
        if args.action in ('update', 'archive', 'restore'):
            from telemetry import peek_task_status
            from_status = peek_task_status(cfg, args.name, history=args.action == 'restore')
        result = _dispatch(cfg, args)
    except (ValueError, OSError) as exc:
        if cfg is not None:
            from telemetry import record_invocation
            record_invocation(cfg, args, duration_ms=(time.monotonic() - start) * 1000.0,
                              ok=False, exc=exc, from_status=from_status)
        raise
    from telemetry import record_invocation
    record_invocation(cfg, args, duration_ms=(time.monotonic() - start) * 1000.0,
                      ok=True, result=result, from_status=from_status)
    return result


_FERN_FLOW_DASHBOARD_MANIFEST = {
    'schema': 1,
    'app': 'fern-flow',
    'title': 'FernFlow Workflow CLI Telemetry',
    'description': 'Cross-project FernFlow CLI invocations, context token volume, and command hotspots.',
    'cards': [
        {
            'id': 'avg_item_count',
            'title': '平均返回条目数',
            'extra_key': 'item_count',
            'aggregation': 'avg',
        },
        {
            'id': 'p95_item_count',
            'title': 'P95 条目数',
            'extra_key': 'item_count',
            'aggregation': 'p95',
        },
        {
            'id': 'top_context_level',
            'title': '常用上下文级别',
            'extra_key': 'level',
            'aggregation': 'top_value',
        },
    ],
    'charts': [
        {
            'id': 'context_phase_dist',
            'title': '工作阶段分布',
            'type': 'bar',
            'extra_key': 'phase',
            'metric': 'count',
            'limit': 6,
        },
    ],
    'filters': [
        {
            'id': 'context_full',
            'label': '仅看 full 上下文',
            'extra_key': 'level',
            'value': 'full',
        },
    ],
    'event_columns': [
        {'key': 'item_count', 'label': '条目数', 'format': 'number'},
        {'key': 'phase', 'label': '阶段', 'format': 'text'},
    ],
}


def _cli_cmd_name(parsed: argparse.Namespace) -> str:
    action = str(getattr(parsed, 'action', '') or 'root')
    for attr in ('spec_action', 'migrate_action'):
        sub = getattr(parsed, attr, None)
        if sub:
            return f'{action} {sub}'
    return action


def _cli_flag_names(parsed: argparse.Namespace) -> list[str]:
    names: list[str] = []
    skip = {'action', 'spec_action', 'migrate_action', 'name', 'target', 'kind', 'query', 'message'}
    for k, v in vars(parsed).items():
        if k in skip or v is None or v is False or v == [] or v == '':
            continue
        names.append(k.replace('_', '-'))
    return names


def _populate_cli_extra(sess, parsed: argparse.Namespace, result: object) -> None:
    if isinstance(result, list):
        sess.record_extra('item_count', len(result))
    elif isinstance(result, dict):
        if 'checked' in result and isinstance(result['checked'], list):
            sess.record_extra('item_count', len(result['checked']))
        elif 'batches' in result and isinstance(result['batches'], list):
            sess.record_extra('item_count', len(result['batches']))
        elif 'specs' in result and isinstance(result['specs'], list):
            sess.record_extra('item_count', len(result['specs']))
    if getattr(parsed, 'action', None) == 'context':
        if getattr(parsed, 'level', None):
            sess.record_extra('level', str(parsed.level))
        if getattr(parsed, 'phase', None):
            sess.record_extra('phase', str(parsed.phase))
    if getattr(parsed, 'project', None):
        sess.workspace_path = str(parsed.project)
    else:
        sess.workspace_path = os.getcwd()


def _ensure_cli_dashboard_manifest(*, flag_disable: bool = False) -> None:
    try:
        import cli_telemetry
        if cli_telemetry.resolve_mode('fern-flow', flag_disable=flag_disable) != 'enabled':
            return
        target_dir, _ = cli_telemetry.resolve_app_dir('fern-flow')
        if not (target_dir / 'dashboard.json').exists():
            cli_telemetry.write_dashboard_manifest(target_dir, _FERN_FLOW_DASHBOARD_MANIFEST)
    except Exception:
        pass


def main(args: argparse.Namespace | None = None) -> int:
    """成功输出 JSON（或已格式化的 text/md）并返回 0；操作失败返回 1，参数错误返回 2。"""
    parsed = args or parser().parse_args()
    import cli_telemetry
    no_tel = bool(getattr(parsed, 'no_telemetry', False))

    with cli_telemetry.track_command(
        'fern-flow',
        _cli_cmd_name(parsed),
        flags=_cli_flag_names(parsed),
        flag_disable=no_tel,
    ) as sess:
        try:
            result = execute(parsed)
            _populate_cli_extra(sess, parsed, result)
            from telemetry import RawOutput
            if isinstance(result, RawOutput):
                print(str(result))
            else:
                print(json.dumps(result, ensure_ascii=False, default=str))
            if getattr(parsed, 'action', None) != 'stats':
                _ensure_cli_dashboard_manifest(flag_disable=no_tel)
            return 0
        except (ValueError, OSError) as exc:
            sess.exit_code = 1
            sess.error_kind = 'runtime'
            if getattr(parsed, 'project', None):
                sess.workspace_path = str(parsed.project)
            print(f'FernFlow: {exc}', file=sys.stderr)
            return 1


if __name__ == '__main__':
    # 子仓可用 ../ 调父仓脚本，但不能通过链接更新别处的副本。
    target = Path(os.path.abspath(__file__)).parents[1]
    if (target / '.fern-flow.json').is_file() and target == Path(__file__).resolve().parents[1]:
        from updater import run_managed
        sys.exit(run_managed(target, parser().parse_args(), main))
    sys.exit(main())
