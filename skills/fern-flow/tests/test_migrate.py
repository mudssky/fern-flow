"""验证从 Trellis 迁移到 FernFlow 的预览、归档备份、恢复、清理与安全阻断边界。"""

import hashlib
import json
from pathlib import Path

from support import Project


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class TestMigrate(Project):
    def write_file(self, rel: str, content: str | bytes) -> Path:
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, str):
            path.write_text(content, encoding='utf-8')
        else:
            path.write_bytes(content)
        return path

    def seed_trellis_project(self, *, with_hashes: bool = True) -> dict[str, bytes]:
        """构造包含多平台 hook、混合配置与非 Trellis 资产的典型 Trellis 仓库。"""
        managed: dict[str, str | bytes] = {
            '.trellis/scripts/task.py': '#!/usr/bin/env python3\nprint("trellis")\n',
            '.trellis/workflow.md': '# Workflow\nTrellis default workflow\n',
            '.trellis/config.yaml': 'version: 1\n',
            '.trellis/agents/implement.md': '# Implement agent\n',
            '.claude/hooks/session-start.py': 'print("start")\n',
            '.claude/hooks/inject-workflow-state.py': 'print("state")\n',
            '.claude/commands/trellis/continue.md': '# continue\n',
            '.claude/skills/trellis-check/SKILL.md': '---\nname: trellis-check\n---\n',
            '.claude/agents/trellis-check.md': '# check agent\n',
            '.codex/hooks/inject-workflow-state.py': 'print("codex")\n',
            '.codex/hooks.json': json.dumps({
                'hooks': {
                    'UserPromptSubmit': [{
                        'hooks': [{
                            'type': 'command',
                            'command': 'python3 -X utf8 .codex/hooks/inject-workflow-state.py',
                            'timeout': 15,
                        }],
                    }],
                },
            }, indent=2) + '\n',
            '.codex/config.toml': '[agents]\nmax_depth = 1\n',
            '.agents/skills/trellis-start/SKILL.md': '---\nname: trellis-start\n---\n',
            '.claude/settings.json': json.dumps({
                'env': {'CLAUDE_BASH_MAINTAIN_PROJECT_WORKING_DIR': '1'},
                'hooks': {
                    'SessionStart': [{
                        'matcher': 'startup',
                        'hooks': [{
                            'type': 'command',
                            'command': 'python3 .claude/hooks/session-start.py',
                            'timeout': 30,
                        }],
                    }],
                    'UserPromptSubmit': [{
                        'hooks': [
                            {'type': 'command', 'command': 'python3 .claude/hooks/inject-workflow-state.py', 'timeout': 15},
                            {'type': 'command', 'command': 'bash scripts/my-check.sh', 'timeout': 10},
                        ],
                    }],
                },
                'enabledPlugins': {'custom': True},
            }, indent=2) + '\n',
            '.zcode/config.json': json.dumps({
                'theme': 'dark',
                'hooks': {
                    'enabled': True,
                    'events': {
                        'SessionStart': [{
                            'matcher': 'startup',
                            'hooks': [{
                                'type': 'command',
                                'command': 'python3 "$(pwd)/.zcode/hooks/session-start.py"',
                                'timeout': 30,
                            }],
                        }],
                    },
                },
            }, indent=2) + '\n',
            '.pi/settings.json': json.dumps({
                'enableSkillCommands': True,
                'extensions': ['./extensions/trellis/index.ts', './extensions/custom/index.ts'],
            }, indent=2) + '\n',
            'AGENTS.md': (
                '<!-- TRELLIS:START -->\n'
                '# Trellis Instructions\n'
                'Managed by Trellis.\n'
                '<!-- TRELLIS:END -->\n\n'
                '## Git Rules\n\n'
                '- Keep clean commits.\n'
            ),
        }

        snapshots: dict[str, bytes] = {}
        hashes: dict[str, str] = {}
        for rel, content in managed.items():
            path = self.write_file(rel, content)
            raw = path.read_bytes()
            snapshots[rel] = raw
            hashes[rel] = _sha(raw)

        # 刻意让 .pi/settings.json 哈希与模板不同，验证混合扩展精准摘除。
        hashes['.pi/settings.json'] = '0' * 64

        self.write_file('.trellis/.version', '0.6.17\n')
        snapshots['.trellis/.version'] = (self.repo / '.trellis/.version').read_bytes()
        if with_hashes:
            self.write_file('.trellis/.template-hashes.json', json.dumps({'__version': 2, 'hashes': hashes}, indent=2) + '\n')
            snapshots['.trellis/.template-hashes.json'] = (self.repo / '.trellis/.template-hashes.json').read_bytes()

        # 残留 __pycache__ 应随脚手架目录回收。
        self.write_file('.trellis/scripts/__pycache__/task.cpython-313.pyc', b'\x00\x01')

        # 应完整保留的业务/数据文件。
        self.write_file('.trellis/tasks/12-13-demo/task.json', json.dumps({
            'id': 'demo', 'name': 'demo', 'title': '存量任务', 'description': '保留',
            'status': 'planning', 'parent': None, 'children': [], 'meta': {},
        }))
        self.write_file('.trellis/tasks/12-13-demo/prd.md', '# 存量任务\n\n## Goal\n\n保留任务。\n')
        self.write_file('.trellis/spec/index.md', '# 规范索引\n')
        self.write_file('.trellis/workspace/alice/journal-1.md', '# 日志\n')
        self.write_file('.agents/my-tool.json', '{"keep": true}\n')
        return snapshots

    def test_archive_migration_and_restore_round_trip(self):
        snapshots = self.seed_trellis_project()
        before_all = {p: p.read_bytes() for p in self.repo.rglob('*') if p.is_file()}

        # 预览不改任何文件。
        preview = self.invoke('migrate', 'trellis')
        self.assertEqual(preview['status'], 'preview')
        self.assertEqual(preview['mode'], 'archive')
        self.assertEqual(preview['source'], 'template-hashes')
        self.assertEqual(preview['config'], {'path': '.trellis/fernflow.json', 'action': 'create'})
        self.assertEqual(preview['blockers'], [])
        self.assertIn('.trellis/tasks', preview['preserved'])
        self.assertIn('.trellis/spec', preview['preserved'])
        self.assertIn('.trellis/workspace', preview['preserved'])
        self.assertEqual({p: p.read_bytes() for p in self.repo.rglob('*') if p.is_file()}, before_all)

        # 执行归档迁移。
        applied = self.invoke('migrate', 'trellis', '--apply')
        self.assertEqual(applied['status'], 'applied')
        backup_dir = Path(applied['backup_path'])
        self.assertTrue((backup_dir / 'manifest.json').is_file())

        # 数据与非 Trellis 资产完整保留。
        self.assertTrue((self.repo / '.trellis/tasks/12-13-demo/prd.md').is_file())
        self.assertTrue((self.repo / '.trellis/spec/index.md').is_file())
        self.assertTrue((self.repo / '.trellis/workspace/alice/journal-1.md').is_file())
        self.assertEqual((self.repo / '.agents/my-tool.json').read_text(encoding='utf-8'), '{"keep": true}\n')

        # Trellis 脚手架与空目录已清理（含 __pycache__）。
        self.assertFalse((self.repo / '.trellis/scripts').exists())
        self.assertFalse((self.repo / '.trellis/.version').exists())
        self.assertFalse((self.repo / '.codex').exists())
        self.assertFalse((self.repo / '.agents/skills').exists())

        # 混合配置精确摘除 Trellis hook/受管块，保留用户内容。
        claude_cfg = json.loads((self.repo / '.claude/settings.json').read_text(encoding='utf-8'))
        self.assertEqual(claude_cfg['env'], {'CLAUDE_BASH_MAINTAIN_PROJECT_WORKING_DIR': '1'})
        self.assertEqual(claude_cfg['enabledPlugins'], {'custom': True})
        self.assertEqual(list(claude_cfg['hooks'].keys()), ['UserPromptSubmit'])
        self.assertEqual(claude_cfg['hooks']['UserPromptSubmit'][0]['hooks'][0]['command'], 'bash scripts/my-check.sh')

        zcode_cfg = json.loads((self.repo / '.zcode/config.json').read_text(encoding='utf-8'))
        self.assertEqual(zcode_cfg, {'theme': 'dark'})

        pi_cfg = json.loads((self.repo / '.pi/settings.json').read_text(encoding='utf-8'))
        self.assertEqual(pi_cfg['extensions'], ['./extensions/custom/index.ts'])

        agents_md = (self.repo / 'AGENTS.md').read_text(encoding='utf-8')
        self.assertNotIn('TRELLIS:START', agents_md)
        self.assertIn('## Git Rules', agents_md)

        # FernFlow 共享配置已写入，且后续命令无缝工作。
        self.assertFalse((self.repo / '.fernflow').exists())
        ff_cfg = json.loads((self.repo / '.trellis/fernflow.json').read_text(encoding='utf-8'))
        self.assertEqual(ff_cfg, {'version': 1, 'trellis': 'reuse'})
        current = self.invoke('config', 'current')
        self.assertEqual(current['warnings'], [])
        self.assertEqual(Path(current['tasks']), self.repo / '.trellis/tasks')
        self.assertEqual(Path(current['spec']), self.repo / '.trellis/spec')
        self.assertEqual([t['dir'] for t in self.invoke('list', '--tree')], ['12-13-demo'])

        # 重复执行迁移为 noop。
        self.assertEqual(self.invoke('migrate', 'trellis')['status'], 'noop')

        # 预览恢复并执行恢复，核对逐字节还原。
        r_preview = self.invoke('migrate', 'restore')
        self.assertEqual(r_preview['status'], 'preview')
        self.assertEqual(r_preview['conflicts'], [])
        self.assertEqual(r_preview['remove_config'], '.trellis/fernflow.json')
        restored = self.invoke('migrate', 'restore', '--apply')
        self.assertEqual(restored['status'], 'restored')
        self.assertFalse((self.repo / '.trellis/fernflow.json').exists())
        self.assertFalse((self.repo / '.fernflow').exists())
        self.assertFalse((self.repo / '.trellis/.fernflow-migrated').exists())
        for rel, raw in snapshots.items():
            self.assertEqual((self.repo / rel).read_bytes(), raw, rel)

    def test_spec_only_keeps_separate_task_config(self):
        self.seed_trellis_project()
        result = self.invoke('migrate', 'trellis', '--trellis', 'spec-only', '--apply')
        self.assertEqual(result['config']['path'], '.fernflow/config.json')
        current = self.invoke('config', 'current')
        self.assertEqual(Path(current['root']), self.repo / '.fernflow')
        self.assertEqual(Path(current['spec']), self.repo / '.trellis/spec')

    def test_clean_mode_preserves_data_and_non_trellis_assets_without_backup(self):
        self.seed_trellis_project()
        result = self.invoke('migrate', 'trellis', '--mode', 'clean', '--apply')
        self.assertEqual(result['status'], 'applied')
        self.assertEqual(result['mode'], 'clean')
        self.assertNotIn('backup_path', result)
        self.assertFalse((self.repo / '.trellis/.fernflow-migrated').exists())
        self.assertFalse((self.repo / '.trellis/scripts').exists())
        self.assertFalse((self.repo / '.codex').exists())
        self.assertTrue((self.repo / '.trellis/tasks/12-13-demo/prd.md').is_file())
        self.assertTrue((self.repo / '.trellis/spec/index.md').is_file())
        self.assertTrue((self.repo / '.trellis/workspace/alice/journal-1.md').is_file())
        self.assertTrue((self.repo / '.agents/my-tool.json').is_file())
        self.assertIn('## Git Rules', (self.repo / 'AGENTS.md').read_text(encoding='utf-8'))

    def test_modified_files_skipped_by_default_and_conservative_config_protected(self):
        self.seed_trellis_project()
        self.write_file('.trellis/workflow.md', '# Custom workflow\n')
        self.write_file('.codex/config.toml', '[agents]\nmax_depth = 3\n# custom\n')

        preview = self.invoke('migrate', 'trellis')
        manual_paths = {item['path'] for item in preview['manual']}
        self.assertEqual(manual_paths, {'.trellis/workflow.md', '.codex/config.toml'})

        self.invoke('migrate', 'trellis', '--mode', 'clean', '--apply')
        self.assertTrue((self.repo / '.trellis/workflow.md').is_file())
        self.assertTrue((self.repo / '.codex/config.toml').is_file())

        # --include-modified 可迁出已改动的普通受管文件，但仍保护保守配置 .codex/config.toml。
        self.seed_trellis_project()
        self.write_file('.trellis/workflow.md', '# Custom workflow\n')
        self.write_file('.codex/config.toml', '[agents]\nmax_depth = 3\n# custom\n')
        res = self.invoke('migrate', 'trellis', '--mode', 'clean', '--include-modified', '--apply')
        self.assertFalse((self.repo / '.trellis/workflow.md').exists())
        self.assertTrue((self.repo / '.codex/config.toml').is_file())
        self.assertEqual([m['path'] for m in res['manual']], ['.codex/config.toml'])

    def test_heuristic_fallback_without_template_hashes(self):
        self.seed_trellis_project(with_hashes=False)
        preview = self.invoke('migrate', 'trellis')
        self.assertEqual(preview['source'], 'heuristic')
        self.assertTrue(preview['warnings'])
        self.invoke('migrate', 'trellis', '--apply')
        self.assertFalse((self.repo / '.trellis/scripts').exists())
        self.assertFalse((self.repo / '.claude/hooks/session-start.py').exists())
        self.assertTrue((self.repo / '.agents/my-tool.json').is_file())
        self.assertIn('## Git Rules', (self.repo / 'AGENTS.md').read_text(encoding='utf-8'))

    def test_blockers_refuse_apply_for_active_session_broken_files_and_symlinks(self):
        self.seed_trellis_project()
        # 1. 活跃会话阻断
        session = self.write_file('.trellis/.runtime/sessions/worker.json',
                                  json.dumps({'current_task': '.trellis/tasks/12-13-demo'}))
        blocked = self.invoke('migrate', 'trellis')
        self.assertEqual(blocked['status'], 'blocked')
        self.assertTrue(any('活跃 Trellis 会话' in b for b in blocked['blockers']))
        self.invoke('migrate', 'trellis', '--apply', ok=False)
        session.unlink()

        # 2. 受管标记不配对阻断
        self.write_file('AGENTS.md', '<!-- TRELLIS:START -->\n未闭合\n')
        self.assertEqual(self.invoke('migrate', 'trellis')['status'], 'blocked')
        self.invoke('migrate', 'trellis', '--apply', ok=False)

        # 3. 混合 JSON 损坏阻断
        self.write_file('AGENTS.md', '## Git Rules\n')
        self.write_file('.claude/settings.json', '{broken')
        self.assertEqual(self.invoke('migrate', 'trellis')['status'], 'blocked')
        self.invoke('migrate', 'trellis', '--apply', ok=False)

        # 4. 符号链接阻断
        self.write_file('.claude/settings.json', '{}')
        outside = self.home / 'outside.py'
        outside.write_text('x', encoding='utf-8')
        hook = self.repo / '.claude/hooks/session-start.py'
        hook.unlink()
        try:
            hook.symlink_to(outside)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f'无法创建测试链接：{exc}')
        self.assertEqual(self.invoke('migrate', 'trellis')['status'], 'blocked')
        self.invoke('migrate', 'trellis', '--apply', ok=False)

    def test_restore_refuses_conflicts_and_updates_existing_shared_config_in_place(self):
        self.seed_trellis_project()
        existing_cfg = self.write_file('.fernflow/config.json', json.dumps({'language': 'zh-CN'}, indent=2) + '\n')
        original_cfg_bytes = existing_cfg.read_bytes()

        res = self.invoke('migrate', 'trellis', '--apply')
        self.assertEqual(res['config']['action'], 'update')
        merged = json.loads(existing_cfg.read_text(encoding='utf-8'))
        self.assertEqual(merged, {'language': 'zh-CN', 'version': 1, 'trellis': 'reuse'})

        # 迁移后手工修改 AGENTS.md，恢复应拒绝覆盖。
        agents = self.repo / 'AGENTS.md'
        after_migrate = agents.read_bytes()
        agents.write_text(agents.read_text(encoding='utf-8') + '\n- New rule\n', encoding='utf-8')
        blocked = self.invoke('migrate', 'restore')
        self.assertEqual(blocked['status'], 'blocked')
        self.assertTrue(any('AGENTS.md' in c for c in blocked['conflicts']))
        self.invoke('migrate', 'restore', '--apply', ok=False)

        # 还原 AGENTS.md 但制造同名新文件冲突，恢复仍拒绝。
        agents.write_bytes(after_migrate)
        conflict_file = self.write_file('.trellis/workflow.md', '# New file\n')
        self.invoke('migrate', 'restore', '--apply', ok=False)
        conflict_file.unlink()

        # 消除冲突后成功恢复，并把原 .fernflow/config.json 逐字节还原。
        restored = self.invoke('migrate', 'restore', '--apply')
        self.assertEqual(restored['status'], 'restored')
        self.assertEqual(existing_cfg.read_bytes(), original_cfg_bytes)
