"""在临时 release tree 和项目中离线验证公开 npm 包。"""

import hashlib
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pack import HERE, PUBLIC, REGISTRY, SKILL, pack


class TestPack(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.tree = self.home / 'tree'
        self.out = self.home / 'out'
        registry = self.tree / REGISTRY
        registry.parent.mkdir(parents=True)
        registry.write_text(json.dumps({'skills': {'fern-flow': {
            'path': SKILL, 'status': 'published', 'visibility': 'public',
        }}}))
        self.files = []
        self.manifest = {
            'schemaVersion': 1,
            'registry': {'path': REGISTRY, 'sha256': hashlib.sha256(registry.read_bytes()).hexdigest()},
            'skills': [{'id': 'fern-flow', 'path': SKILL, 'sourcePath': SKILL,
                        'files': self.files, 'bins': {}}],
        }
        for name in sorted(PUBLIC):
            data = (HERE.parents[1] / SKILL / name).read_bytes()
            path = self.tree / SKILL / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            path.chmod(0o644)
            self.files.append({'path': name, 'mode': 0o644, 'sha256': hashlib.sha256(data).hexdigest()})

    def build(self, version=None):
        (self.tree / '.skillhub-release.json').write_text(json.dumps(self.manifest))
        return pack(self.tree, version, self.out)

    def test_pack_and_install_offline(self):
        archive = self.build()
        template = json.loads((HERE / 'package.json').read_bytes())
        self.assertIs(template.pop('private'), True)
        self.assertEqual(archive.name, f"fern-flow-{template['version']}.tgz")
        with tarfile.open(archive, 'r:gz') as package:
            meta = json.load(package.extractfile('package/package.json'))
        self.assertEqual(meta.pop('fernFlowFiles'), {f['path']: f['sha256'] for f in self.files})
        self.assertEqual(meta, template)
        project = self.home / '临时 project'
        project.mkdir()
        env = dict(os.environ, HOME=str(self.home), XDG_STATE_HOME=str(self.home / 'state'),
                   npm_config_cache=str(self.home / 'cache'))
        subprocess.run(['npm', 'install', '--offline', '--ignore-scripts', '--no-audit',
                        '--no-fund', '--prefix', str(self.home), str(archive)],
                       cwd=self.home, env=env, check=True, capture_output=True)
        cli = self.home / 'node_modules/.bin/fern-flow'
        result = subprocess.run([str(cli), 'install', '--project', str(project)],
                                cwd=self.home, env=env, check=True, capture_output=True)
        self.assertEqual(json.loads(result.stdout)['version'], template['version'])
        self.assertFalse((project / 'package.json').exists())
        target = project / '.agents/skills/fern-flow'
        for name in PUBLIC:
            self.assertEqual((target / name).read_bytes(), (self.tree / SKILL / name).read_bytes())
        with self.assertRaises(FileExistsError):
            self.build()

    def test_reject_unsafe_package_template(self):
        template = json.loads((HERE / 'package.json').read_bytes())
        for key, value in (
            ('private', False), ('version', '0.2.0-beta'), ('name', 'other'), ('license', 'other'),
            ('scripts', {'install': 'unsafe'}), ('dependencies', {}), ('fernFlowFiles', {}),
            ('bin', {'fern-flow': 'other.mjs'}), ('files', ['*']),
            ('publishConfig', {'registry': 'https://registry.npmjs.org/', 'access': 'restricted'}),
        ):
            with self.subTest(key=key), patch('pack.HERE', self.home):
                (self.home / 'package.json').write_text(json.dumps({**template, key: value}))
                with self.assertRaises(ValueError):
                    self.build('1.0.0')
        self.assertFalse(self.out.exists())

    def test_update_and_rollback_offline(self):
        self.build('0.1.0')
        self.build('0.1.1')
        # 模拟固定的公共 registry，真实运行两个 tarball 的安装器和受管任务进程。
        (self.home / 'sitecustomize.py').write_text("""
import base64, hashlib, io, json, pathlib, urllib.request

root = pathlib.Path(__file__).parent
class Registry:
    def open(self, url, **kwargs):
        base = 'https://registry.npmjs.org/fern-flow'
        assert url.startswith(base + '/')
        name = url.split('/')[-1]
        if name.endswith('.tgz'):
            return io.BytesIO((root / 'out' / name).read_bytes())
        version = '0.1.1' if name == 'latest' else name
        path = root / 'out' / f'fern-flow-{version}.tgz'
        digest = base64.b64encode(hashlib.sha512(path.read_bytes()).digest()).decode()
        meta = {'name': 'fern-flow', 'version': version, 'dist': {
            'tarball': base + '/-/' + path.name, 'integrity': 'sha512-' + digest}}
        return io.BytesIO(json.dumps(meta).encode())

urllib.request.build_opener = lambda *args: Registry()
""")
        env = dict(os.environ, HOME=str(self.home), PYTHONPATH=str(self.home),
                   XDG_STATE_HOME=str(self.home / 'state'), LOCALAPPDATA=str(self.home / 'state'),
                   npm_config_cache=str(self.home / 'cache'))
        project = self.home / 'project'
        project.mkdir()
        subprocess.run(['npm', 'install', '--offline', '--ignore-scripts', '--no-audit',
                        '--no-fund', '--prefix', str(self.home), str(self.out / 'fern-flow-0.1.0.tgz')],
                       cwd=self.home, env=env, check=True, capture_output=True)
        cli = self.home / 'node_modules/.bin/fern-flow'
        target = project / '.agents/skills/fern-flow'

        def invoke(*args):
            result = subprocess.run(args, cwd=project, env=env, capture_output=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout)

        def version():
            return json.loads((target / '.fern-flow.json').read_bytes())['version']

        nested = project / 'modules/lib'
        nested.mkdir(parents=True)
        task = [sys.executable, '-B', nested / '../../.agents/skills/fern-flow/scripts/task.py']
        invoke(cli, 'install')
        self.assertEqual(invoke(cli, 'check')['status'], 'available')
        invoke(cli, 'auto-update', 'on')
        self.assertEqual(invoke(*task, 'list'), [])
        self.assertEqual(version(), '0.1.0')
        created = invoke(*task, 'create', '更新验证', '-d', '保留数据')
        self.assertEqual(version(), '0.1.1')
        self.assertEqual(invoke(cli, 'check')['status'], 'current')
        invoke(cli, 'update', '--version', '0.1.0')
        self.assertEqual(version(), '0.1.0')
        self.assertEqual(invoke(*task, 'list')[0]['dir'], created['dir'])
        self.assertEqual(invoke(cli, 'update')['version'], '0.1.1')

    def test_reject_unreviewed_or_tampered_release(self):
        with self.assertRaises(ValueError):
            self.build('1.0.0-beta')
        self.files.append({'path': '../escape', 'mode': 0o644})
        with self.assertRaises(ValueError):
            self.build()
        self.files.pop()
        doc = self.tree / SKILL / self.files[0]['path']
        doc.write_bytes(b'http://git.internal/test')
        with self.assertRaisesRegex(ValueError, '摘要'):
            self.build()
        self.files[0]['sha256'] = hashlib.sha256(doc.read_bytes()).hexdigest()
        with self.assertRaisesRegex(ValueError, '敏感'):
            self.build()
        doc.rename(self.home / 'external')
        doc.symlink_to(self.home / 'external')
        with self.assertRaisesRegex(ValueError, '链接'):
            self.build()
        self.assertFalse(self.out.exists())
