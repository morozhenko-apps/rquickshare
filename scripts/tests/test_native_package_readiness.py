"""Run actual maintainer scripts only against isolated synthetic package roots."""
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ASSETS = Path(__file__).parents[2] / "native_desktop/packaging"
WORKERS = ("usr/bin/rquickshare", "usr/libexec/rquickshare-daemon")
MANIFEST = "usr/share/rquickshare-native/ready-v1.sha256"
RECEIPT = "var/lib/rquickshare-native/ready-v1.sha256"


class PackageReadinessTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        for index, name in enumerate(WORKERS):
            target = self.root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(f"synthetic-worker-{index}".encode())
            target.chmod(0o755)
        (self.root / MANIFEST).parent.mkdir(parents=True)
        self.manifest("1.0.3-1")

    def manifest(self, version):
        text = f"rquickshare-ready-v1 {version}\n" + "".join(
            f"{hashlib.sha256((self.root / name).read_bytes()).hexdigest()}  {name}\n"
            for name in WORKERS
        )
        (self.root / MANIFEST).write_text(text)
        return text.encode()

    def run_script(self, name="postinst-ready", action="configure"):
        return subprocess.run(["/bin/sh", str(ASSETS / name), action], env=dict(os.environ, DPKG_ROOT=str(self.root)), capture_output=True, timeout=10)

    def test_given_complete_configure_when_both_workers_match_then_exact_receipt_is_published(self):
        self.assertEqual(self.run_script(action="abort-upgrade").returncode, 0)
        self.assertFalse((self.root / RECEIPT).exists())
        self.assertEqual(self.run_script().returncode, 0)
        self.assertEqual((self.root / RECEIPT).read_bytes(), (self.root / MANIFEST).read_bytes())
        self.assertEqual((self.root / RECEIPT).stat().st_mode & 0o777, 0o644)
        self.assertEqual(self.run_script().returncode, 0)
        self.assertEqual(list((self.root / RECEIPT).parent.iterdir()), [self.root / RECEIPT])

    def test_given_partial_unpack_when_configure_runs_then_old_receipt_is_not_replaced(self):
        self.assertEqual(self.run_script().returncode, 0)
        old = (self.root / RECEIPT).read_bytes()
        first = self.root / WORKERS[0]
        second = self.root / WORKERS[1]
        first.write_bytes(b"new desktop")
        second.write_bytes(b"new daemon")
        wanted = self.manifest("1.0.4-1")
        second.write_bytes(b"old daemon")
        self.assertNotEqual(self.run_script().returncode, 0)
        self.assertEqual((self.root / RECEIPT).read_bytes(), old)
        self.assertNotEqual(old, wanted)
        second.write_bytes(b"new daemon")
        self.assertEqual(self.run_script().returncode, 0)
        self.assertEqual((self.root / RECEIPT).read_bytes(), wanted)

    def test_given_untrusted_or_missing_input_when_configure_runs_then_no_receipt(self):
        valid = (self.root / MANIFEST).read_bytes()
        for bad in (b"", b"rquickshare-ready-v1 1.0.3-1\n", valid + b"extra\n", valid.replace(b"usr/bin/rquickshare", b"etc/passwd")):
            (self.root / MANIFEST).write_bytes(bad)
            self.assertNotEqual(self.run_script().returncode, 0)
            self.assertFalse((self.root / RECEIPT).exists())
        (self.root / MANIFEST).write_bytes(valid)
        worker = self.root / WORKERS[1]
        worker.unlink()
        self.assertNotEqual(self.run_script().returncode, 0)
        worker.symlink_to(self.root / WORKERS[0])
        self.assertNotEqual(self.run_script().returncode, 0)
        self.assertFalse((self.root / RECEIPT).exists())

    def test_given_symlinked_state_when_configure_runs_then_target_not_touched(self):
        state = (self.root / RECEIPT).parent
        state.parent.mkdir(parents=True)
        other = self.root / "other"
        other.mkdir()
        state.symlink_to(other, target_is_directory=True)
        self.assertNotEqual(self.run_script().returncode, 0)
        self.assertEqual(list(other.iterdir()), [])

    def test_given_existing_receipt_when_upgrade_or_remove_then_only_remove_clears_own_receipt(self):
        self.assertEqual(self.run_script().returncode, 0)
        receipt = self.root / RECEIPT
        other = receipt.parent / "unrelated"
        other.write_bytes(b"preserve")
        self.assertEqual(self.run_script("postrm-ready", "upgrade").returncode, 0)
        self.assertTrue(receipt.exists())
        self.assertEqual(self.run_script("postrm-ready", "remove").returncode, 0)
        self.assertFalse(receipt.exists())
        self.assertEqual(other.read_bytes(), b"preserve")
        self.assertEqual(self.run_script("postrm-ready", "purge").returncode, 0)
        self.assertTrue(other.exists())


if __name__ == "__main__":
    unittest.main()
