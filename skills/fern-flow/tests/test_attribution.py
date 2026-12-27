"""验证模型署名探针（Claude Code / Codex / Pi / OMP / 环境变量）与 Git trailer 格式化。"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / 'scripts'
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from attribution import (  # noqa: E402
    append_trailers,
    detect_host_and_model,
    format_attribution_trailers,
    merge_contributors,
    parse_model_input,
)


class AttributionProbeTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_claude_probe_uses_session_id_or_pid_chain(self):
        sid = 'sess-abc-123'
        proj = self.home / '.claude/projects/-demo'
        proj.mkdir(parents=True)
        (proj / f'{sid}.jsonl').write_text(
            json.dumps({'type': 'user', 'message': {'role': 'user'}}) + '\n'
            + json.dumps({'type': 'assistant', 'message': {'model': 'claude-sonnet-4-5'}}) + '\n'
            + json.dumps({'type': 'assistant', 'message': {'model': 'claude-opus-4-6'}}) + '\n',
            encoding='utf-8',
        )
        # 1. CLAUDE_SESSION_ID 精确命中
        env = {'CLAUDECODE': '1', 'CLAUDE_SESSION_ID': sid}
        res = detect_host_and_model(env=env, home=self.home)
        self.assertEqual(res, {'model': 'claude-opus-4-6', 'host': 'claude', 'source': 'probe:claude'})

        # 2. 无 CLAUDE_SESSION_ID 时沿当前 PID 链匹配 sessions/<pid>.json
        sess_dir = self.home / '.claude/sessions'
        sess_dir.mkdir(parents=True)
        cur_pid = os.getpid()
        (sess_dir / f'{cur_pid}.json').write_text(
            json.dumps({'pid': cur_pid, 'sessionId': sid}),
            encoding='utf-8',
        )
        res_pid = detect_host_and_model(env={'CLAUDECODE': '1'}, home=self.home, start_pid=cur_pid)
        self.assertEqual(res_pid, {'model': 'claude-opus-4-6', 'host': 'claude', 'source': 'probe:claude'})

        # 3. 环境变量 AGENT_CLI_MODEL 优先级高于探针
        res_env = detect_host_and_model(
            env={'CLAUDECODE': '1', 'CLAUDE_SESSION_ID': sid, 'AGENT_CLI_MODEL': 'explicit-model'},
            home=self.home,
        )
        self.assertEqual(res_env, {'model': 'explicit-model', 'host': 'claude', 'source': 'env'})

    def test_codex_probe_thread_jsonl_and_config_fallback(self):
        tid = '019a-thread-xyz'
        sess_dir = self.home / '.codex/sessions/2026/12/27'
        sess_dir.mkdir(parents=True)
        (sess_dir / f'rollout-2026-12-27-{tid}.jsonl').write_text(
            json.dumps({'type': 'turn_context', 'payload': {'model': 'gpt-5.3'}}) + '\n'
            + json.dumps({'type': 'turn_context', 'payload': {'model': 'gpt-6.3-astra'}}) + '\n',
            encoding='utf-8',
        )
        res = detect_host_and_model(env={'CODEX_THREAD_ID': tid}, home=self.home)
        self.assertEqual(res, {'model': 'gpt-6.3-astra', 'host': 'codex', 'source': 'probe:codex'})

        # 找不到线程日志时回退 ~/.codex/config.toml 顶层 model
        (self.home / '.codex/config.toml').write_text(
            '# comment\nmodel = "gpt-5.4"\n[other]\nmodel = "ignored"\n',
            encoding='utf-8',
        )
        res_fb = detect_host_and_model(env={'CODEX_CI': '1'}, home=self.home)
        self.assertEqual(res_fb, {'model': 'gpt-5.4', 'host': 'codex', 'source': 'probe:codex'})

    def test_pi_and_omp_probes(self):
        cwd = self.home / 'projects/demo-app'
        cwd.mkdir(parents=True)

        # Pi 通过 PI_SESSION_ID 命中
        pi_dir = self.home / '.pi/agent/sessions/--demo--'
        pi_dir.mkdir(parents=True)
        (pi_dir / '2026-12-27_pi-sess-1.jsonl').write_text(
            json.dumps({'type': 'message', 'message': {'model': 'old-model'}}) + '\n'
            + json.dumps({'type': 'model_change', 'modelId': 'glm-5.3-flash'}) + '\n',
            encoding='utf-8',
        )
        res_pi = detect_host_and_model(env={'PI_SESSION_ID': 'pi-sess-1'}, home=self.home, cwd=cwd)
        self.assertEqual(res_pi, {'model': 'glm-5.3-flash', 'host': 'pi', 'source': 'probe:pi'})

        # OMP 通过目录编码匹配近 2 小时内活跃日志
        omp_dir = self.home / '.omp/agent/sessions/-projects-demo-app'
        omp_dir.mkdir(parents=True)
        (omp_dir / '2026-12-27_active.jsonl').write_text(
            json.dumps({'type': 'model_usage', 'model': 'glm5.4'}) + '\n',
            encoding='utf-8',
        )
        res_omp = detect_host_and_model(env={'OH_MY_PI': '1'}, home=self.home, cwd=cwd)
        self.assertEqual(res_omp, {'model': 'glm5.4', 'host': 'omp', 'source': 'probe:omp'})

    def test_merge_parse_and_append_trailers(self):
        parsed = [
            parse_model_input('claude-opus-4-6'),
            parse_model_input('claude-opus-4-6 (claude)'),
            parse_model_input('gpt-6.3-astra (codex)'),
        ]
        merged = merge_contributors([], parsed)
        self.assertEqual(
            merged,
            [
                {'model': 'claude-opus-4-6', 'host': 'claude'},
                {'model': 'gpt-6.3-astra', 'host': 'codex'},
            ],
        )
        trailers = format_attribution_trailers(merged, mode='trailer')
        self.assertEqual(
            trailers,
            [
                'Assisted-By: claude-opus-4-6 (claude)',
                'Assisted-By: gpt-6.3-astra (codex)',
            ],
        )
        msg, added = append_trailers('feat: demo\n\nCloses #12', trailers)
        self.assertEqual(added, trailers)
        self.assertEqual(
            msg,
            'feat: demo\n\nCloses #12\nAssisted-By: claude-opus-4-6 (claude)\nAssisted-By: gpt-6.3-astra (codex)',
        )
        # 幂等去重
        msg2, added2 = append_trailers(msg, trailers)
        self.assertEqual(added2, [])
        self.assertEqual(msg2, msg)


if __name__ == '__main__':
    unittest.main()
