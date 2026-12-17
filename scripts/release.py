"""准备发布附件；仅 publish 子命令写 GitHub，不负责向 npm 发布。"""

import argparse
import hashlib
import json
import re
import subprocess
import sys
import time
from datetime import date
from pathlib import Path

from pack import REPO, SKILL, _stable_version, pack

HISTORICAL_TAGS = ('v0.2.0', 'v0.2.1')


def release_notes(changelog: str, version: str) -> str:
    """提取指定稳定版的正文，排除其他版本和文末的链接定义。"""
    sections = re.split(r'^##[ \t]+(.+)$', changelog, flags=re.M)
    matches = [(heading, body) for heading, body in zip(sections[1::2], sections[2::2])
               if heading.startswith(f'[{version}]')]
    if len(matches) != 1:
        raise ValueError(f'CHANGELOG.md 必须恰有一个 [{version}] 版本段')
    heading, body = matches[0]
    if not re.fullmatch(rf'\[{re.escape(version)}\] - \d{{4}}-\d{{2}}-\d{{2}}', heading):
        raise ValueError(f'版本标题格式错误：{heading}')
    date.fromisoformat(heading[-10:])
    notes = re.split(r'^\[[^\]]+\]:[ \t]+', body, maxsplit=1, flags=re.M)[0].strip()
    if not any(line.strip() and not line.startswith('#') for line in notes.splitlines()):
        raise ValueError(f'[{version}] 没有发布说明')
    return notes


def _registry_tarball(version: str) -> bytes:
    # 与受管更新器共用固定 registry、包名/版本、下载地址和 SHA-512 校验。
    sys.path.insert(0, str(REPO / SKILL / 'scripts'))
    try:
        from updater import _download, _metadata
        return _download(_metadata(version))
    finally:
        sys.path.pop(0)


def prepare(tag: str, output: Path, *, historical: bool = False) -> Path:
    """生成发布说明、原包及校验文件；历史版本只下载，不重新构建。"""
    version = _version(tag)
    notes = release_notes((REPO / 'CHANGELOG.md').read_text(encoding='utf-8'), version)
    if historical and tag not in HISTORICAL_TAGS:
        raise ValueError('只补发已有的 v0.2.0 和 v0.2.1')
    output.mkdir(parents=True, exist_ok=False)
    if historical:
        archive = output / f'fern-flow-{version}.tgz'
        archive.write_bytes(_registry_tarball(version))
    else:
        archive = pack(output, check_tag=tag)
    (output / 'notes.md').write_text(notes + '\n', encoding='utf-8')
    (output / 'SHA256SUMS').write_text(_checksum(archive), encoding='ascii')
    return archive


def _version(tag: str) -> str:
    if not tag.startswith('v'):
        raise ValueError('发布标签须为 vX.Y.Z')
    return _stable_version(tag[1:])


def _checksum(archive: Path) -> str:
    return f'{hashlib.sha256(archive.read_bytes()).hexdigest()}  {archive.name}\n'


def _gh(*args: str) -> str:
    return subprocess.check_output(['gh', *args], text=True)


def _existing(tag: str) -> tuple[dict | None, bool]:
    # 按标签查公开 Release 看不到未发布的草稿；失败重试必须能找到它。
    pages = json.loads(_gh('api', '--paginate', '--slurp', 'repos/{owner}/{repo}/releases'))
    releases = [r for page in pages for r in page]
    matches = [r for r in releases if r['tag_name'] == tag]
    if len(matches) > 1:
        raise ValueError(f'发现多个 {tag} Release，请人工核对')
    # 补发或重试旧版本不能挤掉更新的稳定版。
    newer = any(not r['draft'] and not r['prerelease']
                and re.fullmatch(r'v[0-9]+[.][0-9]+[.][0-9]+', r['tag_name'])
                and tuple(map(int, r['tag_name'][1:].split('.'))) > tuple(map(int, tag[1:].split('.')))
                for r in releases)
    return (matches[0] if matches else None), not newer and tag != 'v0.2.0'


def _after_write(tag: str, expected: dict[str, str]) -> tuple[dict, bool]:
    # GitHub 写入后列表可能暂时看不到草稿或新附件。只重读，不重复创建或上传。
    for delay in (0, 1, 2, 4):
        if delay:
            time.sleep(delay)
        release, latest = _existing(tag)
        if not release:
            continue
        assets = {a['name']: a.get('digest') for a in release['assets']}
        if not assets.items() <= expected.items():
            raise ValueError('现有 Release 附件不匹配，拒绝覆盖')
        if assets == expected:
            return release, latest
    raise ValueError('暂时无法确认草稿或附件，请稍后核对并重试')


def publish(tag: str, output: Path) -> None:
    """仅补齐匹配草稿缺少的附件；内容冲突时停止，绝不覆盖或移动标签。"""
    version = _version(tag)
    archive = output / f'fern-flow-{version}.tgz'
    sums = output / 'SHA256SUMS'
    notes = output / 'notes.md'
    body = release_notes((REPO / 'CHANGELOG.md').read_text(encoding='utf-8'), version)
    if notes.read_text(encoding='utf-8').strip() != body or sums.read_text('ascii') != _checksum(archive):
        raise ValueError('发布说明或校验文件不匹配')
    # 本地重打的同版包也能通过自己的 SHA256SUMS，但不能用来补发。
    if tag in HISTORICAL_TAGS and archive.read_bytes() != _registry_tarball(version):
        raise ValueError('历史附件与 npm 原包不同，请使用 backfill 准备附件')
    assets = {p.name: 'sha256:' + hashlib.sha256(p.read_bytes()).hexdigest() for p in (archive, sums)}
    title = f'FernFlow {tag}'
    release, latest = _existing(tag)
    if release is None:
        _gh('release', 'create', tag, '--verify-tag', '--draft', '--title', title, '--notes-file', str(notes))
        release, latest = _after_write(tag, {})
    if (not release or release['name'] != title or release['prerelease']
            or (release['body'] or '').replace('\r\n', '\n').strip() != body):
        raise ValueError('现有 Release 与预期不一致，请人工核对')
    remote = {a['name']: a.get('digest') for a in release['assets']}
    if not remote.items() <= assets.items() or (not release['draft'] and remote != assets):
        raise ValueError('现有 Release 附件不匹配，拒绝覆盖')
    if not release['draft']:
        return
    missing = [str(output / name) for name in assets if name not in remote]
    if missing:
        _gh('release', 'upload', tag, *missing)
        updated, latest = _after_write(tag, assets)
        if (not updated['draft'] or updated['name'] != title or updated['prerelease']
                or (updated['body'] or '').replace('\r\n', '\n').strip() != body):
            raise ValueError('上传期间草稿发生变化，请人工核对')
    _gh('api', 'repos/{owner}/{repo}/git/ref/tags/' + tag)
    _gh('release', 'edit', tag, '--draft=false', '--latest' if latest else '--latest=false')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['prepare', 'backfill', 'publish'])
    parser.add_argument('tag')
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    try:
        if args.action == 'publish':
            publish(args.tag, args.output)
        else:
            print(prepare(args.tag, args.output, historical=args.action == 'backfill'))
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f'FernFlow 发布失败：{exc}\n')
