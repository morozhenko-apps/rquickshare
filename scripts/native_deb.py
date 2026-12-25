#!/usr/bin/env python3
"""Build/verify an uninstalled native Debian artifact. Never calls a user manager."""
import argparse
import configparser
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "native_desktop/packaging"
COMPONENT = "io.github.morozhenko_apps.RQuickShare"
META = f"usr/share/metainfo/{COMPONENT}.metainfo.xml"
META_SOURCE = ASSETS / "metainfo" / Path(META).name
HISTORICAL_WITHOUT_META = {"1.0.0-1", "1.0.1-1", "1.0.2-1"}
FILES = {
    META: (META_SOURCE, 0o644),
    "usr/bin/rquickshare": (None, 0o755),
    "usr/libexec/rquickshare-daemon": (None, 0o755),
    "usr/libexec/rquickshare-preview-helper": (None, 0o755),
    "usr/share/doc/rquickshare-native/LICENSE": (ROOT / "LICENSE", 0o644),
    "usr/share/doc/rquickshare-native/README.md": (ASSETS / "README.md", 0o644),
}
for relative in [
    "lib/systemd/user/rquickshare-daemon.service",
    "lib/systemd/user/rquickshare-desktop.service",
    "share/applications/io.github.morozhenko_apps.RQuickShare.desktop",
    "share/dbus-1/services/io.github.morozhenko_apps.RQuickShare.service",
    "share/dbus-1/services/io.github.morozhenko_apps.RQuickShare.Desktop.service",
    "share/kio/servicemenus/io.github.morozhenko_apps.RQuickShare.Send.desktop",
]:
    FILES["usr/" + relative] = (ASSETS / relative, 0o644)

for size, source in [(32, "32x32.png"), (128, "128x128.png"), (256, "128x128@2x.png")]:
    FILES[f"usr/share/icons/hicolor/{size}x{size}/apps/rquickshare.png"] = (
        ROOT / "native_desktop/assets/icons" / source, 0o644,
    )

# Immutable historical package assets admitted only while verifying a previous
# authenticated archive. New candidates must match the current source exactly.
HISTORICAL_ASSET_SHA256 = {
    ("1.0.0-1", "usr/share/icons/hicolor/32x32/apps/rquickshare.png"):
        "f515c6f17de2f55da07e2e37a4f9b6573943cb28103a0600e30034666800c30c",
    ("1.0.0-1", "usr/share/icons/hicolor/128x128/apps/rquickshare.png"):
        "3617712b2506319bedbdd8f0b2fd6d8bcd62320c4518531daf53e56aefefdfb5",
    ("1.0.0-1", "usr/share/icons/hicolor/256x256/apps/rquickshare.png"):
        "24fbeec1d235ea1ec858c9cf6956026d13dedfc3383a09ddd7601a4c13c67a6f",
    ("1.0.1-1", "usr/share/icons/hicolor/32x32/apps/rquickshare.png"):
        "f515c6f17de2f55da07e2e37a4f9b6573943cb28103a0600e30034666800c30c",
    ("1.0.1-1", "usr/share/icons/hicolor/128x128/apps/rquickshare.png"):
        "3617712b2506319bedbdd8f0b2fd6d8bcd62320c4518531daf53e56aefefdfb5",
    ("1.0.1-1", "usr/share/icons/hicolor/256x256/apps/rquickshare.png"):
        "24fbeec1d235ea1ec858c9cf6956026d13dedfc3383a09ddd7601a4c13c67a6f",
    ("1.0.0-1", "usr/lib/systemd/user/rquickshare-daemon.service"):
        "c78a7b063be536ec078b68fc20f18ad361fab317ebbc13b3dc51c5fa5fd2a115",
    ("1.0.0-1", "usr/lib/systemd/user/rquickshare-desktop.service"):
        "86d3f2eca1a5d01185fff245c3e6c3db6cb33923718a85984ac2ed65989fadef",
    ("1.0.0-1", "usr/share/kio/servicemenus/io.github.morozhenko_apps.RQuickShare.Send.desktop"):
        "81a1a735dd6e75bb2d4021c0f3bfb5faab9b0067c7bd0e41efa080f77d47d242",
    ("1.0.1-1", "usr/lib/systemd/user/rquickshare-daemon.service"):
        "c78a7b063be536ec078b68fc20f18ad361fab317ebbc13b3dc51c5fa5fd2a115",
    ("1.0.1-1", "usr/lib/systemd/user/rquickshare-desktop.service"):
        "86d3f2eca1a5d01185fff245c3e6c3db6cb33923718a85984ac2ed65989fadef",
    ("1.0.1-1", "usr/share/kio/servicemenus/io.github.morozhenko_apps.RQuickShare.Send.desktop"):
        "81a1a735dd6e75bb2d4021c0f3bfb5faab9b0067c7bd0e41efa080f77d47d242",
    ("1.0.0-1", "usr/share/doc/rquickshare-native/README.md"):
        "4eafd5100f7ee1be61cc0b130578b61b9c21a6671e34dc89dc244aea7c5cb48b",
    ("1.0.1-1", "usr/share/doc/rquickshare-native/README.md"):
        "71191a04d6f1c3c49bbd4398e78bcb41b470a819dd95eba1c9ebbd8780d6e400",
    ("1.0.2-1", "usr/share/doc/rquickshare-native/README.md"):
        "71191a04d6f1c3c49bbd4398e78bcb41b470a819dd95eba1c9ebbd8780d6e400",
}


