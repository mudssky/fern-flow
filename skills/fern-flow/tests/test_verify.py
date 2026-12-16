"""验证 FernFlow 本地验证门禁、业务代码指纹防过期与远端 CI 等待机制。"""

import json
import os
import stat
import subprocess
import sys
from pathlib import Path

from support import Project


class VerifyGateTests(Project):
    def _init_git(self):
        subprocess.run(['git', 'init'], cwd=self.repo, env=self.env, check=True, capture_output=True)
        subprocess.run(['git', 'config', 'user.name', 'Test'], cwd=self.repo, env=self.env, check=True)
        subprocess.run(['git', 'config', 'user.email', 'test@example.com'], cwd=self.repo, env=self.env, check=True)
        (self.repo / 'app.py').write_text('print("v1")\n', encoding='utf-8')
        subprocess.run(['git', 'add', 'app.py'], cwd=self.repo, env=self.env, check=True)
        subprocess.run(['git', 'commit', '-m', 'init'], cwd=self.repo, env=self.env, check=True, capture_output=True)

    def _put_config(self, data: dict):
        cfg_path = self.repo / '.fernflow/config.json'
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        cfg_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')

    def _install_fake_gh(self, script_body: str) -> Path:
        bindir = self.home / 'fake-bin'
        bindir.mkdir(exist_ok=True)
        gh = bindir / 'gh'
        gh.write_text(f'#!{sys.executable}\n{script_body}', encoding='utf-8')
        gh.chmod(stat.S_IRWXU)
        self.env['PATH'] = str(bindir) + os.pathsep + self.env.get('PATH', '')
        return gh

    def test_unconfigured_project_stays_backward_compatible(self):
        created = self.invoke('create', '兼容旧项目', '-d', '未配置 verify 时可直接完成')
        self.invoke('update', created['dir'], '--status', 'in_progress')
        res = self.invoke('verify', created['dir'])
        self.assertEqual(res['status'], 'unconfigured')
        self.assertTrue(res['passed'])
        done = self.invoke('update', created['dir'], '--status', 'completed', '--verified')
        self.assertEqual(done['status'], 'completed')

    def test_local_verify_staleness_gate_and_task_doc_exemption(self):
        self._init_git()
        self._put_config({
            'version': 1,
            'verify': {
                'commands': {
                    'unit': f'{sys.executable} -c "print(\'unit-ok\')"',
                    'optional': {
                        'cmd': f'{sys.executable} -c "print(\'opt-ok\')"',
                        'required': False,
                    },
                },
            },
        })
        created = self.invoke('create', '门禁测试', '-d', '验证防过期')
        tid = created['dir']
        self.invoke('update', tid, '--status', 'in_progress')

        # 未跑 verify 前拒绝完成
        err = self.invoke('update', tid, '--status', 'completed', '--verified', ok=False)
        self.assertIn('task verify', err)

        # dry-run 不生成 verify.json
        dry = self.invoke('verify', tid, '--dry-run')
        self.assertEqual(dry['status'], 'dry_run')
        self.assertEqual([c['name'] for c in dry['planned']], ['unit'])
        self.assertFalse((Path(created['path']) / 'verify.json').exists())

        # 仅跑非必跑项仍缺少必跑命令
        self.invoke('verify', tid, '--only', 'optional')
        err = self.invoke('update', tid, '--status', 'completed', '--verified', ok=False)
        self.assertIn('必跑命令', err)

        # 跑必跑项通过
        passed = self.invoke('verify', tid)
        self.assertEqual(passed['status'], 'passed')
        self.assertTrue(passed['passed'])
        self.assertTrue(passed['required_covered'])

        # 修改业务文件导致验证证据过期
        (self.repo / 'app.py').write_text('print("v2")\n', encoding='utf-8')
        err = self.invoke('update', tid, '--status', 'completed', '--verified', ok=False)
        self.assertIn('已过期', err)

        # 重跑 verify 通过后，再编辑任务目录内 prd.md 不会误报过期
        self.invoke('verify', tid, '--all')
        prd = Path(created['path']) / 'prd.md'
        prd.write_text(prd.read_text(encoding='utf-8') + '\n- [x] 已实测通过\n', encoding='utf-8')
        done = self.invoke('update', tid, '--status', 'completed', '--verified')
        self.assertEqual(done['status'], 'completed')

    def test_verify_failure_timeout_and_explicit_waiver(self):
        self._init_git()
        self._put_config({
            'version': 1,
            'verify': {
                'commands': {
                    'fail': f'{sys.executable} -c "import sys; print(\'boom\', file=sys.stderr); sys.exit(2)"',
                    'slow': {
                        'cmd': f'{sys.executable} -c "import time; time.sleep(5)"',
                        'timeout': 0.2,
                        'required': False,
                    },
                },
            },
        })
        created = self.invoke('create', '失败与超时', '-d', '校验失败证据和显式豁免')
        tid = created['dir']
        self.invoke('update', tid, '--status', 'in_progress')

        failed = self.invoke('verify', tid)
        self.assertEqual(failed['status'], 'failed')
        self.assertFalse(failed['passed'])
        self.assertIn('boom', failed['results'][0]['stderr_tail'])
        self.invoke('update', tid, '--status', 'completed', '--verified', ok=False)

        timed = self.invoke('verify', tid, '--only', 'slow')
        self.assertEqual(timed['status'], 'timeout')
        self.assertTrue(timed['results'][0]['timed_out'])

        # 用户显式授权豁免可完成并落盘记录
        done = self.invoke('update', tid, '--status', 'completed', '--verified',
                           '--waive-verify', '用户授权跳过外部依赖测试')
        self.assertEqual(done['status'], 'completed')
        task_json = json.loads((Path(created['path']) / 'task.json').read_text(encoding='utf-8'))
        self.assertEqual(task_json['meta']['fernflow']['verify_waiver']['reason'], '用户授权跳过外部依赖测试')

    def test_ci_command_provider_pass_fail_timeout_and_required_gate(self):
        self._init_git()
        self._put_config({
            'version': 1,
            'verify': {
                'ci': {
                    'mode': 'required',
                    'provider': 'command',
                    'command': f'{sys.executable} -c "import os; assert len(os.environ[\'FERNFLOW_CI_SHA\']) == 40; print(os.environ[\'FERNFLOW_CI_SHA\'])"',
                    'timeoutSeconds': 10,
                },
            },
        })
        created = self.invoke('create', 'CI 门禁', '-d', '测试 command provider')
        tid = created['dir']
        self.invoke('update', tid, '--status', 'in_progress')

        # required CI 未运行前拒绝完成
        err = self.invoke('update', tid, '--status', 'completed', '--verified', ok=False)
        self.assertIn('verify.ci.mode=required', err)

        ci_res = self.invoke('verify', tid, '--ci')
        self.assertEqual(ci_res['status'], 'passed')
        self.assertTrue(ci_res['passed'])
        self.assertEqual(ci_res['provider'], 'command')

        done = self.invoke('update', tid, '--status', 'completed', '--verified')
        self.assertEqual(done['status'], 'completed')

        # 失败与超时场景
        self._put_config({
            'version': 1,
            'verify': {
                'ci': {
                    'mode': 'watch',
                    'provider': 'command',
                    'command': f'{sys.executable} -c "import sys; sys.stderr.write(\'ci-err\'); sys.exit(1)"',
                    'timeoutSeconds': 5,
                },
            },
        })
        fail_res = self.invoke('verify', '--ci')
        self.assertEqual(fail_res['status'], 'failed')
        self.assertIn('ci-err', fail_res['stderr_tail'])

        self._put_config({
            'version': 1,
            'verify': {
                'ci': {
                    'mode': 'watch',
                    'provider': 'command',
                    'command': f'{sys.executable} -c "import time; time.sleep(5)"',
                    'timeoutSeconds': 0.2,
                },
            },
        })
        timeout_res = self.invoke('verify', '--ci')
        self.assertEqual(timeout_res['status'], 'timeout')
        self.assertFalse(timeout_res['passed'])

    def test_ci_github_provider_pass_fail_no_runs_and_waiting_approval(self):
        self._init_git()
        subprocess.run(['git', 'remote', 'add', 'origin', 'https://github.com/example/demo.git'],
                       cwd=self.repo, env=self.env, check=True)
        self._put_config({
            'version': 1,
            'verify': {
                'ci': {
                    'mode': 'watch',
                    'provider': 'auto',
                    'timeoutSeconds': 5,
                    'startupGraceSeconds': 0.2,
                },
            },
        })
        self.env['FERNFLOW_CI_POLL_INTERVAL'] = '0.05'

        # 1) in_progress -> completed/success
        state_file = self.home / 'gh-state.txt'
        self._install_fake_gh(f"""
import json, pathlib, sys
args = sys.argv[1:]
state = pathlib.Path({str(state_file)!r})
count = int(state.read_text()) if state.exists() else 0
if args[:2] == ['run', 'list']:
    count += 1
    state.write_text(str(count))
    if count == 1:
        print(json.dumps([{{'databaseId': 101, 'name': 'CI', 'status': 'in_progress', 'conclusion': '', 'url': 'https://github.com/example/demo/actions/runs/101', 'workflowName': 'CI'}}]))
    else:
        print(json.dumps([{{'databaseId': 101, 'name': 'CI', 'status': 'completed', 'conclusion': 'success', 'url': 'https://github.com/example/demo/actions/runs/101', 'workflowName': 'CI'}}]))
""")
        ok_res = self.invoke('verify', '--ci')
        self.assertEqual(ok_res['provider'], 'github')
        self.assertEqual(ok_res['status'], 'passed')
        self.assertTrue(ok_res['passed'])

        # 2) failed run grabs --log-failed
        self._install_fake_gh("""
import json, sys
args = sys.argv[1:]
if args[:2] == ['run', 'list']:
    print(json.dumps([{'databaseId': 202, 'name': 'CI', 'status': 'completed', 'conclusion': 'failure', 'url': 'https://github.com/example/demo/actions/runs/202', 'workflowName': 'CI'}]))
elif args[:2] == ['run', 'view']:
    print('AssertionError: expected 1 == 2')
""")
        fail_res = self.invoke('verify', '--ci')
        self.assertEqual(fail_res['status'], 'failed')
        self.assertFalse(fail_res['passed'])
        self.assertIn('AssertionError', fail_res['runs'][0]['failed_log_tail'])

        # 3) no runs within startupGraceSeconds
        self._install_fake_gh("""
import sys
if sys.argv[1:3] == ['run', 'list']:
    print('[]')
""")
        no_runs = self.invoke('verify', '--ci')
        self.assertEqual(no_runs['status'], 'no_runs')
        self.assertTrue(no_runs['passed'])

        # 4) waiting for manual approval stops immediately
        self._install_fake_gh("""
import json, sys
if sys.argv[1:3] == ['run', 'list']:
    print(json.dumps([{'databaseId': 303, 'name': 'Deploy', 'status': 'waiting', 'conclusion': '', 'url': 'https://github.com/example/demo/actions/runs/303', 'workflowName': 'Deploy'}]))
""")
        waiting = self.invoke('verify', '--ci')
        self.assertEqual(waiting['status'], 'waiting_approval')
        self.assertFalse(waiting['passed'])

    def test_verify_config_validation_rejects_invalid_values(self):
        for bad in (
            {'verify': {'unknown': 1}},
            {'verify': {'gate': 'yes'}},
            {'verify': {'commands': {'bad name!': 'echo 1'}}},
            {'verify': {'commands': {'unit': {'cmd': 'echo 1', 'cwd': '../outside'}}}},
            {'verify': {'ci': {'mode': 'invalid'}}},
            {'verify': {'ci': {'provider': 'command'}}},
            {'verify': {'ci': {'events': ['invalid']}}},
            {'verify': {'ci': {'maxFixRounds': -1}}},
        ):
            with self.subTest(bad=bad):
                self._put_config({'version': 1, **bad})
                self.invoke('config', 'current', ok=False)
