"""FernFlow 审查包组装、阶段挂钩计算与多任务并行批次规划（纯确定性计算）。"""

from __future__ import annotations

import relations
from catalog import Catalog, task_repos, task_write_scope
from config import Config
from repos import canonical_remote, match_repo_query
from spec_ops import git_changed_files, glob_match, match_specs

WRITE_BOUNDARY_NOTE = (
    '子代理仅在各自互斥代码边界内实施或只读审查；'
    '所有任务元数据写入（.trellis/tasks/ 或 .fernflow/tasks/）与 task commit 统一由主代理串行收口。'
)

VALID_PLAN_CHECKPOINT_POLICIES = ('none', 'manual', 'task')
VALID_ROADMAP_CHECKPOINT_POLICIES = ('none', 'manual', 'task', 'milestone', 'release')
_GLOB_CHARS = ('*', '?', '[')


def _business_changed_files(cfg: Config) -> list[str]:
    """获取当前工作区变更文件，排除任务目录避免任务文档干扰代码路径匹配。"""
    tasks_rel = None
    try:
        tasks_rel = cfg.tasks.resolve().relative_to(cfg.project.resolve()).as_posix().rstrip('/')
    except ValueError:
        tasks_rel = None
    files = []
    for rel in git_changed_files(cfg.project):
        if tasks_rel and (rel == tasks_rel or rel.startswith(tasks_rel + '/')):
            continue
        files.append(rel)
    return files


def evaluate_hooks(cfg: Config, stage: str, changed_files: list[str]) -> list[dict[str, object]]:
    """按阶段与变更文件路径计算命中的 stageHooks 列表。"""
    entries = cfg.stage_hooks.get(stage, [])
    matched: list[dict[str, object]] = []
    for item in entries:
        patterns: list[str] = list(item.get('when', []))  # type: ignore[arg-type]
        if not patterns:
            hits: list[str] = []
        else:
            hits = [f for f in changed_files if any(glob_match(f, pat) for pat in patterns)]
            if not hits:
                continue
        result: dict[str, object] = {
            'required': bool(item.get('required', False)),
            'matched_files': hits,
        }
        if 'skill' in item:
            result['skill'] = item['skill']
        if 'checklist' in item:
            result['checklist'] = list(item['checklist'])  # type: ignore[arg-type]
        if 'note' in item:
            result['note'] = item['note']
        matched.append(result)
    return matched


def build_review_bundle(cfg: Config, *, changed_files: list[str] | None = None) -> dict[str, object]:
    """组装 --phase review 的结构化审查包，计算 dispatch、fallback、命中规范与挂钩。"""
    files = list(changed_files) if changed_files is not None else _business_changed_files(cfg)
    review_cfg = cfg.review
    mode = str(review_cfg['mode'])
    min_files = review_cfg['minChangedFiles']
    trigger_paths: list[str] = list(review_cfg['paths'])  # type: ignore[arg-type]
    subagent_pref = str(cfg.execution['subagent'])

    trigger_reasons: list[str] = []
    if mode != 'off':
        if min_files is None and not trigger_paths:
            trigger_reasons.append(f'review.mode={mode}')
        else:
            if isinstance(min_files, int) and len(files) >= min_files:
                trigger_reasons.append(f'changed_files({len(files)}) >= minChangedFiles({min_files})')
            if trigger_paths:
                hit_paths = [f for f in files if any(glob_match(f, pat) for pat in trigger_paths)]
                if hit_paths:
                    trigger_reasons.append(f'matched review.paths ({len(hit_paths)} files)')
    triggered = bool(trigger_reasons)

    if mode == 'self' or subagent_pref == 'off':
        dispatch = 'inline'
        fallback: str | None = None
    elif subagent_pref == 'required':
        dispatch = 'subagent'
        fallback = 'block_and_report'
    else:
        dispatch = 'subagent'
        fallback = 'inline_checklist'

    spec_matches = match_specs(cfg, files=files, git_diff=False)['matched'] if files else []
    hooks = evaluate_hooks(cfg, 'review', files)
    recommended_skills = list(dict.fromkeys(
        str(h['skill']) for h in hooks if 'skill' in h
    ))
    return {
        'mode': mode,
        'triggered': triggered,
        'trigger_reasons': trigger_reasons,
        'dispatch': dispatch,
        'fallback': fallback,
        'readonly': True,
        'severity_levels': ['Blocker', 'Major', 'Minor'],
        'changed_files': files,
        'matched_specs': spec_matches,
        'recommended_skills': recommended_skills,
        'hooks': hooks,
        'write_boundary': WRITE_BOUNDARY_NOTE,
    }