READY_MANIFEST = "usr/share/rquickshare-native/ready-v1.sha256"
READY_WORKERS = ("usr/bin/rquickshare", "usr/libexec/rquickshare-daemon")


def publishes_readiness(version):
    return not version.endswith(".debug") and tuple(map(int, version.split("-")[0].split("."))) >= (1, 0, 3)


def readiness_manifest(version, hashes):
    require(publishes_readiness(version), "Unexpected readiness version")
    require(set(hashes) == set(READY_WORKERS), "Incomplete worker digests")
    return (f"rquickshare-ready-v1 {version}\n" + "".join(f"{hashes[name]}  {name}\n" for name in READY_WORKERS)).encode("ascii")


def write_readiness_manifest(stage, version):
    if publishes_readiness(version):
        hashes = {}
        for name in READY_WORKERS:
            with (stage / name).open("rb") as worker:
                hashes[name] = hashlib.file_digest(worker, "sha256").hexdigest()
        manifest = stage / READY_MANIFEST
        manifest.parent.mkdir(parents=True, exist_ok=True)
        manifest.write_bytes(readiness_manifest(version, hashes))
        manifest.chmod(0o644)


def control_scripts(version):
    if not publishes_readiness(version):
        return {}
    postinst = (ASSETS / "postinst-ready").read_bytes()
    # The migration is deliberately absent from debug builds and all later packages.
    if version == "1.0.3-1":
        postinst += b"\n" + (ASSETS / "postinst-1.0.3").read_bytes().split(b"\n", 1)[1]
    return {"postinst": (postinst, 0o755), "postrm": ((ASSETS / "postrm-ready").read_bytes(), 0o755)}


class PackageAssetMismatch(ValueError):
    """Fixed diagnostic category; never log archive-controlled file contents."""


def run(*args, cwd=None, env=None):
    return subprocess.check_output(args, cwd=cwd, env=env, text=True).strip()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def native_revision(value):
    require(type(value) is int and 1 <= value <= 2147483647, "Invalid native revision")
    return value


def native_version(version, revision, debug=False):
    require(re.fullmatch(r"\d+\.\d+\.\d+", version) is not None, "Invalid source version")
    return version + "-" + str(native_revision(revision)) + (".debug" if debug else "")


def validate_metadata(fields):
    require(fields.get("Package") == "rquickshare-native", "Unexpected package identity")
    require(fields.get("Conflicts") == "rquickshare" and fields.get("Replaces") == "rquickshare", "Missing legacy package conflict/replacement")
    version = re.fullmatch(r"(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)-([1-9][0-9]{0,9})(?:\.debug)?", fields.get("Version", ""))
    require(version is not None, "Invalid native version")
    native_revision(int(version[1]))
    require(fields.get("Architecture") in {"amd64", "arm64"}, "Unsupported architecture")
    depends = fields.get("Depends", "")
    names = {re.match(r"[a-z0-9+.-]+", item.strip())[0] for item in depends.split(",") if re.match(r"[a-z0-9+.-]+", item.strip())}
    require({"systemd", "libpam-systemd", "dbus-user-session", "bluez", "xdg-desktop-portal", "libgtk-4-1", "libgtk4-layer-shell0", "bubblewrap", "glycin-loaders"} <= names, "Missing runtime dependency")
    require("libgtk-4-1 (>= 4.12)" in depends, "Missing GTK API floor")
    require("glycin-loaders (>= 2.1)" in depends, "Missing Glycin loader floor")


