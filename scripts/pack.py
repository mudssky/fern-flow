"""从已验证的 SkillHub release tree 离线生成 FernFlow 公共 npm 包，不执行发布。"""

import argparse
import hashlib
import json
import re
import shutil
import stat
import subprocess
import tarfile
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL = 'skills/software-development/fern-flow'
REGISTRY = '.skillhub/registry.normalized.json'
BIN = 'dist/fern-flow.mjs'

# 新增的 Git 发布文件须经公开范围复核后再进入 npm。
PUBLIC = {
    'SKILL.md',
    *(f'assets/templates/{name}.md' for name in ('design', 'implement', 'prd')),
    *(f'references/{name}.md' for name in (
        'brainstorm', 'commits', 'configuration', 'finish', 'hierarchy',
        'implement', 'license', 'migrate-trellis', 'update-spec')),
    *(f'scripts/{name}.py' for name in (
        'archive', 'catalog', 'commits', 'config', 'context', 'distribution',
        'engine', 'migrate', 'migrate_patch', 'migrate_plan', 'migrate_restore',
        'relations', 'storage', 'task', 'trellis_guard', 'updater')),
}
SENSITIVE = re.compile(
    r'\b(?:[\w.-]+\.(?:local|lan)|[\w.-]+\.internal)\b|/(?:home|Users)/[\w.-]+/'
    r'|\b(?:192\.168|10\.10|172\.(?:1[6-9]|2\d|3[01]))\.\d{1,3}\.\d{1,3}\b'
    r'|://[^/@\s]+@|-----BEGIN [A-Z ]*PRIVATE KEY-----|_authToken\s*='
    r'|\b(?:npm_|gh[pousr]_|github_pat_|sk-|glpat-|ding|AKIA)[\w-]{16,}'
    r'|^\w*(?:SECRET|TOKEN|PASSWORD|API_KEY)\w*\s*=\s*["\x27]?[\w+/-]{12,}',
    re.I | re.M,
)


def _read(path: Path, mode: int | None = None) -> bytes:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or path.resolve() != path:
        raise ValueError(f'拒绝链接或非普通文件：{path.name}')
    if mode is not None and stat.S_IMODE(info.st_mode) != mode:
        raise ValueError(f'文件权限不匹配：{path.name}')
    return path.read_bytes()


def _runtime(tree: Path) -> dict[str, bytes]:
    manifest = json.loads(_read(tree / '.skillhub-release.json'))
    registry = _read(tree / REGISTRY)
    if manifest['schemaVersion'] != 1 or manifest['registry'] != {
        'path': REGISTRY, 'sha256': hashlib.sha256(registry).hexdigest(),
    }:
        raise ValueError('发布清单版本或 registry 摘要错误')
    entry = json.loads(registry)['skills']['fern-flow']
    if (entry['status'], entry['visibility'], entry['path']) != ('published', 'public', SKILL):
        raise ValueError('FernFlow 未在 registry 中公开发布')
    skill, = [item for item in manifest['skills'] if item['id'] == 'fern-flow']
    if skill['path'] != SKILL or skill['sourcePath'] != SKILL or skill['bins'] != {}:
        raise ValueError('FernFlow 发布路径或入口异常')
    files = {}
    for item in skill['files']:
        name = item['path']
        if name not in PUBLIC or name in files or item['mode'] not in (0o644, 0o755):
            raise ValueError('存在未审核、重复或权限异常的文件')
        data = _read(tree / SKILL / name, item['mode'])
        if hashlib.sha256(data).hexdigest() != item['sha256']:
            raise ValueError(f'文件摘要不匹配：{name}')
        files[name] = data
    if missing := PUBLIC - files.keys():
        raise ValueError(f'缺少运行文件：{sorted(missing)}')
    return files


def _verify(archive: Path, files: dict[str, bytes]) -> None:
    if archive.stat().st_size > 8 * 1024**2:
        raise ValueError('压缩包超过 8 MiB')
    expected = {f'package/{name}': data for name, data in files.items()}
    with tarfile.open(archive, 'r:gz') as package:
        for member in package:
            data = expected.pop(member.name, None)
            if data is None or not member.isfile() or package.extractfile(member).read() != data:
                raise ValueError('npm 包文件集合或内容不符')
            if member.name == f'package/{BIN}' and not member.mode & 0o111:
                raise ValueError('npm 入口不可执行')
    if expected:
        raise ValueError(f'npm 包缺少文件：{sorted(expected)}')


def _stable_version(value: object) -> str:
    if not isinstance(value, str) or not re.fullmatch(r'(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}', value):
        raise ValueError('请输入稳定版本号 X.Y.Z')
    return value


def _metadata(version: str | None) -> dict:
    meta = json.loads(_read(HERE / 'package.json'))
    if (not isinstance(meta, dict) or meta.get('private') is not True
            or meta.keys() != {'name', 'version', 'private', 'description', 'license', 'bin', 'files', 'publishConfig'}
            or meta['name'] != 'fern-flow' or meta['license'] != 'MIT'
            or not isinstance(meta['description'], str) or not meta['description'].strip()
            or meta['bin'] != {'fern-flow': BIN} or meta['files'] != [BIN, 'skills/fern-flow']
            or meta['publishConfig'] != {'registry': 'https://registry.npmjs.org/', 'access': 'public'}):
        raise ValueError('请核对公共包 package.json 模板的字段、入口和发布范围')
    del meta['private']
    _stable_version(meta['version'])
    if version is not None:
        meta['version'] = _stable_version(version)
    return meta


def pack(tree: Path, version: str | None, output: Path) -> Path:
    """生成并核验独立的公共 npm tarball，版本传入 None 时采用模板版本。"""
    metadata = _metadata(version)
    runtime = _runtime(tree.resolve(strict=True))
    metadata['fernFlowFiles'] = {name: hashlib.sha256(data).hexdigest()
                                 for name, data in sorted(runtime.items())}
    files = {
        **{f'skills/fern-flow/{name}': data for name, data in runtime.items()},
        'package.json': (json.dumps(metadata, ensure_ascii=False, indent=2) + '\n').encode(),
        'README.md': _read(HERE / 'README.md'),
        'LICENSE': runtime['references/license.md'],
        BIN: _read(HERE / 'fern-flow.mjs'),
    }
    if sum(map(len, files.values())) > 8 * 1024**2:
        raise ValueError('超出安装器的 8 MiB 副本限制')
    name = f"fern-flow-{metadata['version']}.tgz"
    with tempfile.TemporaryDirectory(prefix='fern-flow-') as stage:
        for rel, data in files.items():
            if SENSITIVE.search(data.decode()):
                raise ValueError(f'公开文件含敏感信息：{rel}')
            path = Path(stage) / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            path.chmod(0o755 if rel == BIN else 0o644)
        subprocess.run(['npm', 'pack', '--offline', '--ignore-scripts', '--json'],
                       cwd=stage, check=True, stdout=subprocess.DEVNULL)
        archive = Path(stage) / name
        _verify(archive, files)
        output.mkdir(parents=True, exist_ok=True)
        with archive.open('rb') as source, (output / name).open('xb') as dest:
            shutil.copyfileobj(source, dest)
    return output / name


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('tree', type=Path, help='SkillHub release tree')
    parser.add_argument('version', nargs='?', help='临时覆盖 package.json 中的稳定版本号 X.Y.Z')
    parser.add_argument('output', type=Path, help='输出目录')
    args = parser.parse_args()
    try:
        print(pack(args.tree, args.version, args.output))
    except (OSError, ValueError, KeyError, TypeError, tarfile.TarError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f'FernFlow 打包失败：{exc}\n')