def _has_glob(text: str) -> bool:
    return any(ch in text for ch in _GLOB_CHARS)


def _literal_edges(segment: str) -> tuple[str, str]:
    """提取单个路径段在首个通配符前的固定前缀与末个通配符后的固定后缀。"""
    first = len(segment)
    last = -1
    for ch in _GLOB_CHARS:
        idx = segment.find(ch)
        if idx != -1 and idx < first:
            first = idx
        ridx = segment.rfind(ch)
        if ridx > last:
            last = ridx
    if last == -1:
        return segment, segment
    return segment[:first], segment[last + 1:]


def _segment_can_overlap(seg_a: str, seg_b: str) -> bool:
    """保守判断两个单层路径/glob 段是否可能匹配同一名称。"""
    if seg_a == seg_b or seg_a in ('*', '**') or seg_b in ('*', '**'):
        return True
    if not _has_glob(seg_a) and not _has_glob(seg_b):
        return seg_a == seg_b
    if glob_match(seg_a, seg_b) or glob_match(seg_b, seg_a):
        return True
    pref_a, suff_a = _literal_edges(seg_a)
    pref_b, suff_b = _literal_edges(seg_b)
    min_pref = min(len(pref_a), len(pref_b))
    if pref_a[:min_pref] != pref_b[:min_pref]:
        return False
    min_suff = min(len(suff_a), len(suff_b))
    if min_suff > 0 and suff_a[-min_suff:] != suff_b[-min_suff:]:
        return False
    return True


def _looks_like_file_leaf(segment: str) -> bool:
    """判断末段是否明显带有文件扩展名（而非目录通配或纯目录名）。"""
    if segment == '**' or '.' not in segment or segment.startswith('.'):
        return False
    _, suff = _literal_edges(segment)
    return '.' in suff and not suff.endswith('.')


def patterns_overlap(pat_a: str, pat_b: str) -> bool:
    """确定性且保守地判断两条规范化 POSIX 路径/glob 写边界是否存在交集。"""
    a = pat_a.strip('/').replace('\\', '/')
    b = pat_b.strip('/').replace('\\', '/')
    if not a or not b:
        return False
    if a == b:
        return True
    glob_a, glob_b = _has_glob(a), _has_glob(b)
    if not glob_a and not glob_b:
        return a.startswith(b + '/') or b.startswith(a + '/')
    if glob_match(a, b) or glob_match(b, a):
        return True

    parts_a = a.split('/')
    parts_b = b.split('/')
    has_ds_a = '**' in parts_a
    has_ds_b = '**' in parts_b

    # 首个通配段前的静态路径段若已分叉，必然无交集。
    head_a = parts_a[:parts_a.index('**')] if has_ds_a else parts_a
    head_b = parts_b[:parts_b.index('**')] if has_ds_b else parts_b
    common = min(len(head_a), len(head_b))
    for i in range(common):
        if not _segment_can_overlap(head_a[i], head_b[i]):
            return False

    if not has_ds_a and not has_ds_b:
        if len(parts_a) == len(parts_b):
            return True
        short, _long = (parts_a, parts_b) if len(parts_a) < len(parts_b) else (parts_b, parts_a)
        # 较短路径若末段是明确带扩展名的文件 glob（如 src/*.py），不会覆盖更深层子目录。
        if _looks_like_file_leaf(short[-1]):
            return False
        return True

    # 至少一方含 **：若双方末段均明确带文件扩展名且扩展名/文件名互斥（如 **/*.py vs **/*.ts），则无交集。
    if _looks_like_file_leaf(parts_a[-1]) and _looks_like_file_leaf(parts_b[-1]):
        return _segment_can_overlap(parts_a[-1], parts_b[-1])
    return True


