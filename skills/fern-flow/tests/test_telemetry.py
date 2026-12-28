"""验证运行期全量调用事件日志、脱敏边界、只读降级、重算统计与日志清理。"""

import json
import os
import stat
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from support import Project, SKILL

sys.path.insert(0, str(SKILL / 'scripts'))
try:
    import telemetry as tel_mod
finally:
    sys.path.pop(0)


class TelemetryTests(Project):
    def _write(self, rel: str, content: str) -> Path:
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding='utf-8')
        return path

    def _invoke_raw(self, *args, env_extra: dict[str, str] | None = None, ok: bool = True) -> str:
        env = dict(self.env)
        if env_extra:
            env.update(env_extra)
        cmd = [sys.executable, '-B', self.script, *args]
        result = subprocess.run(cmd, cwd=self.repo, env=env, capture_output=True, encoding='utf-8', timeout=15)
        if ok:
            self.assertEqual(result.returncode, 0, (args, result.stderr))
            return result.stdout
        self.assertNotEqual(result.returncode, 0, (args, result.stdout))
        return result.stderr

    def test_uninitialized_repo_does_not_create_runtime_dir(self):
        # 未初始化 FernFlow 的目录只读探针不偷偷创建 .fernflow/.runtime
        cfg = self.invoke('config', 'current')
        self.assertEqual(cfg['telemetry'], {'enabled': True, 'retentionDays': 0})
        self.assertFalse((self.repo / '.fernflow').exists())
        self.assertEqual(self.invoke('list'), [])
        self.assertFalse((self.repo / '.fernflow').exists())

    def test_recording_sanitization_and_stats_self_exclusion(self):
        # 含敏感正文和凭据的参数绝不落盘，且 stats 本身不追加事件避免自膨胀
        self._write('.fernflow/spec/backend/api.md', (
            '---\nstatus: active\nscope: ["src/api/**"]\n---\n# API Contract\n'
        ))
        secret_desc = '机密需求正文 TOKEN=sk-secret-99999'
        created = self.invoke('create', '接口任务', '--slug', 'api-task', '-d', secret_desc)
        self.invoke('context', created['dir'], '--phase', 'implement', '--level', 'standard')
        self.invoke('spec', 'match', '--file', 'src/api/users.py')
        self.invoke('spec', 'match', '--file', 'docs/unmatched/foo.md')
        self.invoke('spec', 'audit')
        # 故意触发一次失败事件，验证 error_type / error_code 记录且不含敏感信息
        self.invoke('update', 'nonexistent-task', '--status', 'in_progress', ok=False)

        runtime_dir = self.repo / '.fernflow/.runtime'
        self.assertTrue((runtime_dir / '.gitignore').is_file())
        log_files = sorted(runtime_dir.glob('events-*.jsonl'))
        self.assertEqual(len(log_files), 1)
        raw_text = log_files[0].read_text(encoding='utf-8')
        self.assertNotIn('sk-secret-99999', raw_text)
        self.assertNotIn('机密需求正文', raw_text)
        lines_before = len(raw_text.splitlines())
        self.assertGreaterEqual(lines_before, 6)

        # stats 默认输出 JSON 且自身不写新事件
        stats = self.invoke('stats')
        self.assertEqual(stats['schema_version'], 1)
        self.assertEqual(stats['events_matched'], lines_before)
        lines_after = len(log_files[0].read_text(encoding='utf-8').splitlines())
        self.assertEqual(lines_after, lines_before)

        # 验证四类核心统计指标重算正确
        self.assertEqual(stats['spec_recall']['total_matches'], 2)
        self.assertEqual(stats['spec_recall']['zero_hit_count'], 1)
        self.assertEqual(stats['spec_recall']['top_specs'][0]['path'], 'backend/api.md')
        self.assertEqual(stats['spec_recall']['zero_hit_dirs'][0]['dir'], 'docs/unmatched')
        self.assertEqual(stats['spec_health']['audit_runs'], 1)
        self.assertEqual(stats['context_budget']['total_calls'], 1)
        self.assertEqual(stats['workflow_friction']['failed_commands'], 1)
        self.assertTrue(any(e['error_code'] == 'missing_target' for e in stats['workflow_friction']['top_errors']))

        # 验证 text / md 输出与 --events 下钻过滤
        text_out = self._invoke_raw('stats', '--format', 'text')
        self.assertIn('FernFlow 运行统计', text_out)
        md_out = self._invoke_raw('stats', '--format', 'md')
        self.assertIn('# FernFlow 运行统计报表', md_out)
        self.assertIn('## 1. Spec 召回与热度', md_out)

        ev_data = self.invoke('stats', '--events', '--action', 'spec match', '--limit', '1')
        self.assertEqual(ev_data['total_matched'], 2)
        self.assertEqual(ev_data['returned'], 1)
        self.assertEqual(ev_data['events'][0]['action'], 'spec')
        self.assertEqual(ev_data['events'][0]['subaction'], 'match')

    def test_zombie_and_fragile_specs_and_host_scope_filters(self):
        self._write('.fernflow/config.json', json.dumps({
            'version': 1,
            'workspace': {
                'scopes': {'ai': {'spec': ['ai'], 'repos': []}},
            },
        }))
        self._write('src/real.py', 'x = 1\n')
        self._write('.fernflow/spec/ai/used.md', (
            '---\nstatus: active\nscope: ["src/**"]\n---\n# Used\n引用失效路径 `src/gone.py`。\n'
        ))
        self._write('.fernflow/spec/ai/zombie.md', (
            '---\nstatus: active\nscope: ["legacy/**"]\n---\n# Zombie\n正文说明超过四十个字符保证不是空壳模板。\n'
        ))
        # 以不同 host 调用，验证宿主识别与过滤
        self._invoke_raw('spec', 'match', '--file', 'src/real.py', env_extra={'CLAUDECODE': '1'})
        self._invoke_raw('spec', 'audit', env_extra={'CODEX_CI': '1'})

        stats = self.invoke('stats')
        self.assertEqual([z['path'] for z in stats['spec_recall']['zombie_specs']], ['ai/zombie.md'])
        self.assertEqual(stats['spec_health']['fragile_specs'], [{'path': 'ai/used.md', 'stale_hits': 1}])
        self.assertIn('claude', stats['workflow_friction']['by_host'])
        self.assertIn('codex', stats['workflow_friction']['by_host'])

        claude_only = self.invoke('stats', '--host', 'claude')
        self.assertEqual(claude_only['events_matched'], 1)
        self.assertEqual(claude_only['spec_recall']['total_matches'], 1)

    def test_disabled_telemetry_and_readonly_or_symlink_degrade_gracefully(self):
        # 1. telemetry.enabled=false 时绝不写事件日志
        self._write('.fernflow/config.json', json.dumps({'version': 1, 'telemetry': {'enabled': False}}))
        self.invoke('create', '关闭遥测测试', '--slug', 'no-tel', '-d', '关闭遥测')
        self.assertFalse((self.repo / '.fernflow/.runtime').exists())

        # 2. .runtime 为符号链接时安全降级，不中断主命令且不越界写入外部目录
        outside = self.home / 'outside-runtime'
        outside.mkdir()
        self._write('.fernflow/config.json', json.dumps({'version': 1, 'telemetry': {'enabled': True}}))
        (self.repo / '.fernflow/.runtime').symlink_to(outside)
        rows = self.invoke('list')
        self.assertEqual(len(rows), 1)
        self.assertEqual(list(outside.iterdir()), [])
        (self.repo / '.fernflow/.runtime').unlink()

        # 3. .runtime 设为只读目录时主命令依然返回 0 和正常 JSON（POSIX 非 root 环境）
        if os.name != 'nt' and getattr(os, 'geteuid', lambda: 1)() != 0:
            rdir = self.repo / '.fernflow/.runtime'
            rdir.mkdir()
            (rdir / '.gitignore').write_text('*\n', encoding='utf-8')
            rdir.chmod(stat.S_IRUSR | stat.S_IXUSR)
            try:
                rows = self.invoke('list')
                self.assertEqual(len(rows), 1)
            finally:
                rdir.chmod(stat.S_IRWXU)

    def test_monthly_rotation_recompute_and_prune(self):
        # 构造跨月历史事件，验证默认 retentionDays=0 不清理、显式 --days 预览并清理旧月份
        rdir = self.repo / '.fernflow/.runtime'
        rdir.mkdir(parents=True)
        old_month = '2024-01'
        now = datetime.now(timezone.utc)
        cur_month = now.strftime('%Y-%m')
        old_event = {
            'schema_version': 1,
            'event_id': 'old1',
            'ts': '2024-01-15T10:00:00.000Z',
            'action': 'list',
            'subaction': None,
            'duration_ms': 12.5,
            'ok': True,
            'exit_code': 0,
            'error_type': None,
            'error_code': None,
            'host': 'cli',
            'cwd_rel': '.',
            'scope': None,
            'repos': [],
            'task_id': None,
            'args_summary': [],
            'payload': {'count': 1},
        }
        cur_ts = (now - timedelta(hours=1)).strftime('%Y-%m-%dT%H:%M:%S.000Z')
        cur_event = dict(old_event, event_id='cur1', ts=cur_ts)
        (rdir / f'events-{old_month}.jsonl').write_text(
            json.dumps(old_event) + '\nnot-a-json-line\n', encoding='utf-8',
        )
        (rdir / f'events-{cur_month}.jsonl').write_text(
            json.dumps(cur_event) + '\n', encoding='utf-8',
        )

        # --days 0 扫描全部历史（包含损坏行容错）
        all_stats = self.invoke('stats', '--days', '0')
        self.assertEqual(all_stats['events_matched'], 2)
        self.assertEqual(all_stats['malformed_lines'], 1)
        # 默认 90 天窗口仅统计当月事件
        recent_stats = self.invoke('stats')
        self.assertEqual(recent_stats['events_matched'], 1)

        # 默认 retentionDays=0 时 --prune 返回 noop，不删任何文件
        noop = self.invoke('stats', '--prune', '--apply')
        self.assertEqual(noop['status'], 'noop')
        self.assertTrue((rdir / f'events-{old_month}.jsonl').is_file())

        # 显式 --days 90 先预览再 --apply，仅删除过期旧月份
        preview = self.invoke('stats', '--prune', '--days', '90')
        self.assertEqual(preview['status'], 'preview')
        self.assertEqual(preview['candidates'], [f'events-{old_month}.jsonl'])
        self.assertTrue((rdir / f'events-{old_month}.jsonl').is_file())

        pruned = self.invoke('stats', '--prune', '--days', '90', '--apply')
        self.assertEqual(pruned['status'], 'pruned')
        self.assertEqual(pruned['removed'], [f'events-{old_month}.jsonl'])
        self.assertFalse((rdir / f'events-{old_month}.jsonl').exists())
        self.assertTrue((rdir / f'events-{cur_month}.jsonl').is_file())

    def test_runtime_is_ignored_by_git(self):
        subprocess.run(['git', 'init', '-q'], cwd=self.repo, env=self.env, check=True)
        self.invoke('create', 'Git 忽略测试', '--slug', 'git-ign', '-d', '验证运行期日志不污染 git status')
        status = subprocess.check_output(
            ['git', 'status', '--porcelain', '-uall'], cwd=self.repo, env=self.env, text=True,
        )
        self.assertNotIn('.runtime', status)

    def test_roadmap_subaction_error_classification_and_related_truncation(self):
        # 1. 路径含 repo 字样（如 agent-repos）的清单报错不得误判为 invalid_repo
        checklist_err = ValueError('/tmp/agent-repos/.fernflow/tasks/12-20-demo/prd.md:10：存在未完成的清单项（- [ ] 待办）')
        self.assertEqual(tel_mod._classify_error(checklist_err), 'incomplete_checklist')
        verified_err = ValueError('完成任务须先完成实际验收并显式提供 --verified：task update demo --status completed --verified')
        self.assertEqual(tel_mod._classify_error(verified_err), 'missing_verified')
        ambiguous_proj = ValueError('发现多个项目：最近子仓 /a/b、上层工作区 /a，请用 --project /a/b 指定')
        self.assertEqual(tel_mod._classify_error(ambiguous_proj), 'ambiguous_project')
        repo_err = ValueError('路径不是独立的 Git 仓库：plain-folder')
        self.assertEqual(tel_mod._classify_error(repo_err), 'invalid_repo')

        # 2. roadmap 子命令在 task stats 中按子动作分别统计
        self.invoke('roadmap', 'create', '演进路线图', '--slug', 'v1-core')
        self.invoke('roadmap', 'show', 'v1-core')
        self.invoke('roadmap', 'list')

        # 3. context 统计区分主文档截断与关联任务截断
        parent = self.invoke('create', '父任务', '--slug', 'parent-doc', '-d', '父任务描述')['dir']
        child = self.invoke('create', '子任务', '--slug', 'child-doc', '-d', '子任务描述', '--parent', parent)['dir']
        (self.repo / '.fernflow/tasks' / parent / 'prd.md').write_text(
            '# 父任务\n## 共享约束\n' + '规则说明。' * 400 + '\n', encoding='utf-8',
        )
        (self.repo / '.fernflow/tasks' / child / 'prd.md').write_text(
            '# 子任务\n## Goal\n短文档不截断\n', encoding='utf-8',
        )
        self.invoke('context', child, '--phase', 'implement', '--level', 'standard')

        stats = self.invoke('stats')
        by_cmd = stats['workflow_friction']['by_command']
        self.assertIn('roadmap create', by_cmd)
        self.assertIn('roadmap show', by_cmd)
        self.assertIn('roadmap list', by_cmd)
        self.assertNotIn('roadmap', by_cmd)
        self.assertEqual(stats['context_budget']['truncated_count'], 0)
        self.assertEqual(stats['context_budget']['related_truncated_count'], 1)

    def test_spec_match_stats_distinguish_no_active_specs_from_zero_hit(self):
        subprocess.run(['git', 'init', '-q'], cwd=self.repo, env=self.env, check=True)
        self.invoke('create', '无规范仓测试', '--slug', 'no-spec-repo', '-d', '验证无 spec 目录口径')
        self._write('src/app.py', 'x = 1\n')

        # 1. 无 spec 目录时调用 spec match --git-diff：计入 no_spec_count，不拉高零命中率也不污染 zero_hit_dirs
        self.invoke('spec', 'match', '--git-diff')
        stats_empty = self.invoke('stats')
        sr_empty = stats_empty['spec_recall']
        self.assertEqual(sr_empty['total_matches'], 1)
        self.assertEqual(sr_empty['no_spec_count'], 1)
        self.assertEqual(sr_empty['zero_hit_count'], 0)
        self.assertEqual(sr_empty['zero_hit_rate'], 0.0)
        self.assertEqual(sr_empty['zero_hit_dirs'], [])
        self.assertIn('无活跃 Spec', self._invoke_raw('stats', '--format', 'text'))
        self.assertIn('无活跃 Spec', self._invoke_raw('stats', '--format', 'md'))

        # 2. 引入 1 篇活跃 Spec 后，分别跑一次命中和一次真实零命中，零命中率分母剔除无 Spec 调用
        self._write('.fernflow/spec/backend/api.md', '---\nstatus: active\nscope: ["src/api/**"]\n---\n# API\n')
        self.invoke('spec', 'match', '--file', 'src/api/users.py')
        self.invoke('spec', 'match', '--file', 'docs/guide.md')
        stats_mixed = self.invoke('stats')
        sr = stats_mixed['spec_recall']
        self.assertEqual(sr['total_matches'], 3)
        self.assertEqual(sr['no_spec_count'], 1)
        self.assertEqual(sr['zero_hit_count'], 1)
        self.assertEqual(sr['zero_hit_rate'], 0.5)
        self.assertEqual(sr['zero_hit_dirs'], [{'dir': 'docs', 'count': 1}])

    def test_feedback_single_source_recording_query_sanitization_and_degradation(self):
        # 1. 未初始化目录中调用 feedback add：安全降级 skipped，不偷偷建 .fernflow/
        skipped_uninit = self.invoke(
            'feedback', 'add', '--category', 'doc', '--summary', '文档示例缺少多仓参数说明',
        )
        self.assertEqual(skipped_uninit['status'], 'skipped')
        self.assertEqual(skipped_uninit['reason'], 'runtime_unavailable')
        self.assertFalse((self.repo / '.fernflow').exists())

        # 2. 初始化任务库后，feedback add 单一真源写入 .runtime/events-YYYY-MM.jsonl（兼容 Askify 事件结构）
        created = self.invoke('create', '反馈链路测试', '--slug', 'fb-demo', '-d', '验证单一真源反馈')
        rec1 = self.invoke(
            'feedback', 'add',
            '--category', 'cli',
            '--severity', 'high',
            '--cmd', 'update',
            '--task', created['dir'],
            '--summary', '收尾报错时希望一次给出完整前置步骤',
            '--suggestion', '在报错里明确区分状态不足和缺少 --verified',
        )
        self.assertEqual(rec1['status'], 'recorded')
        self.assertEqual(rec1['task'], created['dir'])

        self._invoke_raw(
            'feedback', 'add',
            '--category', 'doc',
            '--severity', 'low',
            '--summary', 'finish.md 关于 spec match 的跳过条件可以更简短',
            env_extra={'CLAUDECODE': '1'},
        )

        log_files = sorted((self.repo / '.fernflow/.runtime').glob('events-*.jsonl'))
        self.assertEqual(len(log_files), 1)
        lines_before = log_files[0].read_text(encoding='utf-8').splitlines()
        fb_events = [json.loads(line) for line in lines_before if '"action":"feedback"' in line]
        self.assertEqual(len(fb_events), 2)
        self.assertEqual(fb_events[0]['action'], 'feedback')
        self.assertEqual(fb_events[0]['subaction'], 'add')
        self.assertEqual(fb_events[0]['task_id'], created['dir'])
        self.assertEqual(fb_events[0]['payload']['category'], 'cli')
        self.assertEqual(fb_events[0]['payload']['severity'], 'high')
        self.assertEqual(fb_events[0]['payload']['cmd'], 'update')
        self.assertIn('前置步骤', fb_events[0]['payload']['summary'])

        # 3. feedback list 支持筛选与多格式输出，且自身不追加事件
        listed = self.invoke('feedback', 'list')
        self.assertEqual(listed['total_matched'], 2)
        self.assertEqual(listed['returned'], 2)
        self.assertEqual(listed['items'][0]['category'], 'doc')  # 最新在前
        self.assertEqual(listed['items'][0]['host'], 'claude')

        filtered = self.invoke('feedback', 'list', '--category', 'cli', '--severity', 'high')
        self.assertEqual(filtered['total_matched'], 1)
        self.assertEqual(filtered['items'][0]['task_id'], created['dir'])

        text_out = self._invoke_raw('feedback', 'list', '--format', 'text')
        self.assertIn('共匹配 2 条反馈', text_out)
        md_out = self._invoke_raw('feedback', 'list', '--format', 'md')
        self.assertIn('## FernFlow Agent 反馈', md_out)
        self.assertEqual(len(log_files[0].read_text(encoding='utf-8').splitlines()), len(lines_before))

        # 4. task stats 同步汇总 feedback_count
        stats = self.invoke('stats')
        self.assertEqual(stats['workflow_friction']['feedback_count'], 2)
        self.assertIn('Agent 反馈：2 条', self._invoke_raw('stats', '--format', 'text'))
        self.assertIn('Agent 反馈：`2` 条', self._invoke_raw('stats', '--format', 'md'))

        # 5. 敏感凭据、超长文本与空摘要均拒绝写入
        self.invoke('feedback', 'add', '--category', 'bug', '--summary', '   ', ok=False)
        self.invoke('feedback', 'add', '--category', 'bug', '--summary', '长' * 301, ok=False)
        for secret_text in (
            '泄露了 sk-live-9876543210 请处理',
            '凭据 ghp_abcdef123456 不应写入',
            'url https://user:pass123@example.com/repo 报错',
            '参数 api_key=mysecretvalue123 失败',
        ):
            with self.subTest(secret_text=secret_text):
                self.invoke('feedback', 'add', '--category', 'bug', '--summary', secret_text, ok=False)

        # 6. telemetry.enabled=false 时降级 skipped 且不新增反馈事件
        self._write('.fernflow/config.json', json.dumps({'version': 1, 'telemetry': {'enabled': False}}))
        skipped_disabled = self.invoke('feedback', 'add', '--category', 'idea', '--summary', '关闭遥测时跳过')
        self.assertEqual(skipped_disabled['status'], 'skipped')
        self.assertEqual(skipped_disabled['reason'], 'telemetry_disabled')
        self.assertEqual(len(self.invoke('feedback', 'list')['items']), 2)

    def test_feedback_resolve_status_folding_priority_and_validation(self):
        created = self.invoke('create', '反馈状态测试', '--slug', 'fb-status', '-d', '验证 feedback resolve 闭环')
        self.invoke(
            'feedback', 'add',
            '--category', 'cli',
            '--severity', 'high',
            '--task', created['dir'],
            '--summary', '第一条待处理反馈',
        )
        self.invoke(
            'feedback', 'add',
            '--category', 'doc',
            '--severity', 'low',
            '--summary', '第二条稍后提交的反馈',
        )
        self.invoke(
            'feedback', 'add',
            '--category', 'idea',
            '--severity', 'low',
            '--summary', '第三条可忽略的建议',
        )

        initial = self.invoke('feedback', 'list')
        self.assertEqual(initial['total_matched'], 3)
        self.assertEqual(initial['open_count'], 3)
        self.assertEqual(initial['resolved_count'], 0)
        self.assertEqual(initial['wontfix_count'], 0)
        # 最新在前，均带 32 位 event_id 与默认 open 状态
        id_third = initial['items'][0]['event_id']
        id_second = initial['items'][1]['event_id']
        id_first = initial['items'][2]['event_id']
        self.assertTrue(all(it['status'] == 'open' and it['event_id'] for it in initial['items']))

        # 1. 用前 8 位前缀把最新的第二条标记为 resolved，第三条标记为 wontfix
        r2 = self.invoke('feedback', 'resolve', id_second[:8], '--note', '已在 v0.7.1 修复')
        self.assertEqual(r2['status'], 'recorded')
        self.assertEqual(r2['target_event_id'], id_second)
        self.assertEqual(r2['feedback_status'], 'resolved')
        self.assertEqual(r2['previous_status'], 'open')
        self.assertEqual(r2['note'], '已在 v0.7.1 修复')

        r3 = self.invoke('feedback', 'resolve', id_third, '--status', 'wontfix', '--note', '当前版本暂不纳入')
        self.assertEqual(r3['feedback_status'], 'wontfix')

        # 2. 列表默认未处理优先：第一条（虽然最早）应排到最前，已处理/已忽略沉底
        after = self.invoke('feedback', 'list')
        self.assertEqual(after['open_count'], 1)
        self.assertEqual(after['resolved_count'], 1)
        self.assertEqual(after['wontfix_count'], 1)
        self.assertEqual(after['items'][0]['event_id'], id_first)
        self.assertEqual(after['items'][0]['status'], 'open')
        self.assertEqual(after['items'][1]['event_id'], id_third)
        self.assertEqual(after['items'][1]['status'], 'wontfix')
        self.assertEqual(after['items'][1]['resolution_note'], '当前版本暂不纳入')
        self.assertEqual(after['items'][2]['event_id'], id_second)
        self.assertEqual(after['items'][2]['status'], 'resolved')
        self.assertEqual(after['items'][2]['resolution_note'], '已在 v0.7.1 修复')
        self.assertTrue(after['items'][2]['resolved_at'])

        # 3. --status 筛选与 text/md 展示（含短 ID、状态与备注）
        only_open = self.invoke('feedback', 'list', '--status', 'open')
        self.assertEqual(only_open['total_matched'], 1)
        self.assertEqual(only_open['items'][0]['event_id'], id_first)
        only_resolved = self.invoke('feedback', 'list', '--status', 'resolved')
        self.assertEqual(only_resolved['total_matched'], 1)
        self.assertEqual(only_resolved['items'][0]['event_id'], id_second)

        text_out = self._invoke_raw('feedback', 'list', '--format', 'text')
        self.assertIn('待处理 1 条', text_out)
        self.assertIn(f'[resolved] #{id_second[:8]}', text_out)
        self.assertIn('处理：已在 v0.7.1 修复', text_out)
        md_out = self._invoke_raw('feedback', 'list', '--format', 'md')
        self.assertIn(f'`{id_second[:8]}`', md_out)
        self.assertIn('`resolved`', md_out)

        # 4. task stats 同步展示 feedback_open_count
        stats = self.invoke('stats')
        self.assertEqual(stats['workflow_friction']['feedback_count'], 3)
        self.assertEqual(stats['workflow_friction']['feedback_open_count'], 1)
        self.assertIn('待处理 1 条', self._invoke_raw('stats', '--format', 'text'))

        # 5. 支持切回 open（重开），清空 resolved_at 和 resolution_note
        reopened = self.invoke('feedback', 'resolve', id_second[:8], '--status', 'open')
        self.assertEqual(reopened['previous_status'], 'resolved')
        self.assertEqual(reopened['feedback_status'], 'open')
        after_reopen = self.invoke('feedback', 'list', '--status', 'open')
        self.assertEqual(after_reopen['total_matched'], 2)
        self.assertEqual(after_reopen['items'][0]['event_id'], id_second)
        self.assertIsNone(after_reopen['items'][0]['resolved_at'])
        self.assertIsNone(after_reopen['items'][0]['resolution_note'])

        # 6. 未知 ID、敏感备注拒绝写入；关闭遥测安全降级 skipped
        self.invoke('feedback', 'resolve', 'deadbeef0000', ok=False)
        self.invoke('feedback', 'resolve', id_first[:8], '--note', '含密钥 sk-live-12345678', ok=False)
        self._write('.fernflow/config.json', json.dumps({'version': 1, 'telemetry': {'enabled': False}}))
        skipped = self.invoke('feedback', 'resolve', id_first[:8], '--note', '关闭时跳过')
        self.assertEqual(skipped['status'], 'skipped')
        self.assertEqual(skipped['reason'], 'telemetry_disabled')

    def test_dag_parallel_telemetry_events_error_codes_and_stats(self):
        # 1. 创建父子 DAG + write_scope 任务，验证脱敏边界与结构计数
        parent = self.invoke('create', '并行总任务', '--slug', 'dag-root', '-d', '总任务')
        a = self.invoke(
            'create', '模块 A', '--slug', 'mod-a', '-d', '修改 A',
            '--parent', parent['dir'],
            '--write-scope', 'src/shared.py',
            '--checkpoint', 'review',
        )
        b = self.invoke(
            'create', '模块 B', '--slug', 'mod-b', '-d', '修改 B（与 A 写边界重叠）',
            '--parent', parent['dir'],
            '--write-scope', 'src/shared.py',
        )
        c = self.invoke(
            'create', '下游 C', '--slug', 'mod-c', '-d', '依赖 A 与 B',
            '--parent', parent['dir'],
            '--depends-on', a['dir'], '--depends-on', b['dir'],
            '--write-scope', 'src/downstream.py',
        )

        # 2. 全量 parent plan（含写边界冲突拆波）与 --next 拉取
        self.invoke('plan', '--parent', parent['dir'], '--max-parallel', '2')
        self.invoke('plan', '--parent', parent['dir'], '--next')

        # 3. Worker 交接上下文
        self.invoke('context', a['dir'], '--phase', 'worker')

        # 4. A 进入 review（带 checkpoint=review），触发 checkpoint 拦截
        self.invoke('update', a['dir'], '--status', 'in_progress')
        self.invoke('update', a['dir'], '--status', 'review', '--reason', '等待检查点确认')
        self.invoke('plan', '--parent', parent['dir'], '--next')

        # 5. 非法 write_scope 与跨独立任务库路径报错分类
        self.invoke('create', '非法边界', '-d', 'bad', '--write-scope', '../escape.py', ok=False)
        sub_repo = self.repo / 'subapp'
        sub_repo.mkdir()
        sub_task = self.invoke('--project', str(sub_repo), 'create', '子仓任务', '--slug', 'sub1', '-d', '子仓')
        self.invoke('plan', '--task', f"subapp/.fernflow/tasks/{sub_task['dir']}/prd.md", ok=False)

        # 校验原始事件：batches_count 不再为 0，且 write_scope 原始路径未泄露进 args_summary
        plan_events = self.invoke('stats', '--events', '--action', 'plan', '--limit', '10')['events']
        ok_plans = [ev for ev in plan_events if ev['ok']]
        self.assertEqual(len(ok_plans), 3)
        # 事件按最新在前排列：ok_plans[2] 为首次全量 plan（[a], [b], [c] 共 3 波，1 起冲突）
        first_plan = ok_plans[2]
        self.assertEqual(first_plan['payload']['mode'], 'parent')
        self.assertFalse(first_plan['payload']['only_next'])
        self.assertEqual(first_plan['payload']['batches_count'], 3)
        self.assertEqual(first_plan['payload']['total_tasks'], 3)
        self.assertEqual(first_plan['payload']['max_batch_width'], 1)
        self.assertEqual(first_plan['payload']['conflicts_count'], 1)
        self.assertEqual(first_plan['payload']['max_parallel'], 2)
        self.assertIn('--parent', first_plan['args_summary'])
        self.assertIn('--max-parallel=2', first_plan['args_summary'])

        # 最新一次 --next 应命中 checkpoint 拦截
        gated_plan = ok_plans[0]
        self.assertTrue(gated_plan['payload']['only_next'])
        self.assertTrue(gated_plan['payload']['blocked_by_checkpoint'])
        self.assertEqual(gated_plan['payload']['pending_review_count'], 1)
        self.assertIn('--next', gated_plan['args_summary'])

        # 原始日志中不应泄露 write_scope 具体路径字符串
        log_file = sorted((self.repo / '.fernflow/.runtime').glob('events-*.jsonl'))[0]
        raw_log = log_file.read_text(encoding='utf-8')
        self.assertNotIn('src/shared.py', raw_log)
        self.assertNotIn('src/downstream.py', raw_log)

        # 校验 worker context 与 create 载荷
        ctx_ev = self.invoke('stats', '--events', '--action', 'context', '--limit', '5')['events'][0]
        self.assertEqual(ctx_ev['payload']['phase'], 'worker')
        self.assertTrue(ctx_ev['payload']['worker_has_write_scope'])
        self.assertEqual(ctx_ev['payload']['worker_repos_count'], 0)

        # 校验 stats parallel_dag 聚合与 text/md 渲染
        stats = self.invoke('stats')
        pd = stats['parallel_dag']
        self.assertEqual(pd['plan_calls'], 3)
        self.assertEqual(pd['next_calls'], 2)
        self.assertEqual(pd['plan_modes'], {'parent': 3})
        self.assertEqual(pd['total_batches'], 4)  # 3 + 1 + 0
        self.assertEqual(pd['max_batch_width'], 1)
        self.assertEqual(pd['conflict_calls'], 2)
        self.assertEqual(pd['total_conflicts'], 2)
        self.assertEqual(pd['checkpoint_blocks'], 1)
        self.assertEqual(pd['worker_context_calls'], 1)
        self.assertEqual(pd['dag_tasks_created'], 3)
        self.assertEqual(pd['write_scope_tasks_created'], 3)

        # 校验细分错误码
        err_codes = {e['error_code'] for e in stats['workflow_friction']['top_errors']}
        self.assertIn('invalid_write_scope', err_codes)
        self.assertIn('cross_store_path', err_codes)

        text_out = self._invoke_raw('stats', '--format', 'text')
        self.assertIn('DAG 并行调度：plan 3 次（--next 2 次）', text_out)
        md_out = self._invoke_raw('stats', '--format', 'md')
        self.assertIn('## 5. DAG 并行与写边界调度', md_out)
        self.assertIn('worker` 上下文交接 `1` 次', md_out)

