"""Fedora payload/readiness and source-only packaging contracts (no host install)."""
from pathlib import Path
import stat
import shlex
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

    def test_given_frozen_source_command_when_enumerated_then_packaging_modules_and_notices_present(self):
        import subprocess
        workflow = (rpm.ROOT / '.github/workflows/native-package-smoke.yml').read_text()
        lines = [line.strip() for line in workflow.splitlines()
                 if line.strip().startswith('git archive --format=tar HEAD ')]
        self.assertEqual(len(lines), 1)
        arguments = shlex.split(lines[0])
        self.assertEqual(arguments[:4], ['git', 'archive', '--format=tar', 'HEAD'])
        self.assertEqual(arguments[-2:], ['>', '$work/source.tar'])
        paths = arguments[4:-2]
        tracked = set(subprocess.check_output(
            ['git', 'ls-tree', '-r', '--name-only', 'HEAD', '--', *paths],
            cwd=rpm.ROOT, text=True).splitlines())
        required = {'scripts/native_deb.py', 'scripts/native_rpm.py',
                    'scripts/native_rpm_licenses.py', 'scripts/fedora_rpm_candidate.sh',
                    *[path.relative_to(rpm.ROOT).as_posix() for path in
                      (rpm.licenses.POLICY, rpm.licenses.SUPPLEMENTS, rpm.licenses.BUNDLE)]}
        self.assertFalse(required - tracked, sorted(required - tracked))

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
            self.assertEqual((stage/rpm.LICENSE_DEPENDENCIES).read_bytes(), rpm.licenses.BUNDLE.read_bytes())
            self.assertFalse((stage/rpm.LICENSE_DOC).exists())
            self.assertEqual(rpm.FILES[rpm.META], rpm.deb.FILES[rpm.META])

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
        for variant in ("extra", "missing", "mode", "altered-worker", "metadata", "manifest", "license", "missing-license", "symlink"):
            with self.subTest(variant=variant), tempfile.TemporaryDirectory() as temp:
                stage, workers = self.fixture(Path(temp)); rpm.stage(stage, workers)
                worker=stage/rpm.deb.READY_WORKERS[0]
                if variant == 'extra': (stage/'extra').touch()
                elif variant == 'missing': (stage/rpm.META).unlink()
                elif variant == 'mode': worker.chmod(0o644)
                elif variant == 'altered-worker': worker.write_bytes(worker.read_bytes()+b'x')
                elif variant == 'metadata': (stage/rpm.META).write_text('bad')
                elif variant == 'manifest': (stage/rpm.deb.READY_MANIFEST).write_text('bad')
                elif variant == 'license': (stage/rpm.LICENSE_DEPENDENCIES).write_text('bad')
                elif variant == 'missing-license': (stage/rpm.LICENSE_DEPENDENCIES).unlink()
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
        self.assertIn('python3 scripts/native_rpm_licenses.py verify', spec)
        self.assertIn('%license /usr/share/licenses/%{name}/THIRD_PARTY_LICENSES.txt', spec)
        self.assertIn('%postun -p /bin/sh\n[ "$1" = 0 ] || exit 0',spec)
        self.assertNotIn('postinst-1.0.3',spec)
        self.assertNotIn('systemctl',spec)
        self.assertNotIn('AutoReqProv: no',spec)
        self.assertEqual(spec.count('cargo build --offline --locked --release'),2)
        self.assertIn('${RUSTFLAGS:-} -Cdebuginfo=0 -Cstrip=debuginfo', spec)
        self.assertIn('readelf -SW "$binary"', spec)
        self.assertIn('Unexpected native debug sections', spec)
        self.assertIn('Requires:       glycin-loaders >= 2.1',spec)
        self.assertNotIn('@POST',spec)

    def test_given_minimal_fedora_defaults_when_transaction_then_full_docs_required(self):
        script = (rpm.ROOT / 'scripts/fedora_rpm_candidate.sh').read_text()
        transactions = [shlex.split(line.strip()) for line in script.splitlines()
                        if line.strip().startswith('dnf -y ') and '"$output/$package"' in line]
        self.assertEqual(len(transactions), 2)
        self.assertEqual({cmd[-2] for cmd in transactions}, {'install', 'reinstall'})
        for cmd in transactions:
            self.assertEqual([arg for arg in cmd if arg.startswith('--setopt=tsflags=')],
                             ['--setopt=tsflags='])
        doc = 'usr/share/doc/rquickshare-native/README.md'
        self.assertIn(doc, rpm.FILES)
        self.assertIn('%doc /usr/share/doc/%{name}/README.md', rpm.render_spec())
        with tempfile.TemporaryDirectory() as temp:
            stage, workers = self.fixture(Path(temp)); rpm.stage(stage, workers)
            path = stage / doc
            path.chmod(0o600)
            with self.assertRaisesRegex(ValueError, 'Unexpected RPM payload mode: ' + doc):
                rpm.verify_tree(stage, installed=False)
            path.unlink()
            with self.assertRaisesRegex(ValueError, 'Missing or unsafe RPM payload file: ' + doc):
                rpm.verify_tree(stage, installed=False)

    def test_given_wrong_appstream_component_when_checked_then_refuse(self):
        with tempfile.TemporaryDirectory() as temp:
            fixture=Path(temp)/'bad.xml'
            fixture.write_bytes(rpm.META_SOURCE.read_bytes().replace(rpm.COMPONENT.encode(),b'com.example.invalid'))
            with patch.object(rpm,'META_SOURCE',fixture), self.assertRaises(ValueError):
                rpm.metadata()


