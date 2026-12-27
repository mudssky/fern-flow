"""模型署名与宿主会话探针：纯标准库只读探测，支持多模型去重与 Git trailer 格式化。"""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
from collections.abc import Mapping
from pathlib import Path

from cli_telemetry import detect_caller, sanitize_model

ATTRIBUTION_MODES = ('off', 'trailer', 'co-author')
DEFAULT_TRAILER_KEY = 'Assisted-By'
DEFAULT_EMAIL_DOMAIN = 'users.noreply.local'
_TRAILER_KEY_RE = re.compile(r'^[A-Za-z][A-Za-z0-9-]{0,63}$')
_TRAILER_LINE_RE = re.compile(
    r'^(?:[A-Za-z][A-Za-z0-9-]*:\s+\S|(?:Closes|Fixes|Resolves|Refs)\s+\S)',
    re.I,
)
_TAIL_READ_BYTES = 256 * 1024
_ACTIVE_SESSION_WINDOW_SEC = 2 * 60 * 60
_MAX_PID_DEPTH = 16
_NON_MODEL_HOSTS = frozenset({'', 'cli', 'tui'})


def validate_trailer_key(value: object, *, label: str = 'attribution.trailerKey') -> str:
    """校验 Git trailer 键名（仅允许字母开头，字母/数字/连字符）。"""
    if not isinstance(value, str) or not _TRAILER_KEY_RE.fullmatch(value.strip()):
        raise ValueError(f'{label} 必须是合法的 Git trailer 键名（如 Assisted-By）')
    return value.strip()


def validate_contributor(raw: object, *, label: str = 'contributor') -> dict[str, str]:
    """校验并规范化单条模型贡献者记录。"""
    if not isinstance(raw, dict):
        raise ValueError(f'{label} 必须为 JSON 对象')
    allowed = {'model', 'host'}
    extra = sorted(set(raw) - allowed)
    if extra:
        raise ValueError(f'{label} 包含未知字段：{", ".join(extra)}')
    raw_model = raw.get('model')
    if not isinstance(raw_model, str) or not raw_model.strip():
        raise ValueError(f'{label}.model 必须为非空字符串')
    model = sanitize_model(raw_model)
    if not model:
        raise ValueError(f'{label}.model 包含非法字符或敏感模式：{raw_model!r}')
    entry: dict[str, str] = {'model': model}
    raw_host = raw.get('host')
    if raw_host is not None:
        if not isinstance(raw_host, str):
            raise ValueError(f'{label}.host 必须为字符串或 null')
        host = raw_host.strip().lower()
        if host and host not in _NON_MODEL_HOSTS:
            entry['host'] = host
    return entry


def merge_contributors(
    existing: list[dict[str, str]] | None,
    additions: list[dict[str, str]] | None,
) -> list[dict[str, str]]:
    """按 (model, host) 合并多条模型贡献者记录并保持顺序；同模型有宿主信息时优先保留带宿主版本。"""
    result: list[dict[str, str]] = []
    index_by_key: dict[tuple[str, str], int] = {}
    bare_index_by_model: dict[str, int] = {}

    for group in (existing or [], additions or []):
        for item in group:
            clean = validate_contributor(item)
            model = clean['model']
            host = clean.get('host', '')
            key = (model.casefold(), host.casefold())
            if key in index_by_key:
                continue
            if host and model.casefold() in bare_index_by_model:
                # 已有同模型但无 host 的占位项时原地升级，避免同一模型重复署两条。
                pos = bare_index_by_model.pop(model.casefold())
                old_key = (model.casefold(), '')
                index_by_key.pop(old_key, None)
                result[pos] = clean
                index_by_key[key] = pos
                continue
            if not host and any(k[0] == model.casefold() for k in index_by_key):
                continue
            pos = len(result)
            result.append(clean)
            index_by_key[key] = pos
            if not host:
                bare_index_by_model[model.casefold()] = pos
    return result


def parse_model_input(raw: str, *, default_host: str = '') -> dict[str, str]:
    """解析单条 --model 参数，支持 `model` 或 `model (host)` 形式。"""
    text = raw.strip()
    host = default_host.strip().lower()
    m = re.fullmatch(r'(.+?)\s*\(([a-z0-9._-]+)\)', text, re.I)
    if m:
        text = m.group(1).strip()
        host = m.group(2).strip().lower()
    model = sanitize_model(text)
    if not model:
        raise ValueError(f'无效的模型署名：{raw!r}')
    entry: dict[str, str] = {'model': model}
    if host and host not in _NON_MODEL_HOSTS:
        entry['host'] = host
    return entry


