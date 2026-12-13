"""FernFlow 清单、归档、恢复和回退边界。"""

import sys
from datetime import date
from pathlib import Path
from unittest.mock import patch

from support import Project, SKILL

sys.path.insert(0, str(SKILL / 'scripts'))
try:
    import archive
    import storage
finally:
    sys.path.pop(0)


class ArchiveTests(Project):
    def setUp(self):
        super().setUp()
        self.tasks = self.repo / '.fernflow/tasks'
        self.folder = self.tasks / '12-12-export'
        self.folder.mkdir(parents=True)
        self.record = storage.new_task('导出', 'export', '导出订单', parent='12-12-center')
        self.record['external'] = {'version': 8}
        storage.save_tasks({self.folder: self.record})
        self.done = dict(self.record, status='completed', completedAt='2026-12-12')
        self.prd = self.folder / 'prd.md'
        self.prd.write_text('# 导出\n\n仅允许导出本人订单。', encoding='utf-8')
        self.plan = self.folder / 'implement.md'

    def link(self, path, target):
        try:
            path.symlink_to(target, target_is_directory=target.is_dir())
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f'当前环境无法建立测试链接：{exc}')

    def test_plain_text_and_fenced_examples(self):
        archive.check_complete(self.folder)
        self.plan.write_text('````md\n```\n- [ ] 示例\n````\n~~~\nTBD\n~~~\n- [X] 已通过\n',
                             encoding='utf-8')
        archive.check_complete(self.folder)

    def test_unfinished_items_and_placeholders_report_line(self):
        for line in ('- [ ] 待办', '  * [ ] 嵌套', '1. [ ] 顺序', '+ [~] 暂缓', '- TBD', 'TBD'):
            with self.subTest(line=line):
                self.plan.write_text(f'# 实施\n- [x] 完成\n{line}\n', encoding='utf-8')
                with self.assertRaisesRegex(ValueError, r'implement\.md:3'):
                    archive.check_complete(self.folder)
        self.prd.write_text('# 需求\n- [ ] 未验收', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, r'prd\.md:2'):
            archive.check_complete(self.folder)

    def test_prd_required(self):
        self.prd.write_text('\ufeff \n', encoding='utf-8')
        with self.assertRaises(ValueError):
            archive.check_complete(self.folder)
        self.prd.unlink()
        with self.assertRaises(FileNotFoundError):
            archive.check_complete(self.folder)

    def test_round_trip_retains_attachments_and_history(self):
        extra = self.folder / 'assets/图.bin'
        extra.parent.mkdir()
        extra.write_bytes(b'\x00\xff')
        with patch.object(archive, 'date') as clock:
            clock.today.return_value = date(2027, 1, 2)
            target = archive.relocate(self.tasks, self.folder, self.done)
        self.assertEqual(target, self.tasks / 'archive/2027-01' / self.folder.name)
        self.assertFalse(self.folder.exists())
        self.assertEqual(storage.read_task(target), self.done)
        restored = archive.relocate(self.tasks, target, self.record, restore=True)
        self.assertEqual(restored, self.folder)
        self.assertFalse(target.exists())
        self.assertEqual(storage.read_task(restored), self.record)
        self.assertEqual(extra.read_bytes(), b'\x00\xff')

    def test_never_replace_existing_destination(self):
        target = self.tasks / 'archive/2027-01' / self.folder.name
        target.mkdir(parents=True)
        with patch.object(archive, 'date') as clock:
            clock.today.return_value = date(2027, 1, 1)
            with self.assertRaises(FileExistsError):
                archive.relocate(self.tasks, self.folder, self.done)
        self.assertEqual(storage.read_task(self.folder), self.record)
        storage.save_tasks({target: self.done})
        with self.assertRaises(FileExistsError):
            archive.relocate(self.tasks, target, self.record, restore=True)
        self.assertEqual(storage.read_task(target), self.done)
        self.assertEqual(storage.read_task(self.folder), self.record)

    def test_unrelated_directories_and_wrong_identity_stay_put(self):
        for folder in (self.repo / 'src', self.tasks / 'docs', self.tasks / 'nested/12-12-export'):
            folder.mkdir(parents=True)
            if folder.name != 'docs':
                storage.save_tasks({folder: self.record})
            with self.assertRaises((ValueError, OSError)):
                archive.relocate(self.tasks, folder, self.done)
            self.assertTrue(folder.is_dir())
        with self.assertRaises(ValueError):
            archive.relocate(self.tasks, self.folder, dict(self.done, id='other'))
        with self.assertRaises(ValueError):
            archive.relocate(self.tasks, self.folder, self.record, restore=True)
        self.assertFalse((self.tasks / 'archive').exists())

    def test_metadata_failure_restores_original_directory_in_both_directions(self):
        for restore in (False, True):
            source = archive.relocate(self.tasks, self.folder, self.done) if restore else self.folder
            before = (source / 'task.json').read_bytes()
            with patch.object(storage, 'save_tasks', side_effect=OSError('写入失败')):
                with self.assertRaisesRegex(OSError, '写入失败'):
                    archive.relocate(self.tasks, source, self.record if restore else self.done,
                                     restore=restore)
            self.assertEqual((source / 'task.json').read_bytes(), before)
            self.assertTrue((source / 'prd.md').is_file())
            self.assertEqual(self.folder.exists(), not restore)

    def test_symlink_documents_and_attachments_are_rejected(self):
        self.link(self.plan, self.prd)
        with self.assertRaises(ValueError):
            archive.check_complete(self.folder)
        self.plan.unlink()
        self.link(self.folder / 'outside', self.repo)
        with self.assertRaises(ValueError):
            archive.relocate(self.tasks, self.folder, self.done)
        self.assertTrue(self.prd.is_file())

    def test_linked_archive_root_cannot_create_month_outside(self):
        external = self.home / 'external'
        external.mkdir()
        self.link(self.tasks / 'archive', external)
        with self.assertRaises((ValueError, OSError)):
            archive.relocate(self.tasks, self.folder, self.done)
        self.assertEqual(list(external.iterdir()), [])
        self.assertEqual(storage.read_task(self.folder), self.record)
