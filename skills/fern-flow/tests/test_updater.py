"""日常检查、受管入口和兼容更新策略，测试不访问 npm。"""

import argparse
import base64
import hashlib
import io
import json
import os
import sys
from contextlib import redirect_stderr
from datetime import date, timedelta
from unittest.mock import Mock, patch

from support import Project, SKILL

sys.path.insert(0, str(SKILL / 'scripts'))
try:
    import updater
finally:
    sys.path.pop(0)


class UpdaterTests(Project):
    def setUp(self):
        super().setUp()
        self.target = self.repo / '.agents/skills/fern-flow'
        self.enter(patch.dict(os.environ, self.env, clear=True))
        self.enter(redirect_stderr(io.StringIO()))
        self.state = updater._state(self.target)
        self.fetch = self.enter(patch.object(updater, '_fetch'))
        self.meta = {'name': 'fern-flow', 'version': '1.2.0'}
        self.fetch.return_value = json.dumps(self.meta).encode()

    def enter(self, context):
        self.addCleanup(context.__exit__, None, None, None)
        return context.__enter__()

    def test_daily_isolation_explicit_refresh_and_new_day(self):
        self.assertEqual(updater._daily(self.state), '1.2.0')
        updater._daily(self.state)
        self.fetch.assert_called_once()
        updater._daily(updater._state(self.home / 'other'))
        next_day = (date.today() + timedelta(days=1)).isoformat()
        with patch.object(updater, 'date') as clock:
            clock.today.return_value.isoformat.return_value = next_day
            updater._daily(self.state)
        with patch.object(updater, 'inspect_install', return_value='1.0.0'):
            args = argparse.Namespace(project=self.repo, command='check')
            self.assertEqual(updater._command(args)['status'], 'available')
        self.assertEqual(self.fetch.call_count, 4)
        self.assertFalse(any(self.repo.iterdir()))

    def test_offline_does_not_retry_or_change_task_result(self):
        self.fetch.side_effect = TimeoutError('offline')
        run = Mock(return_value=7)
        with patch.object(updater, 'inspect_install', return_value='1.0.0'):
            for _ in range(2):
                self.assertEqual(updater.run_managed(self.target, argparse.Namespace(action='list'), run), 7)
        self.assertEqual(run.call_count, 2)
        self.fetch.assert_called_once()

    def test_auto_requires_opt_in_compatible_release_and_successful_write(self):
        run = Mock(return_value=0)
        execute = self.enter(patch.object(updater.subprocess, 'run'))
        auto = self.enter(patch.object(updater, '_automatic'))
        self.enter(patch.object(updater, 'inspect_install', return_value='1.1.0'))
        write = argparse.Namespace(action='create')
        updater.run_managed(self.target, write, run)
        switch = argparse.Namespace(command='auto-update', project=self.repo, mode='on')
        updater._command(switch)
        for action in ('list', 'context', 'config', 'migrate', 'commit'):
            updater.run_managed(self.target, argparse.Namespace(action=action), run)
        execute.assert_not_called()
        execute.return_value.returncode = 1
        self.assertEqual(updater.run_managed(self.target, write, run), 1)
        auto.assert_not_called()
        execute.return_value.returncode = 0
        self.assertEqual(updater.run_managed(self.target, write, run), 0)
        auto.assert_called_once_with(self.target, self.state, '1.1.0', '1.2.0', write)
        with patch.object(updater, '_daily', return_value='2.0.0'):
            updater.run_managed(self.target, write, run)
        switch.mode = 'off'
        updater._command(switch)
        updater.run_managed(self.target, write, run)
        self.assertEqual(auto.call_count, 1)

    def test_version_policy_and_registry_identity(self):
        self.assertEqual(updater._status('0.1.2', '0.2.0'), 'incompatible')
        self.assertEqual(updater._status('0.1.2', '0.1.10'), 'available')
        self.assertEqual(updater._status('1.0.0', '1.0.0'), 'current')
        self.assertEqual(updater._status('1.1.0', '1.0.0'), 'ahead')
        for fields in ({'name': 'other'}, {'version': '1.2.0-beta'}, {'version': '1.3.0'}):
            self.fetch.return_value = json.dumps({**self.meta, **fields}).encode()
            with self.assertRaises(ValueError):
                updater._metadata('1.2.0')

    def test_auto_write_does_not_import_working_directory_modules(self):
        self.state.mkdir(parents=True)
        (self.state / 'auto').touch()
        scripts = self.target / 'scripts'
        scripts.mkdir(parents=True)
        (scripts / 'task.py').write_text('import json\ndef main(): return 0\n')
        (self.repo / 'json.py').write_text('raise RuntimeError("wrong import")\n')
        self.enter(patch.object(updater, 'inspect_install', return_value='1.1.0'))
        auto = self.enter(patch.object(updater, '_automatic'))
        cwd = os.getcwd()
        self.addCleanup(os.chdir, cwd)
        os.chdir(self.repo)
        self.assertEqual(updater.run_managed(self.target, argparse.Namespace(action='create'), Mock()), 0)
        auto.assert_called_once()

    def test_only_successful_explicit_downgrade_disables_auto(self):
        flag = self.state / 'auto'
        self.state.mkdir(parents=True)
        flag.touch()
        args = argparse.Namespace(command='update', project=self.repo, version=None, root=None, trellis=None)
        self.enter(patch.object(updater, 'inspect_install', return_value='1.3.0'))
        self.enter(patch.object(updater, '_download', return_value=b'archive'))
        replace = self.enter(patch.object(updater, 'replace_from_tarball'))
        self.assertEqual(updater._command(args)['status'], 'ahead')
        replace.assert_not_called()
        self.assertTrue(flag.exists())
        args.version = '1.2.0'
        replace.side_effect = ValueError('bad archive')
        with self.assertRaises(ValueError):
            updater._command(args)
        self.assertTrue(flag.exists())
        replace.side_effect = None
        updater._command(args)
        self.assertFalse(flag.exists())

    def test_download_validates_origin_and_integrity(self):
        data = b'tarball'
        self.fetch.return_value = data
        dist = {'tarball': 'https://example.org/untrusted'}
        self.meta['dist'] = dist
        with self.assertRaises(ValueError):
            updater._download(self.meta)
        self.fetch.assert_not_called()
        dist['tarball'] = updater._REGISTRY + '/-/fern-flow-1.2.0.tgz'
        with self.assertRaises(ValueError):
            updater._download(self.meta)
        dist['integrity'] = 'sha512-' + base64.b64encode(hashlib.sha512(data).digest()).decode()
        self.assertEqual(updater._download(self.meta), data)

    def test_auto_update_does_not_cross_project_boundaries(self):
        self.state.mkdir(parents=True, exist_ok=True)
        (self.state / 'auto').touch()
        other = self.home / 'other'
        other.mkdir()
        args = argparse.Namespace(project=other, root='data', trellis=None)
        with patch.object(updater, 'inspect_install', return_value='1.0.0'):
            updater._automatic(self.target, self.state, '1.0.0', '1.2.0', args)
        self.fetch.assert_not_called()
        self.assertFalse(any(other.iterdir()))

    def test_busy_or_changed_target_defers_update(self):
        args = argparse.Namespace(project=self.repo, root=None, trellis=None)
        self.state.mkdir(parents=True)
        (self.state / 'auto').touch()
        with updater._lock(self.state / 'install.lock', shared=True):
            with self.assertRaises(OSError):
                updater._automatic(self.target, self.state, '1.0.0', '1.2.0', args)
        with patch.object(updater, 'inspect_install', return_value='1.1.0'):
            updater._automatic(self.target, self.state, '1.0.0', '1.2.0', args)
        self.fetch.assert_not_called()
