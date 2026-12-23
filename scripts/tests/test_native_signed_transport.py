"""Real signed APT fixtures exercise frozen delivery across partial provider writes."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).parents[1]))
import native_apt as apt
import native_r2 as r2
import native_release_transport as transport
import native_signed_transport as signed
import test_native_apt as fixtures
from test_native_ci_archive import FakeS3
from test_native_r2 import Store, public_proof


class FrozenAptTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.NativeAptTests.setUpClass.__func__(cls)
        try:
            directory = cls.root / "next-fixture"
            directory.mkdir()
            candidate = fixtures.deb_test.NativeDebTests().create(
                directory, lambda tree: fixtures.NativeAptTests.change_version(tree, "1.0.1-1"))
            cls.next_unsigned = cls.root / "next-unsigned"
            apt.prepare([candidate], cls.next_unsigned, cls.now)
            cls.next_signed = cls.root / "next-signed"
            apt.sign(cls.next_unsigned, cls.next_signed, cls.home, cls.keyring, cls.fingerprint,
                     cls.now, cls.signed)
            cls.package_dir = cls.root / "candidate-package"
            cls.package_dir.mkdir()
            for path in (cls.next_signed / "linux").glob("*.deb*"):
                shutil.copyfile(path, cls.package_dir / path.name)
        except BaseException:
            cls.tearDownClass()
            raise

    @classmethod
    def tearDownClass(cls):
        fixtures.NativeAptTests.tearDownClass.__func__(cls)

    def prior_store(self, legacy=False):
        store = Store()
        objects, active = r2.publication(self.signed, self.keyring, self.fingerprint, now=self.now)
        for item in objects + [active]:
            store.assign(item.key, item.source.read_bytes())
        state = apt.verify(self.signed, self.keyring, self.fingerprint, self.now)
        manifest = r2.manifest_from_state(self.signed, state, "a" * 40, schema=1 if legacy else 2)
        store.assign("latest.json", json.dumps(manifest, indent=2, sort_keys=True).encode() + b"\n")
        return store

    def snapshot(self, root, store):
        snapshot = root / "snapshot.json"
        sha = signed.freeze(self.next_signed, self.signed, self.keyring, self.fingerprint,
                            "b" * 40, "1.0.1", "1", store, snapshot)
        return snapshot, sha

    def recover(self, root, store, snapshot, sha):
        # The provider fake exposes existing immutable package objects, including
        # the previous package, but no current mutable index is used for restore.
        store.client = FakeS3({r2.PREFIX + key: item[0] for key, item in store.objects.items()})
        candidate = root / "candidate"
        previous = root / "previous"
        baseline = signed.restore(snapshot, sha, self.package_dir, candidate, previous,
                                  self.keyring, self.fingerprint, "b" * 40, "1.0.1", "1", store)
        self.assertTrue(all(key.endswith((".deb", ".deb.sha256")) for key in store.client.requests))
        self.assertTrue(all(body.closed for body in store.client.bodies))
        return candidate, previous, baseline

    def publish(self, store, candidate, previous, baseline, receipt, public=None):
        return r2.publish_release(candidate, self.keyring, self.fingerprint, store, "b" * 40,
                                  51, receipt, previous, self.now,
                                  public_verify=public or (lambda item: public_proof(store, item)),
                                  frozen_latest=baseline)

    def test_forward_release_from_legacy_pointer_freezes_and_migrates(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            store = self.prior_store(legacy=True)
            snapshot, sha = self.snapshot(root, store)
            candidate, previous, baseline = self.recover(root, store, snapshot, sha)
            result = self.publish(store, candidate, previous, baseline, root/"accepted.json")
            self.assertEqual(json.loads(store.objects["latest.json"][0])["schema"], 2)
            self.assertEqual(result["version"], "1.0.1")
            before = len(store.events)
            self.publish(store, candidate, previous, baseline, root/"retry.json")
            self.assertFalse(any(event[0]=="put" for event in store.events[before:]))

    def test_partial_index_delivery_and_accepted_retry_preserve_all_signed_bytes(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            store = self.prior_store()
            snapshot, sha = self.snapshot(root, store)
            frozen = json.loads(snapshot.read_text())
            self.assertEqual(set(frozen["candidate"]), set(signed.LIMITS))
            self.assertEqual(set(frozen["previous"]), set(signed.LIMITS))
            self.assertEqual(frozen["package_sha256"], apt.digest(next(self.package_dir.glob("*.deb"))))
            # Fail after the first mutable index is written but before InRelease.
            def public(item):
                if item.key == "linux/Packages":
                    raise OSError("Synthetic readback failure")
                return public_proof(store, item)
            first = root / "failed.json"
            with self.assertRaises(OSError):
                self.publish(store, self.next_signed, self.signed, frozen["latest_baseline"], first, public)
            self.assertFalse(first.exists())
            self.assertEqual(store.objects[r2.ACTIVE][0], (self.signed / r2.ACTIVE).read_bytes())
            self.assertEqual(store.objects["linux/Packages"][0],
                             (self.next_signed / "linux/Packages").read_bytes())
            candidate, previous, baseline = self.recover(root, store, snapshot, sha)
            for path in (self.next_signed / "linux").iterdir():
                self.assertEqual((candidate / "linux" / path.name).read_bytes(), path.read_bytes())
            for path in (self.signed / "linux").iterdir():
                self.assertEqual((previous / "linux" / path.name).read_bytes(), path.read_bytes())
            self.publish(store, candidate, previous, baseline, root / "accepted.json")
            before = len(store.events)
            self.publish(store, candidate, previous, baseline, root / "retry.json")
            self.assertFalse(any(event[0] == "put" for event in store.events[before:]))
            self.assertEqual(json.loads(store.objects["latest.json"][0])["commit"], "b" * 40)

    def test_retry_after_active_commit_delivers_only_missing_latest_pointer(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            store = self.prior_store()
            snapshot, sha = self.snapshot(root, store)
            candidate, previous, baseline = self.recover(root, store, snapshot, sha)

            def public(item):
                if item.key == r2.ACTIVE:
                    raise OSError("Synthetic active readback failure")
                return public_proof(store, item)

            with self.assertRaises(OSError):
                self.publish(store, candidate, previous, baseline, root / "failed.json", public)
            self.assertFalse((root / "failed.json").exists())
            self.assertEqual(store.objects[r2.ACTIVE][0], (candidate / r2.ACTIVE).read_bytes())
            self.assertEqual(json.loads(store.objects["latest.json"][0])["commit"], "a" * 40)
            before = len(store.events)
            self.publish(store, candidate, previous, baseline, root / "accepted.json")
            writes = [event[1] for event in store.events[before:] if event[0] == "put"]
            self.assertEqual(writes, ["latest.json"])

    def test_latest_or_index_conflict_blocks_before_any_mutation(self):
        for key in ["latest.json", "linux/Packages", "linux/Packages.gz", r2.ACTIVE]:
            with self.subTest(key=key), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                store = self.prior_store()
                snapshot, sha = self.snapshot(root, store)
                candidate, previous, baseline = self.recover(root, store, snapshot, sha)
                store.assign(key, b"conflicting authority")
                before = len(store.events)
                with self.assertRaises(r2.Conflict):
                    self.publish(store, candidate, previous, baseline, root / "blocked.json")
                self.assertFalse(any(event[0] == "put" for event in store.events[before:]))
                self.assertFalse((root / "blocked.json").exists())

    def test_snapshot_digest_key_and_identity_tamper_cannot_read_or_publish(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            store = self.prior_store()
            snapshot, sha = self.snapshot(root, store)
            original = snapshot.read_bytes()
            for kind in ("bytes", "key", "identity", "package"):
                with self.subTest(kind=kind):
                    snapshot.write_bytes(original)
                    value = json.loads(original)
                    expected = sha
                    if kind == "bytes":
                        snapshot.write_bytes(original + b" ")
                    else:
                        field = {"key": "keyring_sha256", "identity": "commit",
                                 "package": "package_sha256"}[kind]
                        value[field] = "c" * (40 if kind == "identity" else 64)
                        snapshot.write_text(json.dumps(value))
                        expected = transport.digest(snapshot)
                    store.client = FakeS3({})
                    with self.assertRaises(ValueError):
                        signed.restore(snapshot, expected, self.package_dir, root / "candidate",
                                       root / "previous", self.keyring, self.fingerprint, "b" * 40,
                                       "1.0.1", "1", store)
                    self.assertFalse(store.client.requests)
                    self.assertFalse((root / "candidate").exists())

    def test_first_release_and_same_version_signing_boundary(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            store = Store()
            snapshot = root / "first.json"
            sha = signed.freeze(self.next_signed, None, self.keyring, self.fingerprint,
                                "b" * 40, "1.0.1", "1", store, snapshot)
            candidate, previous, baseline = self.recover(root, store, snapshot, sha)
            self.assertIsNone(baseline)
            self.assertFalse(previous.exists())
            self.publish(store, candidate, None, baseline, root / "receipt.json")
            before = len(store.events)
            with self.assertRaises(subprocess.CalledProcessError):
                signed.freeze(self.next_signed, self.next_signed, self.keyring, self.fingerprint,
                              "b" * 40, "1.0.1", "1", store, root / "same.json")
            self.assertFalse(any(event[0] == "put" for event in store.events[before:]))
            self.assertFalse((root / "same.json").exists())

    def test_committed_active_with_conflicting_index_cannot_be_repaired_by_retry(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            store = self.prior_store()
            snapshot, sha = self.snapshot(root, store)
            candidate, previous, baseline = self.recover(root, store, snapshot, sha)
            self.publish(store, candidate, previous, baseline, root / "accepted.json")
            store.assign("linux/Packages", (self.signed / "linux/Packages").read_bytes())
            before = len(store.events)
            with self.assertRaises(r2.Conflict):
                self.publish(store, candidate, previous, baseline, root / "blocked.json")
            self.assertFalse(any(event[0] == "put" for event in store.events[before:]))


if __name__ == "__main__":
    unittest.main()
