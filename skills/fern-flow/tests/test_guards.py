"""通过实际命令验证任务归属、Trellis 归档和恢复前置条件。"""

import json
from pathlib import Path

from support import Project


class TestGuards(Project):
    def setUp(self):
        super().setUp()
        self.base = self.repo / '.trellis'
        self.tasks = self.base / 'tasks'
        self.tasks.mkdir(parents=True)
        self.env['FERNFLOW_TRELLIS'] = 'reuse'

    def create(self, slug, *args):
        return self.invoke('create', slug, '-d', '验证任务', '--slug', slug, *args)['dir']

    def link_path(self, path, target):
        try:
            path.symlink_to(target, target_is_directory=target.is_dir())
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f'无法创建测试链接：{exc}')

    def reject_archive(self, name):
        json_path = self.tasks / name / 'task.json'
        before = json_path.read_bytes()
        self.invoke('archive', name, '--resolution', 'cancelled', '--reason', '取消', ok=False)
        self.assertEqual(json_path.read_bytes(), before)
        self.assertFalse((self.tasks / 'archive').exists())

    def test_link_inside_repo_cannot_hide_trellis_version(self):
        target = self.repo / 'data'
        self.tasks.rename(target)
        self.link_path(self.tasks, target)
        (self.base / '.version').write_text('999', encoding='utf-8')
        self.invoke('create', '拒绝链接', '-d', '不可绕过版本检查', ok=False)
        self.assertEqual(list(target.iterdir()), [])

    def test_malformed_context_tail_or_version_blocks_start(self):
        name = self.create('guarded')
        folder = self.tasks / name
        before = (folder / 'task.json').read_bytes()
        rows = '{"file":"docs/check.md","reason":"read"}\n'
        for extra in ('{}', '{', '{"file":" ","reason":"bad"}'):
            (folder / 'check.jsonl').write_text(rows + extra, encoding='utf-8')
            self.invoke('update', name, '--status', 'in_progress', ok=False)
        (folder / 'check.jsonl').write_text(rows, encoding='utf-8')
        (self.base / '.version').write_text('999', encoding='utf-8')
        error = self.invoke('update', name, '--status', 'in_progress', ok=False)
        self.assertIn('999', error)
        self.assertIn('0.6.17', error)
        self.assertEqual((folder / 'task.json').read_bytes(), before)

    def test_nested_trellis_requires_explicit_project(self):
        nested = self.repo / 'packages/api/.trellis'
        nested.mkdir(parents=True)
        (self.repo / '.fernflow.json').write_text(
            '{"paths":{"tasks":"packages/api/.trellis/tasks"}}', encoding='utf-8')
        self.invoke('create', '拒绝跨项目', '-d', '不能跳过子仓门禁', ok=False)
        self.assertFalse((nested / 'tasks').exists())

    def test_session_matches_decoded_reference_not_substrings(self):
        name = self.create('订单')
        sessions = self.base / '.runtime/sessions'
        sessions.mkdir(parents=True)
        pointer = sessions / 'worker.json'
        for ref in (f'.trellis/tasks/{name}', f'.trellis\\tasks\\{name}', str(self.tasks / name)):
            with self.subTest(ref=ref):
                pointer.write_text(json.dumps({'current_task': ref}), encoding='utf-8')
                self.reject_archive(name)
        pointer.write_text(json.dumps({'current_task': f'.trellis/tasks/{name}-other', 'note': name},
                                      ensure_ascii=False), encoding='utf-8')
        self.invoke('archive', name, '--resolution', 'cancelled', '--reason', '取消')
        self.assertFalse((self.tasks / name).exists())

    def test_broken_or_linked_session_fails_closed(self):
        name = self.create('guard')
        sessions = self.base / '.runtime/sessions'
        sessions.mkdir(parents=True)
        pointer = sessions / 'worker.json'
        for text in ('{', '[]', '{"current_task":42}', '{"current_task":"a","current_task":"b"}'):
            with self.subTest(text=text):
                pointer.write_text(text, encoding='utf-8')
                self.reject_archive(name)
        pointer.unlink()
        legacy = self.base / '.current-task'
        legacy.write_text(f'.trellis/tasks/{name}\n', encoding='utf-8')
        self.reject_archive(name)
        legacy.write_text('{}', encoding='utf-8')
        self.link_path(pointer, legacy)
        self.reject_archive(name)

    def test_uncertain_branch_requires_native_archive(self):
        # 已开工（in_progress）或正常交付完成（completed）的任务仍须校验 branch 与 base_branch
        name = self.create('branch-in-progress')
        self.invoke('update', name, '--status', 'in_progress')
        path = self.tasks / name / 'task.json'
        record = json.loads(path.read_text(encoding='utf-8'))
        for branch in (None, ' ', 'main'):
            with self.subTest(phase='in_progress', branch=branch):
                record.update(branch=branch, base_branch='main')
                path.write_text(json.dumps(record), encoding='utf-8')
                self.reject_archive(name)
        record.update(branch='feature/branch')
        path.write_text(json.dumps(record), encoding='utf-8')
        self.invoke('archive', name, '--resolution', 'cancelled', '--reason', '取消')

        done = self.create('branch-completed')
        self.invoke('update', done, '--status', 'in_progress')
        self.invoke('update', done, '--status', 'completed', '--verified')
        done_path = self.tasks / done / 'task.json'
        done_rec = json.loads(done_path.read_text(encoding='utf-8'))
        # 存在独立 worktree 或 branch 与 base_branch 相同，仍必须拦截
        for patch in (
            {'branch': None, 'base_branch': 'main', 'worktree_path': '/tmp/wt'},
            {'branch': 'main', 'base_branch': 'main', 'worktree_path': None},
        ):
            with self.subTest(phase='completed', **patch):
                done_rec.update(patch)
                done_path.write_text(json.dumps(done_rec), encoding='utf-8')
                self.invoke('archive', done, ok=False)
                self.assertTrue((self.tasks / done).exists())

        # 从未建过独立 branch/worktree 的旧 Trellis 已验收任务：会话占用时仍拦截，无占用时允许归档
        done_rec.update(branch=None, base_branch='main', worktree_path=None)
        done_path.write_text(json.dumps(done_rec), encoding='utf-8')
        (self.base / '.current-task').write_text(f'.trellis/tasks/{done}\n', encoding='utf-8')
        self.invoke('archive', done, ok=False)
        (self.base / '.current-task').unlink()

        res = self.invoke('archive', done)
        self.assertTrue(res['archived'])
        self.assertFalse((self.tasks / done).exists())

    def test_planning_non_delivery_archive_relaxes_branch_but_keeps_session_guard(self):
        # 未开工（planning）的旧 Trellis 任务仅遗留 base_branch=main 与 branch=null/main 时，
        # cancelled / superseded 非交付归档放宽分支检查，但会话占用保护仍然生效。
        busy = self.create('plan-busy')
        busy_path = self.tasks / busy / 'task.json'
        busy_rec = json.loads(busy_path.read_text(encoding='utf-8'))
        busy_rec.update(branch=None, base_branch='main')
        busy_path.write_text(json.dumps(busy_rec), encoding='utf-8')
        (self.base / '.current-task').write_text(f'.trellis/tasks/{busy}\n', encoding='utf-8')
        self.reject_archive(busy)
        (self.base / '.current-task').unlink()

        for resolution, branch in (('superseded', None), ('cancelled', 'main'), ('cancelled', ' '), ('deferred', None)):
            with self.subTest(resolution=resolution, branch=branch):
                legacy_name = self.create(f'plan-{resolution}-{branch or "none"}'.replace(' ', 'blank'))
                legacy_path = self.tasks / legacy_name / 'task.json'
                legacy_rec = json.loads(legacy_path.read_text(encoding='utf-8'))
                legacy_rec.update(branch=branch, base_branch='main')
                legacy_path.write_text(json.dumps(legacy_rec), encoding='utf-8')
                res = self.invoke('archive', legacy_name, '--resolution', resolution, '--reason', '已由新任务替代')
                self.assertTrue(res['archived'])
                self.assertEqual(res['resolution'], resolution)
                self.assertFalse((self.tasks / legacy_name).exists())

        # blocked 态无 worktree 时也允许 deferred 非交付归档，但存在 worktree 仍拦截
        blk_name = self.create('blk-deferred')
        self.invoke('update', blk_name, '--status', 'blocked', '--reason', '外部阻塞')
        blk_path = self.tasks / blk_name / 'task.json'
        blk_rec = json.loads(blk_path.read_text(encoding='utf-8'))
        blk_rec.update(branch=None, base_branch='main', worktree_path='/tmp/wt')
        blk_path.write_text(json.dumps(blk_rec), encoding='utf-8')
        self.invoke('archive', blk_name, '--resolution', 'deferred', '--reason', '长期暂缓', ok=False)
        blk_rec.update(worktree_path=None)
        blk_path.write_text(json.dumps(blk_rec), encoding='utf-8')
        blk_res = self.invoke('archive', blk_name, '--resolution', 'deferred', '--reason', '长期暂缓')
        self.assertTrue(blk_res['archived'])
        self.assertEqual(blk_res['resolution'], 'deferred')

    def test_coordination_parent_relaxes_empty_manifest_and_null_branch_but_keeps_protections(self):
        # 叶子任务的空清单仍必须拦截
        leaf = self.create('leaf-empty-manifest')
        (self.tasks / leaf / 'implement.jsonl').write_text('', encoding='utf-8')
        self.invoke('update', leaf, '--status', 'in_progress', ok=False)

        # 纯协调型父任务（有子任务、无独立 worktree）允许 0 字节占位清单与 branch=null 归档，
        # 但清单有畸形内容、存在会话占用、或存在独立 worktree 时仍必须拦截。
        parent = self.create('coord-parent')
        child = self.create('coord-child', '--parent', parent)
        self.invoke('update', child, '--status', 'in_progress')
        self.invoke('update', child, '--status', 'completed', '--verified')
        self.invoke('archive', child)

        parent_dir = self.tasks / parent
        (parent_dir / 'implement.jsonl').write_text('{"file": " ", "reason": "bad"}\n', encoding='utf-8')
        self.invoke('update', parent, '--status', 'in_progress', ok=False)

        (parent_dir / 'implement.jsonl').write_text('', encoding='utf-8')
        (parent_dir / 'check.jsonl').write_text('\n', encoding='utf-8')
        self.invoke('update', parent, '--status', 'in_progress')
        self.invoke('update', parent, '--status', 'completed', '--verified')

        parent_path = parent_dir / 'task.json'
        parent_rec = json.loads(parent_path.read_text(encoding='utf-8'))
        parent_rec.update(branch=None, base_branch='main', worktree_path='/tmp/wt')
        parent_path.write_text(json.dumps(parent_rec), encoding='utf-8')
        self.invoke('archive', parent, ok=False)

        parent_rec.update(worktree_path=None)
        parent_path.write_text(json.dumps(parent_rec), encoding='utf-8')
        (self.base / '.current-task').write_text(f'.trellis/tasks/{parent}\n', encoding='utf-8')
        self.invoke('archive', parent, ok=False)
        (self.base / '.current-task').unlink()

        res = self.invoke('archive', parent)
        self.assertTrue(res['archived'])
        self.assertFalse(parent_dir.exists())

    def test_restore_cannot_invalidate_in_progress_dependency(self):
        first = self.create('first')
        self.invoke('update', first, '--status', 'in_progress')
        self.invoke('update', first, '--status', 'completed', '--verified')
        target = Path(self.invoke('archive', first)['path'])
        second = self.create('second', '--depends-on', first)
        self.invoke('update', second, '--status', 'in_progress')
        self.invoke('restore', first, ok=False)
        self.assertTrue((target / 'task.json').is_file())
        self.assertFalse((self.tasks / first).exists())
        self.invoke('update', second, '--status', 'planning')
        self.assertEqual(self.invoke('restore', first)['status'], 'planning')

    def test_source_tree_cannot_be_treated_as_an_existing_task(self):
        src = self.repo / 'src'
        src.mkdir()
        (self.repo / '.fernflow.json').write_text('{"paths":{"tasks":"src"}}', encoding='utf-8')
        for name in ('module', '12-01-missing-prd'):
            folder = src / name
            folder.mkdir()
            path = folder / 'task.json'
            before = '{"title":"module","id":"module","status":"planning"}'
            path.write_text(before, encoding='utf-8')
            if name == 'module':
                (folder / 'prd.md').write_text('其他资料', encoding='utf-8')
            self.invoke('update', name, '--title', '不应写入', ok=False)
            self.invoke('archive', name, '--resolution', 'cancelled', '--reason', '不可移动', ok=False)
            self.assertEqual(path.read_text(encoding='utf-8'), before)
            self.assertFalse((src / 'archive').exists())

    def test_invalid_parent_stops_creation_relink_and_detach(self):
        parent = self.create('parent')
        child = self.create('child', '--parent', parent)
        other = self.create('other')
        prd = self.tasks / parent / 'prd.md'
        prd.unlink()
        before = {p: p.read_bytes() for p in self.tasks.glob('*/task.json')}
        self.invoke('create', 'another', '-d', '子项', '--parent', parent, ok=False)
        self.invoke('link', other, '--parent', parent, ok=False)
        self.invoke('link', child, '--detach', ok=False)
        self.assertEqual({p: p.read_bytes() for p in self.tasks.glob('*/task.json')}, before)
        self.link_path(prd, self.tasks / child / 'prd.md')
        self.invoke('update', parent, '--title', '不能修改', ok=False)
        self.assertEqual({p: p.read_bytes() for p in self.tasks.glob('*/task.json')}, before)

    def test_one_workflow_spec_only_or_reuse_with_session_conflict(self):
        spec = self.base / 'spec'
        spec.mkdir()
        guide = spec / 'index.md'
        guide.write_text('规范', encoding='utf-8')
        self.env['FERNFLOW_TRELLIS'] = 'spec-only'
        name = self.create('isolated')
        context = self.invoke('context', name)
        self.assertIn(str(guide), context['references'])
        self.assertTrue((self.repo / '.fernflow/tasks' / name).is_dir())
        self.assertFalse(list(self.tasks.iterdir()))
        self.env['FERNFLOW_TRELLIS'] = 'reuse'
        name = self.create('shared')
        self.invoke('update', name, '--status', 'in_progress')
        self.invoke('update', name, '--status', 'completed', '--verified')
        pointer = self.base / '.current-task'
        pointer.write_text(name, encoding='utf-8')
        error = self.invoke('archive', name, ok=False)
        self.assertIn('会话占用', error)
        self.assertEqual(pointer.read_text(encoding='utf-8'), name)
        self.assertEqual(self.invoke('list', '--pending-archive')[0]['dir'], name)
