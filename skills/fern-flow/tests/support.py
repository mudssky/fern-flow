"""在与开发仓和用户目录隔离的工作区，通过真实入口验证技能。"""

import io
import json
import os
import subprocess
import sys
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

SKILL = Path(__file__).resolve().parents[1]
SCRIPTS = SKILL / 'scripts'
DEFAULT_SCRIPT = (SCRIPTS / 'task.py').resolve()

_TASK_MODULE = None
_TASK_PARSER = None


def _load_task():
    """惰性加载 task 模块与只读解析器，避免高频 CLI 测试重复冷启动 Python。"""
    global _TASK_MODULE, _TASK_PARSER
    if _TASK_MODULE is None:
        scripts_dir = str(SCRIPTS)
        if scripts_dir not in sys.path:
            sys.path.insert(0, scripts_dir)
        import task as task_mod

        _TASK_MODULE = task_mod
        _TASK_PARSER = task_mod.parser()
    return _TASK_MODULE, _TASK_PARSER


class Project(TestCase):
    use_subprocess = False

    def setUp(self):
        sandbox = TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        self.home = Path(sandbox.name).resolve()
        self.repo = self.home / 'project'
        self.repo.mkdir()
        self.env = {k: v for k, v in os.environ.items() if k in (
            'PATH', 'SYSTEMROOT', 'SystemRoot', 'WINDIR', 'COMSPEC', 'TEMP', 'TMP', 'PATHEXT')}
        self.env.update(HOME=str(self.home), USERPROFILE=str(self.home),
                        XDG_CONFIG_HOME=str(self.home / '.config'),
                        APPDATA=str(self.home / 'appdata'), PYTHONUTF8='1',
                        PYTHONDONTWRITEBYTECODE='1', GIT_CONFIG_NOSYSTEM='1')
        self.script = SKILL / 'scripts' / 'task.py'

    def _run_cli(self, args, *, cwd=None, env_extra=None, use_subprocess=None):
        """执行 FernFlow CLI 并返回 (returncode, stdout, stderr)。

        默认走进程内直调以消除重复 Python 启动与编译开销；当显式指定子进程、
        替换了 self.script 副本路径或注入了 PYTHONPATH 启动钩子时，自动回退到真实子进程。
        """
        target_cwd = cwd or self.repo
        effective_env = dict(self.env)
        if env_extra:
            effective_env.update(env_extra)
        force_sub = self.use_subprocess if use_subprocess is None else use_subprocess
        need_sub = (
            force_sub
            or Path(self.script).resolve() != DEFAULT_SCRIPT
            or 'PYTHONPATH' in effective_env
        )
        if need_sub:
            cmd = [sys.executable, '-B', self.script, *args]
            result = subprocess.run(cmd, cwd=target_cwd, env=effective_env,
                                    capture_output=True, encoding='utf-8', timeout=15)
            return result.returncode, result.stdout, result.stderr

        task_mod, task_parser = _load_task()
        argv = [str(a) for a in args]
        out, err = io.StringIO(), io.StringIO()
        orig_cwd = os.getcwd()
        os.chdir(target_cwd)
        try:
            with patch.dict(os.environ, effective_env, clear=True):
                with redirect_stdout(out), redirect_stderr(err):
                    try:
                        parsed = task_parser.parse_args(argv)
                    except SystemExit as exc:
                        code = exc.code if isinstance(exc.code, int) else (1 if exc.code else 0)
                    else:
                        try:
                            code = task_mod.main(parsed)
                        except SystemExit as exc:
                            code = exc.code if isinstance(exc.code, int) else (1 if exc.code else 0)
        finally:
            os.chdir(orig_cwd)
        return code, out.getvalue(), err.getvalue()

    def invoke_raw(self, *args, ok=True, cwd=None, env_extra=None, use_subprocess=None):
        """返回原始 stdout 文本或被拒绝请求的错误信息。"""
        returncode, stdout, stderr = self._run_cli(
            args, cwd=cwd, env_extra=env_extra, use_subprocess=use_subprocess,
        )
        if ok:
            self.assertEqual(returncode, 0, (args, stderr))
            return stdout
        self.assertNotEqual(returncode, 0, (args, stdout))
        self.assertNotIn('Traceback', stderr)
        self.assertTrue(stderr.strip())
        return stderr

    def invoke(self, *args, ok=True, cwd=None, use_subprocess=None):
        """返回成功的 JSON 或被拒绝请求的错误信息。"""
        output = self.invoke_raw(*args, ok=ok, cwd=cwd, use_subprocess=use_subprocess)
        return json.loads(output) if ok else output