def _repos_disjoint(
    repos_a: list[dict[str, str | None]],
    repos_b: list[dict[str, str | None]],
) -> bool:
    """判断两个任务绑定的非空 Git 仓库列表是否完全不相交。"""
    if not repos_a or not repos_b:
        return False
    for ra in repos_a:
        pa = (ra.get('path') or '').strip('/').casefold() or None
        ca = canonical_remote(str(ra['remote'])) if ra.get('remote') else None
        for rb in repos_b:
            pb = (rb.get('path') or '').strip('/').casefold() or None
            cb = canonical_remote(str(rb['remote'])) if rb.get('remote') else None
            if pa and pb:
                if pa == pb or pa.startswith(pb + '/') or pb.startswith(pa + '/'):
                    return False
                if ca and cb and ca == cb:
                    return False
                continue
            if ca and cb:
                if ca == cb:
                    return False
                continue
            # 一方仅绑定未克隆 remote、另一方仅绑定本地 path 时，无法证明二者不是同一仓库。
            return False
    return True


def _scopes_within_repos(scopes: list[str], repos: list[dict[str, str | None]]) -> bool:
    """判断任务声明的 write_scope 是否全部落在其绑定仓库路径之内（空 scope 默认视为仅限绑定仓库）。"""
    if not scopes:
        return True
    repo_paths = [str(r['path']).strip('/') for r in repos if r.get('path')]
    if not repo_paths:
        return False
    for scope in scopes:
        norm = scope.strip('/')
        if not any(norm == rp or norm.startswith(rp + '/') for rp in repo_paths):
            return False
    return True


def _tasks_repo_isolated(rec_a: dict, rec_b: dict) -> bool:
    """两任务位于完全不相交的子仓，且 write_scope 未越出各自子仓边界时，天然无写冲突。"""
    repos_a = task_repos(rec_a)
    repos_b = task_repos(rec_b)
    if not _repos_disjoint(repos_a, repos_b):
        return False
    return _scopes_within_repos(task_write_scope(rec_a), repos_a) and _scopes_within_repos(
        task_write_scope(rec_b), repos_b
    )


def _execution_policy(
    cfg: Config,
    *,
    max_parallel: int | None = None,
) -> tuple[str, str | None, dict[str, object]]:
    subagent_pref = str(cfg.execution['subagent'])
    if subagent_pref == 'off':
        dispatch, fallback = 'inline', None
    elif subagent_pref == 'required':
        dispatch, fallback = 'subagent', 'block_and_report'
    else:
        dispatch, fallback = 'subagent', 'sequential_inline'

    eff_parallel = int(cfg.execution.get('maxParallel', 4))
    if max_parallel is not None:
        if isinstance(max_parallel, bool) or not isinstance(max_parallel, int) or max_parallel < 1:
            raise ValueError('--max-parallel 必须是正整数')
        eff_parallel = max_parallel
    isolation = str(cfg.execution.get('isolation', 'write-scope'))
    conflict_policy = str(cfg.execution.get('conflictPolicy', 'split-wave'))
    return dispatch, fallback, {
        'max_parallel': eff_parallel,
        'isolation': isolation,
        'conflict_policy': conflict_policy,
    }


