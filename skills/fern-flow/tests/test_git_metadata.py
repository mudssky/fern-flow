"""验证任务 Git 分支/Worktree/PR 元数据 CLI 维护、归档前防误清护栏及遥测脱敏边界。"""

import json
import os
import subprocess
from pathlib import Path

from support import Project


class TaskGitMetadataTests(Project):
    def _init_git_repo(self) -> None:
        subprocess.run(['git', 'init', '-b', 'main'], cwd=self.repo, env=self.env, check=True, capture_output=True)
        subprocess.run(['git', 'config', 'user.name', 'Test'], cwd=self.repo, env=self.env, check=True)
        subprocess.run(['git', 'config', 'user.email', 'test@example.com'], cwd=self.repo, env=self.env, check=True)
        (self.repo / 'README.md').write_text('# Demo\n', encoding='utf-8')
        subprocess.run(['git', 'add', 'README.md'], cwd=self.repo, env=self.env, check=True)
        subprocess.run(['git', 'commit', '-m', 'init'], cwd=self.repo, env=self.env, check=True, capture_output=True)

    def _complete(self, task_dir: str) -> None:
        self.invoke('update', task_dir, '--status', 'in_progress')
        prd = self.repo / '.fernflow/tasks' / task_dir / 'prd.md'
        prd.write_text('# Done\n\n## Acceptance Criteria\n\n- [x] ok\n', encoding='utf-8')
        self.invoke('update', task_dir, '--status', 'completed', '--verified')

    def test_create_update_clear_exposure_and_validation(self):
        wt_rel = '../wt-demo-feature'
        pr_link = 'https://github.com/example/demo/pull/128'
        created = self.invoke(
            'create', '独立分支开发', '--slug', 'git-meta', '-d', '验证 Git 元数据维护',
            '--branch', 'feat/git-meta',
            '--base-branch', 'main',
            '--worktree-path', wt_rel,
            '--pr-url', pr_link,
        )
        tdir = created['dir']
        self.assertEqual(created['branch'], 'feat/git-meta')
        self.assertEqual(created['base_branch'], 'main')
        self.assertEqual(created['worktree_path'], wt_rel)
        self.assertEqual(created['pr_url'], pr_link)

        # list / plan / context --phase worker 均透出相关字段
        listed = self.invoke('list')[0]
        self.assertEqual(listed['branch'], 'feat/git-meta')
        self.assertEqual(listed['base_branch'], 'main')
        self.assertEqual(listed['worktree_path'], wt_rel)
        self.assertEqual(listed['pr_url'], pr_link)

        planned = self.invoke('plan', '--task', tdir)
        item = planned['parallel_batches'][0][0]
        self.assertEqual(item['branch'], 'feat/git-meta')
        self.assertEqual(item['worktree_path'], wt_rel)

        worker_ctx = self.invoke('context', tdir, '--phase', 'worker')
        wc = worker_ctx['worker_contract']
        self.assertEqual(wc['branch'], 'feat/git-meta')
        self.assertEqual(wc['base_branch'], 'main')
        self.assertEqual(wc['worktree_path'], wt_rel)

        # update 替换与互斥清空
        updated = self.invoke(
            'update', tdir,
            '--branch', 'feat/git-meta-v2',
            '--base-branch', 'release/v1',
            '--worktree-path', '/tmp/nonexistent-wt-v2',
            '--pr-url', 'https://gitlab.example.com/org/repo/-/merge_requests/9',
        )
        self.assertEqual(updated['branch'], 'feat/git-meta-v2')
        self.assertEqual(updated['base_branch'], 'release/v1')
        self.assertEqual(updated['worktree_path'], '/tmp/nonexistent-wt-v2')
        self.assertEqual(updated['pr_url'], 'https://gitlab.example.com/org/repo/-/merge_requests/9')

        cleared = self.invoke(
            'update', tdir,
            '--clear-branch', '--clear-base-branch', '--clear-worktree-path', '--clear-pr-url',
        )
        self.assertIsNone(cleared['branch'])
        self.assertIsNone(cleared['base_branch'])
        self.assertIsNone(cleared['worktree_path'])
        self.assertIsNone(cleared['pr_url'])

        # 非法分支名拒绝
        for bad_branch in ('', '   ', '-flag', '/lead', 'tail/', 'a..b', 'a//b', 'bad space', 'bad~1', 'x.lock', '@{0}'):
            with self.subTest(bad_branch=bad_branch):
                self.invoke('update', tdir, '--branch', bad_branch, ok=False)
                self.invoke('update', tdir, '--base-branch', bad_branch, ok=False)

        # 非法 PR URL 或含内嵌凭据 URL 拒绝（测试凭据串按片段拼接，避免触发 secret 静态扫描误报）
        for bad_url in (
            '', 'not-a-url', 'ftp://example.com/pr/1', 'https:///no-host',
            'https://' + 'demo_user' + ':' + 'demo_val' + '@github.com/org/repo/pull/1',
            'https://' + 'demo_tok' + '@github.com/org/repo/pull/2',
            'https://github.com/org/repo/pull/3 extra',
        ):
            with self.subTest(bad_url=bad_url):
                self.invoke('update', tdir, '--pr-url', bad_url, ok=False)

        # 非法 worktree_path 拒绝
        for bad_wt in ('', '   ', '.', './', '.git', 'sub/.git/worktrees/a', 'bad\npath'):
            with self.subTest(bad_wt=bad_wt):
                self.invoke('update', tdir, '--worktree-path', bad_wt, ok=False)

    def test_archive_worktree_safety_matrix_never_deletes_disk_files(self):
        self._init_git_repo()

        # 1. 目录已不存在：允许归档并自动清空 worktree_path，保留 branch/base_branch/pr_url
        missing_wt = str(self.home / 'wt-already-removed')
        t_missing = self.invoke(
            'create', '已删目录任务', '--slug', 'wt-missing', '-d', '验证已移除 worktree 归档',
            '--branch', 'feat/missing', '--base-branch', 'main',
            '--worktree-path', missing_wt,
            '--pr-url', 'https://github.com/org/repo/pull/10',
        )['dir']
        self._complete(t_missing)
        arc_missing = self.invoke('archive', t_missing)
        self.assertTrue(arc_missing['archived'])
        self.assertIsNone(arc_missing['worktree_path'])
        self.assertEqual(arc_missing['branch'], 'feat/missing')
        self.assertEqual(arc_missing['base_branch'], 'main')
        self.assertEqual(arc_missing['pr_url'], 'https://github.com/org/repo/pull/10')

        # 2. 真实 Git worktree：有未提交修改或未跟踪文件时拦截；干净后放行且绝不删磁盘目录
        wt_git = self.home / 'wt-git-feature'
        subprocess.run(
            ['git', 'worktree', 'add', '-b', 'feat/wt-git', str(wt_git), 'main'],
            cwd=self.repo, env=self.env, check=True, capture_output=True,
        )
        t_git = self.invoke(
            'create', '真实 Worktree 任务', '--slug', 'wt-git', '-d', '验证真实 git worktree 归档检查',
            '--branch', 'feat/wt-git', '--base-branch', 'main',
            '--worktree-path', str(wt_git),
        )['dir']
        self._complete(t_git)

        # 2a. 未跟踪文件 -> 拦截归档，且文件与任务均保持原状
        scratch = wt_git / 'unsaved-notes.txt'
        scratch.write_text('important draft\n', encoding='utf-8')
        err_untracked = self.invoke('archive', t_git, ok=False)
        self.assertIn('未提交改动或未跟踪文件', err_untracked)
        self.assertIn('--force-clear-worktree-path', err_untracked)
        self.assertTrue(scratch.is_file())

        # 2b. 清理未跟踪文件，改脏已跟踪文件 -> 同样拦截
        scratch.unlink()
        (wt_git / 'README.md').write_text('# Dirty edit\n', encoding='utf-8')
        err_modified = self.invoke('archive', t_git, ok=False)
        self.assertIn('未提交改动或未跟踪文件', err_modified)

        # 2c. 提交改动使 worktree 变干净 -> 允许归档、清空 worktree_path，且磁盘目录与文件完好无损
        subprocess.run(['git', 'add', 'README.md'], cwd=wt_git, env=self.env, check=True)
        subprocess.run(['git', 'commit', '-m', 'feat: update readme'], cwd=wt_git, env=self.env, check=True, capture_output=True)
        arc_git = self.invoke('archive', t_git)
        self.assertTrue(arc_git['archived'])
        self.assertIsNone(arc_git['worktree_path'])
        self.assertEqual(arc_git['branch'], 'feat/wt-git')
        self.assertTrue(wt_git.is_dir())
        self.assertEqual((wt_git / 'README.md').read_text(encoding='utf-8'), '# Dirty edit\n')

        # 3. 非 Git 目录：非空拦截，清空内容成空目录后放行；--force-clear-worktree-path 仅解绑不删盘
        non_git_dir = self.home / 'plain-wt-dir'
        non_git_dir.mkdir()
        keep_file = non_git_dir / 'keep.txt'
        keep_file.write_text('do not delete me\n', encoding='utf-8')
        t_plain = self.invoke(
            'create', '非 Git 目录任务', '--slug', 'wt-plain', '-d', '验证非空非 Git 目录保护',
            '--worktree-path', str(non_git_dir),
        )['dir']
        self._complete(t_plain)
        err_nonempty = self.invoke('archive', t_plain, ok=False)
        self.assertIn('非 Git 目录且仍含', err_nonempty)
        self.assertTrue(keep_file.is_file())

        # 显式 --force-clear-worktree-path：归档并清空元数据，但磁盘文件必须原样保留
        arc_forced = self.invoke('archive', t_plain, '--force-clear-worktree-path')
        self.assertTrue(arc_forced['archived'])
        self.assertIsNone(arc_forced['worktree_path'])
        self.assertTrue(keep_file.is_file())
        self.assertEqual(keep_file.read_text(encoding='utf-8'), 'do not delete me\n')

        # 空非 Git 目录：默认直接安全放行并清空 worktree_path，空目录仍保留在盘上
        empty_dir = self.home / 'empty-wt-dir'
        empty_dir.mkdir()
        t_empty = self.invoke(
            'create', '空目录任务', '--slug', 'wt-empty', '-d', '验证空目录放行',
            '--worktree-path', str(empty_dir),
        )['dir']
        self._complete(t_empty)
        arc_empty = self.invoke('archive', t_empty)
        self.assertIsNone(arc_empty['worktree_path'])
        self.assertTrue(empty_dir.is_dir())

        # 4. 符号链接 worktree_path：默认 fail-closed 拦截
        wt_link = self.home / 'symlink-wt'
        try:
            os.symlink(empty_dir, wt_link)
        except OSError:
            self.skipTest('当前平台不允许创建符号链接')
        t_link = self.invoke(
            'create', '软链目录任务', '--slug', 'wt-link', '-d', '验证软链拦截',
            '--worktree-path', str(wt_link),
        )['dir']
        self._complete(t_link)
        err_link = self.invoke('archive', t_link, ok=False)
        self.assertIn('符号链接', err_link)

    def test_telemetry_sanitizes_git_metadata_values_and_classifies_errors(self):
        secret_wt = str(self.home / 'PRIVATE_WT_MARKER_8842')
        secret_pr = 'https://github.com/org/PRIVATE_PR_MARKER_7731/pull/9'
        non_empty = Path(secret_wt)
        non_empty.mkdir()
        (non_empty / 'draft.txt').write_text('wip\n', encoding='utf-8')

        created = self.invoke(
            'create', '脱敏校验', '--slug', 'git-tel', '-d', '验证遥测不泄露路径与 URL',
            '--branch', 'feat/PRIVATE_BRANCH_5512',
            '--base-branch', 'main',
            '--worktree-path', secret_wt,
            '--pr-url', secret_pr,
        )
        tdir = created['dir']
        # 触发三种错误码分类
        self.invoke('update', tdir, '--branch', 'bad..branch', ok=False)
        self.invoke('update', tdir, '--pr-url', 'ftp://invalid.example.com/1', ok=False)
        self._complete(tdir)
        self.invoke('archive', tdir, ok=False)

        log_files = sorted((self.repo / '.fernflow/.runtime').glob('events-*.jsonl'))
        self.assertEqual(len(log_files), 1)
        raw_log = log_files[0].read_text(encoding='utf-8')
        # 路径、PR URL 与分支原文绝不泄露到遥测日志
        self.assertNotIn('PRIVATE_WT_MARKER_8842', raw_log)
        self.assertNotIn('PRIVATE_PR_MARKER_7731', raw_log)
        self.assertNotIn('PRIVATE_BRANCH_5512', raw_log)

        events = [json.loads(line) for line in raw_log.splitlines() if line.strip()]
        create_ev = [e for e in events if e['action'] == 'create'][0]
        for flag in ('--branch', '--base-branch', '--worktree-path', '--pr-url'):
            self.assertIn(flag, create_ev['args_summary'])

        err_codes = {e['error_code'] for e in events if not e['ok']}
        self.assertIn('invalid_branch', err_codes)
        self.assertIn('invalid_pr_url', err_codes)
        self.assertIn('dirty_worktree', err_codes)
