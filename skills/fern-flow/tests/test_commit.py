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
        stage_file = 'stage.txt'
        (self.repo / file).write_text('ok', encoding='utf-8')
        (self.repo / '文档 1.md').write_text('other', encoding='utf-8')
        (self.repo / stage_file).write_text('v1', encoding='utf-8')
        # 未开工（planning）任务仍拒绝工作提交
        self.work(name, file, '--apply', ok=False)
        self.invoke('update', name, '--status', 'in_progress')
        plan = self.repo / '.fernflow/tasks' / name / 'implement.md'
        plan.write_text('- [ ] test', encoding='utf-8')
        done = ('update', name, '--status', 'completed', '--verified')
        # 结项仍严格校验清单，但工作提交已与结项解耦，允许 in_progress / review 阶段提交
        self.invoke(*done, ok=False)
        self.assertEqual(self.work(name, stage_file)['status'], 'preview')
        self.assertEqual(self.git('ls-files'), '')
        staged_res = self.work(name, stage_file, '--apply')
        self.assertEqual(staged_res['commit'], self.git('rev-parse', 'HEAD'))
        self.invoke('update', name, '--status', 'review', '--reason', '等待线上观察')
        plan.write_text('- [x] test', encoding='utf-8')
        self.invoke(*done)
        self.assertEqual(self.work(name, file)['status'], 'preview')
        result = self.work(name, file, '--apply')
        self.assertEqual(result['commit'], self.git('rev-parse', 'HEAD'))
        self.assertEqual(
            set(self.git('-c', 'core.quotePath=false', 'ls-files').splitlines()),
            {file, stage_file},
        )
        self.assertEqual(self.invoke('list', '--pending-archive')[0]['dir'], name)
        self.assertEqual(self.work(name, file, '--apply')['status'], 'unchanged')
        self.invoke('archive', name)
        self.assertEqual(self.git('rev-list', '--count', 'HEAD'), '2')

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
        # 归档区唯一短 slug 可直接预览/提交；出现同名 slug 冲突时才要求完整目录名
        self.assertEqual(self.invoke(*args, 'partial', '--commit')['status'], 'preview')
        self.assertEqual(self.invoke(*args, name, '--commit')['status'], 'preview')
        dup_dir = '01-02-partial' if name == '01-01-partial' else '01-01-partial'
        dup = self.repo / '.fernflow/tasks/archive/2025-01' / dup_dir
        dup.mkdir(parents=True)
        (dup / 'prd.md').write_text('# 旧同名归档\n', encoding='utf-8')
        (dup / 'task.json').write_text(json.dumps({
            'id': 'partial', 'name': 'partial', 'title': '旧同名', 'status': 'completed',
            'parent': None, 'children': [], 'meta': {},
        }), encoding='utf-8')
        self.invoke(*args, 'partial', '--commit', ok=False)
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
        deferred = self.create('later')
        (self.repo / '.fernflow/tasks' / cancelled / 'prd.md').write_text(
            '# 取消项\n- [ ] 未完成清单\n', encoding='utf-8')
        (self.repo / 'biz.py').write_text('x = 1\n', encoding='utf-8')
        self.invoke('archive', cancelled, '--resolution', 'cancelled', '--reason', '需求取消')
        self.invoke('archive', superseded, '--resolution', 'superseded', '--reason', '由新方案替代')
        self.invoke('archive', deferred, '--resolution', 'deferred', '--reason', '预计下季度启动')
        self.work(cancelled, 'biz.py', '--apply', ok=False)
        self.invoke('commit', 'archive', '--task', cancelled, '--file', 'biz.py',
                    '-m', 'bad', '--apply', ok=False)
        preview = self.invoke('commit', 'archive', '--task', 'drop', '--task', superseded,
                              '--task', 'later', '-m', 'close')
        self.assertEqual(preview['status'], 'preview')
        result = self.invoke('commit', 'archive', '--task', 'drop', '--task', superseded,
                             '--task', 'later', '-m', 'close non-delivered', '--apply')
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

    def test_commit_model_attribution_multi_contributors_and_modes(self):
        # 默认 attribution.mode = off，不附带署名
        (self.repo / '.fernflow.json').write_text(json.dumps({'attribution': {'mode': 'trailer'}}), encoding='utf-8')
        self.env['AGENT_CLI_HARNESS'] = 'claude'
        self.env['AGENT_CLI_MODEL'] = 'claude-opus-4-6'
        name = self.create('multi-model')
        # 模拟 Codex 接手实施，多模型合并落盘 task.json
        self.env['AGENT_CLI_HARNESS'] = 'codex'
        self.env['AGENT_CLI_MODEL'] = 'gpt-6.3-astra'
        updated = self.invoke('update', name, '--status', 'in_progress')
        self.assertEqual(
            updated['contributors'],
            [
                {'model': 'claude-opus-4-6', 'host': 'claude'},
                {'model': 'gpt-6.3-astra', 'host': 'codex'},
            ],
        )
        (self.repo / 'a.py').write_text('a = 1\n', encoding='utf-8')
        preview = self.work(name, 'a.py')
        self.assertEqual(preview['attribution']['status'], 'applied')
        self.assertEqual(
            preview['attribution']['trailers'],
            [
                'Assisted-By: claude-opus-4-6 (claude)',
                'Assisted-By: gpt-6.3-astra (codex)',
            ],
        )
        self.work(name, 'a.py', '--apply')
        body = self.git('log', '-1', '--format=%B')
        self.assertIn('Assisted-By: claude-opus-4-6 (claude)', body)
        self.assertIn('Assisted-By: gpt-6.3-astra (codex)', body)

        # --no-attribution 单次跳过
        (self.repo / 'b.py').write_text('b = 2\n', encoding='utf-8')
        res_skip = self.work(name, 'b.py', '--no-attribution', '--apply')
        self.assertEqual(res_skip['attribution']['status'], 'skipped')
        self.assertNotIn('Assisted-By:', self.git('log', '-1', '--format=%B'))

        # co-author 模式 + 显式多 --model 覆盖
        (self.repo / '.fernflow.json').write_text(
            json.dumps({'attribution': {'mode': 'co-author', 'emailDomain': 'ai.example.test'}}),
            encoding='utf-8',
        )
        (self.repo / 'c.py').write_text('c = 3\n', encoding='utf-8')
        self.work(name, 'c.py', '--model', 'model-a (claude)', '--model', 'model-b (codex)', '--apply')
        co_body = self.git('log', '-1', '--format=%B')
        self.assertIn('Co-Authored-By: model-a (claude) <model-a@ai.example.test>', co_body)
        self.assertIn('Co-Authored-By: model-b (codex) <model-b@ai.example.test>', co_body)

    def test_commit_ignored_dir_prefix_does_not_block_sibling_file(self):
        # .gitignore 忽略 /modules/ 目录时，提交同前缀文件 modules-sync.yaml 不应被误判为被忽略
        (self.repo / '.gitignore').write_text('/modules/\n', encoding='utf-8')
        (self.repo / 'modules').mkdir()
        (self.repo / 'modules' / 'ignored.txt').write_text('ignored\n', encoding='utf-8')
        (self.repo / 'modules-sync.yaml').write_text('sync: true\n', encoding='utf-8')
        self.git('add', '.gitignore')
        self.git('commit', '-m', 'chore: ignore modules dir')

        # 直接验证当 git status --ignored 同时吐出同前缀忽略目录 modules/ 与目标文件时的判定逻辑
        import commits as commits_mod
        self.assertFalse(commits_mod._ignored_hits_scope('modules/', ['modules-sync.yaml'], archive=False))
        self.assertTrue(commits_mod._ignored_hits_scope('modules/', ['modules/ignored.txt'], archive=False))
        self.assertTrue(commits_mod._ignored_hits_scope('modules-sync.yaml', ['modules-sync.yaml'], archive=False))

        name = self.create('sync-engine')
        self.invoke('update', name, '--status', 'in_progress')

        # 同前缀文件应放行提交
        ok_res = self.work(name, 'modules-sync.yaml', '--apply')
        self.assertEqual(ok_res['status'], 'committed')
        self.assertIn('modules-sync.yaml', ok_res['paths'])

        # 真正处于被忽略目录下的文件仍须严格拦截
        self.work(name, 'modules/ignored.txt', '--apply', ok=False)

