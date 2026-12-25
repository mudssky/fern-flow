"""上下文的选材、降级提示和真实文件读取范围。"""

import json
from pathlib import Path

from support import Project, SKILL


class TestContext(Project):
    def setUp(self):
        super().setUp()
        self.root = self.repo / '.fernflow'

    def create(self, slug, *options):
        task = self.invoke('create', slug, '--slug', slug, '-d', '测试需求', *options)
        return self.root / 'tasks' / task['dir']

    def traced_context(self, name, *args):
        # 在独立 CLI 进程观察 open 事件，避免把「没输出」误判为「没读取」。
        log = self.home / 'opened.txt'
        probe = self.home / 'sitecustomize.py'
        probe.write_text('''import os, sys
log = open(os.environ['OPEN_TRACE'], 'w', encoding='utf-8')
def record(event, args):
    if event == 'open' and isinstance(args[0], str):
        print(os.path.abspath(args[0]), file=log, flush=True)
sys.addaudithook(record)
''', encoding='utf-8')
        self.env.update(PYTHONPATH=str(self.home), OPEN_TRACE=str(log))
        result = self.invoke('context', name, *args)
        opened = {Path(line).resolve() for line in log.read_text(encoding='utf-8').splitlines()}
        self.assertIn(self.root / 'tasks' / name / 'task.json', opened)
        return result, opened

    def test_levels_limit_reads_and_preserve_workspace(self):
        parent = self.create('center')
        current = self.create('inbox', '--parent', parent.name)
        sibling = self.create('preferences', '--parent', parent.name)
        (parent / 'prd.md').write_text('# 消息中心\n## 全局约束\n禁止跨租户读取\n', encoding='utf-8')
        (sibling / 'prd.md').write_text('无关订阅规则', encoding='utf-8')
        docs = {'prd.md': '# 收件箱\n## 需求\n展示未读消息\n## 验收标准\n- [ ] 仅本人可见\n',
                'design.md': '# 设计\n## 技术方案\n按租户过滤\n',
                'implement.md': '# 实施\n## 下一步\n检查消息隔离\n'}
        for filename, text in docs.items():
            (current / filename).write_text(text, encoding='utf-8')

        def snapshot():
            return {
                p: p.read_bytes() if p.is_file() else None
                for p in self.repo.rglob('*')
                if '.runtime' not in p.parts
            }

        before = snapshot()
        for level in ('brief', 'standard', 'full'):
            with self.subTest(level=level):
                data, opened = self.traced_context(current.name, '--phase', 'implement', '--level', level)
                self.assertEqual((data['level'], data['phase']), (level, 'implement'))
                self.assertEqual(data['task']['dir'], current.name)
                self.assertEqual(Path(data['path']), current)
                self.assertNotIn(sibling / 'prd.md', opened)
                if level == 'brief':
                    self.assertEqual(data['documents'], {})
                    self.assertFalse([p for p in opened if p.suffix == '.md' and self.repo in p.parents])
                    self.assertCountEqual(data['references'], [str(current / f) for f in docs])
                elif level == 'standard':
                    self.assertIn('禁止跨租户读取', json.dumps(data['parents'], ensure_ascii=False))
                    self.assertIn('检查消息隔离', data['documents']['implement.md'])
                else:
                    for filename, text in docs.items():
                        self.assertEqual(data['documents'][filename].strip(), text.strip())
        self.assertEqual(snapshot(), before)

    def test_child_inherits_shared_and_legacy_parent_constraints_before_long_acceptance(self):
        parent = self.create('parent')
        child = self.create('child', '--parent', parent.name)
        for heading in ('需求', 'Requirements', '共享约束', 'Shared Constraints'):
            with self.subTest(heading=heading):
                (parent / 'prd.md').write_text(
                    '# 父项\n## 验收标准\n' + '多种组合' * 500 + '\n## 集成验收\n' + '跨端' * 500
                    + f'\n## {heading}\n仅允许查看当前租户数据\n', encoding='utf-8')
                data = self.invoke('context', child.name, '--phase', 'implement')
                self.assertIn('仅允许查看当前租户数据', data['parents'][0]['documents']['prd.md'])
                self.assertTrue(any('截断' in warning for warning in data['warnings']))

    def test_coordinator_finish_after_authorized_scope_reduction(self):
        parent = self.create('release')
        child = self.create('push', '--parent', parent.name)
        keep = self.create('inbox', '--parent', parent.name)
        self.invoke('update', keep.name, '--status', 'in_progress')
        self.invoke('update', keep.name, '--status', 'completed', '--verified')
        self.invoke('archive', keep.name)
        cancel = ('archive', child.name, '--resolution', 'cancelled', '--reason', '取消推送')
        self.invoke(*cancel)
        before = self.invoke('context', parent.name, '--level', 'brief')
        self.assertEqual(before['task']['progress'], [1, 2])
        self.assertEqual(before['task']['status'], 'planning')
        self.invoke('restore', child.name)
        for folder in (parent, child):
            with (folder / 'prd.md').open('a', encoding='utf-8') as f:
                f.write(f'\n## 范围调整\n原父项 {parent.name} 已确认取消推送，仅交付收件箱。\n')
        self.invoke('link', child.name, '--detach')
        self.invoke('validate', parent.name)
        self.invoke(*cancel)
        self.invoke('update', parent.name, '--status', 'in_progress')
        check = self.invoke('context', parent.name, '--phase', 'finish')
        self.assertEqual(check['task']['progress'], [1, 1])
        self.assertIn('仅交付收件箱', check['documents']['prd.md'])
        self.invoke('update', parent.name, '--status', 'completed', '--verified')
        self.invoke('archive', parent.name)

    def test_template_sections_reach_their_workflow_phases(self):
        folder = self.create('templates')
        for name in ('prd.md', 'design.md', 'implement.md'):
            (folder / name).write_bytes((SKILL / 'assets/templates' / name).read_bytes())
        for phase, name, headings in (
            ('brainstorm', 'prd.md', ['Goal', 'Requirements', 'Shared Constraints', 'Acceptance Criteria']),
            ('implement', 'design.md', ['Approach and Constraints', 'Key Decisions']),
            ('implement', 'implement.md', ['Implementation Checklist', 'Next Steps']),
            ('finish', 'implement.md', ['Implementation Checklist', 'Verification Results']),
        ):
            with self.subTest(phase=phase, name=name):
                data = self.invoke('context', folder.name, '--phase', phase)
                lines = data['documents'][name].splitlines()
                for heading in headings:
                    self.assertIn('## ' + heading, lines)

    def test_standard_extracts_phase_specific_sections(self):
        folder = self.create('export')
        (folder / 'prd.md').write_text(
            '# 订单导出\n## 已确认决策\n导出为 CSV\n## 待确认问题\n是否允许取消\n'
            '## 验收标准\n- [ ] 跨租户拒绝访问\n## 验收标准\n- [ ] 空列表可下载\n', encoding='utf-8')
        (folder / 'implement.md').write_text(
            '# 开发\n## 示例\n' + '无关背景说明。' * 500 + '\n```md\n## 下一步\n- [ ] 伪任务\n```\n'
            '## 下一步\n验证空列表\n## 验证结果\n隔离测试通过\n', encoding='utf-8')
        for phase, expected in [('brainstorm', ['导出为 CSV', '是否允许取消']),
                                ('implement', ['验证空列表']),
                                ('finish', ['跨租户拒绝访问', '空列表可下载', '隔离测试通过'])]:
            with self.subTest(phase=phase):
                data = self.invoke('context', 'export', '--phase', phase)
                self.assertEqual(data['level'], 'standard')
                body = '\n'.join(data['documents'].values())
                for marker in expected:
                    self.assertIn(marker, body)
                if phase == 'implement':
                    self.assertNotIn('伪任务', body)

    def test_small_current_doc_keeps_custom_headings_without_omission_warning(self):
        folder = self.create('cache')
        (folder / 'prd.md').write_text(
            '# 缓存优化\n## Goal\n减少重复查询\n## 缓存策略\n热点键 TTL 设为 60 秒\n',
            encoding='utf-8')
        data = self.invoke('context', folder.name, '--phase', 'implement')
        self.assertIn('热点键 TTL 设为 60 秒', data['documents']['prd.md'])
        self.assertFalse(any('未选章节' in w for w in data['warnings']), data['warnings'])

    def test_archived_dependency_and_reference_navigation(self):
        dep = self.create('api')
        current = self.create('client', '--depends-on', dep.name)
        self.invoke('update', dep.name, '--status', 'in_progress')
        self.invoke('update', dep.name, '--status', 'completed', '--verified')
        self.invoke('archive', dep.name)
        indexes = [self.root / 'spec' / sub / 'index.md' for sub in ('backend', 'web/frontend')]
        files = [*indexes, current / 'research/notes.md', current / 'implement.jsonl', current / 'check.jsonl']
        for file in files:
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text('{}\n' if file.suffix == '.jsonl' else '# 参考资料\n', encoding='utf-8')
        unrelated = indexes[1].parent / 'unrelated.md'
        unrelated.write_text('无关规范', encoding='utf-8')
        brief, opened = self.traced_context(current.name, '--level', 'brief')
        self.assertEqual(brief['references'], [str(current / 'prd.md')])
        self.assertTrue(brief['dependencies'][0]['archived'])
        self.assertFalse([
            p for p in opened
            if p.suffix in ('.md', '.jsonl') and self.repo in p.parents and '.runtime' not in p.parts
        ])
        data, opened = self.traced_context(current.name, '--phase', 'implement')
        deps = data['dependencies']
        self.assertTrue(any(item.get('dir') == dep.name and item.get('archived') for item in deps))
        refs = [Path(p).as_posix() for p in data['references']]
        for file in files:
            self.assertTrue(any(ref.endswith(file.relative_to(self.root if file in indexes else current).as_posix())
                                for ref in refs), (file, refs))
        self.assertNotIn(unrelated, opened)
        self.assertNotIn(current / 'research/notes.md', opened)

    def test_standard_caps_combined_body_and_reference_lists_but_not_full(self):
        parent = self.create('parent')
        child = self.create('child', '--parent', parent.name)
        text = ('## 共享约束\n' + '规则' * 900 + '\n') * 2
        for folder in (parent, child):
            for file in ('prd.md', 'design.md', 'implement.md'):
                (folder / file).write_text(text, encoding='utf-8')
        folders = (self.root / 'spec', child / 'research')
        for folder in folders:
            folder.mkdir()
            for i in range(15):
                (folder / f'{i}.md').touch()
        data, opened = self.traced_context(child.name)
        total = sum(len(body) for item in [data, *data['parents']] for body in item['documents'].values())
        self.assertLessEqual(total, 10000)
        self.assertNotIn(parent / 'implement.md', opened)
        self.assertTrue(any(str(parent / 'implement.md') in w and '补读' in w for w in data['warnings']))
        full = self.invoke('context', child.name, '--level', 'full')
        self.assertEqual(full['documents']['prd.md'], text)
        for folder in folders:
            self.assertEqual(sum(Path(p).parent == folder for p in data['references']), 10)
            self.assertEqual(sum(Path(p).parent == folder for p in full['references']), 15)
            self.assertTrue(any(str(folder) in w and '补读目录' in w for w in data['warnings']))

    def test_nonstandard_and_truncated_sections_signal_need_to_read_source(self):
        folder = self.create('legacy')
        path = folder / 'prd.md'
        for text in ('# 旧记录\n## 手写特别说明\n历史材料', '## 需求\n' + '长文' * 50000):
            with self.subTest(size=len(text)):
                path.write_text(text, encoding='utf-8')
                data = self.invoke('context', folder.name, '--phase', 'brainstorm')
                self.assertTrue(data['warnings'])
                self.assertIn('prd.md', str(data['warnings']) + str(data['references']))
                if len(text) > 10000:
                    self.assertLess(len(data['documents'].get('prd.md', '')), len(text))

    def test_missing_and_undecodable_prd_do_not_imply_completion(self):
        folder = self.create('incomplete')
        path = folder / 'prd.md'
        self.assertEqual(path.resolve(), self.repo / '.fernflow/tasks' / folder.name / 'prd.md')
        path.unlink()
        for missing in (True, False):
            with self.subTest(missing=missing):
                if not missing:
                    path.write_bytes(b'\xff\xfe\xa0')
                data = self.invoke('context', folder.name, '--phase', 'finish')
                self.assertTrue(data['warnings'])
                self.assertIn('prd.md', str(data['warnings']) + str(data['references']))
                self.assertEqual(data['task']['status'], 'planning')
                self.assertEqual(path.exists(), not missing)

    def test_symlink_cannot_import_external_body(self):
        folder = self.create('safe')
        outside = self.home / 'outside.md'
        outside.write_text('# 外部\n## 方案\nOUTSIDE_BODY\n', encoding='utf-8')
        try:
            (folder / 'design.md').symlink_to(outside)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f'无法创建符号链接: {exc}')
        data, opened = self.traced_context(folder.name, '--level', 'full')
        self.assertNotIn(outside, opened)
        self.assertNotIn('OUTSIDE_BODY', str(data))
        self.assertTrue(data['warnings'])

    def test_relaxed_standard_doc_cap_and_full_related_budget(self):
        parent = self.create('parent-rel')
        child = self.create('child-rel', '--parent', parent.name)
        # 父任务共享约束约 1500 字：在 full 模式下不应再被旧的 900 字小预算误截断
        parent_text = '# 父项\n## 共享约束\n' + '跨模块边界说明。' * 180 + '\n'
        (parent / 'prd.md').write_text(parent_text, encoding='utf-8')
        # 子任务含 3800 字相关章节（超旧 3000 上限但低于新 4500 上限，且单节 <= 3000）
        child_text = (
            '# 子项\n'
            '## 需求\n' + '业务约束。' * 380 + '\n'
            '## 验收标准\n' + '验收条件。' * 380 + '\n'
        )
        (child / 'prd.md').write_text(child_text, encoding='utf-8')

        std = self.invoke('context', child.name, '--phase', 'implement', '--level', 'standard')
        self.assertGreater(len(std['documents']['prd.md']), 3000)
        self.assertFalse(any(str(child / 'prd.md') in w and '截断' in w for w in std['warnings']), std['warnings'])
        self.assertTrue(any(w.startswith('关联任务 ') and '截断' in w for w in std['warnings']), std['warnings'])

        full = self.invoke('context', child.name, '--phase', 'implement', '--level', 'full')
        self.assertEqual(full['documents']['prd.md'].strip(), child_text.strip())
        self.assertEqual(full['parents'][0]['documents']['prd.md'].strip(), parent_text.strip())
        self.assertFalse(any('截断' in w for w in full['warnings']), full['warnings'])

    def test_finish_context_emits_feedback_hint_only_when_configured(self):
        folder = self.create('fb-ctx')
        # 1. 默认 off：finish context 不含 feedback_hint
        ctx_off = self.invoke('context', folder.name, '--phase', 'finish')
        self.assertNotIn('feedback_hint', ctx_off)

        # 2. 开启 on-friction：finish standard/full 附带 feedback_hint，brief 与 implement 不附带
        (self.root / 'config.json').write_text(
            json.dumps({'version': 1, 'feedback': {'mode': 'on-friction'}}), encoding='utf-8',
        )
        ctx_finish = self.invoke('context', folder.name, '--phase', 'finish', '--level', 'standard')
        self.assertIn('feedback_hint', ctx_finish)
        self.assertIn('task feedback add', ctx_finish['feedback_hint'])
        ctx_brief = self.invoke('context', folder.name, '--phase', 'finish', '--level', 'brief')
        self.assertNotIn('feedback_hint', ctx_brief)
        ctx_impl = self.invoke('context', folder.name, '--phase', 'implement', '--level', 'standard')
        self.assertNotIn('feedback_hint', ctx_impl)
