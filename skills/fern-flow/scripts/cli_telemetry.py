"""CLI Telemetry Specification v1 — zero-dependency single-file Python SDK.

This file is intentionally self-contained (stdlib only) so it can be BOTH:
1. Installed as the ``cli-telemetry`` Python package, AND
2. Vendored as a single file into zero-dependency Python skill CLIs.
"""

from __future__ import annotations

import contextlib
import dataclasses
import datetime as dt
import hashlib
import json
import os
import re
import secrets
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Iterator, Mapping, Sequence, TextIO

SCHEMA_VERSION = 1

_APP_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
_HARNESS_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
_FLAG_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$")
_MODEL_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._:/@-]{0,127}$")

_FALSEY = frozenset({"", "0", "false", "no", "off", "disabled"})
_SECRET_KEYS = (
    "secret",
    "token",
    "password",
    "passwd",
    "apikey",
    "api_key",
    "credential",
    "cookie",
    "auth",
)
_ALLOWED_TOKEN_KEYS = frozenset(
    {"estimated_tokens", "budget_tokens", "max_tokens", "token_budget"}
)
_SECRET_PREFIXES = (
    "sk-",
    "ghp_",
    "gho_",
    "ghu_",
    "ghs_",
    "glpat-",
    "xoxb-",
    "xoxp-",
    "akia",
    "bearer ",
)

_AUTO_HARNESS_RULES: tuple[tuple[str, tuple[str, ...], tuple[str, ...]], ...] = (
    ("claude", ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SSE_PORT"), ("CLAUDE_SESSION_ID",)),
    ("codex", ("CODEX_THREAD_ID", "CODEX_CI", "CODEX_SANDBOX", "CODEX_MANAGED_BY_NPM"), ("CODEX_THREAD_ID",)),
    ("omp", ("OMP_SESSION", "OH_MY_PI", "PI_SESSION_ID"), ("OMP_SESSION", "PI_SESSION_ID")),
    ("cursor", ("CURSOR_AGENT", "CURSOR_TRACE_ID"), ("CURSOR_TRACE_ID",)),
    ("opencode", ("OPENCODE", "OPENCODE_SESSION_ID"), ("OPENCODE_SESSION_ID",)),
    ("gemini-cli", ("GEMINI_CLI",), ()),
    ("ci", ("CI", "GITHUB_ACTIONS", "GITLAB_CI"), ()),
)

_MODEL_FALLBACK_VARS = (
    "CLAUDE_MODEL",
    "ANTHROPIC_MODEL",
    "OPENAI_MODEL",
    "GEMINI_MODEL",
)

_EXCLUDED_COMMANDS = frozenset(
    {"stats", "completion", "__complete", "__completeNoDesc", "telemetry", "help"}
)


@dataclasses.dataclass
class CallerInfo:
    harness: str
    source: str
    model: str = ""
    session_hash: str = ""

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"harness": self.harness, "source": self.source}
        if self.model:
            out["model"] = self.model
        if self.session_hash:
            out["session_hash"] = self.session_hash
        return out


@dataclasses.dataclass
class Event:
    app: str
    cmd: str
    exit_code: int = 0
    duration_ms: int = 0
    stdout_bytes: int = 0
    estimated_tokens: int = 0
    is_tty: bool = False
    caller: CallerInfo = dataclasses.field(default_factory=lambda: CallerInfo("cli", "fallback"))
    schema: int = SCHEMA_VERSION
    ts: str = ""
    app_version: str = ""
    flags: list[str] = dataclasses.field(default_factory=list)
    error_kind: str = ""
    workspace_hash: str = ""
    extra: dict[str, Any] = dataclasses.field(default_factory=dict)

    def to_dict(self, now: dt.datetime | None = None) -> dict[str, Any]:
        ts = self.ts or (now or dt.datetime.now(dt.timezone.utc)).astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        exit_code = max(0, min(255, int(self.exit_code)))
        out: dict[str, Any] = {
            "schema": SCHEMA_VERSION,
            "ts": ts,
            "app": sanitize_app_name(self.app),
            "cmd": normalize_command(self.cmd),
            "exit_code": exit_code,
            "duration_ms": max(0, int(self.duration_ms)),
            "stdout_bytes": max(0, int(self.stdout_bytes)),
            "estimated_tokens": max(0, int(self.estimated_tokens)),
            "is_tty": bool(self.is_tty),
            "caller": self.caller.to_dict(),
        }
        if self.app_version:
            out["app_version"] = self.app_version.strip()[:64]
        flags = sanitize_flags(self.flags)
        if flags:
            out["flags"] = flags
        if self.error_kind:
            out["error_kind"] = self.error_kind.strip()[:64]
        if self.workspace_hash:
            out["workspace_hash"] = self.workspace_hash
        extra = sanitize_extra(self.extra)
        if extra:
            out["extra"] = extra
        return out