def validate_elf(header, architecture):
    require(len(header) >= 20 and header[:6] == b"\x7fELF\x02\x01", "Expected little-endian 64-bit ELF")
    require(int.from_bytes(header[16:18], "little") in {2, 3}, "Expected executable ELF")
    require(int.from_bytes(header[18:20], "little") == {"amd64": 62, "arm64": 183}[architecture], "ELF architecture mismatch")



# Desktop Entry locale names use POSIX encoding. pt is explicitly pt-PT;
# Traditional Chinese is represented by the zh_TW and zh_HK regions.
DESKTOP_LOCALES = frozenset(["ru", "es", "pt_PT", "de", "fr", "it", "pl", "hi", "zh_TW", "zh_HK", "ja", "nl", "sv", "tr", "ko", "bn", "th", "id", "fil", "ar"])


def read_desktop_entry(path):
    entry = configparser.ConfigParser(interpolation=None, strict=True)
    entry.optionxform = str
    with path.open(encoding="utf-8") as source:
        entry.read_file(source)
    return entry


def validate_localized_desktop_entries(application, service):
    """Reject locale drift and changes to packaged launch/consent boundaries."""
    app_base = {
        "Type": "Application",
        "Name": "rQuickShare Native",
        "Comment": "Share files and text with nearby devices",
        "Exec": "/usr/bin/rquickshare",
        "Icon": "rquickshare",
        "Terminal": "false",
        "Categories": "Network;FileTransfer;",
        "StartupNotify": "false",
    }
    menu_base = {
        "Type": "Service",
        "Name": "Send with rQuickShare Native",
        "MimeType": "application/octet-stream;inode/directory;",
        "Actions": "Send;",
        "X-KDE-Protocols": "file",
        "X-KDE-MinNumberOfUrls": "1",
        "X-KDE-MaxNumberOfUrls": "256",
        "X-KDE-Priority": "TopLevel",
    }
    action_base = {
        "Name": "Send with rQuickShare Native…",
        "Icon": "document-send",
        "Exec": "rquickshare send -- %U",
    }
    require(application.sections() == ["Desktop Entry"], "Invalid application desktop groups")
    require(service.sections() == ["Desktop Entry", "Desktop Action Send"], "Invalid Dolphin desktop groups")
    for entry, section, base, translated in [
        (application, "Desktop Entry", app_base, "Comment"),
        (service, "Desktop Entry", menu_base, "Name"),
        (service, "Desktop Action Send", action_base, "Name"),
    ]:
        values = entry[section]
        required = set(base) | {f"{translated}[{locale}]" for locale in DESKTOP_LOCALES}
        require(set(values) == required, f"Unexpected {section} desktop fields or locales")
        require(all(values[key] == value for key, value in base.items()), f"Modified {section} launch contract")
        for locale in DESKTOP_LOCALES:
            value = values[f"{translated}[{locale}]"]
            require(value and value == value.strip(), f"Empty or padded desktop translation: {locale}")
            require(
                not any(
                    ord(char) < 32
                    or ord(char) == 127
                    or 0x202A <= ord(char) <= 0x202E
                    or 0x2066 <= ord(char) <= 0x2069
                    for char in value
                ),
                f"Unsafe desktop translation: {locale}",
            )
            require(
                "%" not in value and chr(92) not in value,
                f"Escaped desktop translation: {locale}",
            )
    for locale in DESKTOP_LOCALES:
        header = service["Desktop Entry"][f"Name[{locale}]"]
        action = service["Desktop Action Send"][f"Name[{locale}]"]
        require("rQuickShare Native" in header and not header.endswith("…"), f"Incorrect Dolphin caption: {locale}")
        require(action == header + "…", f"Incorrect Dolphin actionable caption: {locale}")

def validate_appstream(path):
    require(path.is_file() and not path.is_symlink() and 0 < path.stat().st_size <= 64 * 1024,
            "Invalid AppStream asset")
    data = path.read_bytes()
    require(b"<!DOCTYPE" not in data.upper() and b"<!ENTITY" not in data.upper(), "Unsafe AppStream XML")
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise ValueError("Invalid AppStream XML") from exc
    require(root.tag == "component" and root.attrib == {"type": "desktop-application"}, "Invalid AppStream component")
    for tag, value in (("id", COMPONENT), ("metadata_license", "CC0-1.0"),
                       ("project_license", "GPL-3.0-only"), ("provides/binary", "rquickshare")):
        require([node.text for node in root.findall(tag)] == [value], "AppStream identity mismatch")
    require([(node.attrib, node.text) for node in root.findall("launchable")]
            == [({"type": "desktop-id"}, COMPONENT + ".desktop")], "AppStream launcher mismatch")
    return data


