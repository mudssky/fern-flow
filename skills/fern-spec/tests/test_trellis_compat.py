"""在临时单仓和多包项目里交替使用真实 Trellis 与 FernSpec CLI。"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from support import Project


class TestTrellisCompat(Project):
    package = None

    def setUp(self):
        source = os.environ.get('FERNSPEC_TRELLIS_SCRIPTS')
        if not source:
            self.skipTest('未设置 FERNSPEC_TRELLIS_SCRIPTS，未验证 Trellis 互操作')
        scripts = Path(source)
        self.assertTrue(scripts.is_absolute() and (scripts / 'task.py').is_file(), source)
        super().setUp()
        self.base = self.repo / '.trellis'
        self.tasks = self.base / 'tasks'
        self.tasks.mkdir(parents=True)
        shutil.copytree(scripts, self.base / 'scripts', ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        self.env.update(TRELLIS_DEVELOPER='tester', GIT_CEILING_DIRECTORIES=str(self.home))
        (self.base / '.developer').write_text('name=tester\n', encoding='utf-8')
        (self.base / '.version').write_text('0.6.17\n', encoding='utf-8')
        config = 'session_auto_commit: false\n'
        spec = self.base / 'spec'
        if self.package:
            config += 'packages:\n  api:\n    path: packages/api\n  web:\n    path: packages/web\n'
            for name in ('api', 'web'):
                (self.repo / 'packages' / name).mkdir(parents=True)
            spec = spec / self.package
        (self.base / 'config.yaml').write_text(config, encoding='utf-8')
        self.guide = spec / 'backend/index.md'
        self.guide.parent.mkdir(parents=True)
        self.guide.write_text('# 测试规范\n\n仅返回已授权的数据。\n', encoding='utf-8')

    def native(self, *args):
        result = subprocess.run([sys.executable, '-B', self.base / 'scripts/task.py', *args],
                                cwd=self.repo, env=self.env, capture_output=True, encoding='utf-8', timeout=15)
        self.assertEqual(result.returncode, 0, (args, result.stdout, result.stderr))
        return result.stdout.strip()

    def native_tasks(self):
        rows = json.loads(self.native('list', '--json'))['tasks']
        return {Path(row['dir']).name: row for row in rows}

    def fern(self, *args, ok=True):
        return self.invoke('--trellis', 'reuse', *args, ok=ok)

    def test_native_parent_fern_child_and_archive(self):
        # 由原生建项逻辑生成真实空清单，先验证拒绝启动，再通过原生入口补齐。
        (self.repo / '.claude').mkdir()
        options = ['--package', self.package] if self.package else []
        created = self.native('create', '导出中心', '--description', '按权限导出', '--slug', 'center',
                              '--meta', 'ticket=ABC-42', '--base-branch', 'main', '--no-start', *options)
        parent = Path(created).name
        folder = self.tasks / parent
        (folder / 'prd.md').write_text('# 导出中心\n\n## 验收标准\n- [x] 仅可导出授权数据\n', encoding='utf-8')
        path = folder / 'task.json'
        data = json.loads(path.read_text(encoding='utf-8'))
        self.assertEqual(data['package'], self.package)
        data['future_field'] = {'opaque': [False, 7, '扩展']}
        path.write_text(json.dumps(data), encoding='utf-8')
        before = path.read_bytes()
        self.fern('update', parent, '--status', 'in_progress', ok=False)
        self.assertEqual(path.read_bytes(), before)
        manifests = {}
        for kind in ('implement', 'check'):
            self.native('add-context', created, kind, self.guide.relative_to(self.repo).as_posix(), '权限规范')
            file = folder / f'{kind}.jsonl'
            manifests[file] = file.read_bytes()
        self.native('validate', created)
        self.fern('update', parent, '--status', 'in_progress')
        child = self.fern('create', '导出接口', '--slug', 'export', '-d', '接口遵守权限', '--parent', parent)['dir']
        listing = self.native_tasks()
        self.assertEqual(listing[parent]['status'], 'in_progress')
        self.assertEqual(listing[parent]['children'], [child])
        self.assertEqual(listing[child]['parent'], parent)
        child_dir = self.tasks / child
        (child_dir / 'sample.bin').write_bytes(b'\x00\xff')
        self.fern('update', child, '--status', 'in_progress')
        self.fern('update', child, '--status', 'completed', '--verified')
        self.fern('archive', child)
        listing = self.native_tasks()
        self.assertNotIn(child, listing)
        self.assertEqual(listing[parent]['children'], [child])
        archived, = (self.tasks / 'archive').glob(f'????-??/{child}')
        self.assertEqual((archived / 'sample.bin').read_bytes(), b'\x00\xff')
        self.fern('update', parent, '--status', 'completed', '--verified')
        saved = json.loads(path.read_text(encoding='utf-8'))
        for key in ('future_field', 'meta', 'package', 'creator', 'base_branch'):
            self.assertEqual(saved[key], data[key])
        for file, original in manifests.items():
            self.assertEqual(file.read_bytes(), original)
        self.assertFalse((self.repo / '.fernspec').exists())

    def test_fern_tasks_native_link_and_archive_then_fern_restore(self):
        parent = self.fern('create', '消息中心', '--slug', 'messages', '-d', '消息隔离')['dir']
        child = self.fern('create', '收件箱', '--slug', 'inbox', '-d', '仅可见本人消息')['dir']
        self.assertEqual(set(self.native_tasks()), {parent, child})
        self.native('add-subtask', parent, child)
        self.native('set-meta', child, 'external', 'ticket-789')
        rows = {row['dir']: row for row in self.fern('list', '--tree')}
        self.assertEqual(rows[parent]['children'], [child])
        self.assertEqual(rows[child]['parent'], parent)
        folder = self.tasks / child
        attachment = folder / 'assets/evidence.bin'
        attachment.parent.mkdir()
        attachment.write_bytes(b'\x00\x01\xff')
        self.fern('update', child, '--status', 'in_progress')
        self.fern('update', child, '--status', 'completed', '--verified')
        self.native('archive', child, '--no-commit', '--skip-branch-validation')
        self.assertNotIn(child, self.native_tasks())
        active, = self.fern('list')
        self.assertEqual((active['dir'], active['progress']), (parent, [1, 1]))
        archived, = self.fern('list', '--archived')
        self.assertEqual((archived['dir'], archived['status'], archived['parent']), (child, 'completed', parent))
        self.fern('validate', parent)
        self.fern('restore', child)
        listing = self.native_tasks()
        self.assertEqual(listing[parent]['children'], [child])
        self.assertEqual((listing[child]['parent'], listing[child]['status']), (parent, 'planning'))
        self.assertEqual(attachment.read_bytes(), b'\x00\x01\xff')
        self.assertEqual(json.loads((folder / 'task.json').read_text(encoding='utf-8'))['meta']['external'],
                         'ticket-789')
        self.assertFalse((self.repo / '.fernspec').exists())


class TestTrellisMonorepoCompat(TestTrellisCompat):
    package = 'api'