def _refine_wave(
    db: Catalog,
    ready: list[str],
    *,
    exec_meta: dict[str, object],
) -> tuple[list[list[str]], list[dict[str, object]], list[dict[str, object]]]:
    """对同一拓扑波次做写边界冲突检测、按策略拆波与并发度切片。"""
    max_parallel = int(exec_meta['max_parallel'])  # type: ignore[arg-type]
    isolation = str(exec_meta['isolation'])
    conflict_policy = str(exec_meta['conflict_policy'])

    conflict_graph: dict[str, set[str]] = {name: set() for name in ready}
    conflicts: list[dict[str, object]] = []
    unscoped_warnings: list[dict[str, object]] = []

    if isolation == 'worktree':
        resolution_label = 'worktree'
    elif conflict_policy == 'split-wave':
        resolution_label = 'split_wave'
    elif conflict_policy == 'worktree':
        resolution_label = 'worktree'
    else:
        resolution_label = 'warn'

    for i, name_a in enumerate(ready):
        rec_a = db.records[name_a]
        ws_a = task_write_scope(rec_a)
        for name_b in ready[i + 1:]:
            rec_b = db.records[name_b]
            if _tasks_repo_isolated(rec_a, rec_b):
                continue
            ws_b = task_write_scope(rec_b)
            if not ws_a or not ws_b:
                continue
            overlaps = [
                [pa, pb]
                for pa in ws_a
                for pb in ws_b
                if patterns_overlap(pa, pb)
            ]
            if overlaps:
                conflict_graph[name_a].add(name_b)
                conflict_graph[name_b].add(name_a)
                conflicts.append({
                    'tasks': [name_a, name_b],
                    'overlapping_scopes': overlaps,
                    'resolution': resolution_label,
                })

    if len(ready) >= 2 and isolation == 'write-scope':
        for name in ready:
            rec = db.records[name]
            if task_write_scope(rec):
                continue
            peers_not_isolated = [
                other for other in ready
                if other != name and not _tasks_repo_isolated(rec, db.records[other])
            ]
            if peers_not_isolated:
                unscoped_warnings.append({
                    'dir': name,
                    'title': rec['title'],
                    'peers': peers_not_isolated,
                    'message': (
                        f'任务 {name} 未声明 write_scope 且与同波任务存在潜在共享工作树风险，'
                        '并行前请核对文件边界或补充 --write-scope'
                    ),
                })

    # 仅在同工作树且策略为 split-wave 时按冲突边确定性分桶；其余模式保留单桶。
    if isolation == 'write-scope' and conflict_policy == 'split-wave' and conflicts:
        buckets: list[list[str]] = []
        for name in ready:
            placed = False
            for bucket in buckets:
                if all(other not in conflict_graph[name] for other in bucket):
                    bucket.append(name)
                    placed = True
                    break
            if not placed:
                buckets.append([name])
    else:
        buckets = [list(ready)]

    sliced: list[list[str]] = []
    for bucket in buckets:
        for idx in range(0, len(bucket), max_parallel):
            sliced.append(bucket[idx:idx + max_parallel])
    return sliced, conflicts, unscoped_warnings


def _batch_item(db: Catalog, name: str, *, isolation: str) -> dict[str, object]:
    rec = db.records[name]
    ff = rec.get('meta', {}).get('fernflow', {})
    return {
        'dir': name,
        'title': rec['title'],
        'status': rec['status'],
        'depends_on': relations.deps(rec),
        'write_scope': task_write_scope(rec),
        'repos': task_repos(rec),
        'branch': rec.get('branch'),
        'worktree_path': rec.get('worktree_path'),
        'checkpoint': ff.get('checkpoint'),
        'isolation': isolation,
        'worker_context_cmd': f'task context {name} --phase worker',
    }