def sanitize_app_name(raw: str) -> str:
    s = raw.strip().lower()
    if _APP_NAME_RE.match(s):
        return s
    chars: list[str] = []
    for ch in s:
        if ("a" <= ch <= "z") or ("0" <= ch <= "9") or ch in "._-":
            chars.append(ch)
        elif ch in " /":
            chars.append("-")
        if len(chars) >= 64:
            break
    out = "".join(chars).lstrip("._-")
    return out or "unknown-cli"


def normalize_command(cmd: str) -> str:
    s = " ".join(cmd.strip().split())
    return (s[:128] if s else "root")


def sanitize_flags(flags: Sequence[str]) -> list[str]:
    seen: set[str] = set()
    for raw in flags:
        name = raw.strip().lstrip("-").partition("=")[0]
        if _FLAG_RE.match(name):
            seen.add(name)
    return sorted(seen)


def _looks_like_secret_key(key: str) -> bool:
    k = key.lower()
    if k in _ALLOWED_TOKEN_KEYS:
        return False
    return any(tok in k for tok in _SECRET_KEYS)


def _looks_like_secret_value(val: str) -> bool:
    return val.strip().lower().startswith(_SECRET_PREFIXES)


def sanitize_model(raw: str) -> str:
    s = raw.strip()
    if not s or not _MODEL_RE.match(s) or _looks_like_secret_value(s):
        return ""
    return s


def sanitize_extra(extra: Mapping[str, Any] | None) -> dict[str, Any]:
    if not extra:
        return {}
    out: dict[str, Any] = {}
    for k, v in extra.items():
        key = str(k).strip()
        if not key or len(key) > 64 or _looks_like_secret_key(key):
            continue
        if v is None or isinstance(v, (bool, int, float)):
            out[key] = v
        elif isinstance(v, str):
            trimmed = v.strip()
            if not _looks_like_secret_value(trimmed):
                out[key] = trimmed[:128]
    return out


def app_env_prefix(app: str) -> str:
    return sanitize_app_name(app).upper().replace("-", "_").replace(".", "_")


def is_falsey(val: str) -> bool:
    return val.strip().lower() in _FALSEY


def resolve_mode(
    app: str,
    *,
    flag_disable: bool = False,
    config_enabled: bool | None = None,
    env: Mapping[str, str] | None = None,
) -> str:
    if flag_disable:
        return "disabled"
    environ = os.environ if env is None else env
    if "DO_NOT_TRACK" in environ and not is_falsey(environ["DO_NOT_TRACK"]):
        return "disabled"

    def _parse(val: str) -> str:
        low = val.strip().lower()
        if low in ("log", "debug"):
            return "log"
        if low in _FALSEY:
            return "disabled"
        return "enabled"

    if app:
        app_key = f"{app_env_prefix(app)}_TELEMETRY"
        if app_key in environ:
            return _parse(environ[app_key])
    if "AGENT_CLI_TELEMETRY" in environ:
        return _parse(environ["AGENT_CLI_TELEMETRY"])
    if config_enabled is not None:
        return "enabled" if config_enabled else "disabled"
    return "enabled"


def hash_value(salt: str, raw: str) -> str:
    s = raw.strip()
    if not s:
        return ""
    return hashlib.sha256(f"{salt}:{s}".encode("utf-8")).hexdigest()[:12]