def validate_assets():
    validate_appstream(META_SOURCE)
    application = read_desktop_entry(ASSETS / "share/applications/io.github.morozhenko_apps.RQuickShare.desktop")
    service = read_desktop_entry(ASSETS / "share/kio/servicemenus/io.github.morozhenko_apps.RQuickShare.Send.desktop")
    validate_localized_desktop_entries(application, service)
    unit = configparser.ConfigParser(interpolation=None)
    unit.read(ASSETS / "lib/systemd/user/rquickshare-daemon.service")
    require(set(unit.sections()) == {"Unit", "Service"}, "Unexpected unit enablement")
    require(dict(unit["Service"]) == {
        "type": "exec", "execstart": "/usr/libexec/rquickshare-daemon",
        "restart": "no", "timeoutstopsec": "infinity", "sendsigkill": "no",
    }, "Unsafe process lifetime contract")
    require(unit["Unit"].get("PartOf") == "graphical-session.target", "Missing session ownership")
    activation = configparser.ConfigParser(interpolation=None)
    activation.read(ASSETS / "share/dbus-1/services/io.github.morozhenko_apps.RQuickShare.service")
    require(dict(activation["D-BUS Service"]) == {
        "name": "io.github.morozhenko_apps.RQuickShare",
        "systemdservice": "rquickshare-daemon.service", "exec": "/usr/bin/false",
    }, "Unsafe daemon activation contract")
    desktop = configparser.ConfigParser(interpolation=None)
    desktop.read(ASSETS / "lib/systemd/user/rquickshare-desktop.service")
    require(set(desktop.sections()) == {"Unit", "Service", "Install"}, "Unexpected desktop unit sections")
    require(dict(desktop["Service"]) == {
        "type": "exec", "execstart": "/usr/bin/rquickshare --service",
        "restart": "no", "timeoutstopsec": "infinity", "sendsigkill": "no",
    }, "Unsafe desktop lifetime contract")
    require(desktop["Unit"].get("PartOf") == "graphical-session.target"
            and desktop["Unit"].get("Wants") == "rquickshare-daemon.service"
            and desktop["Unit"].get("After") == "graphical-session-pre.target dbus.socket rquickshare-daemon.service",
            "Unsafe desktop session ordering")
    require(dict(desktop["Install"]) == {"wantedby": "graphical-session.target"}, "Unsafe opt-in enablement")
    gui = configparser.ConfigParser(interpolation=None)
    gui.read(ASSETS / "share/dbus-1/services/io.github.morozhenko_apps.RQuickShare.Desktop.service")
    require(dict(gui["D-BUS Service"]) == {
        "name": "io.github.morozhenko_apps.RQuickShare.Desktop",
        "systemdservice": "rquickshare-desktop.service", "exec": "/usr/bin/false",
    }, "Unsafe desktop activation contract")


def checksum(package):
    with package.open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
    return digest + "  " + package.name + "\n"