def _compute_scope_waves(
    db: Catalog,
    task_dirs: list[str],
    *,
    prior_planned: set[str],
    include_completed: bool,
    exec_meta: dict[str, object],
    require_exists: bool = False,
) -> dict[str, object]:
    """在给定任务范围内做五态分流、Kahn 拓扑排波、写边界冲突拆波与并发度切片。"""
    for name in task_dirs:
        if name not in db.records:
            if require_exists:
                raise ValueError(f'路线图引用了不存在的任务：{name}')
            continue
        relations.validate(db.records, name)

    active_scope: list[str] = []
    skipped_completed: list[str] = []
    blocked: list[dict[str, object]] = []
    pending_review: list[dict[str, object]] = []
    review_set: set[str] = set()
    blocked_set: set[str] = set()

    for name in task_dirs:
        if name in db.archived:
            skipped_completed.append(name)
            continue
        rec = db.records[name]
        if not include_completed and relations.delivered(rec):
            skipped_completed.append(name)
            continue
        ff = rec.get('meta', {}).get('fernflow', {})
        if rec['status'] == 'blocked':
            blocked_set.add(name)
            blocked.append({
                'dir': name,
                'title': rec['title'],
                'status': 'blocked',
                'reason': ff.get('hold_reason'),
                'waiting_on': [],
            })
            continue
        if rec['status'] == 'review':
            review_set.add(name)
            pending_review.append({
                'dir': name,
                'title': rec['title'],
                'status': 'review',
                'reason': ff.get('hold_reason'),
                'checkpoint': ff.get('checkpoint'),
            })
            continue
        active_scope.append(name)

    scope_set = set(active_scope)
    schedulable: set[str] = set()

    for name in active_scope:
        deps = relations.deps(db.records[name])
        unmet = [
            dep for dep in deps
            if dep not in scope_set
            and dep not in prior_planned
            and not (dep in db.records and relations.delivered(db.records[dep]))
        ]
        if unmet:
            blocked.append({
                'dir': name,
                'title': db.records[name]['title'],
                'status': db.records[name]['status'],
                'waiting_on': unmet,
            })
            continue
        schedulable.add(name)

    # 若依赖某个被阻塞、处于 blocked 态或尚在 review 待审态的上游任务，仅级联阻塞该下游，不阻塞无关分支。
    changed = True
    while changed:
        changed = False
        for name in list(schedulable):
            deps = [d for d in relations.deps(db.records[name]) if d in scope_set]
            blocked_deps = [d for d in deps if d not in schedulable]
            if blocked_deps:
                schedulable.remove(name)
                blocked.append({
                    'dir': name,
                    'title': db.records[name]['title'],
                    'status': db.records[name]['status'],
                    'waiting_on': blocked_deps,
                })
                changed = True

    in_degree: dict[str, int] = {name: 0 for name in schedulable}
    dependents: dict[str, list[str]] = {name: [] for name in schedulable}
    for name in sorted(schedulable):
        for dep in relations.deps(db.records[name]):
            if dep in schedulable:
                in_degree[name] += 1
                dependents[dep].append(name)

    isolation = str(exec_meta['isolation'])
    batches: list[list[dict[str, object]]] = []
    all_conflicts: list[dict[str, object]] = []
    all_unscoped_warnings: list[dict[str, object]] = []
    remaining = set(schedulable)
    while remaining:
        ready = sorted(name for name in remaining if in_degree[name] == 0)
        if not ready:
            raise ValueError(f'任务依赖存在循环，无法计算并行批次：{sorted(remaining)}')
        sub_waves, wave_conflicts, wave_warnings = _refine_wave(db, ready, exec_meta=exec_meta)
        all_conflicts.extend(wave_conflicts)
        all_unscoped_warnings.extend(wave_warnings)
        for wave in sub_waves:
            batches.append([_batch_item(db, name, isolation=isolation) for name in wave])
        for name in ready:
            remaining.remove(name)
            for nxt in dependents[name]:
                in_degree[nxt] -= 1

    return {
        'batches': batches,
        'blocked': sorted(blocked, key=lambda item: str(item['dir'])),
        'pending_review': sorted(pending_review, key=lambda item: str(item['dir'])),
        'skipped_completed': skipped_completed,
        'schedulable': schedulable,
        'conflicts': all_conflicts,
        'unscoped_warnings': all_unscoped_warnings,
    }


