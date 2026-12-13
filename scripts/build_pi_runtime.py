#!/usr/bin/env python3
"""Build a relocatable Linux x86_64 pi tool runtime. Never deploy or execute it.

Requires local npm, curl and Python >=3.11. All downloads are pinned and SHA-256 checked.
Output defaults to vendor/pi-tools/runtime-linux-x64 (gitignored).
"""
import argparse
import hashlib
import json
import shutil
import subprocess
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'vendor/pi-tools'
DOWNLOADS = SOURCE / 'downloads'
ASSETS = [
    ('node', 'https://nodejs.org/dist/v24.22.3/node-v24.22.3-linux-x64.tar.xz',
     '4f2b175a6d53a5c617a80dba2676238a0688cef28c6da4eba35c7d844e66fcfb', 'bin/node'),
    ('rg', 'https://github.com/BurntSushi/ripgrep/releases/download/14.1.1/ripgrep-14.1.1-x86_64-unknown-linux-musl.tar.gz',
     '4cf9f2741e6c465ffdb7c26f38056a59e2a2544b51f7cc128ef28337eeae4d8e', 'rg'),
    ('fd', 'https://github.com/sharkdp/fd/releases/download/v10.3.0/fd-v10.3.0-x86_64-unknown-linux-musl.tar.gz',
     '2b6bfaae8c48f12050813c2ffe1884c61ea26e750d803df9c9114550a314cd14', 'fd'),
]

def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=SOURCE / 'runtime-linux-x64')
    args = parser.parse_args()
    output = args.output.resolve()
    if output.exists():
        raise SystemExit(f'Refusing to overwrite existing runtime: {output}')
    DOWNLOADS.mkdir(exist_ok=True)
    subprocess.run(['npm', 'ci', '--ignore-scripts', '--omit=dev', '--no-audit', '--no-fund'], cwd=SOURCE, check=True)
    with tempfile.TemporaryDirectory(prefix='loola-pi-build-') as temporary:
        staging = Path(temporary) / 'runtime'
        staging.mkdir()
        for name in ['upstream', 'node_modules']:
            shutil.copytree(SOURCE / name, staging / name)
        for name in ['bridge.mjs', 'catalog.json', 'package.json', 'package-lock.json', 'provenance.json', 'LICENSE.upstream', 'MODIFICATIONS.md']:
            shutil.copy2(SOURCE / name, staging / name)
        (staging / 'bin').mkdir()
        manifest = {'platform':'linux-x86_64', 'assets':[], 'package_lock_sha256':digest(SOURCE / 'package-lock.json')}
        for name, url, expected, executable in ASSETS:
            archive = DOWNLOADS / url.rsplit('/', 1)[1]
            if not archive.exists() or digest(archive) != expected:
                subprocess.run(['curl', '-fL', '--retry', '3', '--output', str(archive), url], check=True)
            if digest(archive) != expected:
                raise SystemExit(f'SHA-256 mismatch: {archive}')
            extracted = Path(temporary) / name
            extracted.mkdir()
            with tarfile.open(archive) as tar:
                tar.extractall(extracted, filter='data')
            top, = extracted.iterdir()
            shutil.copy2(top / executable, staging / 'bin' / name)
            (staging / 'bin' / name).chmod(0o755)
            license_dir = staging / 'licenses' / name
            license_dir.mkdir(parents=True)
            for license_file in top.glob('*'):
                if license_file.is_file() and ('LICENSE' in license_file.name.upper() or 'COPYING' in license_file.name.upper() or 'UNLICENSE' in license_file.name.upper()):
                    shutil.copy2(license_file, license_dir / license_file.name)
            if not any(license_dir.iterdir()):
                raise SystemExit(f'Archive has no license: {name}')
            manifest['assets'].append({'name':name,'url':url,'archive_sha256':expected,'binary_sha256':digest(staging/'bin'/name)})
        (staging / 'runtime-manifest.json').write_text(json.dumps(manifest, indent=2)+'\n')
        output.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(staging, output)
    print(output)

if __name__ == '__main__':
    main()