def verify(package, smoke=True, *, historical=False):
    require(not historical or not smoke, "Historical package verification must not execute binaries")
    package = package.resolve(strict=True)
    require(package.with_suffix(package.suffix + ".sha256").read_text() == checksum(package), "Checksum mismatch")
    fields = {name: run("dpkg-deb", "--field", str(package), name) for name in ["Package", "Version", "Architecture", "Depends", "Conflicts", "Replaces"]}
    validate_metadata(fields)
    validate_assets()
    scripts = control_scripts(fields["Version"])
    readiness = publishes_readiness(fields["Version"])
    files = set(FILES) | ({READY_MANIFEST} if readiness else set())
    legacy_meta_optional = historical and fields["Version"] in HISTORICAL_WITHOUT_META
    allowed_dirs = {"", "."} | {str(parent) for name in files for parent in Path(name).parents}
    worker_hashes = {}
    manifest_bytes = None
    for control in [False, True]:
        process = subprocess.Popen(["dpkg-deb", "--ctrl-tarfile" if control else "--fsys-tarfile", str(package)], stdout=subprocess.PIPE)
        try:
            seen = set()
            with tarfile.open(fileobj=process.stdout, mode="r|") as archive:
                for entry in archive:
                    require(entry.uid == 0 and entry.gid == 0, "Non-root archive ownership")
                    name = entry.name.removeprefix("./").rstrip("/")
                    require(not name.startswith("/") and ".." not in Path(name).parts, "Unsafe archive path")
                    if entry.isdir():
                        require(entry.mode == 0o755 and (name in {"", "."} if control else name in allowed_dirs), "Unexpected directory/mode")
                        continue
                    require(entry.isfile() and name not in seen, "Unexpected link/special/duplicate entry")
                    seen.add(name)
                    if control:
                        if name == "control":
                            require(entry.mode == 0o644, "Unexpected control mode")
                        else:
                            require(name in scripts and entry.mode == scripts[name][1], "Unexpected maintainer script/control asset")
                            require(archive.extractfile(entry).read() == scripts[name][0], "Maintainer script mismatch")
                    else:
                        if name == READY_MANIFEST and readiness:
                            require(entry.mode == 0o644 and entry.size <= 256, "Invalid readiness manifest metadata")
                            manifest_bytes = archive.extractfile(entry).read()
                            continue
                        require(name in files and name in FILES and entry.mode == FILES[name][1], f"Unexpected package file/mode: {name} ({entry.mode:o})")
                        source = FILES[name][0]
                        if source is not None:
                            payload = archive.extractfile(entry).read()
                            if payload != source.read_bytes():
                                expected = HISTORICAL_ASSET_SHA256.get((fields["Version"], name)) if historical else None
                                if expected is None or hashlib.sha256(payload).hexdigest() != expected:
                                    raise PackageAssetMismatch("Packaged asset mismatch")
                        else:
                            payload = archive.extractfile(entry)
                            header = payload.read(64)
                            validate_elf(header, fields["Architecture"])
                            if readiness and name in READY_WORKERS:
                                digest = hashlib.sha256(header)
                                while chunk := payload.read(1024 * 1024):
                                    digest.update(chunk)
                                worker_hashes[name] = digest.hexdigest()
            expected = {"control", *scripts} if control else files
            require(seen == expected or (not control and legacy_meta_optional and seen == files - {META}),
                    "Incomplete package inventory")
        finally:
            process.stdout.close()
            process.wait()
        require(process.returncode == 0, "Cannot read Debian archive")
    if readiness:
        require(manifest_bytes == readiness_manifest(fields["Version"], worker_hashes), "Readiness manifest mismatch")
    if smoke:
        require(fields["Architecture"] == run("dpkg", "--print-architecture"), "Cannot smoke foreign architecture")
        with tempfile.TemporaryDirectory(prefix="rqs-deb-verify-") as temporary:
            directory = Path(temporary)
            run("dpkg-deb", "--extract", str(package), str(directory))
            clean = os.environ.copy()
            clean["HOME"] = str(directory / "home")
            clean["XDG_CONFIG_HOME"] = str(directory / "config")
            clean["XDG_DATA_HOME"] = str(directory / "data")
            clean.pop("DBUS_SESSION_BUS_ADDRESS", None)
            clean.pop("DISPLAY", None)
            clean.pop("WAYLAND_DISPLAY", None)
            gui = run(str(directory / "usr/bin/rquickshare"), "--help", env=clean)
            require("native tray client" in gui, "Not the native GUI binary")
            daemon = directory / "usr/libexec/rquickshare-daemon"
            helper = directory / "usr/libexec/rquickshare-preview-helper"
            require("Requires Bubblewrap sandbox" in run(str(helper), "--help", env=clean), "Not the private preview helper")
            require("--check" in run(str(daemon), "--help", env=clean), "Not the native daemon")
            settings = directory / "fixture.json"
            settings.write_text('{"visibility":0}')
            require("no service started" in run(str(daemon), "--settings", str(settings), "--check", env=clean), "Offline settings check failed")
    return fields