def _extract_next_action(
    execution_steps: list[dict[str, object]],
) -> tuple[list[dict[str, object]], dict[str, object] | None, dict[str, object] | None]:
    """从 execution_steps 中提取首个检查点 next_stop、当前可派发 next_batch 与检查点阻断信息。"""
    next_stop = next((step for step in execution_steps if step['kind'] == 'checkpoint'), None)
    if not execution_steps:
        return [], None, next_stop
    first = execution_steps[0]
    if first['kind'] == 'checkpoint':
        return [], first, next_stop
    return list(first.get('tasks', [])), None, next_stop  # type: ignore[arg-type]


def compute_parallel_batches(
    cfg: Config,
    db: Catalog,
    *,
    parent: str | None = None,
    targets: list[str] | None = None,
    scope: str | None = None,
    repo: str | None = None,
    include_completed: bool = False,
    max_parallel: int | None = None,
    checkpoint_policy: str | None = None,
    only_next: bool = False,
) -> dict[str, object]:
    """基于 depends_on DAG 与 write_scope 确定性计算无冲突并行批次、检查点与下一波次。"""
    policy = checkpoint_policy or 'manual'
    if policy not in VALID_PLAN_CHECKPOINT_POLICIES:
        raise ValueError(
            f'--checkpoint-policy 在普通规划模式下必须为 {", ".join(VALID_PLAN_CHECKPOINT_POLICIES)} 之一'
        )
    dispatch, fallback, exec_meta = _execution_policy(cfg, max_parallel=max_parallel)

    db.load_history()
    resolved_parent: str | None = None
    if targets:
        scope_names = list(dict.fromkeys(db.select(t) for t in targets))
    elif parent:
        resolved_parent = db.select(parent)
        scope_names = list(db.records[resolved_parent]['children'])
    else:
        scope_names = sorted(name for name in db.records if name not in db.archived)

    if scope is not None:
        want_scope = scope.strip()
        if want_scope.casefold() == 'unscoped':
            scope_names = [n for n in scope_names if not db.records[n].get('scope')]
        else:
            scope_names = [n for n in scope_names if db.records[n].get('scope') == want_scope]
    if repo is not None:
        scope_names = [
            n for n in scope_names
            if any(match_repo_query(entry, repo) for entry in task_repos(db.records[n]))
        ]

    waves = _compute_scope_waves(
        db,
        scope_names,
        prior_planned=set(),
        include_completed=include_completed,
        exec_meta=exec_meta,
    )
    batches: list[list[dict[str, object]]] = waves['batches']  # type: ignore[assignment]
    pending_review: list[dict[str, object]] = waves['pending_review']  # type: ignore[assignment]

    execution_steps: list[dict[str, object]] = []
    review_gate_tasks = (
        [] if policy == 'none' else [
            str(item['dir'])
            for item in pending_review
            if item.get('checkpoint') == 'review'
            or (policy == 'task' and item.get('checkpoint') != 'none')
        ]
    )
    if review_gate_tasks:
        execution_steps.append({
            'kind': 'checkpoint',
            'gate_kind': 'pending_review',
            'tasks': review_gate_tasks,
            'reason': '存在待审验收检查点任务，请先完成审查与确认再继续后续波次',
        })

    for idx, batch in enumerate(batches, start=1):
        execution_steps.append({
            'kind': 'batch',
            'batch_index': idx,
            'tasks': batch,
        })
        gate_tasks = (
            [] if policy == 'none' else [
                str(item['dir'])
                for item in batch
                if item.get('checkpoint') == 'review'
                or (policy == 'task' and item.get('checkpoint') != 'none')
            ]
        )
        if gate_tasks:
            execution_steps.append({
                'kind': 'checkpoint',
                'gate_kind': 'after_task',
                'tasks': gate_tasks,
                'reason': '任务级验收检查点：请核对交付后再继续下一批',
            })

    next_batch, blocked_by_checkpoint, next_stop = _extract_next_action(execution_steps)
    visible_batches = ([next_batch] if next_batch else []) if only_next else batches

    return {
        'parent': resolved_parent if resolved_parent is not None else parent,
        'scope_filter': scope,
        'repo_filter': repo,
        'checkpoint_policy': policy,
        'dispatch': dispatch,
        'fallback': fallback,
        'execution': exec_meta,
        'parallel_batches': visible_batches,
        'next_batch': next_batch,
        'blocked_by_checkpoint': blocked_by_checkpoint,
        'execution_steps': execution_steps,
        'next_stop': next_stop,
        'conflicts': waves['conflicts'],
        'unscoped_warnings': waves['unscoped_warnings'],
        'pending_review': pending_review,
        'blocked': waves['blocked'],
        'skipped_completed': waves['skipped_completed'],
        'write_boundary': WRITE_BOUNDARY_NOTE,
    }


