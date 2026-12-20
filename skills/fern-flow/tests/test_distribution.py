"""在临时目录用内存 npm 包验证副本完整性和异常恢复。"""

import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path
from unittest.mock import patch

from support import Project, SKILL

sys.path.insert(0, str(SKILL / 'scripts'))
try:
    import distribution as dist
finally:
    sys.path.pop(0)


def _package(version, **extra):
    files = {'SKILL.md': b'# FernFlow', 'scripts/task.py': version.encode(), **extra}
    meta = {'name': 'fern-flow', 'version': version,
            'fernFlowFiles': {name: hashlib.sha256(data).hexdigest() for name, data in files.items()}}
    return files, json.dumps(meta).encode()


def _tar(version, *, link=False, corrupt=False, **extra):
    files, meta = _package(version, **extra)
    if corrupt:
        files['scripts/task.py'] = b'changed'
    output = io.BytesIO()
    with tarfile.open(mode='w:gz', fileobj=output) as tar:
        entries = {'package/package.json': meta}
        entries.update({'package/skills/fern-flow/' + k: v for k, v in files.items()})
        for path, data in entries.items():
            info = tarfile.TarInfo(path)
            info.size = len(data)
            if link and path.endswith('task.py'):
                info.type = tarfile.SYMTYPE
                info.linkname = '../other'
            tar.addfile(info, io.BytesIO(data))
    return output.getvalue()