class FedoraSourceReadbackTests(unittest.TestCase):
    @staticmethod
    def record(name, body, mode=stat.S_IFREG | 0o644):
        path = name.encode() + b"\0"
        fields = [1, mode, 0, 0, 1, 0, len(body), 0, 0, 0, 0, len(path), 0]
        header = b"070701" + b"".join(f"{field:08x}".encode() for field in fields)
        return header + path + b"\0" * (-(len(header) + len(path)) % 4) + body + b"\0" * (-len(body) % 4)

    def fixture(self, root):
        paths = {name: root/name for name in ("rquickshare-native.spec", "rquickshare-native-1.0.3.tar.gz")}
        paths["rquickshare-native.spec"].write_bytes(b"spec bytes\n")
        paths["rquickshare-native-1.0.3.tar.gz"].write_bytes(b"frozen source bytes" * 65537)
        return paths

    def test_given_plain_or_qualified_member_names_when_read_then_exact_source_accepted(self):
        import io
        with tempfile.TemporaryDirectory() as temp:
            paths = self.fixture(Path(temp))
            for prefix in ("", "./"):
                for padding in (0, 512, 10240):
                    with self.subTest(prefix=prefix, padding=padding):
                        payload = b"".join(self.record(prefix+name, p.read_bytes()) for name,p in paths.items()) + self.record("TRAILER!!!", b"", 0)
                        if padding: payload += b"\0" * (-len(payload) % padding)
                        rpm.verify_source_payload(io.BytesIO(payload), paths)

    def test_given_modified_source_or_archive_when_read_then_refused(self):
        import io
        with tempfile.TemporaryDirectory() as temp:
            paths = self.fixture(Path(temp)); names = list(paths)
            good = [self.record(name, p.read_bytes()) for name,p in paths.items()]
            trailer = self.record("TRAILER!!!", b"", 0)
            for label, payload in {
                "changed": self.record(names[0], b"bad bytes!\n") + good[1] + trailer,
                "missing": good[0] + trailer,
                "duplicate": good[0] + good[0] + trailer,
                "unexpected": good[0] + self.record("foreign", b"source") + trailer,
                "traversal": good[0] + self.record("../"+names[1], paths[names[1]].read_bytes()) + trailer,
                "absolute": good[0] + self.record("/"+names[1], paths[names[1]].read_bytes()) + trailer,
                "wrong-mode": self.record(names[0], paths[names[0]].read_bytes(), stat.S_IFREG|0o777) + good[1] + trailer,
                "symlink": self.record(names[0], paths[names[0]].read_bytes(), stat.S_IFLNK|0o644) + good[1] + trailer,
                "truncated": (good[0]+good[1]+trailer)[:-9],
                "trailing": good[0]+good[1]+trailer+b"extra",
                "wrong-magic": b"070702"+good[0][6:]+good[1]+trailer,
            }.items():
                with self.subTest(label=label), self.assertRaises(ValueError):
                    rpm.verify_source_payload(io.BytesIO(payload), paths)
