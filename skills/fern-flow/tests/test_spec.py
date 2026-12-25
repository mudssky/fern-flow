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

    def test_spec_match_health_and_hygiene_audit_checks(self):
        old_day = (date.today() - timedelta(days=200)).isoformat()
        self._write('src/ok.py', 'x = 1\n')
        self._write('.fernflow/config.json', (
            '{"version": 1, "spec": {"maxLines": 10, "maxBytes": 2048, "staleDays": 180, "maxPerDir": 20}}\n'
        ))
        long_body = '\n'.join(f'- 规则条目 {i}：确保接口校验 `src/ok.py` 保持幂等。' for i in range(1, 15))
        self._write('.fernflow/spec/backend/heavy.md', (
            f'---\nstatus: active\nscope: ["src/**"]\nlast_verified: {old_day}\n---\n'
            f'# 重型后端契约\n\n引用失效文件 `src/missing_now.py`。\n{long_body}\n'
        ))
        self._write('.fernflow/spec/backend/stub.md', (
            '---\nstatus: active\n---\n# 待填模板\n\n## 背景\nTODO: [fill in]\n'
        ))
        self._write('.fernflow/spec/backend/concise.md', (
            '---\nstatus: active\n---\n# 铁律\n\n- 禁止直接拼接 SQL，使用 `src/ok.py` 参数化查询。\n'
        ))
        dup_body = (
            '# 共享编码约束\n\n'
            '所有服务端接口在接收外部输入前必须先校验签名、参数范围、租户隔离上下文与幂等键，'
            '禁止在异常日志中输出令牌、私钥、连接串密码或完整请求头，所有重试均须具备退避上限。\n'
        )
        self._write('.fernflow/spec/backend/dup_a.md', f'---\nstatus: active\n---\n{dup_body}')
        self._write('.fernflow/spec/frontend/dup_b.md', f'---\nstatus: active\n---\n{dup_body}')
        self._write('.fernflow/spec/backend/old_dep.md', (
            '---\nstatus: superseded\nsuperseded_by: backend/heavy.md\n---\n# 旧规则\n\n- 已被新规则替代的约束说明。\n'
        ))

        # 1. spec match 内嵌精简 health 摘要，使用 config.json 中的 spec.maxLines=10
        matched = self.invoke('spec', 'match', '--file', 'src/ok.py')
        self.assertEqual(len(matched['matched']), 1)
        health = matched['matched'][0]['health']
        self.assertTrue(health['oversized'])
        self.assertEqual(health['stale_paths_count'], 1)
        self.assertEqual(health['stale_paths'], ['src/missing_now.py'])
        self.assertEqual(health['verified_status'], 'stale')

        # 2. audit 检出 5 类新信号，且不把精炼规则 concise.md 误报为空壳
        audit = self.invoke('spec', 'audit')
        self.assertGreater(audit['summary']['total_bytes'], 0)
        self.assertEqual([d['path'] for d in audit['oversized_docs']], ['backend/heavy.md'])
        self.assertEqual([s['path'] for s in audit['template_stubs']], ['backend/stub.md'])
        self.assertIn('backend/concise.md', audit['unverified_docs'])
        self.assertNotIn('backend/heavy.md', audit['unverified_docs'])
        self.assertEqual([p['path'] for p in audit['pending_archive_specs']], ['backend/old_dep.md'])
        self.assertEqual(audit['pending_archive_specs'][0]['superseded_by'], 'backend/heavy.md')
        self.assertTrue(any(
            c['reason'] == 'exact_hash' and c['paths'] == ['backend/dup_a.md', 'frontend/dup_b.md']
            for c in audit['duplicate_candidates']
        ))
        # 因刚才已运行过 spec match，.runtime 已存在，audit 自动附带 telemetry_hints
        self.assertIn('telemetry_hints', audit)
        self.assertIn('backend/concise.md', audit['telemetry_hints']['zombie_specs'])

        # 3. CLI --max-lines 单次覆盖配置阈值
        audit_relaxed = self.invoke('spec', 'audit', '--max-lines', '500', '--max-bytes', '20480')
        self.assertEqual(audit_relaxed['oversized_docs'], [])

    def test_spec_archive_batch_and_update_index(self):
        self._write('.fernflow/spec/backend/index.md', (
            '# Backend Index\n\n'
            '- [Keep](./keep.md)\n'
            '- [Old One](./old1.md)\n'
            '| [Old Two](./old2.md) | 废弃 |\n'
            '参见正文混排链接 [Old One](./old1.md) 需人工复核。\n'
            '```md\n'
            '- [Fence Example](./old1.md)\n'
            '```\n'
        ))
        self._write('.fernflow/spec/backend/keep.md', '# Keep\n\nBody.\n')
        self._write('.fernflow/spec/backend/old1.md', '# Old 1\n\nBody.\n')
        self._write('.fernflow/spec/backend/old2.md', '# Old 2\n\nBody.\n')

        # 批量归档 + --update-index 预览不改任何文件
        preview = self.invoke(
            'spec', 'archive', 'backend/old1.md', 'backend/old2.md',
            '--reason', '批量清理', '--update-index',
        )
        self.assertEqual(preview['status'], 'preview')
        self.assertTrue(preview['batch'])
        self.assertEqual(preview['count'], 2)
        self.assertEqual(len(preview['index_updates']), 1)
        upd = preview['index_updates'][0]
        self.assertEqual(len(upd['removed_lines']), 2)
        self.assertEqual(len(upd['manual_review_required']), 1)
        self.assertTrue((self.repo / '.fernflow/spec/backend/old1.md').is_file())

        # 正式执行批量归档并联动更新 index.md
        done = self.invoke(
            'spec', 'archive', 'backend/old1.md', 'backend/old2.md',
            '--reason', '批量清理', '--update-index', '--apply',
        )
        self.assertEqual(done['status'], 'archived')
        self.assertFalse((self.repo / '.fernflow/spec/backend/old1.md').exists())
        self.assertFalse((self.repo / '.fernflow/spec/backend/old2.md').exists())
        self.assertTrue((self.repo / '.fernflow/spec/_archive/backend/old1.md').is_file())
        self.assertTrue((self.repo / '.fernflow/spec/_archive/backend/old2.md').is_file())

        idx_after = (self.repo / '.fernflow/spec/backend/index.md').read_text(encoding='utf-8')
        self.assertIn('- [Keep](./keep.md)', idx_after)
        self.assertNotIn('- [Old One](./old1.md)', idx_after)
        self.assertNotIn('| [Old Two](./old2.md) | 废弃 |', idx_after)
        # 混排段落与代码围栏内示例必须完整保留
        self.assertIn('参见正文混排链接 [Old One](./old1.md) 需人工复核。', idx_after)
        self.assertIn('- [Fence Example](./old1.md)', idx_after)

    def test_spec_match_filters_workflow_internal_paths_and_reports_active_count(self):
        self._init_git()
        created = self.invoke('create', '过滤测试任务', '--slug', 'filter-demo', '-d', '测试内部目录过滤')
        self.invoke('roadmap', 'create', '过滤路线图', '--slug', 'v1-filter')
        self._write('src/app.py', 'print(1)\n')

        # 1. 无 spec 目录时 active_spec_count 为 0，且 --git-diff 自动忽略 .fernflow 内部任务/路线图变更
        no_spec = self.invoke('spec', 'match', '--git-diff')
        self.assertEqual(no_spec['active_spec_count'], 0)
        self.assertEqual(no_spec['matched'], [])
        self.assertIn('src/app.py', no_spec['files'])
        self.assertFalse(any(f.startswith('.fernflow/tasks/') or f.startswith('.fernflow/roadmaps/') for f in no_spec['files']))

        # 2. 显式 --file 仍尊重用户输入，不做静默过滤
        explicit_task_doc = f".fernflow/tasks/{created['dir']}/prd.md"
        explicit = self.invoke('spec', 'match', '--file', explicit_task_doc)
        self.assertIn(explicit_task_doc, explicit['files'])

        # 3. active_spec_count 仅计活跃非 index.md 文档
        self._write('.fernflow/spec/backend/index.md', '- [API](./api.md)\n')
        self._write('.fernflow/spec/backend/api.md', '---\nstatus: active\nscope: ["src/**"]\n---\n# API\n')
        self._write('.fernflow/spec/backend/old.md', '---\nstatus: deprecated\nscope: ["src/**"]\n---\n# Old\n')
        with_spec = self.invoke('spec', 'match', '--git-diff')
        self.assertEqual(with_spec['active_spec_count'], 1)
        self.assertEqual([m['rel'] for m in with_spec['matched']], ['backend/api.md'])