def _read_tail_lines(path: Path, *, max_bytes: int = _TAIL_READ_BYTES) -> list[str]:
    """仅读取文件尾部限定字节内的文本行，避免大日志拖慢 CLI。"""
    try:
        size = path.stat().st_size
        with path.open('rb') as fh:
            if size > max_bytes:
                fh.seek(size - max_bytes)
                raw = fh.read()
                nl = raw.find(b'\n')
                if nl >= 0:
                    raw = raw[nl + 1:]
            else:
                raw = fh.read()
        return raw.decode('utf-8', errors='replace').splitlines()
    except OSError:
        return []


def _parent_pid(pid: int) -> int | None:
    """跨平台查询父进程 PID（Linux 读 /proc，macOS 退回 ps）；失败返回 None。"""
    if pid <= 1:
        return None
    proc_stat = Path(f'/proc/{pid}/stat')
    if proc_stat.is_file():
        try:
            text = proc_stat.read_text(encoding='utf-8', errors='replace')
            rparen = text.rfind(')')
            if rparen >= 0:
                fields = text[rparen + 2:].split()
                if len(fields) >= 2:
                    ppid = int(fields[1])
                    return ppid if ppid > 0 and ppid != pid else None
        except (OSError, ValueError):
            pass
    if os.name == 'posix':
        try:
            out = subprocess.run(
                ['ps', '-o', 'ppid=', '-p', str(pid)],
                capture_output=True,
                text=True,
                stdin=subprocess.DEVNULL,
                timeout=1.5,
            )
            if out.returncode == 0 and out.stdout.strip().isdigit():
                ppid = int(out.stdout.strip())
                return ppid if ppid > 0 and ppid != pid else None
        except (OSError, subprocess.SubprocessError, ValueError):
            pass
    return None


def _ancestor_pids(start_pid: int | None = None) -> list[int]:
    """返回从当前进程向上的 PID 链（最多 _MAX_PID_DEPTH 级）。"""
    cur = os.getpid() if start_pid is None else start_pid
    chain: list[int] = []
    seen: set[int] = set()
    for _ in range(_MAX_PID_DEPTH):
        if cur <= 1 or cur in seen:
            break
        seen.add(cur)
        chain.append(cur)
        nxt = _parent_pid(cur)
        if nxt is None:
            break
        cur = nxt
    return chain


def _extract_claude_model(jsonl_path: Path) -> str:
    """从 Claude Code 会话 JSONL 尾部提取最近一次 assistant 响应的真实 model。"""
    for line in reversed(_read_tail_lines(jsonl_path)):
        if '"model"' not in line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if not isinstance(row, dict):
            continue
        msg = row.get('message')
        cand = msg.get('model') if isinstance(msg, dict) else None
        if not cand:
            cand = row.get('model')
        if isinstance(cand, str) and cand.strip():
            clean = sanitize_model(cand)
            if clean:
                return clean
    return ''


def _probe_claude_model(
    env: Mapping[str, str],
    home: Path,
    *,
    start_pid: int | None = None,
) -> str:
    """通过 CLAUDE_SESSION_ID 或父进程 PID 链精确匹配 Claude Code 会话模型，绝不跨窗口串台。"""
    claude_dir = home / '.claude'
    if not claude_dir.is_dir():
        return ''
    session_id = env.get('CLAUDE_SESSION_ID', '').strip()
    if not session_id:
        sessions_dir = claude_dir / 'sessions'
        if sessions_dir.is_dir():
            for pid in _ancestor_pids(start_pid):
                sess_file = sessions_dir / f'{pid}.json'
                if not sess_file.is_file():
                    continue
                try:
                    data = json.loads(sess_file.read_text(encoding='utf-8', errors='replace'))
                except (OSError, ValueError):
                    continue
                sid = data.get('sessionId') if isinstance(data, dict) else None
                if isinstance(sid, str) and sid.strip():
                    session_id = sid.strip()
                    break
    if not session_id:
        return ''
    projects_dir = claude_dir / 'projects'
    if not projects_dir.is_dir():
        return ''
    target_name = f'{session_id}.jsonl'
    try:
        for proj in projects_dir.iterdir():
            if not proj.is_dir():
                continue
            cand = proj / target_name
            if cand.is_file():
                model = _extract_claude_model(cand)
                if model:
                    return model
    except OSError:
        return ''
    return ''


