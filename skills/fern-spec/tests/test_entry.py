import shutil
from pathlib import Path

from support import Project, SKILL


class TestEntry(Project):
    def test_discovery_is_read_only_and_relative_to_project(self):
        tools = self.home / 'other location' / 'scripts'
        shutil.copytree(SKILL / 'scripts', tools)
        self.script = tools / 'task.py'
        self.assertEqual(Path(self.invoke('config', 'current')['root']), self.repo / '.fernspec')
        self.assertEqual(list(self.repo.iterdir()), [])
        nested = self.repo / '包' / 'src'
        nested.mkdir(parents=True)
        folder = self.repo / '.agents'
        folder.mkdir()
        (folder / 'fernspec.json').write_text('{"root":"docs/process"}', encoding='utf-8')
        result = self.invoke('config', cwd=nested)
        self.assertEqual(Path(result['tasks']), self.repo / 'docs/process/tasks')
        self.assertFalse((self.repo / 'docs').exists())
        self.assertFalse((tools / '__pycache__').exists())

    def test_invalid_configuration_is_not_silently_ignored(self):
        (self.repo / '.fernspec.json').write_text('{', encoding='utf-8')
        self.invoke('config', ok=False)
        self.assertFalse((self.repo / '.fernspec').exists())
        self.invoke('bogus', ok=False)
