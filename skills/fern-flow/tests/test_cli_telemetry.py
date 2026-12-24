"""双轨遥测测试：验证 cli-telemetry 跨工具轨道与 .fernflow/.runtime 领域轨道互不干扰。"""

import json
import sys
from pathlib import Path

from support import Project, SKILL

sys.path.insert(0, str(SKILL / 'scripts'))
import cli_telemetry  # noqa: E402


class DualTrackCliTelemetryTest(Project):
    def test_dual_track_writes_domain_and_cli_telemetry_without_interference(self):
        self.env['CLAUDECODE'] = '1'
        self.env['AGENT_CLI_MODEL'] = 'claude-opus-4-7'

        created = self.invoke('create', '双轨测试任务', '--slug', 'demo-task', '-d', '验证双轨遥测')
        listed = self.invoke('list')
        self.assertEqual(len(listed), 1)
        self.invoke('context', created['dir'], '--level', 'brief', '--phase', 'implement')

        # 轨道 A：项目内 .fernflow/.runtime/events-*.jsonl 保持完整
        domain_files = list((self.repo / '.fernflow' / '.runtime').glob('events-*.jsonl'))
        self.assertEqual(len(domain_files), 1)
        domain_events = [
            json.loads(line)
            for line in domain_files[0].read_text(encoding='utf-8').splitlines()
            if line.strip()
        ]
        self.assertEqual([e['action'] for e in domain_events], ['create', 'list', 'context'])

        # 轨道 B：本机用户态 ~/.local/state/fern-flow/telemetry/events-*.jsonl + dashboard.json
        cli_dir = cli_telemetry.app_telemetry_dir('fern-flow', env=self.env)
        cli_files = list(cli_dir.glob('events-*.jsonl'))
        self.assertEqual(len(cli_files), 1)
        cli_events = [
            json.loads(line)
            for line in cli_files[0].read_text(encoding='utf-8').splitlines()
            if line.strip()
        ]
        self.assertEqual([e['cmd'] for e in cli_events], ['create', 'list', 'context'])
        for ev in cli_events:
            self.assertEqual(ev['schema'], 1)
            self.assertEqual(ev['app'], 'fern-flow')
            self.assertEqual(ev['caller']['harness'], 'claude')
            self.assertEqual(ev['caller']['model'], 'claude-opus-4-7')
            self.assertGreater(ev['stdout_bytes'], 0)
            self.assertGreater(ev['estimated_tokens'], 0)

        self.assertEqual(cli_events[1]['extra']['item_count'], 1)
        self.assertEqual(cli_events[2]['extra']['level'], 'brief')
        self.assertEqual(cli_events[2]['extra']['phase'], 'implement')
        self.assertTrue((cli_dir / 'dashboard.json').is_file())

    def test_opt_out_and_custom_dir_auto_registry(self):
        # 1. --no-telemetry 禁止轨道 B 写入
        self.invoke('--no-telemetry', 'list')
        default_dir = cli_telemetry.app_telemetry_dir('fern-flow', env=self.env)
        self.assertFalse(default_dir.exists())

        # 2. DO_NOT_TRACK=1 禁止轨道 B 写入
        self.env['DO_NOT_TRACK'] = '1'
        self.invoke('list')
        self.assertFalse(default_dir.exists())

        # 3. FERN_FLOW_TELEMETRY_DIR 自定义目录写入并自动登记到 registry.json
        del self.env['DO_NOT_TRACK']
        custom_dir = self.home / 'custom-ff-telemetry'
        self.env['FERN_FLOW_TELEMETRY_DIR'] = str(custom_dir)
        self.invoke('list')
        self.assertEqual(len(list(custom_dir.glob('events-*.jsonl'))), 1)
        reg_file = cli_telemetry.registry_path(env=self.env)
        self.assertTrue(reg_file.is_file())
        reg = json.loads(reg_file.read_text(encoding='utf-8'))
        self.assertEqual(reg['apps']['fern-flow']['dir'], str(custom_dir.resolve()))

    def test_app_version_classified_error_workspace_hash_and_broken_pipe(self):
        from unittest import mock
        import task as task_cli

        # 1. 成功与失败事件均记录 app_version、workspace_hash 与细分 error_kind
        created = self.invoke('create', '遥测校验', '--slug', 'tel-check', '-d', '验证版本与错误码')
        self.invoke('update', created['dir'], '--status', 'completed', ok=False)
        self.invoke('update', 'nonexistent-task', '--status', 'in_progress', ok=False)

        cli_dir = cli_telemetry.app_telemetry_dir('fern-flow', env=self.env)
        cli_files = sorted(cli_dir.glob('events-*.jsonl'))
        self.assertEqual(len(cli_files), 1)
        events = [
            json.loads(line)
            for line in cli_files[0].read_text(encoding='utf-8').splitlines()
            if line.strip()
        ]
        self.assertEqual(len(events), 3)
        for ev in events:
            self.assertTrue(ev.get('app_version'), ev)
            self.assertTrue(ev.get('workspace_hash'), ev)
        self.assertEqual(events[1]['error_kind'], 'invalid_status')
        self.assertEqual(events[2]['error_kind'], 'missing_target')

        # 2. BrokenPipeError 静默退出返回 0，不记为失败事件
        parsed = task_cli.parser().parse_args(['--project', str(self.repo), 'list'])
        with mock.patch.dict('os.environ', self.env, clear=True):
            with mock.patch('builtins.print', side_effect=BrokenPipeError):
                rc = task_cli.main(parsed)
        self.assertEqual(rc, 0)
        events_after = [
            json.loads(line)
            for line in cli_files[0].read_text(encoding='utf-8').splitlines()
            if line.strip()
        ]
        self.assertEqual(events_after[-1]['cmd'], 'list')
        self.assertEqual(events_after[-1]['exit_code'], 0)
        self.assertNotIn('error_kind', events_after[-1])
