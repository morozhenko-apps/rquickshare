"""Exercise archive admission against a real, non-executed Debian test fixture."""
import hashlib
from pathlib import Path
import stat
import sys
import tempfile
import unittest
import warnings
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import native_installed_candidate as candidate
import test_native_deb


class InstalledCandidateTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        artifact = test_native_deb.NativeDebTests().create(self.root, version='1.0.3-1')
        self.package = artifact.read_bytes()
        self.digest = hashlib.sha256(self.package).hexdigest()
        self.sidecar = f'{self.digest}  {candidate.PACKAGE}\n'.encode()
        self.archive = self.root / 'artifact.zip'
        self.output = self.root / 'candidate'

    def write(self, members):
        with warnings.catch_warnings(), zipfile.ZipFile(self.archive, 'w') as archive:
            warnings.filterwarnings('ignore', message='Duplicate name:')
            for name, value in members:
                archive.writestr(name, value)
        return hashlib.sha256(self.archive.read_bytes()).hexdigest()

    def members(self):
        return [(candidate.PACKAGE, self.package), (candidate.PACKAGE + '.sha256', self.sidecar)]

    def test_given_exact_real_archive_when_verified_then_only_exact_files_are_staged(self):
        digest = self.write(self.members())
        candidate.extract_verified(self.archive, self.output, digest, self.digest)
        self.assertEqual(sorted(path.name for path in self.output.iterdir()), sorted(name for name, _ in self.members()))
        self.assertEqual((self.output / candidate.PACKAGE).read_bytes(), self.package)
        self.assertEqual((self.output / (candidate.PACKAGE + '.sha256')).read_bytes(), self.sidecar)
        with self.assertRaises(ValueError):
            candidate.extract_verified(self.archive, self.output, digest, self.digest)
        self.assertEqual((self.output / candidate.PACKAGE).read_bytes(), self.package)

    def test_given_wrong_digest_when_verified_then_no_output(self):
        digest = self.write(self.members())
        for archive_sha, package_sha in [('', self.digest), ('0'*64, self.digest), (digest, ''), (digest, '0'*64), (digest.upper(), self.digest)]:
            with self.subTest(archive_sha=archive_sha, package_sha=package_sha), self.assertRaises(ValueError):
                candidate.extract_verified(self.archive, self.output, archive_sha, package_sha)
            self.assertFalse(self.output.exists())

    def test_given_malformed_inventory_when_verified_then_no_output(self):
        package, sidecar = self.members()
        link = zipfile.ZipInfo(candidate.PACKAGE)
        link.create_system = 3
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        for members in [[package], [sidecar], [package, sidecar, ('extra', b'other')],
                        [package, package, sidecar], [('../' + package[0], package[1]), sidecar],
                        [(link, b'elsewhere'), sidecar], [(package[0], b''), sidecar],
                        [package, (sidecar[0], b'x'*257)], [package, (sidecar[0], b'wrong')],
                        [(package[0], b'wrong'), sidecar]]:
            with self.subTest(members=[str(name) for name, _ in members]), self.assertRaises(ValueError):
                candidate.extract_verified(self.archive, self.output, self.write(members), self.digest)
            self.assertFalse(self.output.exists())
        self.assertFalse((self.root.parent / candidate.PACKAGE).exists())

    def test_given_wrong_deb_identity_with_matching_digests_when_verified_then_no_output(self):
        other = self.root / 'other'
        other.mkdir()
        artifact = test_native_deb.NativeDebTests().create(other, version='1.0.2-1')
        data = artifact.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        archive = self.write([(candidate.PACKAGE, data), (candidate.PACKAGE + '.sha256', f'{digest}  {candidate.PACKAGE}\n'.encode())])
        with self.assertRaises(ValueError):
            candidate.extract_verified(self.archive, self.output, archive, digest)
        self.assertFalse(self.output.exists())
