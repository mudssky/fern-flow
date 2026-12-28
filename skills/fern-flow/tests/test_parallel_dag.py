"""验证全自主 DAG 写边界声明、冲突感知拆波、多仓互斥、路径安全解析、五态低阻塞、统一检查点与 Worker 交接包。"""

import json
import os
import subprocess
import sys
from pathlib import Path

from support import Project, SKILL

sys.path.insert(0, str(SKILL / 'scripts'))
try:
    from review_plan import patterns_overlap
finally:
    sys.path.pop(0)


class ParallelDagTests(Project):
    def _init_git(self, directory: Path, remote: str | None = None) -> Path:
        directory.mkdir(parents=True, exist_ok=True)
        subprocess.run(['git', 'init'], cwd=directory, env=self.env, check=True, capture_output=True)
        subprocess.run(['git', 'config', 'user.name', 'Test'], cwd=directory, env=self.env, check=True)
        subprocess.run(['git', 'config', 'user.email', 'test@example.com'], cwd=directory, env=self.env, check=True)
        if remote:
            subprocess.run(['git', 'remote', 'add', 'origin', remote],
                           cwd=directory, env=self.env, check=True, capture_output=True)
        return directory

    def _put_config(self, data: dict, rel: str = '.fernflow/config.json') -> None:
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')

    def _complete(self, task_dir: str) -> None:
        self.invoke('update', task_dir, '--status', 'in_progress')
        prd = self.repo / '.fernflow/tasks' / task_dir / 'prd.md'
        prd.write_text('# Done\n\n## Acceptance Criteria\n\n- [x] ok\n', encoding='utf-8')
        self.invoke('update', task_dir, '--status', 'completed', '--verified')

    def test_write_scope_crud_validation_and_schema(self):
        # Schema 声明 write_scope 字段
        schema_path = SKILL.parents[1] / 'spec/task-v1.schema.json'
        schema = json.loads(schema_path.read_text(encoding='utf-8'))
        ws_prop = schema['properties']['meta']['properties']['fernflow']['properties']['write_scope']
        self.assertEqual(ws_prop['type'], 'array')
        self.assertTrue(ws_prop['uniqueItems'])

        # 合法规范化、去重保序与更新/清空
        created = self.invoke(
            'create', '写边界测试', '--slug', 'ws-crud', '-d', '测试 write_scope 维护',
            '--write-scope', './src/auth//',
            '--write-scope', 'src\\auth',
            '--write-scope', 'tests/test_auth.py',
        )
        self.assertEqual(created['write_scope'], ['src/auth', 'tests/test_auth.py'])

        updated = self.invoke(
            'update', created['dir'],
            '--write-scope', 'src/billing/**',
        )
        self.assertEqual(updated['write_scope'], ['src/billing/**'])

        cleared = self.invoke('update', created['dir'], '--clear-write-scope')
        self.assertEqual(cleared['write_scope'], [])
        raw = json.loads((Path(created['path']) / 'task.json').read_text(encoding='utf-8'))
        self.assertEqual(raw['meta'], {})

        # 拒绝越界、绝对路径、.git 与任务元数据目录
        for bad in ('', '.', '../outside', '/etc/passwd', 'C:/windows/sys', 'src/../secret',
                    '.git/config', '.fernflow/tasks/x', '.trellis/tasks/y'):
            with self.subTest(bad=bad):
                self.invoke('create', '非法边界', '-d', 'desc', '--write-scope', bad, ok=False)

        # 自定义 paths.tasks 同样被拦截
        self._put_config({'version': 1, 'paths': {'tasks': 'custom/tasks'}})
        self.invoke('create', '自定义目录拦截', '-d', 'desc',
                    '--write-scope', 'custom/tasks/foo', ok=False)

    def test_execution_config_extensions_and_validation(self):
        cfg_default = self.invoke('config', 'current')
        self.assertEqual(cfg_default['execution'], {
            'subagent': 'prefer',
            'maxParallel': 4,
            'isolation': 'write-scope',
            'conflictPolicy': 'split-wave',
        })
        self.assertEqual(cfg_default['sources']['execution.maxParallel'], 'default')

        self._put_config({
            'version': 1,
            'execution': {'maxParallel': 6, 'isolation': 'write-scope', 'conflictPolicy': 'warn'},
        })
        self._put_config({
            'version': 1,
            'execution': {'maxParallel': 2, 'isolation': 'worktree'},
        }, rel='.fernflow/config.local.json')
        merged = self.invoke('config', 'current')
        self.assertEqual(merged['execution'], {
            'subagent': 'prefer',
            'maxParallel': 2,
            'isolation': 'worktree',
            'conflictPolicy': 'warn',
        })
        self.assertTrue(merged['sources']['execution.maxParallel'].endswith('config.local.json'))
        self.assertTrue(merged['sources']['execution.conflictPolicy'].endswith('config.json'))

        for bad in (
            {'maxParallel': 0},
            {'maxParallel': -2},
            {'maxParallel': True},
            {'maxParallel': '3'},
            {'isolation': 'docker'},
            {'conflictPolicy': 'ignore'},
        ):
            with self.subTest(bad=bad):
                self._put_config({'version': 1, 'execution': bad}, rel='.fernflow/config.local.json')
                self.invoke('config', 'current', ok=False)

    def test_pattern_overlap_conflict_splitting_policies_and_max_parallel(self):
        # 纯函数重叠矩阵核对
        self.assertTrue(patterns_overlap('src/auth', 'src/auth/login.py'))
        self.assertTrue(patterns_overlap('src/auth/**', 'src/auth/login.py'))
        self.assertTrue(patterns_overlap('src/*.py', 'src/app.py'))
        self.assertTrue(patterns_overlap('apps/*', 'apps/web/src/a.ts'))
        self.assertFalse(patterns_overlap('src/auth/**', 'src/billing/**'))
        self.assertFalse(patterns_overlap('src/*.py', 'src/*.ts'))
        self.assertFalse(patterns_overlap('src/*.py', 'src/sub/app.py'))
        self.assertFalse(patterns_overlap('src/**/*.py', 'src/**/*.md'))

        t1 = self.invoke('create', '认证模块', '--slug', 't1', '-d', '改 auth',
                         '--write-scope', 'src/auth/**')
        t2 = self.invoke('create', '认证补丁', '--slug', 't2', '-d', '也改 auth/login.py',
                         '--write-scope', 'src/auth/login.py')
        t3 = self.invoke('create', '计费模块', '--slug', 't3', '-d', '改 billing',
                         '--write-scope', 'src/billing/**')
        t4 = self.invoke('create', '文档模块', '--slug', 't4', '-d', '改 docs',
                         '--write-scope', 'docs/**')

        # 默认 split-wave + maxParallel=3：t1 与 t2 冲突被拆波，t1/t3/t4 在第一子波，t2 在第二子波
        plan = self.invoke('plan')
        batches = [[item['dir'] for item in b] for b in plan['parallel_batches']]
        self.assertEqual(batches, [[t1['dir'], t3['dir'], t4['dir']], [t2['dir']]])
        self.assertEqual(len(plan['conflicts']), 1)
        self.assertEqual(plan['conflicts'][0]['tasks'], [t1['dir'], t2['dir']])
        self.assertEqual(plan['conflicts'][0]['resolution'], 'split_wave')
        self.assertEqual(plan['unscoped_warnings'], [])

        # --max-parallel 2 切片：第一无冲突子波 [t1, t3, t4] 拆为 [t1, t3] + [t4]，再接 [t2]
        sliced = self.invoke('plan', '--max-parallel', '2')
        sliced_batches = [[item['dir'] for item in b] for b in sliced['parallel_batches']]
        self.assertEqual(sliced_batches, [[t1['dir'], t3['dir']], [t4['dir']], [t2['dir']]])
        self.assertEqual(sliced['execution']['max_parallel'], 2)
        self.invoke('plan', '--max-parallel', '0', ok=False)

        # conflictPolicy=warn 不拆波但记录冲突告警
        self._put_config({'version': 1, 'execution': {'conflictPolicy': 'warn', 'maxParallel': 10}})
        warned = self.invoke('plan')
        self.assertEqual(len(warned['parallel_batches']), 1)
        self.assertEqual(warned['conflicts'][0]['resolution'], 'warn')

        # isolation=worktree 不拆波且标记 worktree
        self._put_config({'version': 1, 'execution': {'isolation': 'worktree', 'maxParallel': 10}})
        wt = self.invoke('plan')
        self.assertEqual(len(wt['parallel_batches']), 1)
        self.assertEqual(wt['conflicts'][0]['resolution'], 'worktree')
        self.assertEqual(wt['parallel_batches'][0][0]['isolation'], 'worktree')

        # 老任务未声明 write_scope 在同波并行时返回 unscoped_warnings，不阻断规划
        self._put_config({'version': 1, 'execution': {'isolation': 'write-scope', 'maxParallel': 5}})
        legacy = self.invoke('create', '旧任务', '--slug', 'legacy', '-d', '未声明写边界')
        with_legacy = self.invoke('plan', '--task', t3['dir'], '--task', legacy['dir'])
        self.assertEqual(len(with_legacy['parallel_batches']), 1)
        self.assertEqual([w['dir'] for w in with_legacy['unscoped_warnings']], [legacy['dir']])

    def test_multi_repo_disjoint_exemption_and_filters(self):
        self._init_git(self.repo)
        self._init_git(self.repo / 'apps/sitehub', remote='git@github.com:org/sitehub.git')
        self._init_git(self.repo / 'apps/portal', remote='git@github.com:org/portal.git')
        self._put_config({
            'version': 1,
            'workspace': {
                'scopes': {
                    'sitehub': {'repos': ['apps/sitehub']},
                    'portal': {'repos': ['apps/portal']},
                },
            },
        })

        r1 = self.invoke('create', 'SiteHub 迭代', '--slug', 'r1', '-d', '仅改 sitehub',
                         '--repo', 'apps/sitehub')
        r2 = self.invoke('create', 'Portal 迭代', '--slug', 'r2', '-d', '仅改 portal',
                         '--repo', 'apps/portal')
        # 不同子仓且未越界声明，即使都没填 write_scope 也免告警且可并行
        disjoint_plan = self.invoke('plan', '--task', r1['dir'], '--task', r2['dir'])
        self.assertEqual([[i['dir'] for i in b] for b in disjoint_plan['parallel_batches']],
                         [[r1['dir'], r2['dir']]])
        self.assertEqual(disjoint_plan['conflicts'], [])
        self.assertEqual(disjoint_plan['unscoped_warnings'], [])

        # 若两任务显式声明了重叠的共享目录，即使绑了不同子仓也会检出冲突拆波
        self.invoke('update', r1['dir'], '--write-scope', 'shared/types.ts')
        self.invoke('update', r2['dir'], '--write-scope', 'shared/types.ts')
        shared_conflict = self.invoke('plan', '--task', r1['dir'], '--task', r2['dir'])
        self.assertEqual(len(shared_conflict['parallel_batches']), 2)
        self.assertEqual(len(shared_conflict['conflicts']), 1)

        # --scope 与 --repo 筛选
        by_scope = self.invoke('plan', '--scope', 'sitehub')
        self.assertEqual([[i['dir'] for i in b] for b in by_scope['parallel_batches']], [[r1['dir']]])
        by_repo = self.invoke('plan', '--repo', 'apps/portal')
        self.assertEqual([[i['dir'] for i in b] for b in by_repo['parallel_batches']], [[r2['dir']]])

    def test_five_state_low_blocking_checkpoints_and_next_wave(self):
        a = self.invoke('create', '基础 A', '--slug', 'a', '-d', 'A', '--write-scope', 'src/a/**')
        b = self.invoke('create', '独立 B', '--slug', 'b', '-d', 'B', '--write-scope', 'src/b/**')
        c = self.invoke('create', '依赖 A 的 C', '--slug', 'c', '-d', 'C',
                        '--depends-on', a['dir'], '--write-scope', 'src/c/**')
        d = self.invoke('create', '独立 D', '--slug', 'd', '-d', 'D',
                        '--depends-on', b['dir'], '--write-scope', 'src/d/**')

        # 将 A 标为 blocked：仅级联阻塞 C，不阻断 B → D 独立分支
        self.invoke('update', a['dir'], '--status', 'blocked', '--reason', '等待外部密钥')
        plan = self.invoke('plan')
        self.assertEqual([[i['dir'] for i in batch] for batch in plan['parallel_batches']],
                         [[b['dir']], [d['dir']]])
        blocked_map = {item['dir']: item for item in plan['blocked']}
        self.assertEqual(set(blocked_map), {a['dir'], c['dir']})
        self.assertEqual(blocked_map[a['dir']]['reason'], '等待外部密钥')
        self.assertEqual(blocked_map[c['dir']]['waiting_on'], [a['dir']])

        # 非 Roadmap 默认 manual：无显式 checkpoint 时 next_stop 为 None
        self.assertIsNone(plan['next_stop'])
        self.assertEqual(plan['checkpoint_policy'], 'manual')

        # 给 B 加 --checkpoint review：生成 after_task gate；--next 只返回当前第一波 [B]
        self.invoke('update', b['dir'], '--checkpoint', 'review')
        next_plan = self.invoke('plan', '--next')
        self.assertEqual([i['dir'] for i in next_plan['next_batch']], [b['dir']])
        self.assertEqual(len(next_plan['parallel_batches']), 1)
        self.assertIsNone(next_plan['blocked_by_checkpoint'])
        self.assertEqual(next_plan['next_stop']['gate_kind'], 'after_task')
        self.assertEqual(next_plan['next_stop']['tasks'], [b['dir']])

        # B 进入 review 待审态：因为 B 带有 checkpoint=review，--next 必须被检查点阻断，绝不越界偷跑
        self.invoke('update', b['dir'], '--status', 'in_progress')
        self.invoke('update', b['dir'], '--status', 'review', '--reason', '等用户验收原型')
        gated = self.invoke('plan', '--next')
        self.assertEqual(gated['next_batch'], [])
        self.assertIsNotNone(gated['blocked_by_checkpoint'])
        self.assertEqual(gated['blocked_by_checkpoint']['gate_kind'], 'pending_review')
        self.assertEqual(gated['pending_review'][0]['dir'], b['dir'])

        # --checkpoint-policy none 可单次忽略非阻塞审查检查点，--checkpoint-policy task 对全员生效
        ignored = self.invoke('plan', '--checkpoint-policy', 'none')
        self.assertIsNone(ignored['next_stop'])
        strict_task = self.invoke('plan', '--task', a['dir'], '--task', b['dir'], '--checkpoint-policy', 'task')
        self.assertEqual(strict_task['checkpoint_policy'], 'task')

        # 完成 B 后，--next 自动推进到下一波 [D]
        self._complete(b['dir'])
        wave2 = self.invoke('plan', '--next')
        self.assertEqual([i['dir'] for i in wave2['next_batch']], [d['dir']])
        self.assertIsNone(wave2['blocked_by_checkpoint'])

    def test_roadmap_next_respects_milestone_checkpoint_and_write_scope(self):
        self.invoke('roadmap', 'create', 'V1 路线图', '--slug', 'v1-core', '--checkpoint-policy', 'milestone')
        t1 = self.invoke('create', 'M1 任务 1', '--slug', 'm1-a', '-d', 'M1-1', '--write-scope', 'src/shared.py')
        t2 = self.invoke('create', 'M1 任务 2', '--slug', 'm1-b', '-d', 'M1-2', '--write-scope', 'src/shared.py')
        t3 = self.invoke('create', 'M2 任务 1', '--slug', 'm2-a', '-d', 'M2-1', '--write-scope', 'src/m2.py')
        self.invoke('roadmap', 'add-milestone', 'v1-core', 'v1-1-alpha', 'M1', '--task', t1['dir'], '--task', t2['dir'])
        self.invoke('roadmap', 'add-milestone', 'v1-core', 'v1-2-beta', 'M2', '--task', t3['dir'])

        # M1 内两任务写边界重叠自动拆波，--next 只取第一波 [t1]，且 next_stop 为 M1 收口检查点
        rm_next = self.invoke('plan', '--roadmap', 'v1-core', '--next')
        self.assertEqual([i['dir'] for i in rm_next['next_batch']], [t1['dir']])
        self.assertEqual(rm_next['next_stop']['gate_kind'], 'after_milestone')
        self.assertEqual(rm_next['next_stop']['milestone'], 'v1-1-alpha')
        self.assertEqual(len(rm_next['conflicts']), 1)

        # 完成 t1 后，t2 进入 review（未完成交付），M1 尚未收口，--next 绝不越过 M1 偷跑 M2 的 t3
        self._complete(t1['dir'])
        self.invoke('update', t2['dir'], '--status', 'in_progress')
        self.invoke('update', t2['dir'], '--status', 'review', '--reason', '等待里程碑核验')
        rm_hold = self.invoke('plan', '--roadmap', 'v1-core', '--next')
        self.assertEqual(rm_hold['next_batch'], [])
        self.assertIsNotNone(rm_hold['blocked_by_checkpoint'])
        self.assertEqual(rm_hold['blocked_by_checkpoint']['gate_kind'], 'after_milestone')

        # M1 全部完成后，--next 进入 M2 的 [t3]
        self._complete(t2['dir'])
        rm_m2 = self.invoke('plan', '--roadmap', 'v1-core', '--next')
        self.assertEqual([i['dir'] for i in rm_m2['next_batch']], [t3['dir']])

    def test_paste_task_path_resolution_symlink_guard_and_cross_store_rejection(self):
        self._init_git(self.repo)
        t1 = self.invoke('create', '路径任务 1', '--slug', 'p1', '-d', '任务 1', '--write-scope', 'src/p1.py')
        t2 = self.invoke('create', '路径任务 2', '--slug', 'p2', '-d', '任务 2', '--write-scope', 'src/p2.py')
        rel_dir = f".fernflow/tasks/{t1['dir']}"
        abs_prd = str(Path(t2['path']) / 'prd.md')

        # 直接传相对任务目录路径与绝对 prd.md 路径均可在 plan / context / update 中正常解析
        planned = self.invoke('plan', '--task', rel_dir, '--task', abs_prd)
        self.assertEqual(
            [[i['dir'] for i in b] for b in planned['parallel_batches']],
            [[t1['dir'], t2['dir']]],
        )
        ctx = self.invoke('context', f".fernflow/tasks/{t1['dir']}/task.json", '--phase', 'worker')
        self.assertEqual(ctx['task']['dir'], t1['dir'])

        # 嵌套独立任务库：明确报错提示 --project，绝不静默跨越
        subrepo = self._init_git(self.repo / 'subapp')
        sub_task = self.invoke('--project', str(subrepo), 'create', '子仓任务', '--slug', 'sub1', '-d', '子仓独立任务')
        cross_err = self.invoke(
            'plan', '--task', f"subapp/.fernflow/tasks/{sub_task['dir']}/prd.md",
            ok=False,
        )
        self.assertIn('--project', cross_err)
        self.assertIn('独立任务库', cross_err)

        # 符号链接逃逸拒绝
        fake_link = self.repo / 'link-to-task'
        try:
            os.symlink(Path(t1['path']), fake_link)
        except OSError:
            self.skipTest('当前平台不允许创建符号链接')
        link_err = self.invoke('context', 'link-to-task/prd.md', ok=False)
        self.assertIn('符号链接', link_err)

    def test_worker_context_contract_payload(self):
        self._init_git(self.repo)
        self._init_git(self.repo / 'apps/api', remote='git@github.com:org/api.git')
        self._put_config({
            'version': 1,
            'execution': {'isolation': 'write-scope'},
            'verify': {
                'gate': False,
                'commands': {
                    'unit': 'python3 -m unittest',
                    'lint': {'cmd': 'ruff check .', 'cwd': 'apps/api', 'required': False},
                },
            },
            'stageHooks': {
                'implement': [{'skill': 'api-guidelines'}],
            },
        })
        parent = self.invoke('create', '父任务', '--slug', 'parent-api', '-d', '整体 API 重构')
        (Path(parent['path']) / 'prd.md').write_text(
            '# 父任务\n\n## Shared Constraints\n\n所有接口必须向后兼容 v1。\n',
            encoding='utf-8',
        )
        dep = self.invoke('create', '底座契约', '--slug', 'dep-schema', '-d', '定义 Schema',
                          '--parent', parent['dir'])
        self._complete(dep['dir'])

        child = self.invoke(
            'create', '用户接口', '--slug', 'user-api', '-d', '实现 /users 接口',
            '--parent', parent['dir'],
            '--depends-on', dep['dir'],
            '--repo', 'apps/api',
            '--write-scope', 'apps/api/routes/users.py',
            '--write-scope', 'apps/api/tests/test_users.py',
        )
        ctx = self.invoke('context', child['dir'], '--phase', 'worker')
        self.assertEqual(ctx['phase'], 'worker')
        self.assertIn('worker_contract', ctx)
        wc = ctx['worker_contract']
        self.assertEqual(wc['task_dir'], child['dir'])
        self.assertEqual(wc['isolation'], 'write-scope')
        self.assertEqual(wc['allowed_write_scope'], ['apps/api/routes/users.py', 'apps/api/tests/test_users.py'])
        self.assertEqual(wc['allowed_repos'][0]['path'], 'apps/api')
        self.assertTrue(wc['no_git_commit'])
        self.assertTrue(wc['no_task_metadata_write'])
        self.assertIn('.fernflow/tasks', wc['forbidden_paths'])
        self.assertEqual({c['name'] for c in wc['verify_commands']}, {'unit', 'lint'})
        self.assertEqual(wc['required_report_fields'],
                         ['changed_files', 'verification_evidence', 'risks_or_blockers'])
        self.assertEqual(ctx['stage_hooks'][0]['skill'], 'api-guidelines')
        self.assertEqual(ctx['parents'][0]['dir'], parent['dir'])
        self.assertEqual(ctx['dependencies'][0]['dir'], dep['dir'])
