"""Build the installable add-on from a Git commit, excluding local experiments."""
import argparse
from copy import copy
import hashlib
import re
import subprocess
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNTIME_DIRS = ('blender', 'core', 'definitions', 'resources', 'updater', 'utilities')
EXCLUDED = {
    'sr_impex/resources/assets/BattleforgeMaterial.blend',
    'sr_impex/resources/assets/blender_assets.cats.txt',
    'sr_impex/resources/assets/earth-cubemap.dds',
    'sr_impex/resources/texconv.dll',
    'sr_impex/resources/vgmstream/in_vgmstream.dll',
    'sr_impex/resources/vgmstream/xmp-vgmstream.dll',
    'sr_impex/blender/forge_capture.js',
    'sr_impex/blender/forge_protocol.py',
    'sr_impex/blender/forge_runtime.js',
    'sr_impex/blender/forge_scenarios.js',
    'sr_impex/blender/forge_view.py',
    'sr_impex/blender/forge_worker.py',
    'sr_impex/utilities/forge_material_test.py',
}


def included(name):
    if name in EXCLUDED or name.endswith('/'):
        return False
    if name in {'license', 'sr_impex/LICENSE', 'sr_impex/THIRD_PARTY_NOTICES.md', 'sr_impex/__init__.py'}:
        return True
    if any(part in {'__pycache__', 'asset_cache', 'temp'} for part in Path(name).parts):
        return False
    if name.endswith(('.pyc', '.pyo')):
        return False
    return any(name.startswith(f'sr_impex/{directory}/') for directory in RUNTIME_DIRS)


def build(ref='HEAD', version=None, output_dir=None):
    commit = subprocess.check_output(
        ['git', 'rev-parse', '--verify', f'{ref}^{{commit}}'], cwd=ROOT, text=True).strip()
    source = subprocess.check_output(
        ['git', 'show', f'{commit}:sr_impex/__init__.py'], cwd=ROOT, text=True)
    match = re.search(r'"version":\s*\((\d+),\s*(\d+),\s*(\d+)\)', source)
    if not match:
        raise SystemExit('Add-on version not found')
    base_version = '.'.join(match.groups())
    channel = re.search(r'^RELEASE_CHANNEL\s*=\s*"([^"]+)"', source, re.MULTILINE)
    expected = base_version + ('-' + channel[1] if channel else '')
    version = version or expected
    if version != expected or not re.fullmatch(r'\d+\.\d+\.\d+(?:-rc\.\d+)?', version):
        raise SystemExit(f'Release version must match committed metadata: {expected}')
    output_dir = Path(output_dir or ROOT / 'artifacts').resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    package = output_dir / f'SR-ImpEx-for-Blender-{version}.zip'
    with tempfile.TemporaryDirectory(prefix='sr-release-') as folder:
        archived = Path(folder) / 'committed.zip'
        subprocess.run(['git', 'archive', '--format=zip', f'--output={archived}',
                        commit, '--', 'sr_impex', 'license'], cwd=ROOT, check=True)
        with zipfile.ZipFile(archived) as original, zipfile.ZipFile(
                package, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=9) as output:
            for entry in original.infolist():
                if included(entry.filename):
                    destination = copy(entry)
                    destination.compress_type = zipfile.ZIP_DEFLATED
                    output.writestr(destination, original.read(entry.filename))
            output.comment = f'SR-ImpEx {version}; commit {commit}'.encode('ascii')
    with zipfile.ZipFile(package) as archive:
        if archive.testzip():
            raise SystemExit('Package integrity check failed')
        for required in ('license', 'sr_impex/LICENSE', 'sr_impex/THIRD_PARTY_NOTICES.md',
                         'sr_impex/__init__.py',
                         'sr_impex/updater/COPYING.GPL-2.0.txt',
                         'sr_impex/resources/LICENSE', 'sr_impex/resources/vgmstream/COPYING'):
            if required not in archive.namelist():
                raise SystemExit(f'Package is missing {required}')
        count = len(archive.namelist())
    checksum = hashlib.sha256(package.read_bytes()).hexdigest()
    package.with_suffix('.zip.sha256').write_text(
        f'{checksum}  {package.name}\n', encoding='ascii')
    print(f'Commit: {commit}\nPackage: {package}\nFiles: {count}\nSHA256: {checksum}')
    return package


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ref', default='HEAD')
    parser.add_argument('--version')
    parser.add_argument('--output-dir', type=Path)
    args = parser.parse_args()
    build(args.ref, args.version, args.output_dir)