def _extract_codex_model(jsonl_path: Path) -> str:
    """从 Codex 会话 JSONL 尾部提取最新的 turn_context / payload.model。"""
    for line in reversed(_read_tail_lines(jsonl_path)):
        if '"model"' not in line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if not isinstance(row, dict):
            continue
        payload = row.get('payload')
        cand = payload.get('model') if isinstance(payload, dict) else None
        if not cand:
            cand = row.get('model')
        if isinstance(cand, str) and cand.strip():
            clean = sanitize_model(cand)
            if clean:
                return clean
    return ''


def _read_codex_config_model(config_toml: Path) -> str:
    """兜底读取 ~/.codex/config.toml 顶层的 model = "..." 配置。"""
    if not config_toml.is_file():
        return ''
    try:
        for raw in config_toml.read_text(encoding='utf-8', errors='replace').splitlines():
            line = raw.strip()
            if not line or line.startswith('#'):
                continue
            if line.startswith('['):
                break
            m = re.match(r'^model\s*=\s*["\']([^"\']+)["\']', line)
            if m:
                clean = sanitize_model(m.group(1))
                if clean:
                    return clean
    except OSError:
        pass
    return ''


def _probe_codex_model(env: Mapping[str, str], home: Path) -> str:
    """优先按 CODEX_THREAD_ID 匹配 Codex 会话日志，找不到时回退 config.toml 顶层 model。"""
    codex_dir = home / '.codex'
    if not codex_dir.is_dir():
        return ''
    thread_id = env.get('CODEX_THREAD_ID', '').strip()
    if thread_id:
        sessions_dir = codex_dir / 'sessions'
        if sessions_dir.is_dir():
            matches: list[tuple[float, Path]] = []
            try:
                for path in sessions_dir.rglob(f'*{thread_id}*.jsonl'):
                    if path.is_file():
                        matches.append((path.stat().st_mtime, path))
            except OSError:
                matches = []
            matches.sort(key=lambda item: item[0], reverse=True)
            for _, path in matches[:3]:
                model = _extract_codex_model(path)
                if model:
                    return model
    return _read_codex_config_model(codex_dir / 'config.toml')


def _extract_pi_omp_model(jsonl_path: Path) -> str:
    """从 Pi / OMP 会话 JSONL 尾部提取最新 model_usage / model_change / message.model。"""
    for line in reversed(_read_tail_lines(jsonl_path)):
        if 'model' not in line.lower():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if not isinstance(row, dict):
            continue
        for key in ('modelId', 'model'):
            cand = row.get(key)
            if isinstance(cand, str) and cand.strip():
                clean = sanitize_model(cand)
                if clean:
                    return clean
        msg = row.get('message')
        if isinstance(msg, dict):
            cand = msg.get('model')
            if isinstance(cand, str) and cand.strip():
                clean = sanitize_model(cand)
                if clean:
                    return clean
    return ''


def _probe_pi_or_omp_model(
    kind: str,
    env: Mapping[str, str],
    home: Path,
    cwd: Path | None,
) -> str:
    """按会话 ID 或工作目录编码匹配 Pi / OMP 的明文 JSONL 会话日志。"""
    if kind == 'pi':
        sessions_dir = home / '.pi' / 'agent' / 'sessions'
        session_id = env.get('PI_SESSION_ID', '').strip()
    else:
        sessions_dir = home / '.omp' / 'agent' / 'sessions'
        session_id = env.get('OMP_SESSION', '').strip()
    if not sessions_dir.is_dir():
        return ''

    if session_id:
        matches: list[tuple[float, Path]] = []
        try:
            for path in sessions_dir.rglob(f'*{session_id}*.jsonl'):
                if path.is_file() and path.name != 'changes.jsonl':
                    matches.append((path.stat().st_mtime, path))
        except OSError:
            matches = []
        matches.sort(key=lambda item: item[0], reverse=True)
        for _, path in matches[:3]:
            model = _extract_pi_omp_model(path)
            if model:
                return model

    if cwd is None:
        return ''
    norm = str(cwd).replace('\\', '/').strip('/')
    slug_variants = {
        f'--{norm.replace("/", "-")}--',
        f'-{norm.replace("/", "-")}',
    }
    home_str = str(home).replace('\\', '/').strip('/')
    if norm.startswith(home_str + '/'):
        rel_home = norm[len(home_str) + 1:]
        slug_variants.add(f'-{rel_home.replace("/", "-")}')

    now = time.time()
    recent: list[tuple[float, Path]] = []
    try:
        for subdir in sessions_dir.iterdir():
            if not subdir.is_dir() or subdir.name not in slug_variants:
                continue
            for path in subdir.glob('*.jsonl'):
                if not path.is_file() or path.name == 'changes.jsonl':
                    continue
                mtime = path.stat().st_mtime
                if now - mtime <= _ACTIVE_SESSION_WINDOW_SEC:
                    recent.append((mtime, path))
    except OSError:
        return ''
    recent.sort(key=lambda item: item[0], reverse=True)
    for _, path in recent[:2]:
        model = _extract_pi_omp_model(path)
        if model:
            return model
    return ''


