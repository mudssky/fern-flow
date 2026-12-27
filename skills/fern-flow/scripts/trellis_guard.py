"""在共享任务库写入前检查 Trellis 原生约束，不执行其脚本或改动会话。"""

import os
import stat
from pathlib import Path

from config import Config
from storage import VALID_NON_DELIVERY_RESOLUTIONS, is_link, load_strict_json

_VERIFIED_VERSIONS = ('0.6.17',)


def _present(path: Path, *, directory: bool = False) -> bool:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    if not expected(info.st_mode) or is_link(info):
        raise ValueError(f'无法安全核实 Trellis 路径，拒绝链接或异常类型：{path}')
    return True


def _check_pointer(path: Path, tasks: Path, name: str, *, legacy: bool = False) -> None:
    if not _present(path):
        return
    try:
        text = path.read_text(encoding='utf-8-sig')
        if legacy:
            ref = text.strip()
        else:
            session = load_strict_json(text)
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
        raise ValueError(f'任务仍被会话占用，拒绝归档：{path.name}')


def _is_coordination_parent(record: dict | None) -> bool:
    """判断是否为仅协调子任务、无独立 worktree 的父任务。"""
    if not isinstance(record, dict):
        return False
    children = record.get('children')
    if not isinstance(children, list) or not children:
        return False
    return not (record.get('worktree_path') or '').strip()


def guard(
    cfg: Config,
    name: str,
    action: str,
    record: dict | None = None,
    *,
    resolution: str | None = None,
) -> None:
    """校验共享库版本、开工清单或归档条件；无法判定时拒绝对应写入。"""
    base = cfg.project / '.trellis'
    if cfg.tasks != base / 'tasks':
        return
    version = base / '.version'
    if _present(version):
        actual = version.read_text(encoding='utf-8').strip()
        if actual not in _VERIFIED_VERSIONS:
            supported = ', '.join(_VERIFIED_VERSIONS)
            raise ValueError(
                f'未验证的 Trellis 模板版本：{actual or "<空>"}（已验证：{supported}），拒绝写入共享库'
            )
    if action == 'start':
        coordination_parent = _is_coordination_parent(record)
        for kind in ('implement', 'check'):
            manifest = cfg.tasks / name / f'{kind}.jsonl'
            if _present(manifest):
                lines = [s for s in manifest.read_text(encoding='utf-8').splitlines() if s.strip()]
                # 旧 Trellis 纯协调型父任务常残留 0 字节/空白占位清单，实际交付由子任务承担；
                # 仅放行空占位清单，若清单已有内容仍须严格校验每行 file/reason 合法性。
                if not lines and coordination_parent:
                    continue
                rows = [load_strict_json(s) for s in lines]
                if not rows or not all(isinstance(row, dict) and all(
                        isinstance(row.get(key), str) and row[key].strip() for key in ('file', 'reason')
                ) for row in rows):
                    raise ValueError(f'开工清单缺少有效的 file/reason：{manifest}')
    if action != 'archive':
        return
    if record is None:
        raise ValueError('缺少 Trellis 归档元数据')
    # 三类旧 Trellis 历史记录常遗留建项默认 base_branch=main 与 branch=null：
    # 1. planning/blocked 态任务的 cancelled/superseded/deferred 非交付归档（含未开独立分支的挂起项）；
    # 2. 已验收完成（completed）且从未在 Trellis 建立独立分支或 worktree 的任务（直接经 FernFlow 交付）；
    # 3. 仅协调子任务、无独立分支/worktree 的父任务（子任务交付/归档前置仍由 _move 强制校验）。
    # 若存在 worktree_path、branch==base_branch（非 planning/blocked 非交付归档）或会话占用，仍严格拦截。
    branch = (record.get('branch') or '').strip()
    worktree = (record.get('worktree_path') or '').strip()
    skip_branch_check = (
        (record.get('status') in ('planning', 'blocked') and resolution in VALID_NON_DELIVERY_RESOLUTIONS and not worktree)
        or (record.get('status') == 'completed' and not branch and not worktree)
        or (_is_coordination_parent(record) and not branch)
    )
    if not skip_branch_check:
        base_branch = (record.get('base_branch') or '').strip()
        if base_branch and (not branch or branch == base_branch):
            raise ValueError('无法核实 branch 与 base_branch 的归档条件，拒绝移动任务')
    _check_pointer(base / '.current-task', cfg.tasks, name, legacy=True)
    runtime = base / '.runtime'
    sessions = runtime / 'sessions'
    if _present(runtime, directory=True) and _present(sessions, directory=True):
        # 不用 glob：无权限枚举时不能把会话目录当作空目录。
        for path in sessions.iterdir():
            if path.suffix.lower() == '.json':
                _check_pointer(path, cfg.tasks, name)
