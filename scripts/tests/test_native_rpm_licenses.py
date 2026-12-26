"""Deterministic Fedora notice and SPDX contracts; no provider or package installation."""
from pathlib import Path
import hashlib
import json
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import native_rpm_licenses as notices


class FedoraNoticeTests(unittest.TestCase):
    def test_given_alternative_licenses_when_enumerating_then_keep_allowed_or_operands(self):
        graph = {"one-1.0": "MIT/Apache-2.0", "two-1.0": "Apache-2.0 OR MIT",
                 "three-1.0": "(MIT OR Apache-2.0) AND Unicode-3.0",
                 "four-1.0": "Apache-2.0 WITH LLVM-exception OR MIT", "root-1.0": "GPL-3.0-only"}
        clauses = [notices.render_expression(x) for x in notices.binary_license_clauses(graph, ["CC0-1.0"])]
        self.assertEqual(clauses, ["GPL-3.0-only", "CC0-1.0", "Unicode-3.0",
                                  "(Apache-2.0 OR MIT)", "(Apache-2.0 WITH LLVM-exception OR MIT)"])
        self.assertEqual(notices.expression_terms(notices.parse_expression("MIT AND (Apache-2.0 OR BSD-3-Clause)")),
                         {"MIT", "Apache-2.0", "BSD-3-Clause"})

    def test_given_invalid_spdx_when_parsed_then_fail_closed(self):
        for value in ("", "MIT ; evil", "MIT AND", "AND MIT", "MIT OR (Apache-2.0", "MIT WITH", "MIT Apache-2.0", "()", "MIT WITH OR"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                notices.parse_expression(value)

    def test_given_cargo_tree_package_rows_when_parsed_then_preserve_identities(self):
        tree = ("root v1.0.0 (/build/source)\n"
                "socket-pktinfo v0.4.3\n"
                "flume v0.12.0 (*)\n"
                "mdns-sd v0.23.1 (registry+https://example.invalid/index)\n"
                "socket-pktinfo v0.4.3 (*)\n")
        self.assertEqual(notices.linked_packages(tree),
                         {"root-1.0.0", "socket-pktinfo-0.4.3", "flume-0.12.0", "mdns-sd-0.23.1"})
        for value in ("", "unknown", "MIT: example v1.0.0", "example", "example v1.0.0 extra"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                notices.linked_packages(value)

    def test_given_equal_documents_and_source_only_data_when_rendering_then_preserve_distinct_mappings(self):
        graph = {"root-1.0": "GPL-3.0-only", "a-1.0": "MIT", "libdbus-sys-0.2.5": "MIT"}
        common = b"Original synthetic license text\nCopyright synthetic A\n"
        source_only = b"Source only synthetic notice\n"
        crates = {"a-1.0": ("MIT", {"LICENSE": common}),
                  "libdbus-sys-0.2.5": ("MIT", {"LICENSE": common, "vendor/dbus/COPYING": source_only}),
                  "unlinked-1.0": ("MIT", {"LICENSE": b"unlinked synthetic notice"})}
        rendered = notices.render_notice(graph, crates)
        sha = hashlib.sha256(common).hexdigest().encode()
        self.assertEqual(rendered.count(common), 1)
        self.assertEqual(rendered.count(sha), 3)  # two mappings, one text heading
        self.assertIn(b"a-1.0: MIT", rendered)
        self.assertIn(b"libdbus-sys-0.2.5: MIT", rendered)
        self.assertNotIn(source_only, rendered)
        self.assertNotIn(b"unlinked synthetic notice", rendered)
        self.assertEqual(rendered, notices.render_notice(dict(reversed(list(graph.items()))), crates))
        with self.assertRaises(ValueError):
            notices.render_notice(graph | {"a-1.0": "ISC"}, crates)

    def supplemental_fixture(self, root):
        license_root = root / "licenses"
        (license_root / "supplements").mkdir(parents=True)
        relative = "supplements/exact.txt"
        content = b"Synthetic verified notice.\n"
        (license_root / relative).write_bytes(content)
        (license_root / "supplements.json").write_text(json.dumps({"schema": 1, "files": {relative: {
            "source": "https://example.invalid/license", "sha256": notices.digest(content), "crates": ["a-1.0"]}}}))
        vendor = root / "vendor/a-1.0"
        vendor.mkdir(parents=True)
        (vendor / "Cargo.toml").write_text('[package]\nname="a"\nversion="1.0"\nlicense="MIT"\n')
        return license_root, vendor, content

    def test_given_exact_supplement_when_reading_vendor_then_map_notice_and_reject_tampering(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            license_root, vendor, content = self.supplemental_fixture(root)
            actual = notices.read_vendor(root, license_root)
            self.assertEqual(actual, {"a-1.0": ("MIT", {"supplements/exact.txt": content})})
            (license_root / "supplements/exact.txt").write_bytes(content + b"tampered")
            with self.assertRaisesRegex(ValueError, "supplement mismatch"):
                notices.read_vendor(root, license_root)

    def test_given_missing_or_unsafe_source_notice_then_fail_closed(self):
        for variant in ("missing", "extra-supplement", "license-path-escape", "symlink", "stale-supplement", "wrong-crate"):
            with self.subTest(variant=variant), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                license_root, vendor, content = self.supplemental_fixture(root)
                metadata = license_root / "supplements.json"
                if variant == "extra-supplement":
                    (license_root / "supplements/extra").write_bytes(b"extra")
                elif variant == "wrong-crate":
                    (vendor / "Cargo.toml").write_text('[package]\nname="wrong"\nversion="1.0"\nlicense="MIT"\n')
                elif variant == "stale-supplement":
                    vendor.rename(root / "vendor/other-1.0")
                    (root / "vendor/other-1.0/Cargo.toml").write_text('[package]\nname="other"\nversion="1.0"\nlicense="MIT"\n')
                    (root / "vendor/other-1.0/LICENSE").write_bytes(b"other")
                elif variant == "symlink":
                    target = root / "outside"
                    target.write_bytes(content)
                    link = vendor / "LICENSE"
                    link.symlink_to(target)
                elif variant == "license-path-escape":
                    with (vendor / "Cargo.toml").open("a") as out:
                        out.write('license-file="../outside"\n')
                else:
                    (license_root / "supplements/exact.txt").unlink()
                    metadata.write_text('{"schema":1,"files":{}}')
                with self.assertRaises(ValueError):
                    notices.read_vendor(root, license_root)

    def test_given_committed_policy_when_checked_then_exact_bundle_and_spec_match(self):
        policy = json.loads(notices.POLICY.read_text())
        actual = notices.BUNDLE.read_bytes()
        self.assertEqual(notices.digest(actual), policy["evidence"]["bundle_sha256"])
        spec = (notices.PACKAGING / "rquickshare-native.spec").read_text()
        self.assertIn("License:        " + " AND ".join(policy["binary_licenses"]) + "\n", spec)
        self.assertIn("(Apache-2.0 OR MIT)", policy["binary_licenses"])
        self.assertIn("CC0-1.0", policy["binary_licenses"])
        self.assertIn("Unicode-DFS-2016", policy["binary_licenses"])
        self.assertEqual(policy["evidence"]["linked_count"], 247)
        self.assertEqual(policy["evidence"]["vendor_count"], 418)


if __name__ == "__main__":
    unittest.main()
