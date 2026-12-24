#!/usr/bin/env python3
"""Verify the exact candidate archive before an isolated installed acceptance run."""
import argparse
import hashlib
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
import zipfile

import native_apt
import native_deb

PACKAGE = 'rquickshare-native_1.0.3-1_amd64.deb'
IDLE_FIXTURE = 'rquickshare-native_1.0.3-2_amd64.deb'


def extract_verified(archive, output, archive_sha256, package_sha256):
    for value in (archive_sha256, package_sha256):
        native_apt.require(re.fullmatch(r'[0-9a-f]{64}', value), 'Expected exact SHA-256 digest')
    native_apt.require(native_apt.digest(archive) == archive_sha256, 'Artifact archive digest mismatch')
    sidecar = PACKAGE + '.sha256'
    with zipfile.ZipFile(archive) as source:
        members = source.infolist()
        native_apt.require(sorted(member.filename for member in members) == sorted([PACKAGE, sidecar]),
                           'Unexpected candidate artifact inventory')
        for member in members:
            kind = stat.S_IFMT(member.external_attr >> 16)
            native_apt.require(kind in (0, stat.S_IFREG) and not member.is_dir()
                               and 0 < member.file_size <= (256 if member.filename == sidecar else native_apt.MAX_PACKAGE),
                               'Unexpected candidate artifact member')
        native_apt.require(source.read(sidecar) == f'{package_sha256}  {PACKAGE}\n'.encode(),
                           'Candidate checksum sidecar mismatch')
        with native_apt.stage(output) as target:
            package = target / PACKAGE
            with source.open(PACKAGE) as data, package.open('xb') as destination:
                shutil.copyfileobj(data, destination)
            (target / sidecar).write_bytes(source.read(sidecar))
            native_apt.require(native_apt.digest(package) == package_sha256, 'Candidate package digest mismatch')
            fields = native_deb.verify(package, smoke=False)
            native_apt.require(fields['Version'] == '1.0.3-1' and fields['Architecture'] == 'amd64',
                               'Candidate package identity mismatch')


def derive_idle_revision(package, output):
    """Produce a private test-only next Debian revision from verified payloads."""
    fields = native_deb.verify(package, smoke=False)
    native_apt.require(fields['Version'] == '1.0.3-1' and fields['Architecture'] == 'amd64',
                       'Idle fixture source identity mismatch')
    with native_apt.stage(output) as target:
        with tempfile.TemporaryDirectory(prefix='rqs-idle-revision-', dir=target.parent) as temporary:
            root = Path(temporary) / 'package'
            subprocess.run(['dpkg-deb', '--raw-extract', str(package), str(root)], check=True)
            control = root / 'DEBIAN/control'
            contents, count = re.subn(rb'^Version: 1\.0\.3-1$', b'Version: 1.0.3-2',
                                      control.read_bytes(), flags=re.MULTILINE)
            native_apt.require(count == 1, 'Unexpected fixture control version')
            control.write_bytes(contents)
            for name, (payload, mode) in native_deb.control_scripts('1.0.3-2').items():
                script = root / 'DEBIAN' / name
                script.write_bytes(payload)
                script.chmod(mode)
            native_deb.write_readiness_manifest(root, '1.0.3-2')
            fixture = target / IDLE_FIXTURE
            subprocess.run(['dpkg-deb', '--root-owner-group', '--build', str(root), str(fixture)],
                           check=True, stdout=subprocess.DEVNULL)
            fixture.with_suffix('.deb.sha256').write_text(native_deb.checksum(fixture))
            native_apt.require(native_deb.verify(fixture, smoke=False) == fields | {'Version': '1.0.3-2'},
                               'Unexpected fixture package metadata')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--archive', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--archive-sha256', required=True)
    parser.add_argument('--package-sha256', required=True)
    args = parser.parse_args()
    extract_verified(args.archive, args.output, args.archive_sha256, args.package_sha256)
    print('PASS: independently identified candidate package and artifact archive')


if __name__ == '__main__':
    main()