def detect_caller(
    app: str,
    *,
    is_tui: bool = False,
    salt: str = "",
    env: Mapping[str, str] | None = None,
    probe_model: bool = True,
) -> CallerInfo:
    environ = os.environ if env is None else env
    prefix = app_env_prefix(app) if app else ""

    harness = ""
    source = ""
    matched_session_vars: tuple[str, ...] = ()

    if prefix and f"{prefix}_CALLER" in environ:
        cand = environ[f"{prefix}_CALLER"].strip().lower()
        if _HARNESS_RE.match(cand):
            harness, source = cand, "explicit"
    if not harness and "AGENT_CLI_HARNESS" in environ:
        cand = environ["AGENT_CLI_HARNESS"].strip().lower()
        if _HARNESS_RE.match(cand):
            harness, source = cand, "explicit"
    if not harness:
        for name, detect_vars, sess_vars in _AUTO_HARNESS_RULES:
            if any(environ.get(v, "").strip() for v in detect_vars):
                harness, source = name, "auto"
                matched_session_vars = sess_vars
                break
    if not harness:
        harness = "tui" if is_tui else "cli"
        source = "fallback"

    model = ""
    model_vars: list[str] = []
    if prefix:
        model_vars.append(f"{prefix}_MODEL")
    model_vars.append("AGENT_CLI_MODEL")
    model_vars.extend(_MODEL_FALLBACK_VARS)
    for var in model_vars:
        raw_val = environ.get(var, "").strip()
        if raw_val:
            model = sanitize_model(raw_val)
            break

    if probe_model and not model and harness in ("claude", "codex", "pi", "omp"):
        try:
            from attribution import probe_host_model

            probe_host = harness
            if harness == "omp" and environ.get("PI_SESSION_ID", "").strip() and not (
                environ.get("OMP_SESSION", "").strip() or environ.get("OH_MY_PI", "").strip()
            ):
                probe_host = "pi"
            home_str = environ.get("HOME", "").strip() or environ.get("USERPROFILE", "").strip()
            probe_home = Path(home_str) if home_str else None
            probed, _ = probe_host_model(probe_host, environ, home=probe_home)
            if probed:
                model = probed
        except Exception:
            pass

    session_hash = ""
    session_vars: list[str] = []
    if prefix:
        session_vars.append(f"{prefix}_SESSION")
    session_vars.append("AGENT_CLI_SESSION")
    if matched_session_vars:
        session_vars.extend(matched_session_vars)
    else:
        for name, _, sess_vars in _AUTO_HARNESS_RULES:
            if name == harness:
                session_vars.extend(sess_vars)
                break
    for var in session_vars:
        raw_val = environ.get(var, "").strip()
        if raw_val:
            session_hash = hash_value(salt, raw_val)
            break

    return CallerInfo(harness=harness, source=source, model=model, session_hash=session_hash)


def _token_weight(raw: bytes) -> int:
    """Accumulate quarter-tokens; rounding each chunk would overcount."""
    weight = 0
    for b in raw:
        if b < 0x80:
            weight += 1
        elif b >= 0xC0:
            weight += 6
    return weight


def estimate_tokens(data: bytes | str) -> int:
    """Estimate tokens for one UTF-8 string or byte sequence."""
    raw = data.encode("utf-8") if isinstance(data, str) else data
    return (_token_weight(raw) + 3) // 4


class CountingWriter:
    """Zero-buffer stdout wrapper tracking bytes and deterministic estimated tokens."""

    def __init__(self, stream: TextIO) -> None:
        self._stream = stream
        self.total_bytes = 0
        self._weight = 0

    def write(self, s: str) -> int:
        n = self._stream.write(s)
        raw = s[:n].encode("utf-8")
        self.total_bytes += len(raw)
        self._weight += _token_weight(raw)
        return n

    def flush(self) -> None:
        self._stream.flush()

    def isatty(self) -> bool:
        return bool(getattr(self._stream, "isatty", lambda: False)())

    def __getattr__(self, name: str) -> Any:
        return getattr(self._stream, name)

    @property
    def estimated_tokens(self) -> int:
        return (self._weight + 3) // 4


def _expand_home(raw: str) -> Path:
    return Path(os.path.expanduser(raw.strip()))


def default_state_root(env: Mapping[str, str] | None = None) -> Path:
    environ = os.environ if env is None else env
    custom = environ.get("AGENT_CLI_TELEMETRY_DIR", "").strip()
    if custom:
        return _expand_home(custom)
    return _platform_state_root(environ)


def _platform_state_root(environ: Mapping[str, str]) -> Path:
    xdg = environ.get("XDG_STATE_HOME", "").strip()
    if xdg:
        return _expand_home(xdg)
    if sys.platform == "win32":
        local_app = environ.get("LOCALAPPDATA", "").strip()
        if local_app:
            return _expand_home(local_app)
    home_override = environ.get("HOME", "").strip()
    home = Path(home_override) if home_override else Path.home()
    if sys.platform == "darwin":
        return home / "Library" / "Application Support"
    return home / ".local" / "state"


def registry_path(env: Mapping[str, str] | None = None) -> Path:
    return default_state_root(env=env) / "cli-telemetry" / "registry.json"


