"""Stage and verify MyLevis Hub Skill files before advertising a release."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
from urllib.request import urlopen
from zipfile import ZIP_STORED, ZipFile, ZipInfo


ROOT = Path(__file__).resolve().parents[1]
SKILL_PATH = ROOT / 'skills' / 'mylevis-hub'
OSS = 'https://oss-ai-market.oss-cn-shenzhen.aliyuncs.com/mylevis-prod/mcp-hub/'
VERSION = r'(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}'
CONTENTS = ('SKILL.md', 'agents/openai.yaml')
WORKBUDDY = ROOT / 'connectors' / 'workbuddy'


def skill_version(text):
    frontmatter = text.split('---', 2)[1] if text.startswith('---\n') else ''
    match = re.search(rf'^  version: "({VERSION})"$', frontmatter, re.MULTILINE)
    if not match:
        raise ValueError('SKILL.md needs a metadata.version with a stable x.y.z version')
    return match.group(1)


def release_paths(version):
    return (
        f'skills/{version}/mylevis-hub.zip',
        'skills/mylevis-hub.zip',
        'guide.md',
    )


def render_guide(source, version, digest):
    source, count_version = re.subn(rf'本指南与 Skill {VERSION} 配套', f'本指南与 Skill {version} 配套', source)
    source, count_url = re.subn(
        rf'\[Skill {VERSION} ZIP\]\({re.escape(OSS)}skills/{VERSION}/mylevis-hub\.zip\)',
        f'[Skill {version} ZIP]({OSS}skills/{version}/mylevis-hub.zip)',
        source,
    )
    source, count_hash = re.subn(r'(?m)^[0-9a-f]{64}$', digest, source)
    if (count_version, count_url, count_hash) != (1, 1, 1):
        raise ValueError('The official guide must contain one release version, one pinned ZIP and one SHA-256')
    return source


def write_zip(path, files):
    path.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(path, 'w') as archive:
        for name, content in files.items():
            info = ZipInfo(name)
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(info, content, compress_type=ZIP_STORED)


def stage(output, version):
    pinned, stable, guide = (output / name for name in release_paths(version))
    files = {
        f'mylevis-hub/{relative}': (SKILL_PATH / relative).read_text(encoding='utf-8').encode()
        for relative in CONTENTS
    }
    write_zip(pinned, files)
    archive_bytes = pinned.read_bytes()
    stable.write_bytes(archive_bytes)
    guide_bytes = render_guide(
        (ROOT / 'docs' / 'quickstart.md').read_text(encoding='utf-8'),
        version,
        sha256(archive_bytes).hexdigest(),
    ).encode()
    guide.write_bytes(guide_bytes)
    (ROOT / 'docs' / 'quickstart.md').write_bytes(guide_bytes)
    metadata = json.loads((WORKBUDDY / 'connector-meta.json').read_text(encoding='utf-8'))
    metadata['version'] = version
    connector_files = {
        'connector-meta.json': (json.dumps(metadata, ensure_ascii=False, indent=2) + '\n').encode(),
        'mcp.json': (WORKBUDDY / 'mcp.json').read_bytes(),
        'icon.png': (WORKBUDDY / 'icon.png').read_bytes(),
        'skills/mylevis-hub/SKILL.md': files['mylevis-hub/SKILL.md'],
    }
    write_zip(output / 'workbuddy' / 'mylevis-hub.zip', connector_files)


def mark(output, version, verify_published):
    paths = release_paths(version)
    archive_bytes, stable_bytes, guide_bytes = [(output / path).read_bytes() for path in paths]
    if archive_bytes != stable_bytes:
        raise ValueError('The pinned and stable ZIPs have different content')
    with ZipFile(output / paths[0]) as archive:
        if set(archive.namelist()) != {f'mylevis-hub/{item}' for item in CONTENTS}:
            raise ValueError('The ZIP does not contain the official Skill files')
        if archive.testzip() is not None or skill_version(archive.read('mylevis-hub/SKILL.md').decode()) != version:
            raise ValueError('The ZIP does not contain the expected Skill version')
        for relative in CONTENTS:
            if archive.read(f'mylevis-hub/{relative}') != (SKILL_PATH / relative).read_text(encoding='utf-8').encode():
                raise ValueError('The staged Skill differs from the current source; stage again')
    guide = guide_bytes.decode()
    if guide_bytes != (ROOT / 'docs' / 'quickstart.md').read_text(encoding='utf-8').encode():
        raise ValueError('The staged guide differs from docs/quickstart.md')
    if render_guide(guide, version, sha256(archive_bytes).hexdigest()) != guide:
        raise ValueError('The guide version, ZIP link or SHA-256 does not match the release')
    if verify_published:
        for path, expected in zip(paths, (archive_bytes, stable_bytes, guide_bytes), strict=True):
            with urlopen(OSS + path, timeout=15) as response:
                if response.read(len(expected) + 1) != expected:
                    raise ValueError(f'Published object differs from the staged release: {path}')
    temp = output / 'latest.json.tmp'
    temp.write_bytes((json.dumps({'version': version}, separators=(',', ':')) + '\n').encode())
    temp.replace(output / 'latest.json')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('stage', 'mark'))
    parser.add_argument('output', type=Path)
    parser.add_argument('--verify-published', action='store_true', help='Verify the three public OSS objects before marking')
    args = parser.parse_args()
    if args.verify_published and args.action != 'mark':
        parser.error('--verify-published applies to mark')
    try:
        version = skill_version((SKILL_PATH / 'SKILL.md').read_text(encoding='utf-8'))
        if args.action == 'stage':
            stage(args.output, version)
        else:
            mark(args.output, version, args.verify_published)
    except (ValueError, OSError) as error:
        parser.exit(1, f'{error}\n')


if __name__ == '__main__':
    main()
