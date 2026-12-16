"""验证独立审查阶段上下文包、stageHooks 路径匹配、配置合并与多任务并行批次计算。"""

import json
import subprocess
from pathlib import Path

from support import Project


class ReviewAndHooksTests(Project):
    def _init_git(self):
        subprocess.run(['git', 'init'], cwd=self.repo, env=self.env, check=True, capture_output=True)
        subprocess.run(['git', 'config', 'user.name', 'Test'], cwd=self.repo, env=self.env, check=True)
        subprocess.run(['git', 'config', 'user.email', 'test@example.com'], cwd=self.repo, env=self.env, check=True)

    def _put_config(self, data: dict, rel: str = '.fernflow/config.json'):
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')

    def _write(self, rel: str, content: str):
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding='utf-8')

    def test_config_merge_and_validation_for_execution_review_and_hooks(self):
        self._put_config({
            'version': 1,
            'execution': {'subagent': 'prefer'},
            'review': {'mode': 'independent', 'minChangedFiles': 3, 'paths': ['src/ui/**']},
            'stageHooks': {
                'review': [
                    {'when': ['src/ui/**'], 'skill': 'workbench-ux', 'required': True},
                ],
            },
        })
        self._put_config({
            'version': 1,
            'execution': {'subagent': 'off'},
            'review': {'mode': 'self'},
        }, rel='.fernflow/config.local.json')

        cfg = self.invoke('config', 'current')
        self.assertEqual(cfg['execution']['subagent'], 'off')
        self.assertEqual(cfg['review']['mode'], 'self')
        self.assertEqual(cfg['review']['minChangedFiles'], 3)
        self.assertEqual(cfg['review']['paths'], ['src/ui/**'])
        self.assertEqual(cfg['stageHooks']['review'][0]['skill'], 'workbench-ux')
        self.assertTrue(cfg['sources']['execution.subagent'].endswith('config.local.json'))
        self.assertTrue(cfg['sources']['review.minChangedFiles'].endswith('config.json'))

        # 非法字段或枚举拒绝解析
        for bad in (
            {'execution': {'subagent': 'always'}},
            {'execution': {'unknown': True}},
            {'review': {'mode': 'auto'}},
            {'review': {'minChangedFiles': 0}},
            {'stageHooks': {'unknownStage': [{'skill': 'x'}]}},
            {'stageHooks': {'review': [{'when': ['**/*.ts']}]}},
            {'stageHooks': {'review': [{'skill': 'x', 'required': 'yes'}]}},
        ):
            with self.subTest(bad=bad):
                self._put_config({'version': 1, **bad}, rel='.fernflow/config.local.json')
                self.invoke('config', 'current', ok=False)

    def test_review_context_bundle_dispatch_fallback_specs_and_hooks(self):
        self._init_git()
        self._put_config({
            'version': 1,
            'execution': {'subagent': 'prefer'},
            'review': {'mode': 'independent', 'paths': ['apps/web/**/*.tsx']},
            'stageHooks': {
                'implement': [{'skill': 'always-implement-check'}],
                'review': [
                    {'when': ['apps/web/**/*.tsx'], 'skill': 'workbench-ux', 'required': True},
                    {'when': ['backend/**/*.py'], 'skill': 'testing-standards'},
                ],
            },
        })
        self._write('.fernflow/spec/frontend/table.md', (
            '---\nstatus: active\nscope: ["apps/web/**/*.tsx"]\n---\n# Table Spec\n'
        ))
        self._write('apps/web/src/Table.tsx', 'export const Table = () => null\n')

        created = self.invoke('create', '表格优化', '-d', '实现吸顶表头与滚动容器')
        tid = created['dir']

        # implement 阶段命中无条件 stageHooks
        imp_ctx = self.invoke('context', tid, '--phase', 'implement')
        self.assertEqual([h['skill'] for h in imp_ctx['stage_hooks']], ['always-implement-check'])

        # review 阶段返回完整审查包
        rev_ctx = self.invoke('context', tid, '--phase', 'review')
        bundle = rev_ctx['review']
        self.assertEqual(bundle['mode'], 'independent')
        self.assertTrue(bundle['triggered'])
        self.assertEqual(bundle['dispatch'], 'subagent')
        self.assertEqual(bundle['fallback'], 'inline_checklist')
        self.assertTrue(bundle['readonly'])
        self.assertIn('apps/web/src/Table.tsx', bundle['changed_files'])
        self.assertEqual([s['rel'] for s in bundle['matched_specs']], ['frontend/table.md'])
        self.assertEqual(bundle['recommended_skills'], ['workbench-ux'])

        # subagent=required -> fallback 为 block_and_report
        self._put_config({'version': 1, 'execution': {'subagent': 'required'}}, rel='.fernflow/config.local.json')
        req_ctx = self.invoke('context', tid, '--phase', 'review')
        self.assertEqual(req_ctx['review']['dispatch'], 'subagent')
        self.assertEqual(req_ctx['review']['fallback'], 'block_and_report')

        # subagent=off -> inline
        self._put_config({'version': 1, 'execution': {'subagent': 'off'}}, rel='.fernflow/config.local.json')
        off_ctx = self.invoke('context', tid, '--phase', 'review')
        self.assertEqual(off_ctx['review']['dispatch'], 'inline')
        self.assertIsNone(off_ctx['review']['fallback'])

    def test_parallel_batches_dag_and_cycle_rejection(self):
        parent = self.invoke('create', '总任务', '-d', '父任务', '--slug', 'root')
        a = self.invoke('create', 'A', '-d', '底层能力 A', '--slug', 'a', '--parent', parent['dir'])
        b = self.invoke('create', 'B', '-d', '底层能力 B', '--slug', 'b', '--parent', parent['dir'])
        c = self.invoke('create', 'C', '-d', '依赖 A 和 B', '--slug', 'c', '--parent', parent['dir'],
                        '--depends-on', a['dir'], '--depends-on', b['dir'])
        d = self.invoke('create', 'D', '-d', '依赖 C', '--slug', 'd', '--parent', parent['dir'],
                        '--depends-on', c['dir'])

        plan = self.invoke('plan', '--parent', parent['dir'])
        self.assertEqual(plan['dispatch'], 'subagent')
        self.assertEqual(plan['fallback'], 'sequential_inline')
        batches = [[item['dir'] for item in batch] for batch in plan['parallel_batches']]
        self.assertEqual(batches, [[a['dir'], b['dir']], [c['dir']], [d['dir']]])
        self.assertEqual(plan['blocked'], [])

        # 若只规划 C 与 D（未纳入尚未完成的 A、B），应标记为 blocked
        partial = self.invoke('plan', '--task', c['dir'], '--task', d['dir'])
        self.assertEqual(partial['parallel_batches'], [])
        self.assertEqual(sorted(item['dir'] for item in partial['blocked']), sorted([c['dir'], d['dir']]))

        # 手工注入循环依赖时必须拒绝
        task_a_json = Path(a['path']) / 'task.json'
        data = json.loads(task_a_json.read_text(encoding='utf-8'))
        data['meta'] = {'fernflow': {'depends_on': [d['dir']]}}
        task_a_json.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
        self.invoke('plan', '--parent', parent['dir'], ok=False)
