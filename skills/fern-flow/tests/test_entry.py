import shutil
from pathlib import Path

from support import Project, SKILL


class TestEntry(Project):
    # 入口契约测试保留真实子进程执行，持续覆盖 shebang、-B 不落 __pycache__ 与真实退出码。
    use_subprocess = True

    def test_discovery_is_read_only_and_relative_to_project(self):
        tools = self.home / 'other location' / 'scripts'
        shutil.copytree(SKILL / 'scripts', tools)
        self.script = tools / 'task.py'
        self.assertEqual(Path(self.invoke('config', 'current')['root']), self.repo / '.fernflow')
        self.assertEqual(list(self.repo.iterdir()), [])
        nested = self.repo / '包' / 'src'
        nested.mkdir(parents=True)
        folder = self.repo / '.agents'
        folder.mkdir()
        (folder / 'fernflow.json').write_text('{"root":"docs/process"}', encoding='utf-8')
        result = self.invoke('config', cwd=nested)
        self.assertEqual(Path(result['tasks']), self.repo / 'docs/process/tasks')
        self.assertFalse((self.repo / 'docs').exists())
        self.assertFalse((tools / '__pycache__').exists())

    def test_invalid_configuration_is_not_silently_ignored(self):
        (self.repo / '.fernflow.json').write_text('{', encoding='utf-8')
        self.invoke('config', ok=False)
        self.assertFalse((self.repo / '.fernflow').exists())
        self.invoke('bogus', ok=False)

    def test_subcommands_reject_abbreviated_options(self):
        name = self.invoke('create', '缩写测试', '--slug', 'abbrev', '-d', '验收')['dir']
        self.invoke('update', name, '--stat', 'in_progress', ok=False)
        self.invoke('archive', name, '--res', 'cancelled', '--reason', '取消', ok=False)
        self.invoke('list', '--arch', ok=False)