def resolve_app_dir(
    app: str,
    *,
    explicit_dir: str | Path | None = None,
    config_dir: str | Path | None = None,
    env: Mapping[str, str] | None = None,
) -> tuple[Path, bool]:
    """Resolve storage dir following 5-layer precedence (Spec v1.1 §2).

    Returns ``(path, is_custom)`` where ``is_custom`` is True for layers 1–3.
    """
    environ = os.environ if env is None else env
    safe = sanitize_app_name(app)
    if explicit_dir is not None and str(explicit_dir).strip():
        return _expand_home(str(explicit_dir)), True
    if app:
        app_dir_key = f"{app_env_prefix(app)}_TELEMETRY_DIR"
        app_dir = environ.get(app_dir_key, "").strip()
        if app_dir:
            return _expand_home(app_dir), True
    if config_dir is not None and str(config_dir).strip():
        return _expand_home(str(config_dir)), True
    global_dir = environ.get("AGENT_CLI_TELEMETRY_DIR", "").strip()
    if global_dir:
        return _expand_home(global_dir) / safe, False
    return _platform_state_root(environ) / safe / "telemetry", False


def app_telemetry_dir(app: str, env: Mapping[str, str] | None = None) -> Path:
    path, _ = resolve_app_dir(app, env=env)
    return path


def _can_auto_register(env: Mapping[str, str] | None) -> bool:
    if env is None:
        return True
    return any(
        env.get(k, "").strip()
        for k in ("AGENT_CLI_TELEMETRY_DIR", "XDG_STATE_HOME", "HOME", "LOCALAPPDATA")
    )


def _write_private_json(target: Path, data: Mapping[str, Any]) -> None:
    """Publish a 0600 file without changing permissions of an existing directory."""
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=target.parent,
        prefix=f".{target.name}-", suffix=".tmp", delete=False,
    )
    try:
        with tmp:
            json.dump(data, tmp, ensure_ascii=False, indent=2)
            tmp.write("\n")
        os.replace(tmp.name, target)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp.name)
        raise


def _read_registry(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"schema": SCHEMA_VERSION, "apps": {}}
    if not isinstance(data, dict) or not isinstance(data.get("apps"), dict):
        raise ValueError("Invalid telemetry registry")
    if data.get("schema", 0) not in (0, SCHEMA_VERSION):
        raise ValueError("Unsupported telemetry registry")
    data["schema"] = SCHEMA_VERSION
    return data


@contextlib.contextmanager
def _registry_lock(path: Path) -> Iterator[None]:
    # Shared with Go/TS. Only new or changed locations contend for the lock.
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    lock = path.with_name(path.name + ".lock")
    deadline = time.monotonic() + 0.25
    while True:
        try:
            lock.mkdir(mode=0o700)
            break
        except FileExistsError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.002)
    try:
        yield
    finally:
        lock.rmdir()


