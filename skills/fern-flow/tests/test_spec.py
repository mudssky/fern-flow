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