def build(args):
    validate_assets()
    versions = [tomllib.loads((ROOT / crate / "Cargo.toml").read_text())["package"]["version"] for crate in ["core_lib", "native_desktop"]]
    require(re.fullmatch(r"\d+\.\d+\.\d+", versions[1]) is not None, "Invalid desktop SemVer")
    architecture = run("dpkg", "--print-architecture")
    require(architecture in {"amd64", "arm64"}, "Unsupported native architecture")
    require(not os.environ.get("CARGO_BUILD_TARGET") and not os.environ.get("CARGO_TARGET_DIR"), "Use native default cargo target directories")
    revision = tomllib.loads((ASSETS / "release.toml").read_text())["revision"]
    version = native_version(versions[1], revision, args.profile == "dev")
    for crate, binary in [("core_lib", "rquickshare-daemon"), ("native_desktop", "rquickshare"), ("native_desktop", "rquickshare-preview-helper")]:
        subprocess.run(["cargo", "+stable", "build", "--locked", "--manifest-path", str(ROOT / crate / "Cargo.toml"), "--bin", binary, "--profile", args.profile], check=True)
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    package = output / f"rquickshare-native_{version}_{architecture}.deb"
    with tempfile.TemporaryDirectory(prefix="rqs-deb-build-") as temporary:
        work = Path(temporary)
        stage = work / "debian/rquickshare-native"
        for destination, (source, mode) in FILES.items():
            if source is None:
                crate = "core_lib" if destination.endswith("/rquickshare-daemon") else "native_desktop"
                source = ROOT / crate / "target" / ("debug" if args.profile == "dev" else "release") / Path(destination).name
            target = stage / destination
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
            target.chmod(mode)
        write_readiness_manifest(stage, version)
        (work / "debian").mkdir(exist_ok=True)
        (work / "debian/control").write_text("Source: rquickshare-native\n\nPackage: rquickshare-native\nArchitecture: any\nDescription: Native nearby sharing\n")
        control = stage / "DEBIAN"
        control.mkdir()
        command = ["dpkg-shlibdeps", "-O", "-e" + str(stage / "usr/bin/rquickshare"), "-e" + str(stage / "usr/libexec/rquickshare-daemon"), "-e" + str(stage / "usr/libexec/rquickshare-preview-helper")]
        for library in args.library_dir:
            command.append("-l" + str(library.resolve(strict=True)))
        if args.shlibs_file:
            command.append("-L" + str(args.shlibs_file.resolve(strict=True)))
        dependencies = run(*command, cwd=work)
        require(dependencies.startswith("shlibs:Depends="), "Missing generated ELF dependencies")
        depends = dependencies.removeprefix("shlibs:Depends=") + ", libgtk-4-1 (>= 4.12), systemd, libpam-systemd, dbus-user-session, bluez, xdg-desktop-portal, bubblewrap, glycin-loaders (>= 2.1)"
        validate_metadata({"Package": "rquickshare-native", "Version": version, "Architecture": architecture, "Depends": depends, "Conflicts": "rquickshare", "Replaces": "rquickshare"})
        (control / "control").write_text(f"Package: rquickshare-native\nVersion: {version}\nArchitecture: {architecture}\nConflicts: rquickshare\nReplaces: rquickshare\nMaintainer: rQuickShare contributors <noreply@github.com>\nSection: net\nPriority: optional\nDepends: {depends}\nRecommends: xdg-desktop-portal-kde\nDescription: rQuickShare Native nearby file and text sharing\n GTK4 tray client and independently owned transfer daemon.\n")
        (control / "control").chmod(0o644)
        for name, (source, mode) in control_scripts(version).items():
            (control / name).write_bytes(source)
            (control / name).chmod(mode)
        for directory in [stage, *[path for path in stage.rglob("*") if path.is_dir()]]:
            directory.chmod(0o755)
        environment = os.environ.copy()
        environment.setdefault("SOURCE_DATE_EPOCH", str(int((ROOT / "core_lib/Cargo.toml").stat().st_mtime)))
        subprocess.run(["dpkg-deb", "--root-owner-group", "--build", str(stage), str(package)], check=True, env=environment)
    package.with_suffix(".deb.sha256").write_text(checksum(package))
    verify(package)
    print("Native Debian package verified:", package)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("build")
    create.add_argument("--profile", choices=["release", "dev"], default="release")
    create.add_argument("--output", type=Path, default=ROOT / "native_desktop/target/packages")
    create.add_argument("--shlibs-file", type=Path, help="Actual Debian shlibs metadata for privately extracted libraries")
    create.add_argument("--library-dir", type=Path, action="append", default=[])
    check = commands.add_parser("verify")
    check.add_argument("package", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "build":
            build(args)
        else:
            verify(args.package)
            print("Native Debian package verified:", args.package.resolve(strict=True))
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        print("Native package failed:", error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
