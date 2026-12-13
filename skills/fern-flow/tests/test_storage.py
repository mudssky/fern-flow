"""FernFlow 任务元数据与原子更新回归。"""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
try:
    import storage
finally:
    sys.path.pop(0)


class StorageTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name).resolve()
        env = patch.dict(os.environ, HOME=str(home), USERPROFILE=str(home),
                         XDG_CONFIG_HOME=str(home / 'xdg'), APPDATA=str(home / 'appdata'))
        env.start()
        self.addCleanup(env.stop)
        self.tasks = home / 'project/.fernflow/tasks'
        self.tasks.mkdir(parents=True)

    def test_new_task_round_trip(self):
        task = storage.new_task('导出', 'export', '按筛选条件导出', parent='12-12-center')
        self.assertEqual(task['id'], 'export')
        self.assertEqual(task['status'], 'planning')
        self.assertEqual((task['priority'], task['creator']), ('P2', 'fernflow'))
        self.assertEqual((task['parent'], task['children']), ('12-12-center', []))
        folder = self.tasks / '12-12-export'
        folder.mkdir()
        storage.save_tasks({folder: task})
        self.assertEqual(storage.read_task(folder), task)

    def test_legacy_null_children_and_unknown_fields_survive_update(self):
        folder = self.tasks / '12-12-legacy'
        folder.mkdir()
        old = {'id': 'legacy', 'name': 'legacy', 'title': '历史任务', 'description': '旧版数据',
               'status': 'planning', 'children': None, 'parent': None, 'branch': 'feature/demo',
               'meta': {'external': {'flag': False}}, 'future': [1, {'value': '保留'}]}
        path = folder / 'task.json'
        path.write_text(json.dumps(old), encoding='utf-8')
        task = storage.read_task(folder)
        self.assertEqual(task['children'], [])
        self.assertEqual(json.loads(path.read_text(encoding='utf-8')), old)
        task['status'] = 'in_progress'
        storage.save_tasks({folder: task})
        saved = json.loads(path.read_text(encoding='utf-8'))
        self.assertEqual(saved['status'], 'in_progress')
        for key in ('branch', 'meta', 'future'):
            self.assertEqual(saved[key], old[key])

    def test_names_cannot_escape_or_select_archive(self):
        self.assertEqual(storage.check_name('12-12-export'), '12-12-export')
        for name in ('', '.', '..', '../other', '/outside', 'a/b', r'a\b', 'archive'):
            with self.subTest(name=name), self.assertRaises((ValueError, OSError)):
                storage.check_name(name)

    def test_invalid_metadata_is_not_repaired_by_reading(self):
        folder = self.tasks / '12-12-corrupt'
        folder.mkdir()
        path = folder / 'task.json'
        for raw in (b'{', b'[]', b'null', b'\xff'):
            with self.subTest(raw=raw):
                path.write_bytes(raw)
                with self.assertRaises((ValueError, OSError)):
                    storage.read_task(folder)
                self.assertEqual(path.read_bytes(), raw)

    def test_invalid_second_target_leaves_first_unchanged(self):
        first = self.tasks / '12-12-first'
        first.mkdir()
        original = storage.new_task('原始', 'first', '保留已写入的数据')
        storage.save_tasks({first: original})
        missing = self.tasks / '12-12-missing'
        with self.assertRaises((ValueError, OSError)):
            storage.save_tasks({first: dict(original, title='不应生效'),
                                missing: storage.new_task('目标', 'missing', '目录不存在')})
        self.assertEqual(storage.read_task(first), original)
        self.assertFalse(missing.exists())

    def test_second_replace_failure_rolls_back_first_write(self):
        original = {}
        for slug in ('first', 'second'):
            folder = self.tasks / ('12-12-' + slug)
            folder.mkdir()
            original[folder] = storage.new_task(slug, slug, '原始数据')
        storage.save_tasks(original)
        changes = {folder: dict(task, status='in_progress') for folder, task in original.items()}
        replace = os.replace
        writes = []

        def fail_once(src, dst, *args, **kwargs):
            if Path(dst).name == 'task.json':
                writes.append(dst)
                if len(writes) == 2:
                    raise OSError('模拟第二个文件替换失败')
            return replace(src, dst, *args, **kwargs)

        with patch.object(os, 'replace', side_effect=fail_once):
            with self.assertRaises((ValueError, OSError)):
                storage.save_tasks(changes)
        self.assertGreaterEqual(len(writes), 2)
        for folder, task in original.items():
            self.assertEqual(storage.read_task(folder), task)
            self.assertEqual(list(folder.iterdir()), [folder / 'task.json'])

    def test_shared_link_json_and_fence_helpers(self):
        class FakeStat:
            def __init__(self, st_mode, st_reparse_tag=0):
                self.st_mode = st_mode
                self.st_reparse_tag = st_reparse_tag

        self.assertFalse(storage.is_link(FakeStat(0o100644, 0)))
        self.assertTrue(storage.is_link(FakeStat(0o040755, 0xA0000003)))
        self.assertTrue(storage.is_link(FakeStat(0o120777, 0)))
        self.assertEqual(storage.load_strict_json('{"a": 1}'), {'a': 1})
        for bad in ('{"a": 1, "a": 2}', '{"x": NaN}', '{"x": Infinity}'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                storage.load_strict_json(bad)
        fence = ''
        for line, expected in (
            ('normal', False), ('```md', True), ('## fake', True), ('```', True), ('real', False)
        ):
            fence, fenced = storage.step_fence(line, fence)
            self.assertEqual(fenced, expected)
