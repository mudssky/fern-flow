"""在与开发仓和用户目录隔离的工作区，通过真实入口验证技能。"""

import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

SKILL = Path(__file__).resolve().parents[1]


class Project(TestCase):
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

    def invoke(self, *args, ok=True, cwd=None):
        """返回成功的 JSON 或被拒绝请求的错误信息。"""
        cmd = [sys.executable, '-B', self.script, *args]
        result = subprocess.run(cmd, cwd=cwd or self.repo, env=self.env,
                                capture_output=True, encoding='utf-8', timeout=15)
        if ok:
            self.assertEqual(result.returncode, 0, (args, result.stderr))
            return json.loads(result.stdout)
        self.assertNotEqual(result.returncode, 0, (args, result.stdout))
        self.assertNotIn('Traceback', result.stderr)
        self.assertTrue(result.stderr.strip())
        return result.stderr
