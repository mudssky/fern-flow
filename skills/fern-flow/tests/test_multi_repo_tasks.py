"""验证多仓具体 Git 仓库绑定、可选 scope 集合、cwd 推断、漂移告警与按作用域召回 Spec。"""

import json
import subprocess
import sys
from pathlib import Path

from support import Project, SKILL

sys.path.insert(0, str(SKILL / 'scripts'))
try:
    import repos as repo_mod
finally:
    sys.path.pop(0)


class MultiRepoTasksTests(Project):
    def _init_git(self, directory: Path, remote: str | None = None) -> Path:
        directory.mkdir(parents=True, exist_ok=True)
        subprocess.run(['git', 'init'], cwd=directory, env=self.env, check=True, capture_output=True)
        subprocess.run(['git', 'config', 'user.name', 'Test'], cwd=directory, env=self.env, check=True)
        subprocess.run(['git', 'config', 'user.email', 'test@example.com'], cwd=directory, env=self.env, check=True)
        if remote:
            subprocess.run(['git', 'remote', 'add', 'origin', remote],
                           cwd=directory, env=self.env, check=True, capture_output=True)
        return directory

    def _put_json(self, rel: str, data: dict) -> Path:
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
        return path

    def _write(self, rel: str, text: str) -> Path:
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')
        return path

    def test_remote_sanitization_and_canonical_matching(self):
        # HTTP/HTTPS 内嵌凭据必须被剥离，SSH 与 HTTPS 必须归一化等价
        raw_https = 'https://' + 'user' + ':' + 'demo_value' + '@github.com/org/DemoRepo.git'
        cleaned = repo_mod.sanitize_remote(raw_https)
        self.assertEqual(cleaned, 'https://github.com/org/DemoRepo.git')
        self.assertNotIn('demo_value', cleaned)

        raw_ssh = 'ssh://' + 'git' + ':' + 'ignored' + '@github.com:22/org/DemoRepo.git'
        ssh_clean = repo_mod.sanitize_remote(raw_ssh)
        self.assertEqual(ssh_clean, 'ssh://git@github.com:22/org/DemoRepo.git')

        canon_https = repo_mod.canonical_remote('https://github.com/org/DemoRepo.git')
        canon_scp = repo_mod.canonical_remote('git@github.com:org/demorepo.git')
        canon_ssh = repo_mod.canonical_remote('ssh://git@github.com/org/DemoRepo')
        canon_bare = repo_mod.canonical_remote('github.com/org/DemoRepo')
        self.assertEqual(canon_https, 'github.com/org/demorepo')
        self.assertEqual(canon_scp, canon_https)
        self.assertEqual(canon_ssh, canon_https)
        self.assertEqual(canon_bare, canon_https)

        entry = {'path': 'apps/portal/demo-repo', 'remote': 'git@github.com:org/DemoRepo.git'}
        self.assertTrue(repo_mod.match_repo_query(entry, 'apps/portal/demo-repo'))
        self.assertTrue(repo_mod.match_repo_query(entry, 'demo-repo'))
        self.assertTrue(repo_mod.match_repo_query(entry, 'https://github.com/org/demorepo.git'))
        self.assertTrue(repo_mod.match_repo_query(entry, 'github.com/org/demorepo'))
        self.assertFalse(repo_mod.match_repo_query(entry, 'other-repo'))

    def test_standalone_repo_binding_sanitizes_remote_and_rejects_non_git_dir(self):
        self._init_git(self.repo)
        sub = self._init_git(
            self.repo / 'apps/sitehub',
            remote='https://' + 'oauth2' + ':' + 'sample_token_val' + '@github.com/example/sitehub.git',
        )
        nested = sub / 'src/components'
        nested.mkdir(parents=True)
        (self.repo / 'plain-folder').mkdir()

        # 传子目录时应自动定位到子仓 Git 根，并自动剥离 URL 中的凭据；无需填 scope
        created = self.invoke(
            'create', '独立子仓需求', '--slug', 'sitehub-ui',
            '-d', '仅修改 sitehub 子仓', '--repo', 'apps/sitehub/src/components',
        )
        self.assertIsNone(created['scope'])
        self.assertEqual(created['repos'], [{
            'path': 'apps/sitehub',
            'remote': 'https://github.com/example/sitehub.git',
        }])

        # 拒绝非 Git 普通目录，防止定位漂移
        err = self.invoke('create', '无效目录', '-d', '普通目录不是仓', '--repo', 'plain-folder', ok=False)
        self.assertIn('不是独立的 Git 仓库', err)

        # 也支持尚未 clone 的纯远端 URL
        remote_only = self.invoke(
            'create', '未克隆仓库需求', '--slug', 'remote-only',
            '-d', '提前记录远端仓库', '--repo', 'git@github.com:example/future-app.git',
        )
        self.assertEqual(remote_only['repos'], [{
            'path': None,
            'remote': 'git@github.com:example/future-app.git',
        }])

        # list --repo 支持跨协议远端、路径与目录名查询
        for query in ('apps/sitehub', 'sitehub', 'git@github.com:example/sitehub.git', 'github.com/example/sitehub'):
            with self.subTest(query=query):
                rows = self.invoke('list', '--repo', query)
                self.assertEqual([r['dir'] for r in rows], [created['dir']])

        unscoped = self.invoke('list', '--scope', 'unscoped')
        self.assertEqual(len(unscoped), 2)

    def test_workspace_scopes_cwd_inference_update_and_drift_validation(self):
        self._init_git(self.repo)
        ai_plat = self._init_git(self.repo / 'apps/ai/ai-platform', remote='git@github.com:org/ai-platform.git')
        ai_bot = self._init_git(self.repo / 'apps/ai/ai-assistant', remote='git@github.com:org/ai-assistant.git')
        portal = self._init_git(self.repo / 'apps/portal/portal-web', remote='git@github.com:org/portal-web.git')
        (ai_plat / 'pkg').mkdir()

        self._put_json('.fernflow/config.json', {
            'version': 1,
            'workspace': {
                'requireScope': False,
                'sharedSpec': ['shared'],
                'scopes': {
                    'ai': {'spec': ['ai'], 'repos': ['apps/ai/*']},
                    'portal': {'spec': ['portal'], 'repos': ['apps/portal/*']},
                    'workspace': {'spec': ['shared'], 'repos': []},
                },
            },
        })

        # 配置快照包含 workspace 及来源
        cfg = self.invoke('config', 'current')
        self.assertEqual(cfg['workspace']['sharedSpec'], ['shared'])
        self.assertIn('workspace.scopes.ai', cfg['sources'])

        # 在子仓目录内调用 create：自动推断 repo 与唯一命中的 scope
        inferred = self.invoke(
            'create', '平台接口改造', '--slug', 'plat-api', '-d', '在子仓内直接建项',
            cwd=ai_plat / 'pkg',
        )
        self.assertEqual(inferred['scope'], 'ai')
        self.assertEqual(inferred['repos'], [{
            'path': 'apps/ai/ai-platform',
            'remote': 'git@github.com:org/ai-platform.git',
        }])

        # 在子仓内使用 list --here 精准筛出该子仓任务
        portal_task = self.invoke(
            'create', '门户样式调整', '--slug', 'portal-ui', '-d', '修改门户',
            '--repo', 'apps/portal/portal-web',
        )
        self.assertEqual(portal_task['scope'], 'portal')
        here_rows = self.invoke('list', '--here', cwd=ai_plat / 'pkg')
        self.assertEqual([r['dir'] for r in here_rows], [inferred['dir']])

        # 跨仓任务：绑定两个仓库并显式指定主 scope
        cross = self.invoke(
            'create', '跨仓联调', '--slug', 'cross-sync', '-d', '同时修改 AI 与门户',
            '--scope', 'ai', '--repo', 'apps/ai/ai-assistant', '--repo', 'apps/portal/portal-web',
        )
        self.assertEqual(cross['scope'], 'ai')
        self.assertEqual(len(cross['repos']), 2)

        ai_rows = self.invoke('list', '--scope', 'ai')
        self.assertEqual(sorted(r['dir'] for r in ai_rows), sorted([inferred['dir'], cross['dir']]))

        # update 支持替换 repos、切换/清理 scope
        updated = self.invoke('update', cross['dir'], '--scope', 'workspace', '--clear-repos')
        self.assertEqual(updated['scope'], 'workspace')
        self.assertEqual(updated['repos'], [])
        updated2 = self.invoke('update', cross['dir'], '--clear-scope')
        self.assertIsNone(updated2['scope'])
        updated3 = self.invoke('update', cross['dir'], '--repo', 'apps/ai/ai-assistant')
        # 原 scope 为空且替换 repos 后唯一命中集合，自动推导回 ai
        self.assertEqual(updated3['scope'], 'ai')
        self.assertEqual(updated3['repos'][0]['path'], 'apps/ai/ai-assistant')

        # 未知 scope 必须被拒绝
        self.invoke('create', '非法域', '-d', '测试白名单', '--scope', 'unknown-domain', ok=False)

        # 开启 requireScope 后：新任务缺少 scope 被拒绝，但存量未标任务 validate 只给 warning 不报错
        legacy = self.invoke('create', '存量无域任务', '--slug', 'legacy-unscoped', '-d', '开启前创建')
        self._put_json('.fernflow/config.json', {
            'version': 1,
            'workspace': {
                'requireScope': True,
                'sharedSpec': ['shared'],
                'scopes': {
                    'ai': {'spec': ['ai'], 'repos': ['apps/ai/*']},
                    'portal': {'spec': ['portal'], 'repos': ['apps/portal/*']},
                    'workspace': {'spec': ['shared'], 'repos': []},
                },
            },
        })
        self.invoke('create', '漏标任务', '-d', '应被拦截', ok=False)

        # 模拟仓库远端漂移与目录迁移消失，validate 应给出清晰告警
        subprocess.run(
            ['git', 'remote', 'set-url', 'origin', 'git@github.com:org/completely-different.git'],
            cwd=ai_plat, env=self.env, check=True, capture_output=True,
        )
        subprocess.run(['rm', '-rf', str(portal)], check=True)
        val = self.invoke('validate')
        self.assertTrue(val['valid'])
        joined = '\n'.join(val['warnings'])
        self.assertIn('未设置 scope', joined)
        self.assertIn('仓库远端发生漂移', joined)
        self.assertIn('仓库路径不存在', joined)
        self.assertIn('git@github.com:org/portal-web.git', joined)

        # 校验未用变量避免 lint 警告
        self.assertTrue(ai_bot.is_dir())
        self.assertTrue(legacy['dir'])

    def test_context_scoped_spec_recall_avoids_limit_truncation(self):
        self._init_git(self.repo)
        self._init_git(self.repo / 'apps/portal/portal-web', remote='git@github.com:org/portal-web.git')
        self._init_git(self.repo / 'apps/ai/ai-platform', remote='git@github.com:org/ai-platform.git')

        # 构造 12 个排在字母表前面的无关业务域，验证 standard 模式下不会被 limit=10 裁掉
        for idx in range(12):
            self._write(f'.fernflow/spec/a{idx:02d}-other/index.md', f'# Other {idx}\n')
        self._write('.fernflow/spec/shared/index.md', '# Shared Conventions\n')
        self._write('.fernflow/spec/portal/index.md', '# Portal Spec\n')
        self._write(
            '.fernflow/spec/cross/ai-integration.md',
            '---\nstatus: active\nrepo: apps/ai/ai-platform\nremote: git@github.com:org/ai-platform.git\n---\n# AI Rule\n',
        )
        self._put_json('.fernflow/config.json', {
            'version': 1,
            'workspace': {
                'sharedSpec': ['shared'],
                'scopes': {
                    'portal': {'spec': ['portal'], 'repos': ['apps/portal/*']},
                },
            },
        })

        task = self.invoke(
            'create', '门户接入 AI', '--slug', 'portal-ai', '-d', '跨仓任务',
            '--repo', 'apps/portal/portal-web', '--repo', 'apps/ai/ai-platform',
        )
        ctx = self.invoke('context', task['dir'], '--level', 'standard')
        refs = ctx['references']
        self.assertTrue(any(r.endswith('.fernflow/spec/shared/index.md') for r in refs), refs)
        self.assertTrue(any(r.endswith('.fernflow/spec/portal/index.md') for r in refs), refs)
        self.assertTrue(any(r.endswith('.fernflow/spec/cross/ai-integration.md') for r in refs), refs)
        self.assertFalse(any('a00-other' in r for r in refs), refs)
        self.assertFalse(any('a11-other' in r for r in refs), refs)

    def test_invalid_workspace_config_is_rejected(self):
        self._init_git(self.repo)
        for bad in (
            {'workspace': {'requireScope': 'yes'}},
            {'workspace': {'sharedSpec': ['../escape']}},
            {'workspace': {'scopes': {'unscoped': {'spec': ['a']}}}},
            {'workspace': {'scopes': {'bad/name': {'spec': ['a']}}}},
            {'workspace': {'unknownKey': True}},
        ):
            with self.subTest(bad=bad):
                self._put_json('.fernflow/config.json', bad)
                self.invoke('config', 'current', ok=False)
