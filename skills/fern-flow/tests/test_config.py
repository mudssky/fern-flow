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
