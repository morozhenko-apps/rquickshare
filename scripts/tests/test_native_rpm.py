"""Fedora payload/readiness and source-only packaging contracts (no host install)."""
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import native_rpm as rpm


class FedoraNativePayloadTests(unittest.TestCase):
    def fixture(self, root):
        binaries = {}
        for name in rpm.WORKERS:
            path = root / Path(name).name
            elf = bytearray(64)
            elf[:6] = b"\x7fELF\x02\x01"
            elf[16:18] = (2).to_bytes(2, "little")
            elf[18:20] = (62).to_bytes(2, "little")
            path.write_bytes(elf + name.encode())
            binaries[name] = path
        stage = root / "stage"
        stage.mkdir()
        return stage, binaries

    def test_given_exact_workers_when_staged_then_payload_and_receipt_match(self):
        with tempfile.TemporaryDirectory() as temp:
            stage, workers = self.fixture(Path(temp))
            rpm.stage(stage, workers)
            rpm.verify_tree(stage, installed=False)
            for name in rpm.WORKERS:
                self.assertEqual((stage/name).read_bytes(), workers[name].read_bytes())
                self.assertEqual(stat.S_IMODE((stage/name).stat().st_mode), 0o755)
            self.assertEqual((stage/rpm.META).read_bytes(), rpm.metadata())
            self.assertTrue((stage/rpm.LICENSE_RPM).is_file())
            self.assertFalse((stage/rpm.LICENSE_DOC).exists())
            self.assertNotIn(rpm.META, rpm.deb.FILES)

    def test_given_wrong_worker_or_root_when_staged_then_refuse(self):
        for variant in ("missing", "foreign-elf", "symlink", "nonempty"):
            with self.subTest(variant=variant), tempfile.TemporaryDirectory() as temp:
                stage, workers = self.fixture(Path(temp))
                name = next(iter(workers)); src=workers[name]
                if variant == "missing": workers.pop(name)
                elif variant == "foreign-elf":
                    data=bytearray(src.read_bytes()); data[18:20]=(183).to_bytes(2,"little"); src.write_bytes(data)
                elif variant == "symlink":
                    dest=src.with_suffix('.copy'); src.rename(dest); src.symlink_to(dest)
                else: (stage/'foreign').touch()
                with self.assertRaises((ValueError, KeyError)):
                    rpm.stage(stage, workers)

    def test_given_wrong_payload_when_verified_then_fail_closed(self):
        for variant in ("extra", "missing", "mode", "altered-worker", "metadata", "manifest", "symlink"):
            with self.subTest(variant=variant), tempfile.TemporaryDirectory() as temp:
                stage, workers = self.fixture(Path(temp)); rpm.stage(stage, workers)
                worker=stage/rpm.deb.READY_WORKERS[0]
                if variant == 'extra': (stage/'extra').touch()
                elif variant == 'missing': (stage/rpm.META).unlink()
                elif variant == 'mode': worker.chmod(0o644)
                elif variant == 'altered-worker': worker.write_bytes(worker.read_bytes()+b'x')
                elif variant == 'metadata': (stage/rpm.META).write_text('bad')
                elif variant == 'manifest': (stage/rpm.deb.READY_MANIFEST).write_text('bad')
                else:
                    worker.unlink(); worker.symlink_to(workers[rpm.deb.READY_WORKERS[0]])
                with self.assertRaises(ValueError):
                    rpm.verify_tree(stage, installed=False)

    def test_given_rpm_spec_when_rendered_then_exact_receipt_scripts_and_offline_source(self):
        spec=rpm.render_spec()
        self.assertIn('Version:        '+rpm.generation().split('-')[0], spec)
        self.assertIn('Release:        '+rpm.generation().split('-')[1]+'%{?dist}', spec)
        for name in ('postinst-ready','postrm-ready'):
            script=(rpm.deb.ASSETS/name).read_text().split('\n',1)[1].replace('%','%%').rstrip()
            self.assertIn(script, spec)
        self.assertIn('%posttrans -p /bin/sh\n# Same readiness',spec)
        self.assertIn('%postun -p /bin/sh\n[ "$1" = 0 ] || exit 0',spec)
        self.assertNotIn('postinst-1.0.3',spec)
        self.assertNotIn('systemctl',spec)
        self.assertNotIn('AutoReqProv: no',spec)
        self.assertEqual(spec.count('cargo build --offline --locked --release'),2)
        self.assertIn('Requires:       glycin-loaders >= 2.1',spec)
        self.assertNotIn('@POST',spec)

    def test_given_wrong_appstream_component_when_checked_then_refuse(self):
        with tempfile.TemporaryDirectory() as temp:
            fixture=Path(temp)/'bad.xml'
            fixture.write_bytes(rpm.META_SOURCE.read_bytes().replace(rpm.COMPONENT.encode(),b'com.example.invalid'))
            with patch.object(rpm,'META_SOURCE',fixture), self.assertRaises(ValueError):
                rpm.metadata()
