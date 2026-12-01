"""Package the pinned sources and build instructions for bundled audio libraries."""
import hashlib
import json
import re
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def build():
    manifest_path = ROOT / 'tools/third_party_sources.json'
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    version = '.'.join(re.search(r'"version":\s*\((\d+),\s*(\d+),\s*(\d+)\)',
                                (ROOT / 'sr_impex/__init__.py').read_text(encoding='utf-8')).groups())
    output = ROOT / 'artifacts'
    cache = output / 'third-party-sources'
    cache.mkdir(parents=True, exist_ok=True)
    for name, entry in manifest.items():
        path = cache / name
        if not path.is_file():
            request = urllib.request.Request(entry['url'], headers={'User-Agent': 'SR-ImpEx-release'})
            with urllib.request.urlopen(request, timeout=60) as response:
                path.write_bytes(response.read())
        if hashlib.sha256(path.read_bytes()).hexdigest() != entry['sha256']:
            raise SystemExit(f'Source checksum mismatch: {name}')
    package = output / f'SR-ImpEx-third-party-sources-{version}.zip'
    with zipfile.ZipFile(package, 'w', compression=zipfile.ZIP_STORED) as archive:
        for name in manifest:
            archive.write(cache / name, name)
        archive.write(manifest_path, 'sources.json')
        archive.write(ROOT / 'sr_impex/THIRD_PARTY_NOTICES.md', 'THIRD_PARTY_NOTICES.md')
        archive.writestr('README.txt',
            'Source archives for the audio tools shipped with SR-ImpEx.\n'
            'The vgmstream-r2055.zip archive contains doc/BUILD.md, doc/BUILD-LIB.md,\n'
            'ext_libs/extra/ffmpeg_options.txt, source changes and build files.\n'
            'The other archives provide the referenced external library sources.\n'
            'These sources are optional for add-on users and are not an installable add-on.\n')
    with zipfile.ZipFile(package) as archive:
        if archive.testzip():
            raise SystemExit('Third-party source archive integrity check failed')
    checksum = hashlib.sha256(package.read_bytes()).hexdigest()
    package.with_suffix('.zip.sha256').write_text(
        f'{checksum}  {package.name}\n', encoding='ascii')
    print(f'Sources: {package}\nArchives: {len(manifest)}\nSHA256: {checksum}')
    return package


if __name__ == '__main__':
    build()
