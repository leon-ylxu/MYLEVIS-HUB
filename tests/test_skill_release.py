import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]


class SkillReleaseTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.source = root / 'source'
        self.output = root / 'output'
        for relative in ('skills/mylevis-hub', 'connectors/workbuddy'):
            shutil.copytree(ROOT / relative, self.source / relative)
        for relative in ('scripts/prepare_skill_release.py', 'docs/quickstart.md'):
            target = self.source / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / relative, target)

    def release(self, action, *, check=True):
        return subprocess.run(
            [sys.executable, str(self.source / 'scripts' / 'prepare_skill_release.py'), action, str(self.output)],
            capture_output=True, text=True, check=check,
        )

    def test_marker_matches_the_downloads_and_guide(self):
        self.release('stage')
        marker = self.output / 'latest.json'
        self.assertFalse(marker.exists())
        self.release('mark')
        payload = json.loads(marker.read_text(encoding='utf-8'))
        self.assertEqual(list(payload), ['version'])
        version = payload['version']
        pinned = self.output / 'skills' / version / 'mylevis-hub.zip'
        stable = self.output / 'skills' / 'mylevis-hub.zip'
        guide = (self.output / 'guide.md').read_text(encoding='utf-8')
        self.assertEqual(pinned.read_bytes(), stable.read_bytes())
        self.assertIn(f'Skill {version} ZIP', guide)
        self.assertIn(hashlib.sha256(pinned.read_bytes()).hexdigest(), guide)
        with ZipFile(pinned) as archive:
            self.assertEqual(set(archive.namelist()), {'mylevis-hub/SKILL.md', 'mylevis-hub/agents/openai.yaml'})
            self.assertIn(f'version: "{version}"', archive.read('mylevis-hub/SKILL.md').decode())

    def test_incomplete_release_leaves_the_previous_marker_in_place(self):
        self.release('stage')
        self.release('mark')
        marker = self.output / 'latest.json'
        previous = marker.read_bytes()
        stable = self.output / 'skills' / 'mylevis-hub.zip'
        stable.write_bytes(b'different archive')
        result = self.release('mark', check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(marker.read_bytes(), previous)

    def test_workbuddy_package_reuses_the_skill_and_oauth_connection(self):
        self.release('stage')
        with ZipFile(self.output / 'workbuddy' / 'mylevis-hub.zip') as archive:
            self.assertEqual(set(archive.namelist()), {
                'connector-meta.json', 'mcp.json', 'icon.png',
                'skills/mylevis-hub/SKILL.md',
            })
            source = (self.source / 'skills' / 'mylevis-hub' / 'SKILL.md').read_text(encoding='utf-8')
            self.assertEqual(archive.read('skills/mylevis-hub/SKILL.md').decode(), source)
            metadata = json.loads(archive.read('connector-meta.json'))
            self.assertIn(f'version: "{metadata["version"]}"', source)
            self.assertEqual(metadata['source'], 'mylevis-hub')
            self.assertEqual(metadata['auth_mode'], 'server-side')
            self.assertEqual(metadata['server_auth']['auth_type'], 'mcp_oauth')
            oauth = metadata['server_auth']['data']['mcp_oauth']
            self.assertEqual(oauth['scopes'], 'mcp:call')
            servers = json.loads(archive.read('mcp.json'))['mcpServers']
            self.assertEqual(list(servers), ['mylevis-hub'])
            self.assertEqual(servers['mylevis-hub']['type'], 'streamableHttp')
            self.assertEqual(servers['mylevis-hub']['url'], oauth['server_url'])
            self.assertTrue(oauth['server_url'].startswith('https://'))
            self.assertNotIn('headers', servers['mylevis-hub'])

    def test_guide_changed_after_staging_cannot_be_marked_as_published(self):
        self.release('stage')
        guide = self.output / 'guide.md'
        guide.write_bytes(guide.read_bytes() + b'\nDifferent update instructions.\n')
        result = self.release('mark', check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('staged guide differs from docs/quickstart.md', result.stderr)
        self.assertFalse((self.output / 'latest.json').exists())

    def test_stage_keeps_the_repository_guide_in_sync_when_skill_content_changes(self):
        skill = self.source / 'skills' / 'mylevis-hub' / 'SKILL.md'
        skill.write_bytes(skill.read_bytes() + b'\nAdditional usage guidance.\n')
        self.release('stage')
        guide = (self.output / 'guide.md').read_bytes()
        self.assertEqual((self.source / 'docs' / 'quickstart.md').read_bytes(), guide)
        self.release('mark')

    def test_skill_changed_after_staging_cannot_be_marked_as_published(self):
        self.release('stage')
        skill = self.source / 'skills' / 'mylevis-hub' / 'SKILL.md'
        skill.write_bytes(skill.read_bytes() + b'\nNew instructions after staging.\n')
        result = self.release('mark', check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('staged Skill differs from the current source', result.stderr)
        self.assertFalse((self.output / 'latest.json').exists())
