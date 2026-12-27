"""通过真实 CLI 验证任务生命周期、关系完整性和拒写边界。"""

import json
import shutil

from support import Project


class TestEngine(Project):
    def setUp(self):
        super().setUp()
        self.tasks = self.repo / '.fernflow/tasks'

    def create(self, slug, *options):
        result = self.invoke('create', '需求 ' + slug, '--slug', slug, '--description', '独立验收', *options)
        self.assertEqual(result['status'], 'planning')
        self.assertRegex(result['dir'], rf'^\d{{2}}-\d{{2}}-{slug}$')
        return result['dir']

    def read(self, name):
        return json.loads((self.tasks / name / 'task.json').read_text(encoding='utf-8'))

    def reject(self, *args):
        # 拒绝请求时，既不改已有文件，也不留下孤立的任务目录（不计非 Git 运行期遥测日志）。
        def snapshot():
            return {
                p: p.read_bytes() if p.is_file() else None
                for p in self.repo.rglob('*')
                if '.runtime' not in p.parts
            }

        before = snapshot()
        self.invoke(*args, ok=False)
        self.assertEqual(snapshot(), before)

    def test_create_seeds_only_the_goal_and_preserves_user_text(self):
        task = self.invoke('create', '订单导出', '--slug', 'export', '-d', '导出当前筛选的订单')
        prd = self.tasks / task['dir'] / 'prd.md'
        self.assertEqual(prd.read_text(encoding='utf-8'), '# 订单导出\n\n## Goal\n\n导出当前筛选的订单\n')

    def test_completion_requires_evidence_and_finished_checklists(self):
        name = self.create('export')
        folder = self.tasks / name
        self.assertEqual({p.name for p in folder.iterdir()}, {'task.json', 'prd.md'})
        self.assertEqual(self.invoke('update', 'export', '--status', 'in_progress')['dir'], name)
        self.reject('archive', name)
        complete = ('update', name, '--status', 'completed')
        self.reject(*complete)
        for body in ('   ', '# 需求\n- [ ] 核对权限\n'):
            (folder / 'prd.md').write_text(body, encoding='utf-8')
            self.reject(*complete, '--verified')
        (folder / 'prd.md').write_text('# 需求\n- [x] 核对权限\n', encoding='utf-8')
        plan = folder / 'implement.md'
        plan.write_text('- [ ] 集成验证\n', encoding='utf-8')
        self.reject(*complete, '--verified')
        plan.write_text('- [x] 集成验证\n', encoding='utf-8')
        self.assertEqual(self.invoke(*complete, '--verified')['status'], 'completed')
        self.invoke('validate', name)

    def test_reparent_and_detach_preserve_both_directions(self):
        root = self.create('center')
        child = self.create('inbox', '--parent', root)
        leaf = self.create('read', '--parent', 'inbox')
        self.assertEqual(self.read(child)['children'], [leaf])
        self.assertEqual(self.read(leaf)['parent'], child)
        self.assertIsInstance(self.invoke('list', '--tree'), list)
        self.reject('link', root, '--parent', leaf)
        self.invoke('link', leaf, '--parent', root)
        self.assertEqual(self.read(child)['children'], [])
        self.assertCountEqual(self.read(root)['children'], [child, leaf])
        self.assertEqual(self.read(leaf)['parent'], root)
        self.invoke('link', leaf, '--detach')
        self.assertIsNone(self.read(leaf)['parent'])
        self.assertEqual(self.read(root)['children'], [child])
        self.invoke('validate')

    def test_dependency_replacement_cycle_and_clear(self):
        first = self.create('first')
        second = self.create('second', '--depends-on', first)
        third = self.create('third')
        self.reject('update', second, '--status', 'in_progress')
        self.invoke('link', third, '--depends-on', first, '--depends-on', second)
        self.assertCountEqual(self.read(third)['meta']['fernflow']['depends_on'], [first, second])
        self.invoke('link', third, '--depends-on', second)
        self.assertEqual(self.read(third)['meta']['fernflow']['depends_on'], [second])
        self.reject('link', first, '--depends-on', third)
        self.reject('link', third, '--depends-on', 'missing')
        self.invoke('link', third, '--clear-deps')
        self.assertFalse(self.read(third).get('meta', {}).get('fernflow', {}).get('depends_on'))
        self.invoke('update', third, '--status', 'in_progress')
        self.reject('link', third, '--depends-on', first)

    def test_parent_integration_and_scope_reduction(self):
        parent = self.create('suite')
        child = self.create('optional', '--parent', parent)
        close = ('archive', child, '--resolution', 'cancelled', '--reason', '本期不交付')
        self.invoke(*close)
        self.assertEqual(self.invoke('list')[0]['progress'], [0, 1])
        self.invoke('restore', child)
        self.invoke('link', child, '--detach')
        self.invoke(*close)
        self.invoke('update', parent, '--status', 'in_progress')
        self.invoke('update', parent, '--status', 'completed', '--verified')
        self.invoke('archive', parent)
        self.assertEqual(self.invoke('list'), [])
        self.assertEqual(len(self.invoke('list', '--archived')), 2)

    def test_lock_blocks_racing_writes(self):
        task = self.create('owned')
        (self.tasks / '.fernflow-write.lock').mkdir()
        self.reject('update', task, '--title', '冲突')
        self.assertEqual(self.invoke('context', task)['task']['dir'], task)

    def test_child_archive_and_restore_preserve_parent_and_files(self):
        parent = self.create('parent')
        child = self.create('child', '--parent', parent)
        attachment = self.tasks / child / 'assets' / 'sample.bin'
        attachment.parent.mkdir()
        attachment.write_bytes(b'\x00\xff')
        self.invoke('update', parent, '--status', 'in_progress')
        finish_parent = ('update', parent, '--status', 'completed', '--verified')
        self.reject(*finish_parent)
        self.invoke('update', child, '--status', 'in_progress')
        self.invoke('update', child, '--status', 'completed', '--verified')
        self.assertEqual(self.invoke('archive', child)['dir'], child)
        self.assertFalse((self.tasks / child).exists())
        self.assertEqual([t['dir'] for t in self.invoke('list')], [parent])
        self.assertEqual([t['dir'] for t in self.invoke('list', '--archived')], [child])
        self.assertEqual(self.read(parent)['children'], [child])
        self.assertEqual(self.read(parent)['status'], 'in_progress')
        self.invoke('validate', parent)
        self.assertEqual(self.invoke('restore', child)['dir'], child)
        self.assertEqual(attachment.read_bytes(), b'\x00\xff')
        self.assertEqual(self.read(child)['parent'], parent)
        self.assertEqual(self.read(parent)['children'], [child])

    def test_cancelled_child_cannot_satisfy_parent_acceptance(self):
        parent = self.create('feature')
        child = self.create('part', '--parent', parent)
        self.invoke('update', parent, '--status', 'in_progress')
        self.reject('archive', child, '--resolution', 'cancelled')
        self.invoke('archive', child, '--resolution', 'cancelled', '--reason', '范围取消')
        self.reject('update', parent, '--status', 'completed', '--verified')

    def test_same_slug_and_malformed_input_do_not_overwrite(self):
        name = self.create('sync')
        self.reject('create', '重复', '--slug', 'sync', '--description', '不覆盖')
        self.reject('create', '非法', '--slug', '../other', '--description', '不可越界')
        self.reject('create', '孤立', '--slug', 'other', '--description', '无父级', '--parent', 'absent')
        other = '01-01-sync' if name != '01-01-sync' else '02-01-sync'
        shutil.copytree(self.tasks / name, self.tasks / other)
        self.reject('update', 'sync', '--status', 'in_progress')
        self.invoke('update', name, '--status', 'in_progress')
        self.assertEqual(self.read(other)['status'], 'planning')
        (self.tasks / other / 'task.json').write_bytes(b'{')
        self.reject('update', other, '--status', 'in_progress')
        self.reject('validate', other)
        # 损坏任务仍参与消歧；健康任务可以按完整名称只读接续。
        self.reject('context', 'sync')
        self.reject('context', other)
        self.assertEqual([t['dir'] for t in self.invoke('list', '--tree')], [name])
        data = self.invoke('context', name)
        self.assertIn(other, str(data['warnings']))
        self.assertEqual(data['task']['dir'], name)
        self.reject('update', name, '--priority', 'P1')

    def test_reuse_preserves_unmanaged_data_and_rejects_paths(self):
        old = self.repo / '.trellis'
        tasks = old / 'tasks'
        tasks.mkdir(parents=True)
        create = ('create', '兼容', '--slug', 'demo', '--description', '存量项目')
        self.reject(*create)
        args = ('--project', str(self.repo), '--trellis', 'reuse')
        name = self.invoke(*args, *create, cwd=self.home)['dir']
        folder = tasks / name
        path = folder / 'task.json'
        data = json.loads(path.read_text(encoding='utf-8'))
        data.update(children=None, external={'custom': [1, 2]})
        path.write_text(json.dumps(data), encoding='utf-8')
        manifest = folder / 'implement.jsonl'
        manifest.write_bytes(b'{"file":"docs/guide.md","reason":"guide"}\n')
        before = manifest.read_bytes()
        self.invoke(*args, 'update', name, '--status', 'in_progress')
        self.assertEqual(json.loads(path.read_text(encoding='utf-8'))['external'], data['external'])
        self.assertEqual(manifest.read_bytes(), before)
        self.assertFalse((self.repo / '.fernflow').exists())
        self.assertFalse((old / 'sessions').exists())
        self.assertTrue((old / '.runtime/fernflow').is_dir())
        self.assertTrue((old / '.runtime/.gitignore').is_file())
        outside = self.repo / 'src'
        shutil.copytree(folder, outside)
        self.reject(*args, 'archive', '../../src', '--resolution', 'cancelled', '--reason', '越界')

    def test_pending_archive_is_derived_not_an_instruction_to_move(self):
        parent = self.create('suite')
        child = self.create('export', '--parent', parent)
        for resolution in ('cancelled', 'superseded'):
            other = self.create(resolution)
            self.invoke('archive', other, '--resolution', resolution, '--reason', '范围调整')
        pending = ('list', '--pending-archive', '--tree')
        self.assertEqual(self.invoke(*pending), [])
        self.reject(*pending, '--archived')
        for name in (child, parent):
            self.invoke('update', name, '--status', 'in_progress')
            self.assertFalse(self.invoke('context', name, '--level', 'brief')['task']['pending_archive'])
            result = self.invoke('update', name, '--status', 'completed', '--verified')
            self.assertTrue(result['pending_archive'])
            self.assertTrue(self.invoke('context', name, '--level', 'brief')['task']['pending_archive'])
            if name == child:
                self.assertEqual([(r['dir'], r['depth']) for r in self.invoke(*pending)], [(child, 0)])
        self.assertEqual([(r['dir'], r['depth']) for r in self.invoke(*pending)], [(parent, 0), (child, 1)])
        for name in (child, parent):
            self.assertFalse(self.invoke('archive', name)['pending_archive'])
        self.assertEqual(self.invoke(*pending), [])
        self.assertFalse(any(r['pending_archive'] for r in self.invoke('list', '--archived')))
        self.assertFalse(self.invoke('restore', parent)['pending_archive'])

    def test_slug_selection_requires_date_prefix_and_ascii_archive_month(self):
        legacy = self.tasks / 'legacy-export'
        legacy.mkdir(parents=True)
        (legacy / 'prd.md').write_text('# 旧目录\n## Goal\n历史内容\n', encoding='utf-8')
        (legacy / 'task.json').write_text(json.dumps({
            'id': 'legacy-export', 'name': 'legacy-export', 'title': '旧目录',
            'description': '历史', 'status': 'planning', 'parent': None, 'children': [], 'meta': {},
        }), encoding='utf-8')
        # 非 MM-DD- 前缀不能通过 k[6:] 误命中，仅支持完整目录名读取。
        self.invoke('context', '-export', ok=False)
        self.assertEqual(self.invoke('context', 'legacy-export', '--level', 'brief')['task']['dir'], 'legacy-export')
        # 非 ASCII 数字月份目录不得被当作归档月份扫描。
        weird = self.tasks / 'archive' / '２０２６-12' / '12-13-unicode'
        weird.mkdir(parents=True)
        (weird / 'task.json').write_text(json.dumps({
            'id': 'unicode', 'name': 'unicode', 'title': '全角月份',
            'description': '忽略', 'status': 'completed', 'parent': None, 'children': [], 'meta': {},
        }), encoding='utf-8')
        self.assertEqual(self.invoke('list', '--archived'), [])

    def test_archived_list_default_cap_limit_all_and_month_filter(self):
        import subprocess
        import sys

        # 构造 55 条跨两个月份的归档任务，验证默认 50 条截断、--month、--limit 与 --all
        archive = self.tasks / 'archive'
        for idx in range(30):
            folder = archive / '2026-11' / f'11-{idx + 1:02d}-old-{idx:02d}'
            folder.mkdir(parents=True)
            (folder / 'task.json').write_text(json.dumps({
                'id': folder.name, 'name': folder.name, 'title': f'Old {idx}',
                'description': 'd', 'status': 'completed', 'parent': None, 'children': [], 'meta': {},
            }), encoding='utf-8')
        for idx in range(25):
            folder = archive / '2026-12' / f'12-{idx + 1:02d}-new-{idx:02d}'
            folder.mkdir(parents=True)
            (folder / 'task.json').write_text(json.dumps({
                'id': folder.name, 'name': folder.name, 'title': f'New {idx}',
                'description': 'd', 'status': 'completed', 'parent': None, 'children': [], 'meta': {},
            }), encoding='utf-8')

        proc = subprocess.run(
            [sys.executable, '-B', self.script, 'list', '--archived'],
            cwd=self.repo, env=self.env, capture_output=True, encoding='utf-8', check=True,
        )
        default_rows = json.loads(proc.stdout)
        self.assertEqual(len(default_rows), 50)
        # 归档默认截断按最新月份与目录名倒序返回
        self.assertEqual(default_rows[0]['dir'], '12-25-new-24')
        self.assertIn('共匹配 55 条任务', proc.stderr)
        self.assertIn('--all', proc.stderr)

        all_rows = self.invoke('list', '--archived', '--all')
        self.assertEqual(len(all_rows), 55)
        limited_rows = self.invoke('list', '--archived', '--limit', '10')
        self.assertEqual(len(limited_rows), 10)
        nov_rows = self.invoke('list', '--archived', '--month', '2026-11')
        self.assertEqual(len(nov_rows), 30)
        self.assertTrue(all(r['dir'].startswith('11-') for r in nov_rows))

        # 参数校验：--month 需配合 --archived，非法格式或负数 --limit 拒绝
        self.reject('list', '--month', '2026-12')
        self.reject('list', '--archived', '--month', '2026/12')
        self.reject('list', '--archived', '--limit', '-1')

    def test_clear_completion_errors_and_multi_unchecked_checklist_summary(self):
        name = self.invoke('create', '收尾报错指引', '--slug', 'finish-hints', '-d', '验证清晰报错')['dir']
        err_not_started = self.invoke('update', name, '--status', 'completed', '--verified', ok=False)
        self.assertIn('planning', err_not_started)
        self.assertIn('--status in_progress', err_not_started)

        self.invoke('update', name, '--status', 'in_progress')
        err_no_verified = self.invoke('update', name, '--status', 'completed', ok=False)
        self.assertIn('--verified', err_no_verified)
        self.assertNotIn('planning', err_no_verified)

        prd = self.tasks / name / 'prd.md'
        prd.write_text('# 标题\n## Acceptance Criteria\n- [ ] 第一项\n- [ ] 第二项\n- [ ] 第三项\n', encoding='utf-8')
        err_list = self.invoke('update', name, '--status', 'completed', '--verified', ok=False)
        self.assertIn('3 项未完成的清单项', err_list)
        self.assertIn('3, 4, 5', err_list)

    def test_feedback_hint_only_emitted_on_completion_when_enabled(self):
        # 1. 默认 off：completed 返回不含 feedback_hint
        t1 = self.invoke('create', '默认关闭反馈', '--slug', 'fb-off', '-d', '验证默认零开销')['dir']
        self.invoke('update', t1, '--status', 'in_progress')
        done_off = self.invoke('update', t1, '--status', 'completed', '--verified')
        self.assertNotIn('feedback_hint', done_off)

        # 2. 开启 on-friction：in_progress 不弹，completed --verified 才弹 feedback_hint
        (self.repo / '.fernflow/config.json').write_text(
            json.dumps({'version': 1, 'feedback': {'mode': 'on-friction'}}), encoding='utf-8',
        )
        t2 = self.invoke('create', '开启反馈提示', '--slug', 'fb-on', '-d', '验证条件提示')['dir']
        started = self.invoke('update', t2, '--status', 'in_progress')
        self.assertNotIn('feedback_hint', started)
        done_on = self.invoke('update', t2, '--status', 'completed', '--verified')
        self.assertIn('feedback_hint', done_on)
        self.assertIn('task feedback add', done_on['feedback_hint'])

    def test_review_blocked_transitions_and_deferred_archive_restore(self):
        name = self.invoke('create', '扩展状态与暂缓', '--slug', 'ext-states', '-d', '验证五态与暂缓')['dir']
        # planning 不能直接进 review，也不接受 --reason
        self.reject('update', name, '--status', 'review')
        self.reject('update', name, '--reason', '未在等待态')

        # planning -> blocked 可带原因，并可进入 in_progress 自动清理 hold_reason
        blk = self.invoke('update', name, '--status', 'blocked', '--reason', '等待外部接口就绪')
        self.assertEqual(blk['status'], 'blocked')
        self.assertEqual(blk['hold_reason'], '等待外部接口就绪')
        # blocked 不能直接 completed
        self.reject('update', name, '--status', 'completed', '--verified')

        started = self.invoke('update', name, '--status', 'in_progress')
        self.assertEqual(started['status'], 'in_progress')
        self.assertIsNone(started['hold_reason'])

        # in_progress -> review 可带待审说明，并可直接 completed --verified（清理 hold_reason）
        rev = self.invoke('update', name, '--status', 'review', '--reason', '等待线上观察 24h')
        self.assertEqual(rev['status'], 'review')
        self.assertEqual(rev['hold_reason'], '等待线上观察 24h')
        done = self.invoke('update', name, '--status', 'completed', '--verified')
        self.assertEqual(done['status'], 'completed')
        self.assertIsNone(done['hold_reason'])

        # 长期不做任务使用 --resolution deferred 归档，不满足依赖，可用 restore 复活并保留 previous_resolution
        later = self.invoke('create', '长期想法', '--slug', 'long-term', '-d', '下季度再做')['dir']
        dep = self.invoke('create', '依赖项', '--slug', 'needs-later', '-d', '依赖长期项', '--depends-on', later)['dir']
        self.reject('archive', later, '--resolution', 'deferred')
        arch = self.invoke('archive', later, '--resolution', 'deferred', '--reason', '等待客户排期')
        self.assertTrue(arch['archived'])
        self.assertEqual(arch['resolution'], 'deferred')
        # deferred 归档不算正常交付，依赖项不可开工
        self.reject('update', dep, '--status', 'in_progress')
        restored = self.invoke('restore', later)
        self.assertEqual(restored['status'], 'planning')
        self.assertIsNone(restored['resolution'])
        rec = self.read(later)
        self.assertEqual(rec['meta']['fernflow']['previous_resolution']['resolution'], 'deferred')
        self.assertEqual(rec['meta']['fernflow']['previous_resolution']['reason'], '等待客户排期')

    def test_task_json_multi_contributors_and_clear(self):
        name = self.invoke(
            'create', '多模型记录', '--slug', 'multi-contrib', '-d', '测试 task.json 署名',
            '--model', 'claude-opus-4-6 (claude)',
        )['dir']
        self.assertEqual(
            self.read(name)['meta']['fernflow']['contributors'],
            [{'model': 'claude-opus-4-6', 'host': 'claude'}],
        )
        updated = self.invoke(
            'update', name,
            '--model', 'gpt-6.3-astra (codex)',
            '--model', 'claude-opus-4-6',
        )
        self.assertEqual(
            updated['contributors'],
            [
                {'model': 'claude-opus-4-6', 'host': 'claude'},
                {'model': 'gpt-6.3-astra', 'host': 'codex'},
            ],
        )
        cleared = self.invoke('update', name, '--clear-contributors')
        self.assertEqual(cleared['contributors'], [])
        self.assertNotIn('contributors', self.read(name).get('meta', {}).get('fernflow', {}))
