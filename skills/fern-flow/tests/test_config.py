"""FernFlow 配置发现与写入边界。"""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
try:
    import config
finally:
    sys.path.pop(0)


class ConfigTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.project = self.home / 'workspace'
        (self.project / '.git').mkdir(parents=True)
        env = patch.dict(os.environ, HOME=str(self.home), USERPROFILE=str(self.home),
                         XDG_CONFIG_HOME=str(self.home / 'xdg'), APPDATA=str(self.home / 'appdata'))
        env.start()
        self.addCleanup(env.stop)
        for name in list(os.environ):
            if name.startswith('FERNFLOW_'):
                del os.environ[name]

    @staticmethod
    def put(path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data), encoding='utf-8')

    def test_read_only_defaults_stop_before_home(self):
        self.put(self.home / '.agents/fernflow.json', {'root': 'wrong'})
        cwd = self.project / 'pkg/src'
        cwd.mkdir(parents=True)
        before = set(self.home.rglob('*'))
        cfg = config.resolve(cwd)
        self.assertEqual(cfg.project, self.project)
        self.assertEqual(cfg.root, self.project / '.fernflow')
        self.assertEqual((cfg.tasks, cfg.spec), (cfg.root / 'tasks', cfg.root / 'spec'))
        self.assertEqual(cfg.trellis, 'ask')
        json.dumps(cfg.as_dict())
        self.assertEqual(set(self.home.rglob('*')), before)

    def test_previous_project_and_environment_do_not_redirect_new_tasks(self):
        self.put(self.project / '.agents/fernspec.json', {'root': 'previous'})
        (self.project / '.fernspec/tasks').mkdir(parents=True)
        with patch.dict(os.environ, FERNSPEC_ROOT='previous-env'):
            cfg = config.resolve(self.project, write=True)
        self.assertEqual(cfg.tasks, self.project / '.fernflow/tasks')
        self.assertEqual(list((self.project / '.fernspec/tasks').iterdir()), [])

    def test_field_precedence_and_duplicate_project_configs(self):
        user = 'APPDATA' if os.name == 'nt' else 'XDG_CONFIG_HOME'
        self.put(Path(os.environ[user]) / 'fernflow/config.json', {'root': 'global', 'trellis': 'ignore'})
        self.assertEqual(config.resolve(self.project).root, self.project / 'global')
        self.put(self.project / '.fernflow.json', {'root': 'fallback', 'paths': {'tasks': 'wrong'}})
        self.put(self.project / '.agents/fernflow.json', {
            'root': 'team', 'language': 'en-US', 'paths': {'spec': 'docs/rules'},
        })
        self.put(self.project / '.agents/fernflow.local.json', {'language': 'zh-CN'})
        cfg = config.resolve(self.project)
        self.assertEqual(cfg.tasks, self.project / 'team/tasks')
        self.assertEqual(cfg.spec, self.project / 'docs/rules')
        self.assertEqual((cfg.language, cfg.trellis), ('zh-CN', 'ignore'))
        self.assertTrue(cfg.warnings)
        self.assertTrue(cfg.sources)
        with patch.dict(os.environ, FERNFLOW_ROOT='env', FERNFLOW_TRELLIS='ask'):
            env = config.resolve(self.project)
            self.assertEqual((env.root, env.trellis), (self.project / 'env', 'ask'))
            cli = config.resolve(self.project, root='explicit', trellis='ignore')
            self.assertEqual((cli.root, cli.trellis), (self.project / 'explicit', 'ignore'))

    def test_invalid_primary_config_never_falls_back(self):
        self.put(self.project / '.fernflow.json', {'root': 'fallback'})
        primary = self.project / '.agents/fernflow.json'
        primary.parent.mkdir()
        for text in ('{', '[]', '{"trellis":"maybe"}', '{"root":"../outside"}',
                     '{"paths":{"tasks":"../outside"}}'):
            with self.subTest(text=text):
                primary.write_text(text, encoding='utf-8')
                with self.assertRaises((ValueError, OSError)):
                    config.resolve(self.project, write=True)
        self.assertFalse((self.home / 'outside').exists())
        self.assertFalse((self.project / 'fallback').exists())

    def test_trellis_write_requires_selection(self):
        old = self.project / '.trellis'
        (old / 'tasks').mkdir(parents=True)
        (old / 'spec').mkdir()
        new = self.project / '.fernflow'
        with self.assertRaises((ValueError, OSError)):
            config.resolve(self.project, write=True)
        self.assertFalse(new.exists())
        for mode, tasks, spec in [('reuse', old, old), ('spec-only', new, old), ('ignore', new, new)]:
            with self.subTest(mode=mode):
                cfg = config.resolve(self.project, trellis=mode, write=True)
                self.assertEqual((cfg.tasks, cfg.spec), (tasks / 'tasks', spec / 'spec'))
        (new / 'tasks').mkdir(parents=True, exist_ok=True)
        with self.assertRaises((ValueError, OSError)):
            config.resolve(self.project, write=True)
        self.assertEqual(config.resolve(self.project, root='.trellis', write=True).root, old)

    def test_trellis_config_before_first_task_and_local_override(self):
        root = self.project / '.trellis'
        shared = root / 'fernflow.json'
        local = root / 'fernflow.local.json'
        self.put(shared, {'trellis': 'reuse', 'language': 'en-US'})
        self.put(local, {'language': 'zh-CN'})
        child = self.project / 'child'
        (child / '.git').mkdir(parents=True)
        cfg = config.resolve(child, write=True)
        self.assertEqual((cfg.tasks, cfg.spec), (root / 'tasks', root / 'spec'))
        self.assertEqual(cfg.sources['trellis'], str(shared))
        self.assertEqual(cfg.sources['language'], str(local))
        self.assertEqual(cfg.language, 'zh-CN')
        self.assertFalse((self.project / '.fernflow').exists())

    def test_global_preference_cannot_choose_between_two_task_sources(self):
        for name in ('.trellis', '.fernflow'):
            (self.project / name / 'tasks').mkdir(parents=True)
        user = 'APPDATA' if os.name == 'nt' else 'XDG_CONFIG_HOME'
        self.put(Path(os.environ[user]) / 'fernflow/config.json', {'trellis': 'reuse'})
        with self.assertRaises(ValueError):
            config.resolve(self.project, write=True)
        explicit = config.resolve(self.project, trellis='reuse', write=True)
        self.assertEqual(explicit.tasks, self.project / '.trellis/tasks')
        for root, policy in [('.trellis', 'spec-only'), ('.git', 'ignore')]:
            with self.assertRaises(ValueError):
                config.resolve(self.project, root=root, trellis=policy, write=True)

    def test_nested_repo_can_target_parent_without_leaking_child_config(self):
        child = self.project / 'packages/api'
        (child / '.git').mkdir(parents=True)
        self.put(self.project / '.agents/fernflow.json', {'root': 'shared'})
        self.put(child / '.agents/fernflow.json', {'root': 'child'})
        # 两个仓库都有流程数据时不能猜选；必须显式选择才能继续。
        with self.assertRaisesRegex(ValueError, '--project'):
            config.resolve(child, write=True)
        self.assertEqual(config.resolve(child, project=child).root, child / 'child')
        parent = config.resolve(child, project=self.project)
        self.assertEqual((parent.project, parent.root), (self.project, self.project / 'shared'))

    def test_commit_switches_are_independent_and_track_sources(self):
        from itertools import product

        groups = ('collaborative', 'autonomous', 'archive')
        defaults = config.resolve(self.project).as_dict()
        shared = self.project / '.agents/fernflow.json'
        for key in groups:
            self.assertIs(defaults[key]['commit'], True)
            self.assertEqual(defaults['sources'][key + '.commit'], 'default')
        for flags in product((False, True), repeat=3):
            self.put(shared, {k: {'commit': v} for k, v in zip(groups, flags)})
            cfg = config.resolve(self.project).as_dict()
            self.assertEqual(tuple(cfg[k]['commit'] for k in groups), flags)
        local = self.project / '.agents/fernflow.local.json'
        user = config._user_config()
        self.put(user, {k: {'commit': False} for k in groups})
        self.put(shared, {'collaborative': {'commit': True}, 'archive': {'commit': True}})
        self.put(local, {'archive': {'commit': False}})
        cfg = config.resolve(self.project).as_dict()
        self.assertEqual(tuple(cfg[k]['commit'] for k in groups), (True, False, False))
        self.assertEqual([cfg['sources'][k + '.commit'] for k in groups], list(map(str, (shared, user, local))))

    def test_invalid_commit_policy_never_falls_back_to_enabled(self):
        for value in (None, False, [], {'commmit': False}, {'commit': 'false'},
                      {'commit': 1}, {'commit': None}, {'commit': 0}):
            self.put(self.project / '.fernflow.json', {'archive': value})
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, 'archive'):
                config.resolve(self.project)

    def test_spec_policy_defaults_with_legacy_commit_settings(self):
        self.put(self.project / '.fernflow.json', {'collaborative': {'commit': False}})
        cfg = config.resolve(self.project).as_dict()
        self.assertEqual(cfg['collaborative'], {'commit': False, 'updateSpec': 'ask'})
        self.assertEqual(cfg['autonomous'], {'commit': True, 'updateSpec': 'auto'})
        self.assertEqual(cfg['archive'], {'commit': True})
        for mode in ('collaborative', 'autonomous'):
            self.assertEqual(cfg['sources'][mode + '.updateSpec'], 'default')

    def test_spec_policy_merges_by_field_without_changing_commit_flags(self):
        user = config._user_config()
        shared = self.project / '.agents/fernflow.json'
        local = self.project / '.agents/fernflow.local.json'
        self.put(user, {'collaborative': {'updateSpec': 'auto', 'commit': False}})
        self.put(shared, {'collaborative': {'commit': True}, 'autonomous': {'updateSpec': 'auto'}})
        self.put(local, {'autonomous': {'updateSpec': 'ask', 'commit': False}})
        cfg = config.resolve(self.project).as_dict()
        self.assertEqual(cfg['collaborative'], {'commit': True, 'updateSpec': 'auto'})
        self.assertEqual(cfg['autonomous'], {'commit': False, 'updateSpec': 'ask'})
        self.assertEqual(cfg['sources']['collaborative.updateSpec'], str(user))
        self.assertEqual(cfg['sources']['collaborative.commit'], str(shared))
        self.assertEqual(cfg['sources']['autonomous.updateSpec'], str(local))
        self.assertFalse((self.project / '.fernflow').exists())

    def test_invalid_spec_policy_does_not_fall_back_to_auto(self):
        invalid = [{'updateSpec': v} for v in (None, False, 1, [], {}, 'yes', 'AUTO', ' auto')]
        invalid.append({'updateSpecs': 'ask'})
        for options in invalid:
            self.put(self.project / '.fernflow.json', {'autonomous': options})
            with self.subTest(options=options), self.assertRaisesRegex(ValueError, 'autonomous'):
                config.resolve(self.project)
        self.put(self.project / '.fernflow.json', {'archive': {'updateSpec': 'ask'}})
        with self.assertRaisesRegex(ValueError, 'archive'):
            config.resolve(self.project)

    def test_local_config_supports_fernflow_dir_and_warns_on_duplicate(self):
        shared = self.project / '.fernflow/config.json'
        local_new = self.project / '.fernflow/config.local.json'
        local_old = self.project / '.agents/fernflow.local.json'
        self.put(shared, {'language': 'en-US', 'collaborative': {'commit': True}})
        self.put(local_new, {'language': 'zh-CN', 'collaborative': {'commit': False}})
        cfg = config.resolve(self.project)
        self.assertEqual(cfg.language, 'zh-CN')
        self.assertFalse(cfg.commits['collaborative'])
        self.assertEqual(cfg.sources['language'], str(local_new))
        self.assertEqual(cfg.sources['collaborative.commit'], str(local_new))
        self.assertEqual(cfg.warnings, [])
        # 同时存在两份本机配置时，只读首个并告警，不混合。
        self.put(local_old, {'language': 'ja-JP'})
        dup = config.resolve(self.project)
        self.assertEqual(dup.language, 'ja-JP')
        self.assertTrue(dup.commits['collaborative'])
        self.assertEqual(dup.sources['language'], str(local_old))
        self.assertTrue(any('重复本机配置' in w for w in dup.warnings))
        # 配置文件中的重复 JSON 键须严格拒绝。
        local_old.write_text('{"language": "zh-CN", "language": "en-US"}', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, '重复'):
            config.resolve(self.project)

    def test_telemetry_and_spec_config_and_runtime_empty_detection(self):
        # 仅有 .gitignore、.backup/ 与 .runtime/ 的子仓 .fernflow 目录不得被误判为独立任务库
        parent_tasks = self.project / '.fernflow/tasks'
        parent_tasks.mkdir(parents=True)
        child = self.project / 'apps/web'
        (child / '.git').mkdir(parents=True)
        (child / '.fernflow/.runtime').mkdir(parents=True)
        (child / '.fernflow/.backup').mkdir(parents=True)
        (child / '.fernflow/.gitignore').write_text('/.backup/\n/.runtime/\n', encoding='utf-8')
        discovered = config.resolve(child)
        self.assertEqual(discovered.project, self.project)

        # telemetry 与 spec 配置合法解析与来源追踪
        shared = self.project / '.fernflow/config.json'
        self.put(shared, {
            'version': 1,
            'telemetry': {'enabled': False, 'retentionDays': 90},
            'spec': {'maxLines': 300, 'maxBytes': 16384, 'staleDays': 120, 'maxPerDir': 15},
        })
        cfg = config.resolve(self.project)
        self.assertEqual(cfg.telemetry, {'enabled': False, 'retentionDays': 90})
        self.assertEqual(cfg.spec_config, {'maxLines': 300, 'maxBytes': 16384, 'staleDays': 120, 'maxPerDir': 15})
        self.assertEqual(cfg.sources['telemetry.enabled'], str(shared))
        self.assertEqual(cfg.sources['spec.maxLines'], str(shared))

        # 非法值严格报错
        for bad in (
            {'telemetry': {'enabled': 'yes'}},
            {'telemetry': {'retentionDays': -1}},
            {'telemetry': {'retentionDays': True}},
            {'spec': {'maxLines': 0}},
            {'spec': {'maxBytes': '20480'}},
            {'spec': {'unknownKey': 1}},
        ):
            with self.subTest(bad=bad):
                self.put(shared, bad)
                with self.assertRaises(ValueError):
                    config.resolve(self.project)

    def test_env_project_disambiguates_nested_repos_while_preserving_cli_priority(self):
        child = self.project / 'packages/api'
        (child / '.git').mkdir(parents=True)
        self.put(self.project / '.agents/fernflow.json', {'root': 'shared'})
        self.put(child / '.agents/fernflow.json', {'root': 'child'})

        # 未指定时仍严格报错，且错误消息给出可直接使用的 --project 与 FERNFLOW_PROJECT 指引
        with self.assertRaises(ValueError) as ctx:
            config.resolve(child)
        msg = str(ctx.exception)
        self.assertIn(f'--project {child}', msg)
        self.assertIn('FERNFLOW_PROJECT', msg)

        # FERNFLOW_PROJECT 可消除歧义且记录来源；显式 --project 优先级更高
        with patch.dict(os.environ, FERNFLOW_PROJECT=str(child)):
            env_cfg = config.resolve(child)
            self.assertEqual((env_cfg.project, env_cfg.root), (child, child / 'child'))
            self.assertEqual(env_cfg.sources['project'], 'FERNFLOW_PROJECT')
            cli_cfg = config.resolve(child, project=self.project)
            self.assertEqual((cli_cfg.project, cli_cfg.root), (self.project, self.project / 'shared'))
            self.assertEqual(cli_cfg.sources['project'], '--project')

    def test_feedback_layered_config_env_override_and_validation(self):
        # 1. 默认 off
        default_cfg = config.resolve(self.project)
        self.assertEqual(default_cfg.feedback, {'mode': 'off'})
        self.assertEqual(default_cfg.sources['feedback.mode'], 'default')
        self.assertIsNone(config.feedback_hint(default_cfg))

        # 2. 用户级全局配置 -> 项目共享 -> 项目本机 -> FERNFLOW_FEEDBACK 逐层覆盖
        user = config._user_config()
        shared = self.project / '.fernflow/config.json'
        local = self.project / '.fernflow/config.local.json'
        self.put(user, {'version': 1, 'feedback': {'mode': 'on-friction'}})
        user_cfg = config.resolve(self.project)
        self.assertEqual(user_cfg.feedback, {'mode': 'on-friction'})
        self.assertEqual(user_cfg.sources['feedback.mode'], str(user))
        self.assertIn('task feedback add', config.feedback_hint(user_cfg) or '')

        self.put(shared, {'version': 1, 'feedback': {'mode': 'always'}})
        shared_cfg = config.resolve(self.project)
        self.assertEqual(shared_cfg.feedback, {'mode': 'always'})
        self.assertEqual(shared_cfg.sources['feedback.mode'], str(shared))

        self.put(local, {'version': 1, 'feedback': {'mode': 'off'}})
        local_cfg = config.resolve(self.project)
        self.assertEqual(local_cfg.feedback, {'mode': 'off'})
        self.assertEqual(local_cfg.sources['feedback.mode'], str(local))
        self.assertIsNone(config.feedback_hint(local_cfg))

        with patch.dict(os.environ, FERNFLOW_FEEDBACK='on-friction'):
            env_cfg = config.resolve(self.project)
            self.assertEqual(env_cfg.feedback, {'mode': 'on-friction'})
            self.assertEqual(env_cfg.sources['feedback.mode'], 'FERNFLOW_FEEDBACK')

        # 3. 非法值与未知字段严格拒绝
        for bad in (
            {'feedback': 'on-friction'},
            {'feedback': {'mode': 'sometimes'}},
            {'feedback': {'mode': True}},
            {'feedback': {'unknownKey': 1}},
        ):
            with self.subTest(bad=bad):
                self.put(local, bad)
                with self.assertRaises(ValueError):
                    config.resolve(self.project)

    def test_attribution_layered_config_env_override_and_validation(self):
        default_cfg = config.resolve(self.project)
        self.assertEqual(
            default_cfg.attribution,
            {
                'mode': 'off',
                'trailerKey': 'Assisted-By',
                'includeHost': True,
                'emailDomain': 'users.noreply.local',
            },
        )
        self.assertEqual(default_cfg.sources['attribution.mode'], 'default')

        user = config._user_config()
        shared = self.project / '.fernflow/config.json'
        self.put(user, {'version': 1, 'attribution': {'mode': 'trailer', 'trailerKey': 'Model-By'}})
        user_cfg = config.resolve(self.project)
        self.assertEqual(user_cfg.attribution['mode'], 'trailer')
        self.assertEqual(user_cfg.attribution['trailerKey'], 'Model-By')
        self.assertEqual(user_cfg.sources['attribution.mode'], str(user))

        self.put(shared, {'version': 1, 'attribution': {'mode': 'off', 'includeHost': False}})
        shared_cfg = config.resolve(self.project)
        self.assertEqual(shared_cfg.attribution['mode'], 'off')
        self.assertFalse(shared_cfg.attribution['includeHost'])
        self.assertEqual(shared_cfg.attribution['trailerKey'], 'Model-By')
        self.assertEqual(shared_cfg.sources['attribution.mode'], str(shared))

        with patch.dict(os.environ, FERNFLOW_ATTRIBUTION='co-author'):
            env_cfg = config.resolve(self.project)
            self.assertEqual(env_cfg.attribution['mode'], 'co-author')
            self.assertEqual(env_cfg.sources['attribution.mode'], 'FERNFLOW_ATTRIBUTION')

        for bad in (
            {'attribution': 'trailer'},
            {'attribution': {'mode': 'invalid'}},
            {'attribution': {'trailerKey': 'bad key'}},
            {'attribution': {'includeHost': 'yes'}},
            {'attribution': {'emailDomain': 'not_a_domain'}},
            {'attribution': {'unknownKey': 1}},
        ):
            with self.subTest(bad=bad):
                self.put(shared, bad)
                with self.assertRaises(ValueError):
                    config.resolve(self.project)

