"""验证可配置分支推送策略（push）与一键 task push 行为。"""

import json
import subprocess
from pathlib import Path

from support import Project


class PushPolicyTests(Project):
    def _init_repo_with_bare_remote(self, workdir: Path, bare_name: str, *,
                                    default_branch: str = 'main') -> tuple[Path, Path]:
        bare = self.home / f'{bare_name}.git'
        bare.mkdir(parents=True, exist_ok=True)
        subprocess.run(['git', 'init', '--bare', '-b', default_branch],
                       cwd=bare, env=self.env, check=True, capture_output=True)

        workdir.mkdir(parents=True, exist_ok=True)
        subprocess.run(['git', 'init', '-b', default_branch],
                       cwd=workdir, env=self.env, check=True, capture_output=True)
        subprocess.run(['git', 'config', 'user.name', 'Test'], cwd=workdir, env=self.env, check=True)
        subprocess.run(['git', 'config', 'user.email', 'test@example.com'], cwd=workdir, env=self.env, check=True)
        subprocess.run(['git', 'remote', 'add', 'origin', str(bare)],
                       cwd=workdir, env=self.env, check=True, capture_output=True)
        (workdir / 'README.md').write_text('init\n', encoding='utf-8')
        subprocess.run(['git', 'add', 'README.md'], cwd=workdir, env=self.env, check=True)
        subprocess.run(['git', 'commit', '-m', 'chore: init'], cwd=workdir, env=self.env, check=True, capture_output=True)
        subprocess.run(['git', 'push', '-u', 'origin', default_branch],
                       cwd=workdir, env=self.env, check=True, capture_output=True)
        subprocess.run(['git', 'remote', 'set-head', 'origin', default_branch],
                       cwd=workdir, env=self.env, check=True, capture_output=True)
        return workdir, bare

    def _commit_file(self, workdir: Path, rel: str, content: str, msg: str) -> str:
        target = workdir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding='utf-8')
        subprocess.run(['git', 'add', rel], cwd=workdir, env=self.env, check=True)
        subprocess.run(['git', 'commit', '-m', msg], cwd=workdir, env=self.env, check=True, capture_output=True)
        return subprocess.run(
            ['git', 'rev-parse', 'HEAD'], cwd=workdir, env=self.env,
            check=True, capture_output=True, text=True,
        ).stdout.strip()

    def _remote_ref(self, bare: Path, branch: str) -> str | None:
        proc = subprocess.run(
            ['git', 'rev-parse', '--verify', f'refs/heads/{branch}'],
            cwd=bare, env=self.env, capture_output=True, text=True,
        )
        return proc.stdout.strip() if proc.returncode == 0 else None

    def _put_config(self, data: dict) -> None:
        path = self.repo / '.fernflow/config.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')

    def test_default_config_and_validation(self):
        self._init_repo_with_bare_remote(self.repo, 'cfg-bare')
        cfg = self.invoke('config', 'current')
        self.assertEqual(cfg['push'], {
            'mode': 'feature-only',
            'protectedBranches': ['main', 'master'],
            'remote': 'origin',
            'setUpstream': True,
        })
        self.assertEqual(cfg['sources']['push.mode'], 'default')

        for bad in (
            {'push': {'mode': 'force'}},
            {'push': {'protectedBranches': 'main'}},
            {'push': {'remote': '-bad'}},
            {'push': {'setUpstream': 'yes'}},
            {'push': {'unknown': True}},
        ):
            with self.subTest(bad=bad):
                self._put_config(bad)
                self.invoke('config', 'current', ok=False)

    def test_feature_branch_auto_pushes_and_protected_branches_block(self):
        _, bare = self._init_repo_with_bare_remote(self.repo, 'main-bare', default_branch='main')
        initial_main = self._remote_ref(bare, 'main')

        # 在 main 上默认策略拦截，不推送且返回明确指引
        local_main = self._commit_file(self.repo, 'a.txt', 'v2\n', 'feat: on main')
        blocked = self.invoke('push')
        self.assertEqual(blocked['status'], 'blocked')
        self.assertEqual(blocked['reason'], 'protected_branch')
        self.assertEqual(blocked['protected_by'], 'main')
        self.assertEqual(blocked['next_action'], 'keep_local_or_ask_user')
        self.assertEqual(self._remote_ref(bare, 'main'), initial_main)

        # 切到需求分支：dry-run 返回 preview 不推送，正式运行直接推送并建立 upstream
        subprocess.run(['git', 'checkout', '-b', 'feat/demo'], cwd=self.repo, env=self.env, check=True, capture_output=True)
        feat_sha = self._commit_file(self.repo, 'feat.txt', 'hello\n', 'feat: add demo')

        preview = self.invoke('push', '--dry-run')
        self.assertEqual(preview['status'], 'preview')
        self.assertTrue(preview['upstream_set'])
        self.assertIsNone(self._remote_ref(bare, 'feat/demo'))

        pushed = self.invoke('push')
        self.assertEqual(pushed['status'], 'pushed')
        self.assertEqual(pushed['branch'], 'feat/demo')
        self.assertEqual(pushed['commit'], feat_sha)
        self.assertTrue(pushed['upstream_set'])
        self.assertEqual(pushed['next_action'], 'none')
        self.assertEqual(self._remote_ref(bare, 'feat/demo'), feat_sha)

        # 再次调用无新提交时返回 up_to_date
        again = self.invoke('push')
        self.assertEqual(again['status'], 'up_to_date')
        self.assertFalse(again['upstream_set'])

        # 配置自定义保护规则 release/* 时应拦截 release/v1
        self._put_config({'push': {'protectedBranches': ['main', 'master', 'release/*']}})
        subprocess.run(['git', 'checkout', '-b', 'release/v1'], cwd=self.repo, env=self.env, check=True, capture_output=True)
        rel_blocked = self.invoke('push')
        self.assertEqual(rel_blocked['status'], 'blocked')
        self.assertEqual(rel_blocked['protected_by'], 'release/*')

        # 显式 --push 覆盖（用户明确授权）允许推送受保护分支
        forced_by_user = self.invoke('push', '--push')
        self.assertEqual(forced_by_user['status'], 'pushed')
        self.assertEqual(self._remote_ref(bare, 'release/v1'), feat_sha)

        # detached HEAD 哪怕传 --push 也不推送，要求先切到分支
        subprocess.run(['git', 'checkout', '--detach', 'HEAD'], cwd=self.repo, env=self.env, check=True, capture_output=True)
        detached = self.invoke('push', '--push')
        self.assertEqual(detached['status'], 'blocked')
        self.assertEqual(detached['reason'], 'detached_head')
        self.assertEqual(detached['next_action'], 'checkout_branch')
        self.assertNotEqual(local_main, initial_main)

    def test_remote_default_branch_detection_off_mode_and_non_ff_rejection(self):
        # 远端默认分支为非标准名 trunk，即使未写在 protectedBranches 也应自动拦截
        _, bare = self._init_repo_with_bare_remote(self.repo, 'trunk-bare', default_branch='trunk')
        self._commit_file(self.repo, 't.txt', 'v2\n', 'feat: on trunk')
        blocked = self.invoke('push')
        self.assertEqual(blocked['status'], 'blocked')
        self.assertEqual(blocked['protected_by'], 'default_branch:trunk')

        # push.mode=off 与 --no-push 均返回 disabled
        subprocess.run(['git', 'checkout', '-b', 'feat/work'], cwd=self.repo, env=self.env, check=True, capture_output=True)
        no_push = self.invoke('push', '--no-push')
        self.assertEqual(no_push['status'], 'disabled')
        self.assertEqual(no_push['reason'], 'override_no_push')

        self._put_config({'push': {'mode': 'off'}})
        off_res = self.invoke('push')
        self.assertEqual(off_res['status'], 'disabled')
        self.assertEqual(off_res['reason'], 'policy_off')
        self.assertIsNone(self._remote_ref(bare, 'feat/work'))

        # 先正常推送一次，再在另一个 clone 制造远端分叉，验证绝不自动强推
        self.invoke('push', '--push')
        peer = self.home / 'peer'
        subprocess.run(['git', 'clone', '-b', 'feat/work', str(bare), str(peer)],
                       cwd=self.home, env=self.env, check=True, capture_output=True)
        subprocess.run(['git', 'config', 'user.name', 'Peer'], cwd=peer, env=self.env, check=True)
        subprocess.run(['git', 'config', 'user.email', 'peer@example.com'], cwd=peer, env=self.env, check=True)
        self._commit_file(peer, 'peer.txt', 'remote\n', 'feat: peer change')
        subprocess.run(['git', 'push', 'origin', 'feat/work'], cwd=peer, env=self.env, check=True, capture_output=True)

        self._commit_file(self.repo, 'local.txt', 'local\n', 'feat: local diverge')
        self._put_config({'push': {'mode': 'feature-only'}})
        err = self.invoke('push', ok=False)
        self.assertIn('禁止自动强推', err)

    def test_multi_repo_push_targets_subrepo(self):
        self._init_repo_with_bare_remote(self.repo, 'parent-bare', default_branch='main')
        sub, sub_bare = self._init_repo_with_bare_remote(self.repo / 'apps/demo', 'sub-bare', default_branch='main')
        subprocess.run(['git', 'checkout', '-b', 'feat/sub-feature'],
                       cwd=sub, env=self.env, check=True, capture_output=True)
        sub_sha = self._commit_file(sub, 'sub.py', 'print(1)\n', 'feat: sub change')

        res = self.invoke('push', '--repo', 'apps/demo')
        self.assertEqual(res['status'], 'pushed')
        self.assertEqual(res['repo'], 'apps/demo')
        self.assertEqual(res['branch'], 'feat/sub-feature')
        self.assertEqual(self._remote_ref(sub_bare, 'feat/sub-feature'), sub_sha)