class DistributionTests(Project):
    def setUp(self):
        super().setUp()
        env = patch.dict(os.environ, self.env, clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.source = self.home / 'package/skills/fern-flow'
        self.target = self.repo / '.agents/skills/fern-flow'
        self.backup = self.target.with_name('.fern-flow.backup')
        files, meta = _package('1.0.0')
        for name, data in files.items():
            path = self.source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        (self.home / 'package/package.json').write_bytes(meta)

    def install(self, adopt=False):
        return dist.install(self.target, self.source, '1.0.0', adopt=adopt)

    def test_install_upgrades_and_preserves_old_version_outside_skills(self):
        self.install()
        files, meta = _package('1.1.0')
        (self.source / 'scripts/task.py').write_bytes(files['scripts/task.py'])
        (self.home / 'package/package.json').write_bytes(meta)
        backup = dist.install(self.target, self.source, '1.1.0')
        self.assertEqual(backup.parent, self.repo / '.fernflow/.backup')
        self.assertTrue(backup.name.startswith('fern-flow-1.0.0-'))
        self.assertEqual((backup.parent / '.gitignore').read_bytes(), b'*\n')
        self.assertEqual(dist._installed(backup)['version'], '1.0.0')
        self.assertEqual(dist.inspect_install(self.target), '1.1.0')
        self.assertIsNone(dist.install(self.target, self.source, '1.1.0'))

    def test_git_ignores_only_upgrade_backups(self):
        def git(*args):
            return subprocess.check_output(['git', *args], cwd=self.repo, env=self.env, text=True)

        git('init', '-q')
        self.install()
        root = self.repo / '.fernflow'
        ignore = root / '.gitignore'
        self.assertEqual(ignore.read_bytes(), b'/.backup/\n/.fern-flow.backup-*/\n/.runtime/\n')
        self.assertEqual(list(root.iterdir()), [ignore])
        # 模拟旧项目已有未以换行结尾的自定义规则。
        original = b'# local\r\n/local/'
        ignore.write_bytes(original)
        backup = dist.replace_from_tarball(self.target, _tar('1.1.0'), '1.1.0')
        self.assertEqual(backup.parent, root / '.backup')
        self.assertEqual(
            ignore.read_bytes(),
            original + b'\r\n/.backup/\r\n/.fern-flow.backup-*/\r\n/.runtime/\r\n',
        )
        self.assertEqual((backup.parent / '.gitignore').read_bytes(), b'*\n')
        self.assertIn('/.backup/', git('check-ignore', '-v', str(backup / 'SKILL.md')))
        self.assertIn('/.runtime/', git('check-ignore', '-v', str(root / '.runtime/events-2026-12.jsonl')))
        paths = ['tasks/archive/2026-01/example/prd.md', 'spec/index.md', 'config.json']
        for name in paths:
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
        for output in (git('status', '--porcelain', '-uall'), git('add', '--dry-run', '.')):
            self.assertNotIn('.backup', output)
            self.assertNotIn(backup.name, output)
            for name in ['.gitignore', *paths]:
                self.assertIn('.fernflow/' + name, output)
        # 即使上层 .fernflow/.gitignore 被移除，.backup/.gitignore 仍自忽略备份内容。
        ignore.unlink()
        self.assertIn('*', git('check-ignore', '-v', str(backup / 'SKILL.md')))
        self.assertEqual(git('ls-files'), '')

    def test_repeat_install_repairs_missing_rule_without_creating_backups(self):
        self.install()
        ignore = self.repo / '.fernflow/.gitignore'
        ignore.write_bytes(b'# custom\n')
        self.install()
        with patch.object(dist, 'atomic_replace', side_effect=AssertionError('重复写入')):
            self.install()
        self.assertEqual(ignore.read_bytes(), b'# custom\n/.backup/\n/.fern-flow.backup-*/\n/.runtime/\n')
        self.assertEqual(list(ignore.parent.iterdir()), [ignore])

    def test_nested_install_with_trellis_keeps_backups_local(self):
        nested = self.repo / 'modules/lib'
        (nested / '.trellis/tasks').mkdir(parents=True)
        (nested / '.trellis/fernflow.json').write_text('{"trellis":"reuse"}')
        self.target = nested / '.agents/skills/fern-flow'
        self.install()
        backup = dist.replace_from_tarball(self.target, _tar('1.1.0'), '1.1.0')
        self.assertEqual(backup.parent, nested / '.trellis/.backup')
        self.assertEqual(
            (nested / '.trellis/.gitignore').read_bytes(),
            b'/.backup/\n/.fern-flow.backup-*/\n/.runtime/\n',
        )
        self.assertEqual((nested / '.trellis/.backup/.gitignore').read_bytes(), b'*\n')
        self.assertFalse((self.repo / '.fernflow').exists())
        self.assertFalse((nested / '.fernflow').exists())
        cfg = self.invoke('--project', nested, 'config', 'current')
        self.assertEqual(Path(cfg['tasks']), nested / '.trellis/tasks')

    def test_custom_root_uses_config_precedence_not_task_or_spec_paths(self):
        user = Path(self.env['APPDATA'] if os.name == 'nt' else self.env['XDG_CONFIG_HOME'])
        config = user / 'fernflow/config.json'
        config.parent.mkdir(parents=True)
        config.write_text('{"root":"user/data"}')
        self.install()
        self.assertTrue((self.repo / 'user/data/.gitignore').is_file())
        (self.repo / '.fernflow.json').write_text(
            '{"root":"team/flow","paths":{"tasks":"work/items","spec":"guides"}}')
        first = dist.replace_from_tarball(self.target, _tar('1.1.0'), '1.1.0')
        self.assertEqual(first.parent, self.repo / 'team/flow/.backup')
        with patch.dict(os.environ, FERNFLOW_ROOT='local/data'):
            second = dist.replace_from_tarball(self.target, _tar('1.2.0'), '1.2.0')
            self.assertEqual(second.parent, self.repo / 'local/data/.backup')
        for backup in (first, second):
            self.assertTrue((backup.parent / '.gitignore').is_file())
            self.assertTrue((backup.parent.parent / '.gitignore').is_file())
        for path in ('.fernflow', 'work', 'guides'):
            self.assertFalse((self.repo / path).exists())

    def test_unresolved_trellis_allows_bootstrap_but_does_not_guess_backup_root(self):
        (self.repo / '.trellis/tasks').mkdir(parents=True)
        self.install()
        with self.assertRaisesRegex(ValueError, '--trellis'):
            dist.replace_from_tarball(self.target, _tar('1.1.0'), '1.1.0')
        self.assertEqual(dist.inspect_install(self.target), '1.0.0')
        self.assertFalse((self.repo / '.fernflow').exists())
        self.assertFalse((self.repo / '.trellis/.gitignore').exists())
        saved = dist.replace_from_tarball(self.target, _tar('1.1.0'), '1.1.0', trellis='spec-only')
        self.assertEqual(saved.parent, self.repo / '.fernflow/.backup')
        self.assertFalse((self.repo / '.trellis/.gitignore').exists())

    def test_custom_backup_root_cannot_escape_or_modify_installed_files(self):
        self.install()
        for root in ('../outside', '.agents/skills/fern-flow/data', '.git/data'):
            with self.subTest(root=root), self.assertRaises(ValueError):
                dist.replace_from_tarball(self.target, _tar('1.1.0'), '1.1.0', root=root)
        self.assertEqual(dist.inspect_install(self.target), '1.0.0')
        self.assertFalse((self.home / 'outside').exists())

    def test_nested_installer_files_do_not_shadow_parent_tasks(self):
        (self.repo / '.fernflow/tasks').mkdir(parents=True)
        child = self.repo / 'child'
        (child / '.git').mkdir(parents=True)
        self.target = child / '.agents/skills/fern-flow'
        self.install()
        dist.replace_from_tarball(self.target, _tar('1.1.0'), '1.1.0')
        cfg = self.invoke('config', 'current', cwd=child)
        self.assertEqual(Path(cfg['tasks']), self.repo / '.fernflow/tasks')
        (child / '.fernflow/tasks').mkdir()
        self.assertIn('--project', self.invoke('config', 'current', cwd=child, ok=False))

    def test_existing_backup_is_never_replaced(self):
        self.install()
        saved = self.repo / '.fernflow/.backup/fern-flow-1.0.0-fixed'
        saved.mkdir(parents=True)
        with patch.object(dist, 'datetime') as clock:
            clock.now.return_value.strftime.return_value = 'fixed'
            with self.assertRaisesRegex(ValueError, '备份路径'):
                dist.replace_from_tarball(self.target, _tar('1.1.0'), '1.1.0')
        self.assertEqual(list(saved.iterdir()), [])
        self.assertEqual(dist.inspect_install(self.target), '1.0.0')

    def test_backup_links_and_ignore_write_failure_block_switch(self):
        self.install()
        root = self.repo / '.fernflow'
        ignore = root / '.gitignore'
        ignore.write_bytes(b'# keep')
        with patch.object(dist, 'atomic_replace', side_effect=OSError('denied')), self.assertRaises(OSError):
            dist.replace_from_tarball(self.target, _tar('1.1.0'), '1.1.0')
        self.assertEqual(ignore.read_bytes(), b'# keep')
        self.assertEqual(dist.inspect_install(self.target), '1.0.0')
        outside = self.home / 'external'
        outside.mkdir()
        ignore.unlink()
        try:
            ignore.symlink_to(outside / 'missing')
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f'无法创建测试链接：{exc}')
        with self.assertRaises(ValueError):
            dist.replace_from_tarball(self.target, _tar('1.1.0'), '1.1.0')
        ignore.unlink()
        # .backup 本身为符号链接时必须拒绝写入
        backup_dir = root / '.backup'
        backup_dir.symlink_to(outside, target_is_directory=True)
        with self.assertRaises(ValueError):
            dist.replace_from_tarball(self.target, _tar('1.1.0'), '1.1.0')
        self.assertEqual(list(outside.iterdir()), [])
        backup_dir.unlink()
        # .backup/.gitignore 为符号链接时同样拒绝
        backup_dir.mkdir()
        (backup_dir / '.gitignore').symlink_to(outside / 'missing')
        with self.assertRaises(ValueError):
            dist.replace_from_tarball(self.target, _tar('1.1.0'), '1.1.0')
        shutil.rmtree(backup_dir)
        ignore.unlink(missing_ok=True)
        root.rmdir()
        root.symlink_to(outside, target_is_directory=True)
        with self.assertRaises(ValueError):
            dist.replace_from_tarball(self.target, _tar('1.1.0'), '1.1.0')
        self.assertEqual(list(outside.iterdir()), [])
        self.assertEqual(dist.inspect_install(self.target), '1.0.0')

    def test_manual_install_and_update_require_exact_legacy_snapshot(self):
        shutil.copytree(self.source, self.target)
        script = self.target / 'scripts/task.py'
        script.write_bytes(b'legacy')
        hashes = json.loads(_package('legacy')[1])['fernFlowFiles']
        digest = hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()
        with patch.object(dist, '_LEGACY', {digest}):
            with self.assertRaises(ValueError):
                dist.inspect_install(self.target)
            with self.assertRaises(ValueError):
                dist.replace_from_tarball(self.target, _tar('1.0.0'), '1.0.0')
            script.write_bytes(b'edited')
            with self.assertRaises(ValueError):
                self.install()
            script.write_bytes(b'legacy')
            first = self.install()
            self.assertEqual((first / 'scripts/task.py').read_bytes(), b'legacy')
            self.assertEqual(dist.inspect_install(self.target), '1.0.0')
            shutil.rmtree(self.target)
            first.rename(self.backup)
            dist.recover(self.target)
            second = dist.replace_from_tarball(self.target, _tar('1.1.0'), '1.1.0', allow_legacy=True)
            self.assertEqual((second / 'scripts/task.py').read_bytes(), b'legacy')
            self.assertEqual(dist.inspect_install(self.target), '1.1.0')

    def test_install_repeat_update_and_downgrade(self):
        self.install()
        timestamp = self.target.stat().st_mtime_ns
        self.install()
        self.assertEqual(timestamp, self.target.stat().st_mtime_ns)
        file = self.target / 'assets/templates/prd.md'
        dist.replace_from_tarball(self.target, _tar('1.1.0', **{'assets/templates/prd.md': b'new'}), '1.1.0')
        self.assertEqual(file.read_bytes(), b'new')
        with self.assertRaisesRegex(ValueError, 'update'):
            self.install()
        self.assertEqual(dist.inspect_install(self.target), '1.1.0')
        dist.replace_from_tarball(self.target, _tar('1.0.0'), '1.0.0')
        self.assertFalse(file.exists())
        self.assertEqual(dist.inspect_install(self.target), '1.0.0')
        self.assertEqual(list(self.target.parent.iterdir()), [self.target])

    def test_adoption_requires_opt_in_and_exact_match(self):
        shutil.copytree(self.source, self.target)
        with self.assertRaises(ValueError):
            self.install()
        user_file = self.target / 'scripts/custom.py'
        user_file.write_bytes(b'user')
        with self.assertRaises(ValueError):
            self.install(adopt=True)
        self.assertEqual(user_file.read_bytes(), b'user')
        user_file.unlink()
        self.install(adopt=True)
        self.assertEqual(dist.inspect_install(self.target), '1.0.0')

    def test_reject_modified_source_and_installed_files(self):
        script = self.source / 'scripts/task.py'
        script.write_bytes(b'changes')
        with self.assertRaises(ValueError):
            self.install()
        self.assertFalse(self.target.exists())
        script.write_bytes(b'1.0.0')
        self.install()
        local = self.target / 'SKILL.md'
        local.write_bytes(b'mine')
        with self.assertRaises(ValueError):
            dist.replace_from_tarball(self.target, _tar('1.1.0'), '1.1.0')
        self.assertEqual(local.read_bytes(), b'mine')

    def test_no_linked_paths_or_global_install(self):
        with patch.object(Path, 'home', return_value=self.repo), self.assertRaises(ValueError):
            self.install()
        other = self.home / 'external'
        other.mkdir()
        try:
            (self.repo / '.agents').symlink_to(other, target_is_directory=True)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f'无法创建测试链接：{exc}')
        with self.assertRaises(ValueError):
            self.install()
        self.assertEqual(list(other.iterdir()), [])
        (self.repo / '.agents').unlink()
        self.install()
        local = self.target / 'SKILL.md'
        local.unlink()
        local.symlink_to(self.source / 'SKILL.md')
        with self.assertRaises(ValueError):
            dist.inspect_install(self.target)

    def test_bad_packages_never_replace_old_version(self):
        for data in (b'invalid', _tar('1.0.0'), _tar('1.1.0', link=True), _tar('1.1.0', corrupt=True),
                     _tar('1.1.0', **{'scripts/../outside': b'', 'scripts/new': b'malicious'}),
                     _tar('1.1.0', **{'scripts/..\\escape': b''}),
                     _tar('1.1.0', **{'scripts/TASK.py': b''}), _tar('1.1.0', **{'other': b''})):
            self.install()
            with self.assertRaises(ValueError):
                dist.replace_from_tarball(self.target, data, '1.1.0')
            self.assertEqual(dist.inspect_install(self.target), '1.0.0')

    def test_switch_failure_restores_original(self):
        self.install()
        rename = Path.rename

        def fail_once(src, dest):
            if src.name == 'new':
                raise OSError('denied')
            return rename(src, dest)

        with patch.object(Path, 'rename', fail_once), self.assertRaisesRegex(OSError, 'denied'):
            dist.replace_from_tarball(self.target, _tar('1.1.0'), '1.1.0')
        self.assertEqual(dist.inspect_install(self.target), '1.0.0')
        self.assertFalse(self.backup.exists())

    def test_backup_failure_restores_original(self):
        self.install()
        rename = Path.rename

        def fail_save(src, dest):
            if src == self.backup and dest != self.target:
                raise OSError('denied')
            return rename(src, dest)

        with patch.object(Path, 'rename', fail_save), self.assertRaisesRegex(OSError, 'denied'):
            dist.replace_from_tarball(self.target, _tar('1.1.0'), '1.1.0')
        self.assertEqual(dist.inspect_install(self.target), '1.0.0')
        self.assertFalse(self.backup.exists())

    def test_recover_interrupted_swap_but_preserve_conflicting_target(self):
        self.install()
        self.target.rename(self.backup)
        self.target.mkdir()
        with self.assertRaises(ValueError):
            dist.recover(self.target)
        self.assertTrue(self.backup.is_dir())
        self.target.rmdir()
        dist.recover(self.target)
        self.assertEqual(dist.inspect_install(self.target), '1.0.0')