def register_app_dir(
    app: str,
    directory: str | Path,
    *,
    env: Mapping[str, str] | None = None,
    now: dt.datetime | None = None,
) -> None:
    """Best-effort atomic registration of a custom telemetry dir into registry.json."""
    clean_dir = str(_expand_home(str(directory)).resolve())
    safe = sanitize_app_name(app)
    reg_file = registry_path(env=env)

    def registered(data: dict[str, Any]) -> bool:
        entry = data["apps"].get(safe)
        return isinstance(entry, dict) and entry.get("dir") == clean_dir

    if registered(_read_registry(reg_file)):
        return
    with _registry_lock(reg_file):
        data = _read_registry(reg_file)
        if registered(data):
            return
        t = (now or dt.datetime.now(dt.timezone.utc)).astimezone(dt.timezone.utc)
        data["apps"][safe] = {
            "dir": clean_dir,
            "updated_at": t.strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        _write_private_json(reg_file, data)


def write_dashboard_manifest(directory: str | Path, manifest: Mapping[str, Any]) -> Path:
    """Write `<dir>/dashboard.json` atomically so unified viewers render custom L2 plugin panels."""
    target = _expand_home(str(directory)) / "dashboard.json"
    body = dict(manifest)
    body.setdefault("schema", SCHEMA_VERSION)
    _write_private_json(target, body)
    return target


def load_or_create_salt(directory: Path) -> str:
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    salt_path = directory / "salt"
    if salt_path.exists():
        val = salt_path.read_text(encoding="utf-8").strip()
        if val:
            return val
    salt = secrets.token_hex(16)
    try:
        fd = os.open(str(salt_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(salt + "\n")
        return salt
    except FileExistsError:
        return salt_path.read_text(encoding="utf-8").strip()


def monthly_file_name(now: dt.datetime | None = None) -> str:
    t = (now or dt.datetime.now(dt.timezone.utc)).astimezone(dt.timezone.utc)
    return f"events-{t.strftime('%Y-%m')}.jsonl"


def write_event(
    event: Event,
    *,
    directory: str | Path | None = None,
    config_dir: str | Path | None = None,
    mode: str | None = None,
    stderr: TextIO | None = None,
    env: Mapping[str, str] | None = None,
    now: dt.datetime | None = None,
    auto_register: bool = True,
) -> None:
    resolved_mode = mode or resolve_mode(event.app, env=env)
    if resolved_mode == "disabled":
        return
    t = (now or dt.datetime.now(dt.timezone.utc)).astimezone(dt.timezone.utc)
    payload = json.dumps(event.to_dict(now=t), ensure_ascii=False, separators=(",", ":"))
    if resolved_mode == "log":
        out = stderr if stderr is not None else sys.stderr
        out.write(f"[cli-telemetry] {payload}\n")
        return
    target_dir, is_custom = resolve_app_dir(
        event.app,
        explicit_dir=directory,
        config_dir=config_dir,
        env=env,
    )
    target_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    target_file = target_dir / monthly_file_name(t)
    fd = os.open(str(target_file), os.O_CREAT | os.O_APPEND | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as fh:
        fh.write(payload + "\n")
    if is_custom and auto_register and _can_auto_register(env):
        with contextlib.suppress(Exception):
            register_app_dir(event.app, target_dir, env=env, now=t)


class TelemetrySession:
    """Mutable per-command context object yielded by track_command()."""

    def __init__(self) -> None:
        self.extra: dict[str, Any] = {}
        self.workspace_path: str = ""
        self.error_kind: str = ""
        self.exit_code: int = 0
        self.suppressed: bool = False

    def record_extra(self, key: str, value: Any) -> None:
        self.extra[key] = value


@contextlib.contextmanager
def track_command(
    app: str,
    cmd: str,
    *,
    app_version: str = "",
    flags: Sequence[str] = (),
    flag_disable: bool = False,
    config_enabled: bool | None = None,
    directory: str | Path | None = None,
    config_dir: str | Path | None = None,
    env: Mapping[str, str] | None = None,
    capture_stdout: bool = True,
) -> Iterator[TelemetrySession]:
    """Context manager capturing duration, exit code, stdout tokens, and extra metrics."""
    session = TelemetrySession()
    mode = resolve_mode(app, flag_disable=flag_disable, config_enabled=config_enabled, env=env)
    norm_cmd = normalize_command(cmd)
    head = norm_cmd.split(" ", 1)[0]
    if mode == "disabled" or head in _EXCLUDED_COMMANDS or norm_cmd in _EXCLUDED_COMMANDS:
        yield session
        return

    is_tty = bool(getattr(sys.stdout, "isatty", lambda: False)())
    cw: CountingWriter | None = None
    orig_stdout = sys.stdout
    if capture_stdout:
        cw = CountingWriter(orig_stdout)
        sys.stdout = cw  # type: ignore[assignment]

    start = time.monotonic()
    try:
        yield session
    except SystemExit as exc:
        code = exc.code
        session.exit_code = code if isinstance(code, int) else (1 if code else 0)
        if session.exit_code != 0 and not session.error_kind:
            session.error_kind = "exit_nonzero"
        raise
    except Exception:
        session.exit_code = 1
        if not session.error_kind:
            session.error_kind = "runtime"
        raise
    finally:
        if capture_stdout:
            sys.stdout = orig_stdout
        elapsed_ms = int((time.monotonic() - start) * 1000)
        if not session.suppressed:
            with contextlib.suppress(Exception):
                target_dir, _ = resolve_app_dir(
                    app,
                    explicit_dir=directory,
                    config_dir=config_dir,
                    env=env,
                )
                salt = load_or_create_salt(target_dir) if mode == "enabled" else ""
                caller = detect_caller(app, salt=salt, env=env)
                ev = Event(
                    app=app,
                    app_version=app_version,
                    cmd=norm_cmd,
                    flags=list(flags),
                    exit_code=session.exit_code,
                    error_kind=session.error_kind if session.exit_code != 0 else "",
                    duration_ms=elapsed_ms,
                    stdout_bytes=cw.total_bytes if cw else 0,
                    estimated_tokens=cw.estimated_tokens if cw else 0,
                    is_tty=is_tty,
                    caller=caller,
                    workspace_hash=hash_value(salt, session.workspace_path),
                    extra=session.extra,
                )
                write_event(
                    ev,
                    directory=directory,
                    config_dir=config_dir,
                    mode=mode,
                    env=env,
                )
