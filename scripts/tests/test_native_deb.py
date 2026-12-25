import configparser
import contextlib
import copy
import importlib.util
import io
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest

spec = importlib.util.spec_from_file_location("native_deb", Path(__file__).parents[1] / "native_deb.py")
package = importlib.util.module_from_spec(spec)
spec.loader.exec_module(package)
DEPENDENCIES = "systemd, libpam-systemd, dbus-user-session, bluez, xdg-desktop-portal, libgtk-4-1 (>= 4.12), libgtk4-layer-shell0 (>= 1.3), bubblewrap, glycin-loaders (>= 2.1)"


def fields(version="1.0.0-1"):
    return {"Package": "rquickshare-native", "Version": version, "Architecture": "amd64", "Depends": DEPENDENCIES, "Conflicts": "rquickshare", "Replaces": "rquickshare"}


class NativeDebTests(unittest.TestCase):
    def test_given_metadata_when_identity_version_arch_or_dependencies_are_invalid_then_reject(self):
        # Arrange / Act / Assert
        package.validate_metadata(fields())
        for field, variants in {
            "Package": ["", "other", "rquickshare"],
            "Conflicts": ["", "rquickshare-native", "other"],
            "Replaces": ["", "rquickshare-native", "other"],
            "Version": ["", "1.0.0", "1.0.0+native1", "1.0.0-1.fake", "1.0.0\nInjected: field", "1.0.0-0", "1.0.0-01", "1.0.0-2147483648", "01.0.0-1"],
            "Architecture": ["", "i386", "amd64\n"],
            "Depends": ["", DEPENDENCIES.replace("systemd, ", "", 1), DEPENDENCIES.replace("libgtk4-layer-shell0", "wrong"), DEPENDENCIES.replace(" (>= 4.12)", ""), DEPENDENCIES.replace("bubblewrap", "wrong"), DEPENDENCIES.replace("glycin-loaders", "wrong"), DEPENDENCIES.replace("glycin-loaders (>= 2.1)", "glycin-loaders")],
        }.items():
            for value in variants:
                with self.subTest(field=field, value=value):
                    invalid = fields() | {field: value}
                    with self.assertRaises(ValueError):
                        package.validate_metadata(invalid)
        package.validate_metadata(fields() | {"Version": "1.0.0-1.debug", "Architecture": "arm64"})
        for revision in [1, 2, 10, 2147483647]:
            package.validate_metadata(fields() | {"Version": package.native_version("1.0.0", revision)})
        for revision in [None, True, "2", 0, -1, 2147483648]:
            with self.subTest(revision=revision), self.assertRaises(ValueError):
                package.native_version("1.0.0", revision)
        for left, right in [(1, 2), (2, 10), (10, 2147483647)]:
            subprocess.run(["dpkg", "--compare-versions", package.native_version("1.0.0", left), "lt", package.native_version("1.0.0", right)], check=True)

    def test_given_revision1_1_0_3_candidate_when_versioned_then_ordering_preserves_installed_upgrade(self):
        # The new product SemVer must upgrade previously published packages.
        import tomllib
        root = Path(__file__).parents[2]
        cargo = tomllib.loads((root / "native_desktop/Cargo.toml").read_text())
        locked = tomllib.loads((root / "native_desktop/Cargo.lock").read_text())
        revision = tomllib.loads((root / "native_desktop/packaging/release.toml").read_text())["revision"]
        version = cargo["package"]["version"]
        self.assertEqual(version, "1.0.3")
        self.assertEqual(revision, 1)
        self.assertEqual(
            [entry["version"] for entry in locked["package"] if entry["name"] == "rquickshare-desktop"],
            [version],
        )
        release = package.native_version(version, revision)
        self.assertEqual(release, "1.0.3-1")
        package.validate_metadata(fields() | {"Version": release})
        # Real dpkg ordering: the installed public build and its former debug
        # variant sort lower than this candidate, not equal to it.
        for older in ["0.9.0-1", "0.9.0-2", "0.9.0-3", "0.9.0-4", "0.9.0-4.debug", "0.9.1-1", "1.0.0-1", "1.0.0-2", "1.0.1-1", "1.0.1-1.debug", "1.0.1-2", "1.0.1-2.debug", "1.0.2-1", "1.0.2-1.debug", "1.0.2-2"]:
            subprocess.run(["dpkg", "--compare-versions", older, "lt", release], check=True)
        # Candidate never shadows the debug identity of the same release
        # or a later revision / product SemVer.
        for newer in ["1.0.3-1.debug", "1.0.3-2", "1.0.4-1", "1.1.0-1"]:
            subprocess.run(["dpkg", "--compare-versions", release, "lt", newer], check=True)

    def test_given_selected_assets_when_validated_then_process_ownership_supports_only_opt_in_login_without_direct_fallback(self):
        # Arrange / Act / Assert: actual shipped service/activation assets.
        package.validate_assets()
        self.assertEqual(len(package.FILES), 15)
        component = "usr/share/metainfo/io.github.morozhenko_apps.RQuickShare.metainfo.xml"
        self.assertEqual({name for name in package.FILES if name.startswith("usr/share/metainfo/")}, {component})
        self.assertEqual(package.FILES[component], (package.META_SOURCE, 0o644))
        icons = {name for name in package.FILES if name.startswith("usr/share/icons/")}
        self.assertEqual(icons, {
            f"usr/share/icons/hicolor/{size}x{size}/apps/rquickshare.png"
            for size in [32, 128, 256]
        })
        self.assertFalse(any("autostart" in name for name in package.FILES))

    def test_given_localized_native_desktop_assets_when_verified_then_commands_and_twenty_locale_variants_are_preserved(self):
        # Both files are installed byte-for-byte by the Debian staging contract.
        app = package.read_desktop_entry(
            package.ASSETS / "share/applications/io.github.morozhenko_apps.RQuickShare.desktop"
        )
        service = package.read_desktop_entry(
            package.ASSETS / "share/kio/servicemenus/io.github.morozhenko_apps.RQuickShare.Send.desktop"
        )
        package.validate_localized_desktop_entries(app, service)
        self.assertEqual(len(package.DESKTOP_LOCALES), 20)
        self.assertEqual(app["Desktop Entry"]["Name"], "rQuickShare Native")
        self.assertEqual(
            app["Desktop Entry"]["Exec"], "/usr/bin/rquickshare"
        )
        self.assertEqual(
            service["Desktop Action Send"]["Exec"], "rquickshare send -- %U"
        )
        self.assertEqual(
            app["Desktop Entry"]["Comment[pt_PT]"],
            "Partilhe ficheiros e texto com dispositivos próximos",
        )
        self.assertEqual(
            service["Desktop Action Send"]["Name[pt_PT]"],
            "Enviar com rQuickShare Native…",
        )
        self.assertEqual(
            app["Desktop Entry"]["Comment[zh_TW]"],
            app["Desktop Entry"]["Comment[zh_HK]"],
        )
        for section, key in [
            (app["Desktop Entry"], "Comment"),
            (service["Desktop Entry"], "Name"),
            (service["Desktop Action Send"], "Name"),
        ]:
            self.assertEqual(
                {item.removeprefix(key + "[").removesuffix("]")
                 for item in section if item.startswith(key + "[")},
                package.DESKTOP_LOCALES,
            )
            for unsupported in ["pt", "pt_BR", "zh", "zh_CN", "zh_Hans", "en"]:
                self.assertNotIn(f"{key}[{unsupported}]", section)
            self.assertTrue(section[key])  # English fallback.
        for locale in package.DESKTOP_LOCALES:
            self.assertIn(
                "rQuickShare Native", service["Desktop Entry"][f"Name[{locale}]"]
            )
            self.assertEqual(
                service["Desktop Action Send"][f"Name[{locale}]"],
                service["Desktop Entry"][f"Name[{locale}]"] + "…",
            )

    def test_given_injected_desktop_metadata_when_verifying_then_reject_locale_or_launch_mutation(self):
        original_app = package.read_desktop_entry(
            package.ASSETS / "share/applications/io.github.morozhenko_apps.RQuickShare.desktop"
        )
        original_service = package.read_desktop_entry(
            package.ASSETS / "share/kio/servicemenus/io.github.morozhenko_apps.RQuickShare.Send.desktop"
        )

        def drop_portuguese(app, service):
            app["Desktop Entry"].pop("Comment[pt_PT]")

        def generic_portuguese(app, service):
            app["Desktop Entry"]["Comment[pt]"] = "Wrong regional fallback"

        def simplified_chinese(app, service):
            service["Desktop Entry"]["Name[zh_CN]"] = "Wrong script fallback"

        def override_app_exec(app, service):
            app["Desktop Entry"]["Exec"] = "/bin/sh -c echo"

        def override_dolphin_exec(app, service):
            service["Desktop Action Send"]["Exec"] = "rquickshare send -- %F"

        def override_dolphin_type(app, service):
            service["Desktop Entry"]["Type"] = "Application"

        def override_dolphin_mimetypes(app, service):
            service["Desktop Entry"]["MimeType"] = "text/plain;"

        def override_dolphin_actions(app, service):
            service["Desktop Entry"]["Actions"] = "Other;"

        def hide_localized_action(app, service):
            service["Desktop Action Send"].pop("Name[fil]")

        def remove_action_ellipsis(app, service):
            service["Desktop Action Send"]["Name[ru]"] = "Отправить через rQuickShare"

        def inject_direction_override(app, service):
            app["Desktop Entry"]["Comment[ar]"] += chr(0x202E)

        def inject_field_escape(app, service):
            service["Desktop Entry"]["Name[ru]"] += "%U"

        def rebrand_binary(app, service):
            service["Desktop Entry"]["Name[de]"] = "Ein anderes Produkt"

        for label, mutation in [
            ("missing Portuguese", drop_portuguese),
            ("generic Portuguese", generic_portuguese),
            ("Simplified Chinese", simplified_chinese),
            ("application command", override_app_exec),
            ("Dolphin command", override_dolphin_exec),
            ("Dolphin type", override_dolphin_type),
            ("Dolphin MIME types", override_dolphin_mimetypes),
            ("Dolphin action list", override_dolphin_actions),
            ("missing Filipino", hide_localized_action),
            ("dialog marker", remove_action_ellipsis),
            ("direction override", inject_direction_override),
            ("unsafe field escape", inject_field_escape),
            ("product attribution", rebrand_binary),
        ]:
            with self.subTest(case=label):
                app, service = copy.deepcopy(original_app), copy.deepcopy(original_service)
                mutation(app, service)
                with self.assertRaises(ValueError):
                    package.validate_localized_desktop_entries(app, service)
        with tempfile.TemporaryDirectory() as temporary:
            corrupted = Path(temporary) / "duplicate.desktop"
            corrupted.write_text(
                (package.ASSETS / "share/applications/io.github.morozhenko_apps.RQuickShare.desktop").read_text()
                + "Comment[ru]=duplicate\n",
                encoding="utf-8",
            )
            with self.assertRaises(configparser.DuplicateOptionError):
                package.read_desktop_entry(corrupted)

    def test_given_package_workflow_when_desktop_assets_are_checked_then_use_correct_contract_for_each_type(self):
        # Freedesktop validates application launchers; KDE service menus have
        # their own Type=Service + MimeType/Actions schema and strict project check.
        workflow = (Path(__file__).parents[2] / ".github/workflows/native-package-smoke.yml").read_text(
            encoding="utf-8"
        )
        app_path = "native_desktop/packaging/share/applications/io.github.morozhenko_apps.RQuickShare.desktop"
        service_path = "native_desktop/packaging/share/kio/servicemenus/io.github.morozhenko_apps.RQuickShare.Send.desktop"
        validator_lines = [
            line.strip() for line in workflow.splitlines()
            if line.strip().startswith("desktop-file-validate ")
        ]
        self.assertEqual(validator_lines, [f"desktop-file-validate {app_path}"])
        self.assertIn("native_deb.validate_assets()", workflow)
        self.assertIn("import native_deb", workflow)
        self.assertNotIn(f"desktop-file-validate {service_path}", workflow)
        app = package.read_desktop_entry(package.ASSETS / "share/applications" / Path(app_path).name)
        service = package.read_desktop_entry(
            package.ASSETS / "share/kio/servicemenus" / Path(service_path).name
        )
        self.assertEqual(app["Desktop Entry"]["Type"], "Application")
        self.assertEqual(service["Desktop Entry"]["Type"], "Service")
        self.assertEqual(service["Desktop Entry"]["MimeType"], "application/octet-stream;inode/directory;")
        self.assertEqual(service["Desktop Entry"]["Actions"], "Send;")
        package.validate_localized_desktop_entries(app, service)

    def test_given_elf_header_when_truncated_wrong_type_endian_or_machine_then_reject_relabelled_binary(self):
        # Arrange / Act / Assert: actual ELF machine identity, independent of file names.
        for architecture, machine in [("amd64", 62), ("arm64", 183)]:
            header = bytearray(64)
            header[:6] = b"\x7fELF\x02\x01"
            header[16:18] = (3).to_bytes(2, "little")
            header[18:20] = machine.to_bytes(2, "little")
            package.validate_elf(header, architecture)
            for offset, replacement in [(0, 0), (4, 1), (5, 2), (16, 1), (18, 0)]:
                invalid = header.copy()
                invalid[offset] = replacement
                with self.subTest(architecture=architecture, offset=offset), self.assertRaises(ValueError):
                    package.validate_elf(invalid, architecture)
            for size in [0, 5, 19]:
                with self.subTest(architecture=architecture, size=size), self.assertRaises(ValueError):
                    package.validate_elf(header[:size], architecture)

    def create(self, directory, mutation=None, version="1.0.0-1"):
        root = directory / "root"
        root.mkdir()
        for destination, (source, mode) in package.FILES.items():
            target = root / destination
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(source.read_bytes() if source else Path("/bin/true").read_bytes())
            target.chmod(mode)
        package.write_readiness_manifest(root, version)
        control = root / "DEBIAN"
        control.mkdir()
        (control / "control").write_text("\n".join(f"{key}: {value}" for key, value in (fields(version) | {"Architecture": package.run("dpkg", "--print-architecture")}).items()) + "\nMaintainer: Test <noreply@github.com>\nDescription: Test-only offline fixture\n")
        (control / "control").chmod(0o644)
        for name, (source, mode) in package.control_scripts(version).items():
            (control / name).write_bytes(source)
            (control / name).chmod(mode)
        for staged_directory in [root, *[path for path in root.rglob("*") if path.is_dir()]]:
            staged_directory.chmod(0o755)
        if mutation:
            mutation(root)
        artifact = directory / "fixture.deb"
        subprocess.run(["dpkg-deb", "--root-owner-group", "-Zgzip", "--build", str(root), str(artifact)], check=True, stdout=subprocess.DEVNULL, timeout=30)
        artifact.with_suffix(".deb.sha256").write_text(package.checksum(artifact))
        return artifact

    def test_given_actual_debian_archive_when_layout_mode_or_control_is_tampered_then_reject_even_with_valid_checksum(self):
        # Arrange / Act / Assert: real Debian tooling, no mocked package verifier.
        mutations = {
            "extra-file": lambda root: (root / "usr/private").write_text("unexpected"),
            "missing": lambda root: (root / "usr/bin/rquickshare").unlink(),
            "mode": lambda root: (root / "usr/bin/rquickshare").chmod(0o777),
            "link": lambda root: ((root / "usr/bin/rquickshare").unlink(), (root / "usr/bin/rquickshare").symlink_to("/bin/true")),
            "maintainer-script": lambda root: ((root / "DEBIAN/postinst").write_text("#!/bin/sh\nexit 0\n"), (root / "DEBIAN/postinst").chmod(0o755)),
            "asset": lambda root: (root / "usr/lib/systemd/user/rquickshare-daemon.service").write_text("[Service]\nType=dbus\n"),
            "desktop-unit": lambda root: (root / "usr/lib/systemd/user/rquickshare-desktop.service").write_text("[Service]\nExecStart=/usr/bin/rquickshare\n"),
            "desktop-activation": lambda root: (root / "usr/share/dbus-1/services/io.github.morozhenko_apps.RQuickShare.Desktop.service").write_text("[D-BUS Service]\nExec=/usr/bin/rquickshare\n"),
            "extra-directory": lambda root: (root / "etc").mkdir(),
        }
        for name, mutate in [("valid", None), *mutations.items()]:
            with self.subTest(name=name), tempfile.TemporaryDirectory() as temporary:
                artifact = self.create(Path(temporary), mutate)
                with contextlib.redirect_stdout(io.StringIO()):
                    if mutate:
                        with self.assertRaises(ValueError):
                            package.verify(artifact, smoke=False)
                    else:
                        package.verify(artifact, smoke=False)

    def test_only_exact_migration_package_admits_exact_postinstall_script(self):
        for version in ("1.0.2-1", "1.0.3-1", "1.0.3-1.debug", "1.0.3-2", "1.0.4-1"):
            with self.subTest(version=version), tempfile.TemporaryDirectory() as temporary:
                artifact = self.create(Path(temporary), version=version)
                self.assertEqual(package.verify(artifact, smoke=False)["Version"], version)
                self.assertEqual(bool(package.control_scripts(version)), package.publishes_readiness(version))
                if package.publishes_readiness(version):
                    self.assertEqual(b"loginctl" in package.control_scripts(version)["postinst"][0], version == "1.0.3-1")
        for mutation in (
            lambda root: (root / "DEBIAN/postinst").unlink(),
            lambda root: (root / "DEBIAN/postinst").write_text("#!/bin/sh\nexit 0\n"),
        ):
            with tempfile.TemporaryDirectory() as temporary:
                artifact = self.create(Path(temporary), mutation, "1.0.3-1")
                with self.assertRaises(ValueError):
                    package.verify(artifact, smoke=False)
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            artifact = self.create(directory, version="1.0.3-1")
            self.assertEqual(package.verify(artifact, smoke=False, historical=True)["Version"], "1.0.3-1")
            # dpkg-deb normalizes maintainer script modes at build time.
            # Tamper the actual control archive instead, retaining all other bytes.
            members = package.run("ar", "t", str(artifact)).splitlines()
            data_name = next(name for name in members if name.startswith("data.tar"))
            for name in ("debian-binary", data_name):
                (directory / name).write_bytes(subprocess.check_output(["ar", "p", str(artifact), name]))
            control = subprocess.check_output(["dpkg-deb", "--ctrl-tarfile", str(artifact)])
            with tarfile.open(fileobj=io.BytesIO(control), mode="r:") as original, tarfile.open(directory / "control.tar.gz", mode="w:gz") as changed:
                for entry in original.getmembers():
                    if entry.name.removeprefix("./") == "postinst":
                        entry.mode = 0o775
                    changed.addfile(entry, original.extractfile(entry) if entry.isfile() else None)
            tampered = directory / "changed.deb"
            subprocess.run(["ar", "cr", str(tampered), "debian-binary", "control.tar.gz", data_name], cwd=directory, check=True)
            tampered.with_suffix(".deb.sha256").write_text(package.checksum(tampered))
            with self.assertRaisesRegex(ValueError, "Unexpected maintainer script/control asset"):
                package.verify(tampered, smoke=False)

    def test_given_readiness_manifest_when_worker_or_manifest_tampered_then_archive_is_rejected(self):
        for mutation in (
            lambda root: (root / package.READY_MANIFEST).unlink(),
            lambda root: (root / package.READY_MANIFEST).write_text("untrusted\n"),
            lambda root: (root / package.READY_MANIFEST).write_bytes((root / package.READY_MANIFEST).read_bytes().replace(b"1.0.4-1", b"1.0.3-1")),
            lambda root: (root / "usr/bin/rquickshare").write_bytes((root / "usr/bin/rquickshare").read_bytes() + b"changed"),
            lambda root: (root / "DEBIAN/postrm").unlink(),
        ):
            with tempfile.TemporaryDirectory() as temporary:
                artifact = self.create(Path(temporary), mutation, "1.0.4-1")
                with self.assertRaises(ValueError):
                    package.verify(artifact, smoke=False)

    def test_given_exact_historical_deb_when_metainfo_is_absent_then_only_historical_verification_accepts(self):
        def remove_metadata(root):
            (root / package.META).unlink()
            (root / package.META).parent.rmdir()

        for version in ('1.0.0-1', '1.0.1-1', '1.0.2-1', '1.0.3-1', '1.0.4-1', '1.0.2-2', '1.0.2-1.debug'):
            with self.subTest(version=version), tempfile.TemporaryDirectory() as temporary:
                artifact = self.create(Path(temporary), remove_metadata, version)
                with self.assertRaises(ValueError):
                    package.verify(artifact, smoke=False)
                if version in {'1.0.0-1', '1.0.1-1', '1.0.2-1'}:
                    self.assertEqual(package.verify(artifact, smoke=False, historical=True)['Version'], version)
                else:
                    with self.assertRaises(ValueError):
                        package.verify(artifact, smoke=False, historical=True)

    def test_given_current_deb_when_metainfo_is_modified_or_missing_then_exact_verifier_rejects(self):
        for variant in ('wrong-bytes', 'wrong-mode', 'missing', 'extra-file'):
            with self.subTest(variant=variant), tempfile.TemporaryDirectory() as temporary:
                def mutate(root):
                    p = root / package.META
                    if variant == 'wrong-bytes': p.write_bytes(p.read_bytes() + b'\n')
                    elif variant == 'wrong-mode': p.chmod(0o600)
                    elif variant == 'missing': p.unlink()
                    else: (p.parent / 'unapproved.metainfo.xml').write_bytes(p.read_bytes())
                artifact = self.create(Path(temporary), mutate, '1.0.3-1')
                for historical in (False, True):
                    with self.assertRaises(ValueError):
                        package.verify(artifact, smoke=False, historical=historical)

    def test_given_appstream_asset_when_identity_or_xml_is_invalid_then_reject(self):
        data = package.META_SOURCE.read_bytes()
        self.assertEqual(package.validate_appstream(package.META_SOURCE), data)
        variants = [
            data.replace(b'<metadata_license>CC0-1.0', b'<metadata_license>MIT'),
            data.replace(b'<project_license>GPL-3.0-only', b'<project_license>MIT'),
            data.replace(b'<binary>rquickshare', b'<binary>unexpected'),
            data.replace(b'RQuickShare.desktop', b'Unexpected.desktop'),
            data.replace(b'<id>', b'<id>unexpected</id><id>'),
            b'<broken>', b'<!DOCTYPE component><component/>', b'', b'x' * (65536 + 1),
        ]
        for variant in variants:
            with tempfile.TemporaryDirectory() as temporary:
                p = Path(temporary) / 'fixture.xml'
                p.write_bytes(variant)
                with self.assertRaises(ValueError):
                    package.validate_appstream(p)

    def test_given_pre_rename_assets_when_verifying_archive_then_only_historical_mode_accepts(self):
        historical_versions = ("1.0.0-1", "1.0.1-1")
        required_historical_assets = {
            "usr/share/icons/hicolor/32x32/apps/rquickshare.png",
            "usr/share/icons/hicolor/128x128/apps/rquickshare.png",
            "usr/share/icons/hicolor/256x256/apps/rquickshare.png",
            "usr/lib/systemd/user/rquickshare-daemon.service",
            "usr/lib/systemd/user/rquickshare-desktop.service",
            "usr/share/kio/servicemenus/io.github.morozhenko_apps.RQuickShare.Send.desktop",
        }

        for version in historical_versions:
            with self.subTest(version=version):
                mapped_assets = {
                    path for (asset_version, path) in package.HISTORICAL_ASSET_SHA256
                    if asset_version == version
                }
                self.assertTrue(required_historical_assets <= mapped_assets)
                for path in required_historical_assets:
                    self.assertRegex(
                        package.HISTORICAL_ASSET_SHA256[(version, path)],
                        r"^[0-9a-f]{64}$",
                    )

                def restore_published_labels(root):
                    (root / package.META).unlink()
                    (root / package.META).parent.rmdir()
                    for name in package.FILES:
                        if name.startswith(("usr/lib/systemd/user/", "usr/share/kio/servicemenus/")):
                            asset = root / name
                            asset.write_bytes(asset.read_bytes().replace(b"rQuickShare Native", b"rQuickShare"))

                with tempfile.TemporaryDirectory() as temporary:
                    artifact = self.create(Path(temporary), restore_published_labels, version)
                    with self.assertRaises(package.PackageAssetMismatch):
                        package.verify(artifact, smoke=False)
                    self.assertEqual(
                        package.verify(artifact, smoke=False, historical=True)["Version"],
                        version,
                    )

    def test_given_valid_archive_when_validated_as_library_then_stdout_stays_empty(self):
        # Library validation is not the human-facing CLI and must not corrupt caller tokens.
        with tempfile.TemporaryDirectory() as temporary:
            artifact = self.create(Path(temporary))
            captured = io.StringIO()
            with contextlib.redirect_stdout(captured):
                result = package.verify(artifact, smoke=False)
            self.assertEqual(result["Version"], "1.0.0-1")
            self.assertEqual(captured.getvalue(), "")

    def test_given_checksum_when_corrupt_multiple_or_wrong_package_then_reject_before_extraction(self):
        # Arrange / Act / Assert
        with tempfile.TemporaryDirectory() as temporary:
            artifact = self.create(Path(temporary))
            valid = package.checksum(artifact)
            for invalid in ["", valid + valid, "0" * 64 + "  fixture.deb\n", valid.replace("fixture.deb", "other.deb")]:
                with self.subTest(checksum=invalid):
                    artifact.with_suffix(".deb.sha256").write_text(invalid)
                    with self.assertRaisesRegex(ValueError, "Checksum mismatch"):
                        package.verify(artifact, smoke=False)


if __name__ == "__main__":
    unittest.main()