def compute_roadmap_plan(
    cfg: Config,
    db: Catalog,
    roadmap_id: str,
    *,
    milestone_id: str | None = None,
    include_completed: bool = False,
    max_parallel: int | None = None,
    checkpoint_policy: str | None = None,
    only_next: bool = False,
) -> dict[str, object]:
    """按路线图里程碑顺序与 depends_on DAG 规划分批执行序列、写边界拆波与验收检查点。"""
    from roadmap import load_roadmap

    db.load_history()
    _, record = load_roadmap(cfg, roadmap_id)
    all_milestones: list[dict[str, object]] = list(record['milestones'])  # type: ignore[arg-type]
    if milestone_id is not None:
        selected = [m for m in all_milestones if m['id'] == milestone_id]
        if not selected:
            raise ValueError(f'路线图 {roadmap_id} 中找不到里程碑：{milestone_id}')
    else:
        selected = all_milestones

    policy = checkpoint_policy or str(record['checkpoint_policy'])
    if policy not in VALID_ROADMAP_CHECKPOINT_POLICIES:
        raise ValueError(
            f'--checkpoint-policy 在路线图模式下必须为 {", ".join(VALID_ROADMAP_CHECKPOINT_POLICIES)} 之一'
        )
    dispatch, fallback, exec_meta = _execution_policy(cfg, max_parallel=max_parallel)

    prior_planned: set[str] = set()
    # 若只规划指定里程碑，仍把前面里程碑里已交付的任务视为已满足（未交付的前置里程碑任务会正常报 blocked）
    if milestone_id is not None:
        for m in all_milestones:
            if m['id'] == milestone_id:
                break
            for tdir in m['tasks']:  # type: ignore[union-attr]
                if tdir in db.records and relations.delivered(db.records[tdir]):
                    prior_planned.add(tdir)

    milestone_plans: list[dict[str, object]] = []
    execution_steps: list[dict[str, object]] = []
    flat_batches: list[list[dict[str, object]]] = []
    all_blocked: list[dict[str, object]] = []
    all_pending_review: list[dict[str, object]] = []
    all_skipped: list[str] = []
    all_conflicts: list[dict[str, object]] = []
    all_unscoped_warnings: list[dict[str, object]] = []

    for m in selected:
        mid = str(m['id'])
        mtitle = str(m['title'])
        task_dirs: list[str] = list(m['tasks'])  # type: ignore[arg-type]
        waves = _compute_scope_waves(
            db,
            task_dirs,
            prior_planned=prior_planned,
            include_completed=include_completed,
            exec_meta=exec_meta,
            require_exists=True,
        )
        batches: list[list[dict[str, object]]] = waves['batches']  # type: ignore[assignment]
        blocked: list[dict[str, object]] = waves['blocked']  # type: ignore[assignment]
        pending_review: list[dict[str, object]] = waves['pending_review']  # type: ignore[assignment]
        skipped: list[str] = waves['skipped_completed']  # type: ignore[assignment]
        prior_planned.update(waves['schedulable'])  # type: ignore[arg-type]

        all_blocked.extend(blocked)
        all_pending_review.extend(pending_review)
        all_skipped.extend(skipped)
        all_conflicts.extend(waves['conflicts'])  # type: ignore[arg-type]
        all_unscoped_warnings.extend(waves['unscoped_warnings'])  # type: ignore[arg-type]

        m_gates: list[dict[str, object]] = []
        review_gate_tasks = (
            [] if policy == 'none' else [
                str(item['dir'])
                for item in pending_review
                if item.get('checkpoint') == 'review'
                or (policy == 'task' and item.get('checkpoint') != 'none')
            ]
        )
        if review_gate_tasks:
            gate = {
                'gate_kind': 'pending_review',
                'milestone': mid,
                'tasks': review_gate_tasks,
                'reason': '存在待审验收检查点任务，请先完成审查与确认再继续后续波次',
            }
            m_gates.append(gate)
            execution_steps.append({'kind': 'checkpoint', **gate})

        for idx, batch in enumerate(batches, start=1):
            flat_batches.append(batch)
            execution_steps.append({
                'kind': 'batch',
                'milestone': mid,
                'batch_index': idx,
                'tasks': batch,
            })
            gate_tasks = (
                [] if policy == 'none' else [
                    str(item['dir'])
                    for item in batch
                    if item.get('checkpoint') == 'review'
                    or (policy == 'task' and item.get('checkpoint') != 'none')
                ]
            )
            if gate_tasks:
                gate = {
                    'gate_kind': 'after_task',
                    'milestone': mid,
                    'tasks': gate_tasks,
                    'reason': '任务级验收检查点：请核对交付后再继续下一批',
                }
                m_gates.append(gate)
                execution_steps.append({'kind': 'checkpoint', **gate})

        m_cp = m.get('checkpoint')
        milestone_triggers_gate = policy != 'none' and bool(batches or pending_review) and (
            m_cp == 'review' or (policy == 'milestone' and m_cp != 'none')
        )
        if milestone_triggers_gate:
            gate = {
                'gate_kind': 'after_milestone',
                'milestone': mid,
                'title': mtitle,
                'target_version': m.get('target_version'),
                'acceptance': m.get('acceptance', ''),
                'reason': f'里程碑 {mtitle} 阶段收口验收',
            }
            m_gates.append(gate)
            execution_steps.append({'kind': 'checkpoint', **gate})

        milestone_plans.append({
            'id': mid,
            'title': mtitle,
            'target_version': m.get('target_version'),
            'checkpoint': m_cp,
            'parallel_batches': batches,
            'gates': m_gates,
            'conflicts': waves['conflicts'],
            'unscoped_warnings': waves['unscoped_warnings'],
            'pending_review': pending_review,
            'blocked': blocked,
            'skipped_completed': skipped,
        })

    if policy == 'release' and (flat_batches or all_pending_review) and milestone_id is None:
        release_gate = {
            'gate_kind': 'after_release',
            'roadmap': str(record['id']),
            'title': str(record['title']),
            'reason': f'路线图 {record["title"]} 大版本收口全量验收',
        }
        execution_steps.append({'kind': 'checkpoint', **release_gate})

    next_batch, blocked_by_checkpoint, next_stop = _extract_next_action(execution_steps)
    visible_batches = ([next_batch] if next_batch else []) if only_next else flat_batches

    return {
        'roadmap': str(record['id']),
        'title': str(record['title']),
        'milestone_filter': milestone_id,
        'checkpoint_policy': policy,
        'dispatch': dispatch,
        'fallback': fallback,
        'execution': exec_meta,
        'milestones': milestone_plans,
        'parallel_batches': visible_batches,
        'next_batch': next_batch,
        'blocked_by_checkpoint': blocked_by_checkpoint,
        'execution_steps': execution_steps,
        'next_stop': next_stop,
        'conflicts': all_conflicts,
        'unscoped_warnings': all_unscoped_warnings,
        'pending_review': sorted(all_pending_review, key=lambda item: str(item['dir'])),
        'blocked': sorted(all_blocked, key=lambda item: str(item['dir'])),
        'skipped_completed': all_skipped,
        'write_boundary': WRITE_BOUNDARY_NOTE,
    }
