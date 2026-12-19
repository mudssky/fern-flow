"""验证 Spec Frontmatter 解析、按范围召回、只读体检与归档隔离。"""

import subprocess
from datetime import date, timedelta
from pathlib import Path

from support import Project


class SpecGovernanceTests(Project):
    def _init_git(self):
        subprocess.run(['git', 'init'], cwd=self.repo, env=self.env, check=True, capture_output=True)
        subprocess.run(['git', 'config', 'user.name', 'Test'], cwd=self.repo, env=self.env, check=True)
        subprocess.run(['git', 'config', 'user.email', 'test@example.com'], cwd=self.repo, env=self.env, check=True)

    def _write(self, rel: str, content: str) -> Path:
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding='utf-8')
        return path

    def test_legacy_spec_compatibility_and_archive_isolation(self):
        # 存量无 frontmatter 的 Trellis 规范应照常发现，归档目录与 archived 状态则被跳过
        self._write('.trellis/fernflow.json', '{"version": 1, "trellis": "reuse"}\n')
        self._write('.trellis/spec/backend/legacy.md', '# Legacy Rule\n\nNo frontmatter.\n')
        self._write('.trellis/spec/backend/archived-inline.md',
                    '---\nstatus: archived\nscope: ["src/**"]\n---\n# Old\n')
        self._write('.trellis/spec/_archive/backend/moved.md', '# Moved\n')

        created = self.invoke('create', '测试 Spec 兼容', '-d', '验证旧规范可见且归档不可见')
        ctx = self.invoke('context', created['dir'], '--level', 'standard')
        refs = ctx['references']
        self.assertTrue(any(r.endswith('.trellis/spec/backend/legacy.md') for r in refs), refs)
        self.assertFalse(any('archived-inline.md' in r for r in refs), refs)
        self.assertFalse(any('_archive' in r for r in refs), refs)

    def test_spec_match_by_explicit_files_and_git_diff(self):
        self._init_git()
        self._write('.fernflow/spec/backend/api.md', (
            '---\n'
            'status: active\n'
            'scope:\n'
            '  - "src/api/**"\n'
            '  - "scripts/pack.py"\n'
            'last_verified: 2026-12-17\n'
            'tags: [backend, api]\n'
            '---\n'
            '# API Contract\n'
        ))
        self._write('.fernflow/spec/backend/old.md', (
            '---\n'
            'status: deprecated\n'
            'scope: ["src/api/**"]\n'
            '---\n'
            '# Deprecated\n'
        ))
        self._write('.fernflow/spec/backend/index.md', '- [API](./api.md)\n')

        # 显式文件匹配只命中 active 规范
        res = self.invoke('spec', 'match', '--file', 'src/api/users.py', '--file', 'README.md')
        self.assertEqual([m['rel'] for m in res['matched']], ['backend/api.md'])
        self.assertEqual(res['matched'][0]['matched_files'], ['src/api/users.py'])
        self.assertEqual(res['matched'][0]['tags'], ['backend', 'api'])

        # 通过 git diff 自动匹配
        self._write('scripts/pack.py', 'print(1)\n')
        res_diff = self.invoke('spec', 'match', '--git-diff')
        self.assertEqual([m['rel'] for m in res_diff['matched']], ['backend/api.md'])
        self.assertIn('scripts/pack.py', res_diff['matched'][0]['matched_files'])

    def test_spec_audit_detects_broken_links_orphans_stale_and_overcrowded(self):
        old_day = (date.today() - timedelta(days=240)).isoformat()
        self._write('src/existing.py', 'x = 1\n')
        self._write('.fernflow/spec/backend/index.md', (
            '# Backend\n\n'
            '- [Valid](./valid.md)\n'
            '- [Broken](./missing.md)\n'
        ))
        self._write('.fernflow/spec/backend/valid.md', (
            f'---\nstatus: active\nlast_verified: {old_day}\n---\n'
            '参考 `src/existing.py` 与失效路径 `src/deleted.py`。\n'
            '```bash\n# 围栏中的示例路径不误报\ncat src/example_in_fence.py\n```\n'
        ))
        self._write('.fernflow/spec/backend/orphan.md', (
            '---\nstatus: bad_status\nlast_verified: 2026-99-99\n---\n# Orphan\n'
        ))
        self._write('.fernflow/spec/_archive/backend/old.md', '# Already Archived\n')

        before = sorted(p.relative_to(self.repo).as_posix() for p in (self.repo / '.fernflow/spec').rglob('*'))
        audit = self.invoke('spec', 'audit', '--max-per-dir', '1', '--stale-days', '180')
        after = sorted(p.relative_to(self.repo).as_posix() for p in (self.repo / '.fernflow/spec').rglob('*'))
        # 只读体检不得修改任何文件
        self.assertEqual(before, after)

        self.assertEqual(audit['summary']['archived'], 1)
        self.assertEqual(audit['broken_links'], [{'index': 'backend/index.md', 'target': './missing.md'}])
        self.assertEqual(audit['orphans'], ['backend/orphan.md'])
        self.assertEqual(audit['overcrowded_dirs'], [{'dir': 'backend', 'count': 2, 'limit': 1}])
        self.assertEqual([s['path'] for s in audit['stale_verified']], ['backend/valid.md'])
        self.assertEqual(audit['stale_paths'], [{'path': 'backend/valid.md', 'missing_refs': ['src/deleted.py']}])
        self.assertEqual([i['path'] for i in audit['invalid_frontmatter']], ['backend/orphan.md'])

    def test_spec_archive_preview_apply_and_reject_unsafe_targets(self):
        self._write('.fernflow/spec/backend/index.md', '- [Old Rule](./old-rule.md)\n')
        self._write('.fernflow/spec/backend/old-rule.md', '# Old Rule\n\nBody.\n')

        # 预览不移动文件
        preview = self.invoke('spec', 'archive', 'backend/old-rule.md',
                              '--superseded-by', 'backend/new-rule.md', '--reason', '已合并')
        self.assertEqual(preview['status'], 'preview')
        self.assertEqual(preview['index_references'], ['backend/index.md'])
        self.assertTrue((self.repo / '.fernflow/spec/backend/old-rule.md').is_file())
        self.assertFalse((self.repo / '.fernflow/spec/_archive/backend/old-rule.md').exists())

        # 正式归档
        done = self.invoke('spec', 'archive', 'backend/old-rule.md',
                           '--superseded-by', 'backend/new-rule.md', '--reason', '已合并', '--apply')
        self.assertEqual(done['status'], 'archived')
        self.assertFalse((self.repo / '.fernflow/spec/backend/old-rule.md').exists())
        archived = self.repo / '.fernflow/spec/_archive/backend/old-rule.md'
        self.assertTrue(archived.is_file())
        content = archived.read_text(encoding='utf-8')
        self.assertIn('status: archived', content)
        self.assertIn('superseded_by: backend/new-rule.md', content)
        self.assertIn('archive_reason: 已合并', content)

        # 拒绝重复归档、越界路径、index.md、符号链接
        self._write('.fernflow/spec/backend/old-rule.md', '# Duplicate\n')
        self.invoke('spec', 'archive', 'backend/old-rule.md', '--apply', ok=False)
        self.invoke('spec', 'archive', '../escape.md', ok=False)
        self.invoke('spec', 'archive', 'backend/index.md', ok=False)

        outside = self.home / 'outside.md'
        outside.write_text('# Outside\n', encoding='utf-8')
        link = self.repo / '.fernflow/spec/backend/link.md'
        link.symlink_to(outside)
        self.invoke('spec', 'archive', 'backend/link.md', ok=False)

    def test_multi_repo_spec_frontmatter_match_and_audit_drift(self):
        # 构造父仓 + 两个嵌套子仓
        self._init_git()
        portal = self.repo / 'apps/portal/portal-web'
        portal.mkdir(parents=True)
        subprocess.run(['git', 'init'], cwd=portal, env=self.env, check=True, capture_output=True)
        subprocess.run(['git', 'config', 'user.name', 'Test'], cwd=portal, env=self.env, check=True)
        subprocess.run(['git', 'config', 'user.email', 'test@example.com'], cwd=portal, env=self.env, check=True)
        subprocess.run(['git', 'remote', 'add', 'origin', 'git@github.com:org/portal-web.git'],
                       cwd=portal, env=self.env, check=True, capture_output=True)

        # 父仓 .gitignore 屏蔽 apps/，模拟真实多仓工作区
        self._write('.gitignore', 'apps/\n')
        self._write('apps/portal/portal-web/src/api/users.py', 'def list_users(): pass\n')

        self._write('.fernflow/spec/portal/index.md', '- [API](./api.md)\n- [General](./general.md)\n')
        self._write('.fernflow/spec/portal/api.md', (
            '---\n'
            'status: active\n'
            'repo: apps/portal/portal-web\n'
            'remote: git@github.com:org/portal-web.git\n'
            'scope:\n'
            '  - "src/api/**"\n'
            'last_verified: 2026-12-19\n'
            '---\n'
            '有效子仓代码 `src/api/users.py` 与缺失子仓代码 `src/api/missing.py`。\n'
        ))
        self._write('.fernflow/spec/portal/general.md', (
            '---\n'
            'status: active\n'
            'repo: apps/portal/portal-web\n'
            'remote: git@github.com:org/portal-web.git\n'
            '---\n'
            '# Portal General\n'
        ))
        self._write('.fernflow/spec/billing/index.md', '- [Rule](./rule.md)\n')
        self._write('.fernflow/spec/billing/rule.md', (
            '---\n'
            'status: active\n'
            'repo: apps/billing/billing-api\n'
            'remote: git@github.com:org/billing-api.git\n'
            'scope: ["src/**"]\n'
            '---\n'
            '# Billing Rule\n'
        ))

        # 绑定子仓的任务：通过 --task 自动读取子仓 git diff，命中仓内相对路径 scope
        created = self.invoke('create', '门户接口开发', '--slug', 'portal-api',
                              '-d', '测试子仓 spec match', '--repo', 'apps/portal/portal-web')
        matched = self.invoke('spec', 'match', '--task', created['dir'])
        rels = {item['rel']: item for item in matched['matched']}
        self.assertIn('portal/api.md', rels)
        self.assertEqual(rels['portal/api.md']['matched_by'], 'repo+scope')
        self.assertIn('apps/portal/portal-web/src/api/users.py', rels['portal/api.md']['matched_files'])
        self.assertIn('portal/general.md', rels)
        self.assertNotIn('billing/rule.md', rels)

        # 未 clone 仓库也可通过规范化 remote 精确召回归属规范
        by_remote = self.invoke('spec', 'match', '--repo', 'https://github.com/org/billing-api.git')
        self.assertEqual([m['rel'] for m in by_remote['matched']], ['billing/rule.md'])

        # audit 能按子仓根检验 `src/api/users.py`（不误报）并检出 `src/api/missing.py`，同时检出缺失子仓漂移
        audit_all = self.invoke('spec', 'audit')
        self.assertEqual(audit_all['stale_paths'], [{'path': 'portal/api.md', 'missing_refs': ['src/api/missing.py']}])
        self.assertEqual([d['path'] for d in audit_all['drifted_repos']], ['billing/rule.md'])

        # audit --repo 仅局部体检目标仓库
        audit_portal = self.invoke('spec', 'audit', '--repo', 'apps/portal/portal-web')
        self.assertEqual(audit_portal['drifted_repos'], [])
        self.assertEqual(audit_portal['summary']['active'], 2)

        # 归档单篇多仓规范时应保留 repo 与 remote frontmatter 字段
        done = self.invoke('spec', 'archive', 'portal/general.md', '--reason', '合并', '--apply')
        self.assertEqual(done['status'], 'archived')
        archived_text = (self.repo / '.fernflow/spec/_archive/portal/general.md').read_text(encoding='utf-8')
        self.assertIn('repo: apps/portal/portal-web', archived_text)
        self.assertIn('remote: "git@github.com:org/portal-web.git"', archived_text)

