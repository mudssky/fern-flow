"""隔离验证发布前门禁、原包复用和 GitHub 草稿重试；不写远端。"""

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import release


class TestRelease(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name) / 'release'

    def test_exact_notes_without_other_versions_or_link_definitions(self):
        changelog = '''## [Unreleased]
- next
## [1.2.30] - 2026-02-10
- unrelated
## [1.2.3] - 2026-01-10
### Fixed

- example

[1.2.3]: https://example.org/
'''
        self.assertEqual(release.release_notes(changelog, '1.2.3'), '### Fixed\n\n- example')
        for text in ('', changelog * 2, changelog.replace('- example', ' '),
                     changelog.replace('2026-01-10', '2026-02-30')):
            with self.subTest(text=text), self.assertRaises(ValueError):
                release.release_notes(text, '1.2.3')

    def test_prepare_rejects_package_version_mismatch(self):
        with patch.object(release, 'release_notes', return_value='notes'), self.assertRaisesRegex(ValueError, '标签'):
            release.prepare('v99.0.0', self.out)
        self.assertFalse(list(self.out.glob('*.tgz')))

    def prepare_history(self):
        with patch.object(release, '_registry_tarball', return_value=b'original') as download:
            archive = release.prepare('v0.2.0', self.out, historical=True)
        download.assert_called_once_with('0.2.0')
        self.assertEqual(archive.read_bytes(), b'original')
        self.assertEqual((self.out / 'SHA256SUMS').read_text(),
                         hashlib.sha256(b'original').hexdigest() + '  fern-flow-0.2.0.tgz\n')
        return archive

    def test_no_upload_on_changed_local_files(self):
        archive = self.prepare_history()
        archive.write_bytes(b'changed')
        with patch.object(release, '_gh') as gh, self.assertRaises(ValueError):
            release.publish('v0.2.0', self.out)
        gh.assert_not_called()

    def test_backfill_rejects_rebuilt_package_even_with_its_own_checksum(self):
        archive = self.prepare_history()
        archive.write_bytes(b'rebuilt')
        (self.out / 'SHA256SUMS').write_text(release._checksum(archive))
        with patch.object(release, '_registry_tarball', return_value=b'original'), \
                patch.object(release, '_gh') as gh, self.assertRaisesRegex(ValueError, 'npm 原包'):
            release.publish('v0.2.0', self.out)
        gh.assert_not_called()

    def test_retry_after_partial_upload_and_no_clobber(self):
        archive = self.prepare_history()
        releases = []
        mutations = []

        def gh(*args):
            if args[0] == 'api':
                return json.dumps([releases])
            mutations.append(args)
            if args[1] == 'create':
                self.assertIn('--verify-tag', args)
                self.assertIn('--draft', args)
                releases.append(dict(name='FernFlow v0.2.0', tag_name='v0.2.0', draft=True,
                                     body=(self.out / 'notes.md').read_text(), prerelease=False, assets=[]))
            elif args[1] == 'upload':
                for name in args[3:]:
                    path = Path(name)
                    digest = hashlib.sha256(path.read_bytes()).hexdigest()
                    releases[0]['assets'].append(dict(name=path.name, digest='sha256:' + digest))
                    if path == archive:
                        raise OSError('interrupted')
            else:
                self.assertEqual(args[1], 'edit')
                self.assertIn('--latest=false', args)
                releases[0]['draft'] = False

        with patch.object(release, '_gh', side_effect=gh), \
                patch.object(release, '_registry_tarball', return_value=b'original'):
            with self.assertRaisesRegex(OSError, 'interrupted'):
                release.publish('v0.2.0', self.out)
            self.assertTrue(releases[0]['draft'])
            release.publish('v0.2.0', self.out)
            self.assertEqual(mutations[-2][3:], (str(self.out / 'SHA256SUMS'),))
            self.assertFalse(releases[0]['draft'])
            mutations.clear()
            release.publish('v0.2.0', self.out)
            releases[0]['assets'][0]['digest'] = 'sha256:different'
            with self.assertRaisesRegex(ValueError, '拒绝覆盖'):
                release.publish('v0.2.0', self.out)
            self.assertEqual(mutations, [])

    def test_read_after_write_waits_for_visibility_without_repeating_writes(self):
        draft = dict(assets=[])
        complete = dict(assets=[dict(name='archive', digest='sha256:example')])
        replies = [(None, True), (draft, True), (complete, True)]
        with patch.object(release, '_existing', side_effect=replies), patch('release.time.sleep') as sleep:
            result = release._after_write('v0.2.1', {'archive': 'sha256:example'})
        self.assertEqual(result, (complete, True))
        self.assertEqual(sleep.call_count, 2)

    def test_backfill_cannot_replace_newer_latest(self):
        later = dict(tag_name='v0.10.0', draft=False, prerelease=False)
        with patch.object(release, '_gh', return_value=json.dumps([[later]])):
            self.assertEqual(release._existing('v0.2.1'), (None, False))
            self.assertEqual(release._existing('v0.11.0'), (None, True))
