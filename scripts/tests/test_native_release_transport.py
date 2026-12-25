"""Offline release transport and metadata reconciliation tests."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import native_release_transport as transport
import native_release_metadata as metadata


class TransportTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.notes = self.root / "notes.json"
        self.notes.write_text(json.dumps({"version": "1.2.3", "notes": "Improved transfer stability."}))
        self.package = self.root / "package"
        self.package.mkdir()
        self.name = "rquickshare-native_1.2.3-1_amd64.deb"
        self.deb = self.package / self.name
        self.deb.write_bytes(b"fixture")
        self.sidecar = self.package / (self.name + ".sha256")
        self.sidecar.write_text(hashlib.sha256(b"fixture").hexdigest() + "  " + self.name + "\n")

    def state(self, artifact_id="42"):
        return transport.state(self.package, self.notes, "1.2.3", "1", "a" * 40, "51", artifact_id)

    def test_roundtrip_rejects_replaced_id_or_package(self):
        frozen = self.root / "manifest.json"
        expected = self.state()
        transport.write_manifest(frozen, expected)
        sha = transport.digest(frozen)
        transport.verify_manifest(frozen, sha, self.state())
        with self.assertRaises(ValueError):
            transport.verify_manifest(frozen, sha, self.state("43"))
        self.deb.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            self.state()

    def test_fedora_transfer_frozen_exact_ids_and_sidecars(self):
        fedora = self.root / "fedora"
        fedora.mkdir()
        rpm, srpm = transport.fedora_names("1.2.3", "1")
        for name in (rpm, srpm):
            data = bytes.fromhex("edabeedb") + name.encode()
            (fedora / name).write_bytes(data)
            (fedora / (name + ".sha256")).write_text(hashlib.sha256(data).hexdigest() + "  " + name + "\n")
        def state(artifact_id="43"):
            return transport.state(self.package,self.notes,"1.2.3","1","a"*40,"51","42",
                                   fedora=fedora,fedora_id=artifact_id)
        frozen = self.root / "fedora-manifest.json"
        value = state()
        self.assertEqual(value["selected_targets"],["linux-amd64","fedora45-amd64"])
        self.assertEqual(len(value["platforms"]["fedora45-amd64"]["files"]),4)
        transport.write_manifest(frozen,value)
        checksum = transport.digest(frozen)
        transport.verify_manifest(frozen,checksum,state())
        with self.assertRaises(ValueError):
            transport.verify_manifest(frozen,checksum,state("44"))
        with self.assertRaises(ValueError):
            state("42")
        for name in (rpm, srpm, rpm+".sha256", srpm+".sha256"):
            path=fedora/name
            old=path.read_bytes()
            path.unlink()
            with self.assertRaises(ValueError):
                state()
            path.write_bytes(old)
        (fedora/srpm).write_bytes(b"tamper")
        with self.assertRaises(ValueError):
            state()

    def test_extra_missing_or_symlink_input_fails(self):
        extra = self.package / "unexpected.json"
        extra.write_text("{}")
        with self.assertRaises(ValueError):
            self.state()
        extra.unlink()
        self.sidecar.unlink()
        with self.assertRaises(ValueError):
            self.state()
        self.sidecar.symlink_to(self.deb)
        with self.assertRaises(ValueError):
            self.state()

    def test_notes_version_length_and_schema(self):
        self.assertEqual(transport.notes_for(self.notes, "1.2.3")["en"], "Improved transfer stability.")
        for invalid in (
            {"version": "1.2.4", "notes": "Fix"},
            {"version": "1.2.3", "notes": "x" * 501},
            {"version": "1.2.3", "notes": " "},
            {"version": "1.2.3", "notes": "bad\u0000"},
            {"version": "1.2.3", "notes": "Fix", "extra": "unexpected"},
        ):
            self.notes.write_text(json.dumps(invalid))
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.state()
        self.notes.write_text('{"version":"1.2.3","notes":"Fix","notes":"Duplicate"}')
        with self.assertRaises(ValueError):
            self.state()


class MetadataTests(unittest.TestCase):
    def setUp(self):
        self.note = "Improved transfer stability."
        self.row = {"tag_name": "native/v1.2.3", "name": "rQuickShare Native 1.2.3",
                    "body": metadata.body("1.2.3", "1", self.note),
                    "draft": False, "prerelease": False, "assets": [], "published_at": "fixture"}
        self.rows = []
        self.creates = 0

    def call(self, *args):
        if args[0] == "api":
            return 0, json.dumps(self.rows).encode()
        self.assertEqual(args[:3], ("release", "create", "native/v1.2.3"))
        self.assertIn("--verify-tag", args)
        self.assertEqual(Path(args[args.index("--notes-file") + 1]).read_text(), self.row["body"])
        self.creates += 1
        self.rows = [self.row.copy()]
        return 1, b""  # Simulate accepted create with an ambiguous CLI result.

    def deliver(self):
        metadata.deliver(self.call, "owner/repo", "1.2.3", "1", self.note)

    def test_readback_and_retry(self):
        self.deliver()
        self.deliver()
        self.assertEqual(self.creates, 1)
        self.assertIn("GPLv3", self.row["body"])
        self.assertIn(self.note, self.row["body"])

    def test_delayed_readback_does_not_repeat_create(self):
        reads = iter([(0, b"[]"), (0, b"[]"), (1, b""), (0, json.dumps([self.row]).encode())])
        def delayed(*args):
            if args[0] == "api":
                return next(reads)
            return self.call(*args)
        with patch.object(metadata.time, "sleep") as sleep:
            metadata.deliver(delayed, "owner/repo", "1.2.3", "1", self.note)
        self.assertEqual(self.creates, 1)
        self.assertEqual(sleep.call_count, 2)

    def test_readback_exhaustion_is_bounded(self):
        def missing(*args):
            if args[0] == "api":
                return 0, b"[]"
            return self.call(*args)
        with patch.object(metadata.time, "sleep") as sleep:
            with self.assertRaisesRegex(ValueError, "creation returned failure"):
                metadata.deliver(missing, "owner/repo", "1.2.3", "1", self.note)
        self.assertEqual(self.creates, 1)
        self.assertEqual(sleep.call_count, 4)

    def test_post_create_conflict_fails_immediately(self):
        def conflicting(*args):
            if args[0] == "api":
                return 0, json.dumps(self.rows).encode()
            result = self.call(*args)
            self.rows = [self.row | {"body": "conflict"}]
            return result
        with patch.object(metadata.time, "sleep") as sleep:
            with self.assertRaisesRegex(ValueError, "Conflicting existing release"):
                metadata.deliver(conflicting, "owner/repo", "1.2.3", "1", self.note)
        sleep.assert_not_called()
        self.assertEqual(self.creates, 1)

    def test_existing_version_specific_limitations_are_retained(self):
        self.assertIn("Neither issue is claimed fixed.", metadata.body("1.0.1", "1", self.note))
        self.assertIn("issues/16", metadata.body("1.0.0", "1", self.note))
        self.assertIn("issues/8", metadata.body("0.9.0", "1", self.note))
        self.assertNotIn("Neither issue is claimed fixed.", metadata.body("1.2.3", "1", self.note))
        fedora = metadata.body("1.2.3", "1", self.note, fedora=True)
        for name in ("rquickshare-native-1.2.3-1.fc45.x86_64.rpm", "rquickshare-native-1.2.3-1.fc45.src.rpm"):
            self.assertIn(metadata.BASE + name, fedora)
            self.assertIn(metadata.BASE + name + ".sha256", fedora)
            self.assertNotIn(name, metadata.body("1.2.3", "1", self.note))

    def test_conflict_blocks_mutation(self):
        for changed in ({"body": "conflict"}, {"draft": True}, {"assets": [{}]}, {"published_at": None}):
            self.rows = [self.row | changed]
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                self.deliver()
        self.rows = [self.row, self.row]
        with self.assertRaises(ValueError):
            self.deliver()
        self.assertEqual(self.creates, 0)

    def test_unavailable_inventory_blocks_mutation(self):
        calls = []
        def denied(*args):
            calls.append(args)
            return 1, b""
        with self.assertRaises(ValueError):
            metadata.deliver(denied, "owner/repo", "1.2.3", "1", self.note)
        self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
