"""验证 task migrate import 跨父仓历史任务合并导入引擎的全部边界与安全护栏。"""

import json
import os
import subprocess
import unittest
from pathlib import Path

from support import Project


def _write_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def _init_git_repo(repo_dir: Path, remote_url: str | None = None, env: dict | None = None) -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(['git', 'init', '-q'], cwd=repo_dir, env=env, check=True)
    if remote_url:
        subprocess.run(['git', 'remote', 'add', 'origin', remote_url], cwd=repo_dir, env=env, check=True)


class MigrateImportTests(Project):
    def _configure_workspace(self, scopes: dict[str, object] | None = None, *, require_scope: bool = False) -> None:
        cfg: dict[str, object] = {
            'workspace': {
                'requireScope': require_scope,
                'scopes': scopes or {
                    'domain-a': {'repos': ['apps/alpha-service', 'apps/ui-portal']},
                    'domain-b': {'repos': ['libs/shared-sdk']},
                },
            },
        }
        _write_json(self.repo / '.fernflow/config.json', cfg)

    def test_dry_run_then_apply_covers_six_real_world_boundaries(self):
        self._configure_workspace(require_scope=True)

        # 构造嵌套 Git 子仓（含带凭据的远端 URL，验证自动脱敏 + 短别名防误伤）
        _init_git_repo(
            self.repo / 'apps/alpha-service',
            'https://user:secret-token@git.example.com/team/alpha-service.git',
            env=self.env,
        )
        _init_git_repo(
            self.repo / 'apps/ui-portal',
            'ssh://git@git.example.com:2222/team/ui-portal.git',
            env=self.env,
        )
        _init_git_repo(
            self.repo / 'apps/api',  # 短名 <= 3，用于验证 pr_url 不误伤 /api/ 路径段
            'https://git.example.com/team/api.git',
            env=self.env,
        )
        _init_git_repo(
            self.repo / 'libs/shared-sdk',
            'https://git.example.com/team/shared-sdk.git',
            env=self.env,
        )

        # 显式 --repo-map 映射历史改名仓库
        repo_map = self.home / 'repo-map.json'
        _write_json(repo_map, {
            'legacy-alpha': 'apps/alpha-service',
            'external-tool': {'path': None, 'remote': 'https://tok:pass@git.example.com/ext/tool.git'},
        })

        # 源 1：旧 Trellis 父仓（位于工作区 hubs/domain-a-trellis）
        hub_a = self.repo / 'hubs/domain-a-trellis/.trellis/tasks'
        # 1) 模板空壳（默认跳过）
        _write_json(hub_a / '00-bootstrap-guidelines/task.json', {'id': '00-bootstrap', 'title': 'Bootstrap', 'status': 'planning'})
        # 2) 自定义跳过模板
        _write_json(hub_a / '99-template-demo/task.json', {'id': '99-template', 'title': 'Template', 'status': 'planning'})
        # 3) 缺失 task.json 的空壳目录
        (hub_a / '12-01-empty-shell').mkdir(parents=True, exist_ok=True)
        (hub_a / '12-01-empty-shell/notes.txt').write_text('no task json', encoding='utf-8')
        # 4) 活跃父任务：畸形字段 + 自由文本 scope + package 推导 + 附件子目录
        _write_json(hub_a / '12-10-parent-epic/task.json', {
            'status': 'wip',
            'priority': 'high',
            'scope': 'frontend,backend',
            'package': 'legacy-alpha/core, ui-portal',
            'subtasks': [{'title': '子步骤 A'}, {'name': '子步骤 B'}],
            'children': ['12-11-child-done'],
            'description': None,
            'meta': {},
        })
        (hub_a / '12-10-parent-epic/prd.md').write_text('# Parent Epic\n', encoding='utf-8')
        (hub_a / '12-10-parent-epic/attachments').mkdir()
        (hub_a / '12-10-parent-epic/attachments/spec.txt').write_text('attachment-data', encoding='utf-8')

        # 5) 归档子任务：old status=done + pr_url 推导（含 /api/ 段但不误匹配短别名 api）
        _write_json(hub_a / 'archive/2026-11/12-11-child-done/task.json', {
            'id': 'child-done',
            'name': 'child-done',
            'title': '已完成子任务',
            'status': 'done',
            'scope': '旧域描述',
            'pr_url': 'https://git.example.com/api/v1/ui-portal/pull/42',
            'parent': '12-10-parent-epic',
            'children': [],
            'meta': {},
        })
        (hub_a / 'archive/2026-11/12-11-child-done/prd.md').write_text('# Child\n', encoding='utf-8')
        # 6) archive/ 根下散落非月份文件（自动跳过并记录）
        (hub_a / 'archive/README.txt').write_text('loose file', encoding='utf-8')

        # 源 2：旧 FernFlow 父仓（工作区外路径），含已有 meta.fernflow.repos（不得被覆盖）与旧 scope 推导
        hub_b_root = self.home / 'hub-b-fernflow'
        hub_b = hub_b_root / '.fernflow/tasks'
        _write_json(hub_b / '12-12-sdk-upgrade/task.json', {
            'id': 'sdk-upgrade',
            'name': 'sdk-upgrade',
            'title': 'SDK 升级',
            'status': 'draft',
            'scope': 'shared-sdk',
            'meta': {},
        })
        _write_json(hub_b / '12-13-keep-existing-repos/task.json', {
            'id': 'keep-existing-repos',
            'name': 'keep-existing-repos',
            'title': '保留已有 repos',
            'status': 'planning',
            'package': 'alpha-service',
            'meta': {
                'fernflow': {
                    'repos': [{'path': 'libs/shared-sdk', 'remote': 'https://git.example.com/team/shared-sdk.git'}],
                },
            },
        })

        # 源 1 原始字节快照（验证源目录严格只读不被修改）
        src_before = (hub_a / '12-10-parent-epic/task.json').read_bytes()

        # 1. 默认只读预演（dry-run）
        dry = self.invoke(
            'migrate', 'import',
            '--from', 'hubs/domain-a-trellis=domain-a',
            '--from', f'{hub_b_root}=domain-b',
            '--repo-map', str(repo_map),
            '--skip-dir', '99-template-demo',
        )
        self.assertEqual(dry['mode'], 'dry-run')
        self.assertTrue(dry['can_apply'])
        self.assertEqual(dry['total_ready'], 4)
        self.assertEqual(dry['active_ready'], 3)
        self.assertEqual(dry['archived_ready'], 1)
        self.assertEqual(dry['collision_count'], 0)
        self.assertEqual(dry['skipped_count'], 4)  # 00-bootstrap + 99-template + empty-shell + archive/README.txt
        self.assertEqual(dry['repos_inferred_count'], 3)  # parent-epic, child-done, sdk-upgrade (keep-existing excluded)
        self.assertEqual(dry['legacy_scopes_saved_count'], 3)  # frontend,backend / 旧域描述 / shared-sdk
        self.assertFalse((self.repo / '.fernflow/tasks').exists())

        # 2. 执行 --apply 落盘
        applied = self.invoke(
            'migrate', 'import',
            '--from', 'hubs/domain-a-trellis=domain-a',
            '--from', f'{hub_b_root}=domain-b',
            '--repo-map', str(repo_map),
            '--skip-dir', '99-template-demo',
            '--apply',
        )
        self.assertEqual(applied['mode'], 'apply')
        self.assertEqual(applied['written_count'], 4)
        self.assertTrue(applied['validation']['valid'])
        self.assertEqual(applied['validation']['active_checked'], 3)
        self.assertEqual(applied['validation']['archived_loaded'], 1)
        self.assertEqual(applied['validation']['warnings'], [])

        # 源目录未被修改
        self.assertEqual((hub_a / '12-10-parent-epic/task.json').read_bytes(), src_before)

        # 验证父任务修复、脱敏远端、附件复制与旧字段保留
        parent_rec = json.loads((self.repo / '.fernflow/tasks/12-10-parent-epic/task.json').read_text(encoding='utf-8'))
        self.assertEqual(parent_rec['id'], 'parent-epic')
        self.assertEqual(parent_rec['name'], 'parent-epic')
        self.assertEqual(parent_rec['title'], 'parent-epic')
        self.assertEqual(parent_rec['status'], 'in_progress')
        self.assertEqual(parent_rec['priority'], 'P1')
        self.assertEqual(parent_rec['scope'], 'domain-a')
        self.assertEqual(parent_rec['subtasks'], ['子步骤 A', '子步骤 B'])
        self.assertEqual(parent_rec['meta']['legacy_subtasks'], [{'title': '子步骤 A'}, {'name': '子步骤 B'}])
        self.assertEqual(parent_rec['meta']['legacy_trellis_scope'], 'frontend,backend')
        self.assertEqual(parent_rec['meta']['migrated_from'], 'hubs/domain-a-trellis')
        self.assertEqual(
            parent_rec['meta']['fernflow']['repos'],
            [
                {'path': 'apps/alpha-service', 'remote': 'https://git.example.com/team/alpha-service.git'},
                {'path': 'apps/ui-portal', 'remote': 'ssh://git@git.example.com:2222/team/ui-portal.git'},
            ],
        )
        self.assertEqual(
            (self.repo / '.fernflow/tasks/12-10-parent-epic/attachments/spec.txt').read_text(encoding='utf-8'),
            'attachment-data',
        )

        # 验证归档子任务：仅命中 ui-portal，不误伤短名 apps/api
        child_rec = json.loads(
            (self.repo / '.fernflow/tasks/archive/2026-11/12-11-child-done/task.json').read_text(encoding='utf-8')
        )
        self.assertEqual(child_rec['status'], 'completed')
        self.assertEqual(child_rec['scope'], 'domain-a')
        self.assertEqual(child_rec['meta']['legacy_trellis_scope'], '旧域描述')
        self.assertEqual(
            child_rec['meta']['fernflow']['repos'],
            [{'path': 'apps/ui-portal', 'remote': 'ssh://git@git.example.com:2222/team/ui-portal.git'}],
        )

        # 验证已有 repos 未被覆盖 & 外部源 label 不泄漏绝对路径
        keep_rec = json.loads((self.repo / '.fernflow/tasks/12-13-keep-existing-repos/task.json').read_text(encoding='utf-8'))
        self.assertEqual(
            keep_rec['meta']['fernflow']['repos'],
            [{'path': 'libs/shared-sdk', 'remote': 'https://git.example.com/team/shared-sdk.git'}],
        )
        self.assertEqual(keep_rec['meta']['migrated_from'], 'hub-b-fernflow')

        # 3. 再次运行 --apply：幂等跳过已存在条目，不覆盖目标文件
        (self.repo / '.fernflow/tasks/12-10-parent-epic/prd.md').write_text('# Modified Locally\n', encoding='utf-8')
        rerun = self.invoke(
            'migrate', 'import',
            '--from', 'hubs/domain-a-trellis=domain-a',
            '--from', f'{hub_b_root}=domain-b',
            '--skip-dir', '99-template-demo',
            '--apply',
        )
        self.assertEqual(rerun['written_count'], 0)
        self.assertEqual(rerun['total_ready'], 0)
        reasons = [item['reason'] for item in rerun['skipped']]
        self.assertEqual(reasons.count('target_already_exists'), 4)
        self.assertEqual(
            (self.repo / '.fernflow/tasks/12-10-parent-epic/prd.md').read_text(encoding='utf-8'),
            '# Modified Locally\n',
        )

        # 4. 联动 task validate & task list --tree 零报错
        val = self.invoke('validate')
        self.assertTrue(val['valid'])
        self.assertEqual(val['warnings'], [])
        archived_list = self.invoke('list', '--archived')
        self.assertEqual([item['dir'] for item in archived_list], ['12-11-child-done'])

    def test_collision_abort_blocks_apply_and_skip_keeps_first_source(self):
        self._configure_workspace()
        src_a = self.home / 'hub-a/.trellis/tasks'
        src_b = self.home / 'hub-b/.trellis/tasks'
        _write_json(src_a / '12-15-same-slug/task.json', {'id': 'same-slug', 'title': 'From A', 'status': 'planning'})
        _write_json(src_b / '12-15-same-slug/task.json', {'id': 'same-slug', 'title': 'From B', 'status': 'planning'})
        _write_json(src_b / '12-16-only-b/task.json', {'id': 'only-b', 'title': 'Only B', 'status': 'planning'})

        # 默认 abort：dry-run 报告碰撞且 can_apply=False
        dry = self.invoke(
            'migrate', 'import',
            '--from', f'{self.home / "hub-a"}=domain-a',
            '--from', f'{self.home / "hub-b"}=domain-b',
        )
        self.assertEqual(dry['collision_count'], 1)
        self.assertFalse(dry['can_apply'])

        # 默认 abort 下 --apply 拒绝落盘，目标目录仍不存在
        err = self.invoke(
            'migrate', 'import',
            '--from', f'{self.home / "hub-a"}=domain-a',
            '--from', f'{self.home / "hub-b"}=domain-b',
            '--apply',
            ok=False,
        )
        self.assertIn('碰撞', err)
        self.assertFalse((self.repo / '.fernflow/tasks').exists())

        # --on-collision skip：保留先出现的 hub-a，跳过 hub-b 碰撞项并导入其余任务
        applied = self.invoke(
            'migrate', 'import',
            '--from', f'{self.home / "hub-a"}=domain-a',
            '--from', f'{self.home / "hub-b"}=domain-b',
            '--on-collision', 'skip',
            '--apply',
        )
        self.assertEqual(applied['written_count'], 2)
        self.assertEqual(applied['collision_count'], 1)
        kept = json.loads((self.repo / '.fernflow/tasks/12-15-same-slug/task.json').read_text(encoding='utf-8'))
        self.assertEqual(kept['title'], 'From A')
        self.assertEqual(kept['scope'], 'domain-a')

    def test_active_only_direct_tasks_dir_and_scope_whitelist_validation(self):
        self._configure_workspace()
        direct_tasks = self.home / 'raw-tasks'
        _write_json(direct_tasks / '12-18-active-one/task.json', {'id': 'active-one', 'title': 'Active', 'status': 'planning'})
        _write_json(
            direct_tasks / 'archive/2026-10/10-01-old-one/task.json',
            {'id': 'old-one', 'title': 'Old', 'status': 'completed'},
        )

        # 非白名单 scope 被拒绝
        err = self.invoke(
            'migrate', 'import',
            '--from', str(direct_tasks),
            '--scope', 'unknown-scope',
            ok=False,
        )
        self.assertIn('workspace.scopes', err)

        # --active-only 仅导入活跃区
        res = self.invoke(
            'migrate', 'import',
            '--from', str(direct_tasks),
            '--scope', 'domain-a',
            '--active-only',
            '--apply',
        )
        self.assertEqual(res['active_ready'], 1)
        self.assertEqual(res['archived_ready'], 0)
        self.assertTrue((self.repo / '.fernflow/tasks/12-18-active-one/task.json').is_file())
        self.assertFalse((self.repo / '.fernflow/tasks/archive').exists())

    def test_symlinks_and_self_import_are_rejected(self):
        self._configure_workspace()
        src_tasks = self.home / 'hub-sym/.trellis/tasks'
        _write_json(src_tasks / '12-19-sym-task/task.json', {'id': 'sym-task', 'title': 'Sym', 'status': 'planning'})
        secret = self.home / 'outside-secret.txt'
        secret.write_text('secret', encoding='utf-8')
        try:
            os.symlink(secret, src_tasks / '12-19-sym-task/leak.txt')
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f'当前平台不支持创建符号链接：{exc}')

        err = self.invoke(
            'migrate', 'import',
            '--from', str(self.home / 'hub-sym'),
            '--scope', 'domain-a',
            ok=False,
        )
        self.assertIn('符号链接', err)

        # 拒绝将目标任务目录自身作为源导入
        (self.repo / '.fernflow/tasks').mkdir(parents=True, exist_ok=True)
        self_err = self.invoke(
            'migrate', 'import',
            '--from', str(self.repo),
            '--scope', 'domain-a',
            ok=False,
        )
        self.assertIn('不能与目标任务目录相同', self_err)


if __name__ == '__main__':
    unittest.main()
