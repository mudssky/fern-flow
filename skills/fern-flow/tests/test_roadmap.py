"""FernFlow 路线图（Roadmap / Milestone）、Schema 一致性、检查点规划与外部引用测试。"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
SPEC_DIR = Path(__file__).resolve().parents[3] / 'spec'
sys.path.insert(0, str(SCRIPTS))

import roadmap as roadmap_mod
import storage as storage_mod
import task as task_cli

_TASK_PARSER = task_cli.parser()


class RoadmapAndExternalRefTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        home = Path(self.tmp.name).resolve()
        self.project = home / 'proj'
        self.project.mkdir()
        clean_env = {k: v for k, v in os.environ.items() if k in (
            'PATH', 'SYSTEMROOT', 'SystemRoot', 'WINDIR', 'COMSPEC', 'TEMP', 'TMP', 'PATHEXT')}
        clean_env.update(
            HOME=str(home), USERPROFILE=str(home),
            XDG_CONFIG_HOME=str(home / '.config'), APPDATA=str(home / 'appdata'),
            PYTHONUTF8='1', PYTHONDONTWRITEBYTECODE='1', GIT_CONFIG_NOSYSTEM='1',
        )
        env_patch = mock.patch.dict(os.environ, clean_env, clear=True)
        env_patch.start()
        self.addCleanup(env_patch.stop)
        self._git('init', '-q', '-b', 'main')
        self._git('config', 'user.email', 'dev@example.com')
        self._git('config', 'user.name', 'Dev')
        (self.project / 'README.md').write_text('# Demo\n', encoding='utf-8')
        self._git('add', 'README.md')
        self._git('commit', '-q', '-m', 'init')

    def tearDown(self) -> None:
        pass

    def _git(self, *args: str) -> str:
        res = subprocess.run(['git', *args], cwd=self.project, capture_output=True, text=True, check=True)
        return res.stdout.strip()

    def invoke(self, *argv: str):
        parsed = _TASK_PARSER.parse_args(['--project', str(self.project), '--no-telemetry', *argv])
        return task_cli.execute(parsed)

    def _complete_and_archive(self, task_dir: str) -> None:
        self.invoke('update', task_dir, '--status', 'in_progress')
        prd = self.project / '.fernflow' / 'tasks' / task_dir / 'prd.md'
        prd.write_text('# Done\n\n## Verification\n\n- [x] passed\n', encoding='utf-8')
        self.invoke('update', task_dir, '--status', 'completed', '--verified')
        self.invoke('archive', task_dir)

    def test_conformance_fixtures_match_schema_and_validators(self) -> None:
        fixtures_path = SPEC_DIR / 'conformance' / 'roadmap-v1.fixtures.json'
        fixtures = json.loads(fixtures_path.read_text(encoding='utf-8'))
        # 验证 spec 下 JSON Schema 文件本身合法
        for schema_name in ('roadmap-v1.schema.json', 'task-v1.schema.json'):
            parsed_schema = json.loads((SPEC_DIR / schema_name).read_text(encoding='utf-8'))
            self.assertEqual(parsed_schema['$schema'], 'https://json-schema.org/draft/2020-12/schema')

        for case in fixtures['external_ref_parse_cases']:
            got = roadmap_mod.parse_external_ref_input(case['input'])
            self.assertEqual(got, case['expected'])
            self.assertEqual(storage_mod.format_close_trailer(got), case['trailer'])

        for valid_rm in fixtures['valid_roadmaps']:
            normalized = roadmap_mod.validate_roadmap_record(valid_rm)
            self.assertEqual(normalized['schema'], 1)
            self.assertEqual(normalized['id'], valid_rm['id'])

        for bad in fixtures['invalid_roadmaps']:
            with self.assertRaises(ValueError, msg=bad['reason']):
                roadmap_mod.validate_roadmap_record(bad['record'])

    def test_roadmap_lifecycle_archived_baseline_move_and_validate(self) -> None:
        t_hist = self.invoke('create', '历史基础模块', '--slug', 'baseline-core', '-d', '前期已交付基线')['dir']
        self._complete_and_archive(t_hist)
        archived_json = next((self.project / '.fernflow' / 'tasks' / 'archive').glob(f'*/{t_hist}/task.json'))
        archived_before = archived_json.read_bytes()

        t_a = self.invoke(
            'create', '统一产物中心', '--slug', 'artifact-lib', '-d', '产物归档与对比',
            '--external-ref', 'https://github.com/octocat/demo/issues/11',
        )['dir']
        t_b = self.invoke(
            'create', '图片画框批注', '--slug', 'image-boxes', '-d', '拖拽画框生成结构化坐标',
            '--external-ref', 'gitlab:issue:team/app#25', '--no-close-on-merge',
            '--checkpoint', 'review',
        )['dir']
        t_bug = self.invoke('create', '修复偶发空指针', '--slug', 'fix-npe', '-d', '不绑路线图的日常修 bug')['dir']

        # 创建主路线图 + 历史基线里程碑 + 两个中版本里程碑
        rm = self.invoke(
            'roadmap', 'create', 'V0 工作台路线图', '--slug', 'v0-workbench',
            '-d', '统一规划基线与后续迭代',
            '--checkpoint-policy', 'milestone',
            '--external-ref', 'https://github.com/octocat/demo/milestone/3',
        )
        self.assertEqual(rm['schema'], 1)
        self.assertEqual(rm['external_ref']['ref'], 'octocat/demo%3')
        self.assertTrue((self.project / '.fernflow' / 'roadmaps' / 'v0-workbench' / 'roadmap.md').is_file())

        self.invoke(
            'roadmap', 'add-milestone', 'v0-workbench', 'v0-2-baseline', 'v0.2 历史已交付基线',
            '--target-version', 'v0.2.0', '--task', t_hist,
        )
        # 归档任务文件必须保持字节级不可变
        self.assertEqual(archived_json.read_bytes(), archived_before)

        self.invoke(
            'roadmap', 'add-milestone', 'v0-workbench', 'v0-3-core', 'v0.3 核心体验',
            '--target-version', 'v0.3.0', '--acceptance', '产物中心与画框批注端到端验收',
            '--task', t_a, '--task', t_b,
        )
        self.invoke(
            'roadmap', 'add-milestone', 'v0-workbench', 'v0-4-next', 'v0.4 后续规划',
            '--target-version', 'v0.4.0',
        )

        # 需求顺延：把 t_b 从 v0-3-core 挪到 v0-4-next（写操作默认返回精简视图，tasks 为目录名列表）
        moved = self.invoke('roadmap', 'move-task', 'v0-workbench', t_b, '--to', 'v0-4-next')
        by_ms = {m['id']: m for m in moved['milestones']}
        self.assertEqual(by_ms['v0-2-baseline']['status'], 'completed')
        self.assertEqual(by_ms['v0-2-baseline']['progress'], [1, 1])
        self.assertEqual(by_ms['v0-2-baseline']['archived_count'], 1)
        self.assertEqual(by_ms['v0-3-core']['tasks'], [t_a])
        self.assertEqual(by_ms['v0-4-next']['tasks'], [t_b])
        self.assertEqual(moved['progress'], [1, 3])

        # roadmap show 仍返回完整任务对象视图，且写操作精简返回明显小于 show
        shown = self.invoke('roadmap', 'show', 'v0-workbench')
        shown_ms = {m['id']: m for m in shown['milestones']}
        self.assertEqual([t['dir'] for t in shown_ms['v0-3-core']['tasks']], [t_a])
        self.assertEqual([t['dir'] for t in shown_ms['v0-4-next']['tasks']], [t_b])
        self.assertLess(len(json.dumps(moved, ensure_ascii=False)), len(json.dumps(shown, ensure_ascii=False)))

        # list --roadmap 只返回归属该路线图的活跃任务，日常修 bug 不在其中
        rm_tasks = self.invoke('list', '--roadmap', 'v0-workbench')
        self.assertEqual({row['dir'] for row in rm_tasks}, {t_a, t_b})
        by_dir = {row['dir']: row for row in rm_tasks}
        self.assertEqual(by_dir[t_a]['close_trailer'], 'Closes octocat/demo#11')
        self.assertEqual(by_dir[t_b]['close_trailer'], 'Refs team/app#25')
        self.assertEqual(by_dir[t_b]['milestone'], 'v0-4-next')
        all_tasks = {row['dir']: row for row in self.invoke('list')}
        self.assertIsNone(all_tasks[t_bug]['roadmap'])

        # 全局 validate 同时检查任务和路线图
        val = self.invoke('validate')
        self.assertTrue(val['valid'])
        self.assertEqual(val['roadmaps_checked'], ['v0-workbench'])
        self.assertEqual(val['warnings'], [])

        # remove-task 后活跃任务反向指针应被清理
        self.invoke('roadmap', 'remove-task', 'v0-workbench', t_b)
        after_rm = {row['dir']: row for row in self.invoke('list')}
        self.assertIsNone(after_rm[t_b]['roadmap'])
        self.assertIsNone(after_rm[t_b]['milestone'])

    def test_roadmap_plan_cross_milestone_deps_and_checkpoint_policies(self) -> None:
        t1 = self.invoke('create', '底层模型', '--slug', 'model', '-d', '模型定义')['dir']
        t2 = self.invoke('create', '并行接口', '--slug', 'api', '-d', '接口层', '--checkpoint', 'review')['dir']
        t3 = self.invoke('create', '依赖模型的二期前端', '--slug', 'ui-v2', '-d', '二期界面', '--depends-on', t1)['dir']
        t4 = self.invoke('create', '外部孤立依赖', '--slug', 'orphan-dep', '-d', '未入路线图')['dir']
        t5 = self.invoke('create', '被外部阻塞任务', '--slug', 'blocked-ui', '-d', '等待外部任务', '--depends-on', t4)['dir']

        self.invoke('roadmap', 'create', '发布路线图', '--slug', 'v1-plan', '--checkpoint-policy', 'milestone')
        self.invoke('roadmap', 'add-milestone', 'v1-plan', 'm1', 'M1 MVP', '--task', t1, '--task', t2)
        self.invoke('roadmap', 'add-milestone', 'v1-plan', 'm2', 'M2 收口', '--task', t3, '--task', t5)

        plan = self.invoke('plan', '--roadmap', 'v1-plan')
        self.assertEqual(plan['checkpoint_policy'], 'milestone')
        # M1 中 t1 与 t2 并行，但 t2 带任务级 review 覆盖 -> 批末触发 after_task，随后触发 after_milestone
        # M2 中 t3 依赖 M1 的 t1 -> 不应被误判为 blocked；t5 依赖路线图外未完成任务 t4 -> blocked
        self.assertEqual([b['dir'] for b in plan['blocked']], [t5])
        step_kinds = [(s['kind'], s.get('milestone')) for s in plan['execution_steps']]
        self.assertEqual(step_kinds, [
            ('batch', 'm1'),
            ('checkpoint', 'm1'),  # t2 的任务级 review
            ('checkpoint', 'm1'),  # m1 里程碑收口
            ('batch', 'm2'),
            ('checkpoint', 'm2'),  # m2 里程碑收口
        ])
        self.assertEqual(plan['next_stop']['kind'], 'checkpoint')
        self.assertEqual(plan['next_stop']['tasks'], [t2])

        # 切换为 release 策略且清除 t2 任务级覆盖 -> 仅在整份路线图末尾停一次
        self.invoke('update', t2, '--clear-checkpoint')
        self.invoke('roadmap', 'update', 'v1-plan', '--checkpoint-policy', 'release')
        rel_plan = self.invoke('plan', '--roadmap', 'v1-plan')
        self.assertEqual(
            [s['kind'] for s in rel_plan['execution_steps']],
            ['batch', 'batch', 'checkpoint'],
        )
        self.assertEqual(rel_plan['next_stop']['roadmap'], 'v1-plan')

    def test_from_issue_one_way_pull_and_commit_suggested_trailer(self) -> None:
        fake_issue = {
            'title': '支持统一产物中心',
            'body': '把各处产物集中展示并支持跨条目对比。\n\n详细背景略。',
            'url': 'https://github.com/octocat/bench/issues/88',
            'milestone': {'title': 'v0.3.0'},
        }
        with mock.patch.object(roadmap_mod, '_run_cli_json', return_value=fake_issue) as mocked:
            created = self.invoke(
                'create', '--from-issue', 'https://github.com/octocat/bench/issues/88',
                '--slug', 'unified-artifacts',
            )
        mocked.assert_called_once()
        self.assertEqual(created['title'], '支持统一产物中心')
        self.assertEqual(created['external_ref']['ref'], 'octocat/bench#88')
        self.assertEqual(created['close_trailer'], 'Closes octocat/bench#88')

        # 验收后 commit preview 自动给出 suggested_trailers（不暗改提交说明）
        tdir = created['dir']
        self.invoke('update', tdir, '--status', 'in_progress')
        prd = self.project / '.fernflow' / 'tasks' / tdir / 'prd.md'
        prd.write_text('# OK\n\n## Verification\n\n- [x] ok\n', encoding='utf-8')
        self.invoke('update', tdir, '--status', 'completed', '--verified')
        (self.project / 'demo.txt').write_text('hello\n', encoding='utf-8')
        preview = self.invoke('commit', 'collaborative', '--task', tdir, '--file', 'demo.txt', '-m', 'feat: demo')
        self.assertEqual(preview['suggested_trailers'], ['Closes octocat/bench#88'])

    def test_from_issue_graceful_error_when_cli_missing(self) -> None:
        with mock.patch.object(roadmap_mod.shutil, 'which', return_value=None):
            with self.assertRaises(ValueError) as ctx:
                self.invoke('create', '--from-issue', 'https://github.com/octocat/bench/issues/9')
        self.assertIn('gh', str(ctx.exception))
        self.assertIn('--external-ref', str(ctx.exception))

    def test_trellis_compatibility_no_extra_top_level_fields(self) -> None:
        created = self.invoke('create', '普通任务', '--slug', 'plain-task', '-d', '不绑定路线图与外部引用')
        raw = json.loads((self.project / '.fernflow' / 'tasks' / created['dir'] / 'task.json').read_text(encoding='utf-8'))
        # 不使用路线图/外部引用时，meta 保持空对象，不污染任何 Trellis 顶层字段
        self.assertEqual(raw['meta'], {})
        self.assertNotIn('roadmap', raw)
        self.assertNotIn('external_ref', raw)

    def test_builtin_naming_modes_and_validation_warnings(self) -> None:
        # cycle 模式合法命名：0 警告
        self.invoke('roadmap', 'create', '2026 Q2 周期规划', '--slug', '2026-q2', '--naming', 'cycle')
        self.invoke('roadmap', 'add-milestone', '2026-q2', 'm1-core', '阶段一')
        ok_cycle = self.invoke('roadmap', 'validate', '2026-q2')
        self.assertEqual(ok_cycle['warnings'], [])

        # release 模式合法命名：0 警告
        self.invoke('roadmap', 'create', 'v1.0 首发冲刺', '--slug', 'v1-0-launch', '--naming', 'release')
        self.invoke('roadmap', 'add-milestone', 'v1-0-launch', 'm1-mvp', 'MVP')
        ok_rel = self.invoke('roadmap', 'validate', 'v1-0-launch')
        self.assertEqual(ok_rel['warnings'], [])

        # version 模式下偏离命名：温和返回警告而非阻断
        self.invoke('roadmap', 'create', '随意命名', '--slug', 'random-plan', '--naming', 'version')
        self.invoke('roadmap', 'add-milestone', 'random-plan', 'phase-a', '阶段 A')
        warned = self.invoke('roadmap', 'validate', 'random-plan')
        self.assertTrue(warned['valid'])
        self.assertEqual(len(warned['warnings']), 2)
        self.assertTrue(any('random-plan' in w and 'version' in w for w in warned['warnings']))
        self.assertTrue(any('phase-a' in w and 'version' in w for w in warned['warnings']))

    def test_roadmap_draft_status_lifecycle(self) -> None:
        created = self.invoke(
            'roadmap', 'create', '原生化储备路线图', '--slug', 'v1-native-reserve', '--status', 'draft',
        )
        self.assertEqual(created['status'], 'draft')

        drafts = self.invoke('roadmap', 'list', '--status', 'draft')
        self.assertEqual([item['id'] for item in drafts], ['v1-native-reserve'])
        actives = self.invoke('roadmap', 'list', '--status', 'active')
        self.assertEqual(actives, [])

        activated = self.invoke('roadmap', 'update', 'v1-native-reserve', '--status', 'active')
        self.assertEqual(activated['status'], 'active')
        self.assertEqual(self.invoke('roadmap', 'list', '--status', 'draft'), [])

    def test_corrupted_archived_task_isolated_and_reported(self) -> None:
        # 构造一条正常归档任务 + 一条含非法跨仓 parent 的历史归档任务
        good = self.invoke('create', '正常历史任务', '--slug', 'good-history', '-d', '正常历史基线')['dir']
        self.invoke('archive', good, '--resolution', 'cancelled', '--reason', '基线')
        bad = self.invoke('create', '损坏历史任务', '--slug', 'bad-history', '-d', '待构造损坏历史')['dir']
        self.invoke('archive', bad, '--resolution', 'cancelled', '--reason', '基线')
        bad_json = next((self.project / '.fernflow' / 'tasks' / 'archive').rglob(f'{bad}/task.json'))
        bad_data = json.loads(bad_json.read_text(encoding='utf-8'))
        bad_data['parent'] = 'dev-workspace:.fernflow/tasks/01-01-fleet-root'
        bad_json.write_text(json.dumps(bad_data, ensure_ascii=False, indent=2), encoding='utf-8')

        # 活跃任务更新/归档、路线图操作均不被无关损坏历史阻断
        active = self.invoke('create', '活跃任务', '--slug', 'live-work', '-d', '活跃任务测试')['dir']
        self.invoke('update', active, '--status', 'in_progress')
        self.invoke('roadmap', 'create', '演进路线图', '--slug', 'v1-demo', '--status', 'draft')
        self.invoke('roadmap', 'add-milestone', 'v1-demo', 'v1-0-base', '基线', '--task', good)
        self.invoke('roadmap', 'add-milestone', 'v1-demo', 'v1-1-next', '下一阶段', '--task', active)
        updated_rm = self.invoke('roadmap', 'update', 'v1-demo', '--status', 'active')
        self.assertEqual(updated_rm['status'], 'active')

        # validate 通过并在 warnings 中透出被隔离的历史坏记录与跨仓 parent 引导
        val = self.invoke('roadmap', 'validate', 'v1-demo')
        self.assertTrue(val['valid'])
        self.assertTrue(any(bad in w and '不支持跨仓路径' in w for w in val['warnings']))

        # 显式操作损坏归档本身时仍严格报错
        with self.assertRaises(ValueError) as ctx:
            self.invoke('restore', bad)
        self.assertIn('不支持跨仓路径', str(ctx.exception))


if __name__ == '__main__':
    unittest.main()
