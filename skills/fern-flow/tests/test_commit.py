"""在无外部远端的临时 Git 仓中验证显式提交与任务命令的隔离。"""

import json
import os
import shutil
import subprocess
from pathlib import Path
from unittest import skipUnless

from support import Project


@skipUnless(shutil.which('git'), '缺少 Git')
class TestCommit(Project):
    def git(self, *args):
        result = subprocess.run(['git', *args], cwd=self.repo, env=self.env, capture_output=True,
                                encoding='utf-8', timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def setUp(self):
        super().setUp()
        self.env['GIT_CEILING_DIRECTORIES'] = str(self.home)
        self.git('init', '-q')
        self.git('config', 'user.name', 'Test')
        self.git('config', 'user.email', 'test@example.invalid')
        self.git('config', 'core.autocrlf', 'false')
        self.git('init', '--bare', '-q', str(self.home / 'remote.git'))
        self.git('remote', 'add', 'origin', str(self.home / 'remote.git'))

    def create(self, slug, *args):
        return self.invoke('create', slug, '-d', '验收', *args)['dir']

    def finish(self, name):
        self.invoke('update', name, '--status', 'in_progress')
        self.invoke('update', name, '--status', 'completed', '--verified')

    def work(self, name, file, *args, kind='collaborative', ok=True):
        return self.invoke('commit', kind, '--task', name, '--file', file, '-m', 'work', *args, ok=ok)

    def test_collaboration_repair_then_defer_and_resume(self):
        name = self.create('work')
        file = '文档 [1].md'
        (self.repo / file).write_text('ok', encoding='utf-8')
        (self.repo / '文档 1.md').write_text('other', encoding='utf-8')
        self.work(name, file, '--apply', ok=False)
        self.invoke('update', name, '--status', 'in_progress')
        plan = self.repo / '.fernflow/tasks' / name / 'implement.md'
        plan.write_text('- [ ] test', encoding='utf-8')
        done = ('update', name, '--status', 'completed', '--verified')
        self.invoke(*done, ok=False)
        self.work(name, file, '--apply', ok=False)
        self.assertEqual(self.git('ls-files'), '')
        plan.write_text('- [x] test', encoding='utf-8')
        self.invoke(*done)
        self.assertEqual(self.work(name, file)['status'], 'preview')
        self.assertEqual(self.git('ls-files'), '')
        result = self.work(name, file, '--apply')
        self.assertEqual(result['commit'], self.git('rev-parse', 'HEAD'))
        self.assertEqual(self.git('-c', 'core.quotePath=false', 'ls-files'), file)
        self.assertEqual(self.invoke('list', '--pending-archive')[0]['dir'], name)
        self.assertEqual(self.work(name, file, '--apply')['status'], 'unchanged')
        self.invoke('archive', name)
        self.assertEqual(self.git('rev-list', '--count', 'HEAD'), '1')

    def test_autonomous_units_and_one_archive_preserve_index_and_remote(self):
        parent = self.create('suite')
        first = self.create('first', '--parent', parent)
        second = self.create('second', '--parent', parent, '--depends-on', first)
        self.git('add', '--', f'.fernflow/tasks/{first}')
        self.git('commit', '-qm', 'seed')
        (self.repo / 'unrelated').write_text('staged', encoding='utf-8')
        self.git('add', 'unrelated')
        staged = self.git('diff', '--cached')
        (self.repo / 'unrelated').write_text('edited', encoding='utf-8')
        for name in (first, second):
            self.invoke('update', name, '--status', 'in_progress')
            (self.repo / name).write_text('delivered', encoding='utf-8')
            self.assertEqual((self.repo / name).read_text(encoding='utf-8'), 'delivered')
            self.invoke('update', name, '--status', 'completed', '--verified')
            result = self.work(name, name, '--apply', kind='autonomous')
            self.assertEqual(result['paths'], [name])
        self.invoke('update', parent, '--status', 'in_progress')
        plan = self.repo / '.fernflow/tasks' / parent / 'implement.md'
        plan.write_text('- [ ] 集成', encoding='utf-8')
        done = ('update', parent, '--status', 'completed', '--verified')
        self.invoke(*done, ok=False)
        self.assertEqual({item['dir'] for item in self.invoke('list', '--pending-archive')}, {first, second})
        plan.write_text('- [x] 集成', encoding='utf-8')
        self.invoke(*done)
        names = (first, second, parent)
        for name in names:
            self.invoke('archive', name)
        args = ('commit', 'archive', '-m', 'close', '--apply', '--task', first, '--task', second, '--task', parent)
        self.invoke(*args, '--file', 'unrelated', ok=False)
        self.assertEqual(self.git('log', '--format=%s'), 'work\nwork\nseed')
        result = self.invoke(*args)
        self.assertEqual(len(result['paths']), 9)
        self.assertEqual(self.git('log', '--format=%s'), 'close\nwork\nwork\nseed')
        self.assertEqual(self.git('diff', '--cached'), staged)
        self.assertEqual(self.git('status', '--porcelain'), 'AM unrelated')
        self.assertEqual(self.git('ls-remote', 'origin'), '')
        self.assertEqual(self.invoke(*args)['status'], 'unchanged')

    def test_config_and_explicit_no_commit_allow_move_without_committing(self):
        name = self.create('scope')
        self.finish(name)
        (self.repo / '.fernflow.json').write_text(json.dumps({'collaborative': {'commit': False}}))
        (self.repo / 'code').write_text('business', encoding='utf-8')
        self.assertEqual(self.work(name, 'code', '--apply')['status'], 'disabled')
        self.assertEqual(self.work(name, 'code', '--commit')['status'], 'preview')
        self.assertEqual(self.work(name, 'code', kind='autonomous')['status'], 'preview')
        self.assertEqual(self.work(name, 'code', '--apply', '--no-commit', kind='autonomous')['status'], 'disabled')
        self.invoke('archive', name)
        args = ('commit', 'archive', '--task', name, '-m', 'archive', '--apply')
        self.assertEqual(self.invoke(*args, '--no-commit')['status'], 'disabled')
        self.assertEqual(self.git('ls-files'), '')
        self.invoke(*args)
        self.assertEqual(self.git('status', '--porcelain', '--', 'code'), '?? code')

    def test_reject_unsafe_scope_staged_files_and_ignored_archive(self):
        name = self.create('limited')
        self.finish(name)
        (self.repo / 'file').write_text('one', encoding='utf-8')
        self.git('add', 'file')
        (self.repo / 'file').write_text('two', encoding='utf-8')
        self.git('init', '-q', 'child')
        (self.repo / 'child/foo').write_text('nested', encoding='utf-8')
        for path in ('.', '../file', 'file', 'child', 'child/foo', '.git/config', 'missing', '.fernflow'):
            self.work(name, path, '--apply', ok=False)
        self.assertEqual(self.git('show', ':file'), 'one')
        (self.repo / '.gitignore').write_text('.fernflow/tasks/archive/\n', encoding='utf-8')
        self.git('add', '--', f'.fernflow/tasks/{name}')
        self.git('commit', '-qm', 'seed')
        dest = Path(self.invoke('archive', name)['path'])
        self.invoke('commit', 'archive', '--task', name, '--apply', '-m', 'ignored', ok=False)
        self.assertTrue(dest.exists())
        self.assertEqual(self.git('log', '--format=%s'), 'seed')

    @skipUnless(os.name != 'nt', '使用 POSIX 拒绝钩子')
    def test_retry_after_hook_failure_does_not_move_twice(self):
        name = self.create('retry')
        self.finish(name)
        dest = Path(self.invoke('archive', name)['path'])
        hook = self.repo / '.git/hooks/pre-commit'
        hook.write_text('#!/bin/sh\nexit 1\n', encoding='utf-8')
        hook.chmod(0o755)
        args = ('commit', 'archive', '--task', name, '-m', 'close', '--apply')
        self.invoke(*args, ok=False)
        self.assertTrue(dest.is_dir())
        self.assertEqual(self.invoke('list', '--pending-archive'), [])
        hook.unlink()
        self.assertEqual(self.invoke(*args)['status'], 'committed')
        self.assertEqual(self.git('status', '--porcelain'), '')
        self.assertEqual(self.git('log', '--format=%s'), 'close')

    def test_not_a_git_repo(self):
        shutil.rmtree(self.repo / '.git')
        name = self.create('offline')
        self.finish(name)
        (self.repo / 'file').write_text('one', encoding='utf-8')
        self.work(name, 'file', '--apply', ok=False)
        self.assertFalse((self.repo / '.git').exists())

    def test_archive_disabled_does_not_block_work_or_move(self):
        name = self.create('partial')
        self.finish(name)
        (self.repo / '.fernflow.json').write_text('{"archive":{"commit":false}}', encoding='utf-8')
        (self.repo / 'work').write_text('ok', encoding='utf-8')
        self.assertEqual(self.work(name, 'work', '--apply')['status'], 'committed')
        folder = self.invoke('archive', name)['path']
        args = ('commit', 'archive', '-m', 'close', '--task')
        result = self.invoke(*args, name, '--apply')
        self.assertEqual(result['status'], 'disabled')
        self.assertTrue(Path(folder).is_dir())
        self.assertEqual(self.git('log', '--format=%s'), 'work')
        self.invoke(*args, 'partial', '--commit', '--apply', ok=False)
        self.assertEqual(self.invoke(*args, name, '--commit')['status'], 'preview')

    def test_gitlink_delete_and_ambiguous_project_are_rejected(self):
        name = self.create('scope')
        self.finish(name)
        (self.repo / 'code').write_text('v1', encoding='utf-8')
        self.git('add', 'code')
        self.git('commit', '-qm', 'seed')
        self.git('update-index', '--add', '--cacheinfo', '160000', self.git('rev-parse', 'HEAD'), 'child')
        self.git('commit', '-qm', 'pointer')
        self.work(name, 'child', '--apply', ok=False)
        (self.repo / 'code').write_text('v2', encoding='utf-8')
        (self.repo / '.trellis/tasks').mkdir(parents=True)
        self.work(name, 'code', '--apply', ok=False)
        self.assertEqual(self.git('log', '--format=%s'), 'pointer\nseed')

    def test_cancelled_and_superseded_archive_commits_and_invalid_rejects(self):
        cancelled = self.create('drop')
        superseded = self.create('old')
        (self.repo / '.fernflow/tasks' / cancelled / 'prd.md').write_text(
            '# 取消项\n- [ ] 未完成清单\n', encoding='utf-8')
        (self.repo / 'biz.py').write_text('x = 1\n', encoding='utf-8')
        self.invoke('archive', cancelled, '--resolution', 'cancelled', '--reason', '需求取消')
        self.invoke('archive', superseded, '--resolution', 'superseded', '--reason', '由新方案替代')
        self.work(cancelled, 'biz.py', '--apply', ok=False)
        self.invoke('commit', 'archive', '--task', cancelled, '--file', 'biz.py',
                    '-m', 'bad', '--apply', ok=False)
        preview = self.invoke('commit', 'archive', '--task', cancelled, '--task', superseded, '-m', 'close')
        self.assertEqual(preview['status'], 'preview')
        result = self.invoke('commit', 'archive', '--task', cancelled, '--task', superseded,
                             '-m', 'close non-delivered', '--apply')
        self.assertEqual(result['status'], 'committed')
        self.assertEqual(self.git('status', '--porcelain', '--', 'biz.py'), '?? biz.py')
        # 非法非交付归档（缺少非空 reason 或未标记 completed）必须拒绝提交。
        bad = self.create('invalid')
        self.invoke('archive', bad, '--resolution', 'cancelled', '--reason', '临时')
        archived_dir = next((self.repo / '.fernflow/tasks/archive').rglob(bad))
        meta_path = archived_dir / 'task.json'
        data = json.loads(meta_path.read_text(encoding='utf-8'))
        data['meta']['fernflow']['reason'] = '   '
        meta_path.write_text(json.dumps(data), encoding='utf-8')
        self.invoke('commit', 'archive', '--task', bad, '-m', 'bad reason', '--apply', ok=False)
        data['meta']['fernflow']['reason'] = '有原因但状态不对'
        data['status'] = 'planning'
        meta_path.write_text(json.dumps(data), encoding='utf-8')
        self.invoke('commit', 'archive', '--task', bad, '-m', 'bad status', '--apply', ok=False)
