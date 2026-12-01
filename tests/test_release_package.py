"""Exercise the commit-only package boundary, including the deferred Forge."""
import hashlib
import importlib.util
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    'release_builder', Path(__file__).resolve().parents[1] / 'tools/build_release.py')
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)


class ReleasePackageTests(unittest.TestCase):
    def test_build_uses_committed_runtime_and_not_working_files(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            def put(name, content):
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content, encoding='utf-8')
            fixtures = {
                'license': 'project license',
                'sr_impex/LICENSE': 'add-on license',
                'sr_impex/THIRD_PARTY_NOTICES.md': 'third-party notices',
                'sr_impex/__init__.py': 'bl_info = {"version": (4, 0, 0)}\nRELEASE_CHANNEL = "rc.1"\n',
                'sr_impex/blender/editor.py': '# committed',
                'sr_impex/blender/forge_view.py': '# deferred',
                'sr_impex/utilities/forge_environment.py': '# normal Blender rendering',
                'sr_impex/docs/research.md': 'private research',
                'sr_impex/resources/assets/BattleforgeMaterial.blend': 'obsolete',
                'sr_impex/resources/LICENSE': 'converter license',
                'sr_impex/resources/vgmstream/COPYING': 'codec notices',
                'sr_impex/updater/COPYING.GPL-2.0.txt': 'updater license',
            }
            for name, content in fixtures.items():
                put(name, content)
            def git(*args):
                return subprocess.run(['git', *args], cwd=root, check=True, capture_output=True)
            git('init')
            git('add', '.')
            git('-c', 'user.name=Release Test', '-c', 'user.email=test@example.invalid',
                '-c', 'commit.gpgsign=false', 'commit', '-m', 'Fixture')
            put('sr_impex/blender/editor.py', '# uncommitted edit')
            put('sr_impex/blender/experiment.py', '# untracked')
            original_root = builder.ROOT
            try:
                builder.ROOT = root
                package = builder.build(output_dir=root / 'output')
                with zipfile.ZipFile(package) as archive:
                    self.assertEqual(archive.read('sr_impex/blender/editor.py'), b'# committed')
                    self.assertIn('sr_impex/utilities/forge_environment.py', archive.namelist())
                    self.assertNotIn('sr_impex/blender/experiment.py', archive.namelist())
                    self.assertFalse(any('forge_view' in p or '/docs/' in p or p.endswith('.blend')
                                         for p in archive.namelist()))
                    self.assertIn(b'commit ', archive.comment)
                digest = hashlib.sha256(package.read_bytes()).hexdigest()
                self.assertEqual(package.with_suffix('.zip.sha256').read_text().split()[0], digest)
                with self.assertRaisesRegex(SystemExit, 'committed metadata'):
                    builder.build(version='4.0.0', output_dir=root / 'output')
            finally:
                builder.ROOT = original_root


if __name__ == '__main__':
    unittest.main()