def probe_host_model(
    host: str,
    env: Mapping[str, str],
    *,
    home: Path | None = None,
    cwd: Path | None = None,
    start_pid: int | None = None,
) -> tuple[str, str]:
    """按已识别的宿主名只读探测会话模型；返回 (model, source)，探不到返回 ('', 'none')。"""
    user_home = Path.home() if home is None else home
    if host == 'claude':
        model = _probe_claude_model(env, user_home, start_pid=start_pid)
        return (model, 'probe:claude') if model else ('', 'none')
    if host == 'codex':
        model = _probe_codex_model(env, user_home)
        return (model, 'probe:codex') if model else ('', 'none')
    if host == 'pi':
        model = _probe_pi_or_omp_model('pi', env, user_home, cwd)
        return (model, 'probe:pi') if model else ('', 'none')
    if host == 'omp':
        model = _probe_pi_or_omp_model('omp', env, user_home, cwd)
        return (model, 'probe:omp') if model else ('', 'none')
    return '', 'none'


def detect_host_and_model(
    *,
    env: Mapping[str, str] | None = None,
    cwd: Path | None = None,
    home: Path | None = None,
    start_pid: int | None = None,
) -> dict[str, str]:
    """统一探测当前运行宿主与模型名；优先级为环境变量 > 宿主会话探针，探不到返回空串。"""
    environ = os.environ if env is None else env
    user_home = Path.home() if home is None else home
    caller = detect_caller('fern-flow', env=environ, probe_model=False)
    host = caller.harness
    if host == 'omp' and environ.get('PI_SESSION_ID', '').strip() and not (
        environ.get('OMP_SESSION', '').strip() or environ.get('OH_MY_PI', '').strip()
    ):
        host = 'pi'
    if host in _NON_MODEL_HOSTS and environ.get('PI_CODING_AGENT_DIR', '').strip():
        host = 'pi'

    if caller.model:
        return {'model': caller.model, 'host': '' if host in _NON_MODEL_HOSTS else host, 'source': 'env'}

    model, source = probe_host_model(host, environ, home=user_home, cwd=cwd, start_pid=start_pid)
    return {
        'model': model,
        'host': '' if host in _NON_MODEL_HOSTS else host,
        'source': source,
    }


def format_attribution_trailers(
    contributors: list[dict[str, str]],
    *,
    mode: str,
    trailer_key: str = DEFAULT_TRAILER_KEY,
    include_host: bool = True,
    email_domain: str = DEFAULT_EMAIL_DOMAIN,
) -> list[str]:
    """按生效模式将多条贡献者记录格式化为标准 Git trailer 行列表。"""
    if mode == 'off' or not contributors:
        return []
    lines: list[str] = []
    for item in merge_contributors([], contributors):
        model = item['model']
        host = item.get('host', '')
        if mode == 'co-author':
            slug = re.sub(r'[^a-z0-9._-]+', '-', model.lower()).strip('-') or 'agent'
            display = f'{model} ({host})' if include_host and host else model
            lines.append(f'Co-Authored-By: {display} <{slug}@{email_domain}>')
        else:
            value = f'{model} ({host})' if include_host and host else model
            lines.append(f'{trailer_key}: {value}')
    return lines


def append_trailers(message: str, trailers: list[str]) -> tuple[str, list[str]]:
    """按 Git trailer 规范将未重复的 trailer 追加到提交说明末尾；返回 (最终消息, 实际新增行)。"""
    if not trailers:
        return message, []
    existing_lines = {line.strip().casefold() for line in message.splitlines() if line.strip()}
    to_add = [line for line in trailers if line.strip().casefold() not in existing_lines]
    if not to_add:
        return message, []
    base = message.rstrip()
    non_empty = [line for line in base.splitlines() if line.strip()]
    has_trailing_trailer = bool(non_empty and _TRAILER_LINE_RE.match(non_empty[-1].strip()))
    sep = '\n' if has_trailing_trailer else '\n\n'
    return base + sep + '\n'.join(to_add), to_add
