#!/usr/bin/env python3
"""Stage and verify the independent Fedora native RPM candidate (no publication)."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tomllib
from xml.etree import ElementTree as ET

import native_deb as deb

ROOT = deb.ROOT
PACKAGE = "rquickshare-native"
COMPONENT = "io.github.morozhenko_apps.RQuickShare"
META = f"usr/share/metainfo/{COMPONENT}.metainfo.xml"
META_SOURCE = deb.ASSETS / "metainfo" / Path(META).name
LICENSE_DOC = f"usr/share/doc/{PACKAGE}/LICENSE"
LICENSE_RPM = f"usr/share/licenses/{PACKAGE}/LICENSE"
FILES = {name: data for name, data in deb.FILES.items() if name != LICENSE_DOC}
FILES[LICENSE_RPM] = deb.FILES[LICENSE_DOC]
FILES[META] = (META_SOURCE, 0o644)
FILES[deb.READY_MANIFEST] = (None, 0o644)
WORKERS = {name for name, (source, mode) in FILES.items() if source is None and mode == 0o755}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def generation():
    version = tomllib.loads((ROOT / "native_desktop/Cargo.toml").read_text())["package"]["version"]
    revision = tomllib.loads((deb.ASSETS / "release.toml").read_text())["revision"]
    result = deb.native_version(version, revision)
    require(deb.publishes_readiness(result), "RPM requires the stable readiness contract")
    return result


def metadata():
    data = META_SOURCE.read_bytes()
    root = ET.fromstring(data)
    require(root.tag == "component" and root.attrib == {"type": "desktop-application"}, "Invalid AppStream component")
    for tag, value in (("id", COMPONENT), ("project_license", "GPL-3.0-only"), ("provides/binary", "rquickshare")):
        require([node.text for node in root.findall(tag)] == [value], "AppStream identity mismatch")
    require([(node.attrib, node.text) for node in root.findall("launchable")] == [({"type": "desktop-id"}, COMPONENT+".desktop")], "AppStream launcher mismatch")
    return data


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def render_spec():
    version, revision = generation().split("-")
    template = (deb.ASSETS / "rquickshare-native.spec").read_text()
    require(template.count("@POSTINST_READY@") == template.count("@POSTRM_READY@") == 1, "Invalid RPM scriptlet template")
    # RPM expands percent expressions in shell scriptlets; escape the literal
    # stat/printf formats in the exact existing receipt implementation.
    for placeholder, script in (("@POSTINST_READY@", "postinst-ready"), ("@POSTRM_READY@", "postrm-ready")):
        body = (deb.ASSETS / script).read_text().split("\n", 1)[1]
        template = template.replace(placeholder, body.replace("%", "%%").rstrip())
    require(template.count("%{native_version}") == template.count("%{native_revision}") == 1, "Invalid RPM version template")
    return template.replace("%{native_version}", version).replace("%{native_revision}", revision)


def worker_sources():
    return {name: ROOT / ("core_lib" if name.endswith("/rquickshare-daemon") else "native_desktop") / "target/release" / Path(name).name for name in WORKERS}


def stage(root, workers):
    require(root.is_dir() and not root.is_symlink() and not any(root.iterdir()), "Expected empty RPM build root")
    require(set(workers) == WORKERS, "Incomplete native worker inventory")
    deb.validate_assets()
    metadata()
    for name, (source, mode) in FILES.items():
        if name == deb.READY_MANIFEST:
            continue
        src = source if source is not None else workers[name]
        require(src.is_file() and not src.is_symlink(), "Missing/unsafe source asset")
        if name in WORKERS:
            with src.open("rb") as stream:
                deb.validate_elf(stream.read(64), "amd64")
        dest = root / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dest)
        dest.chmod(mode)
    deb.write_readiness_manifest(root, generation())
    verify_tree(root, installed=False)


def verify_tree(root, *, installed):
    metadata()
    require(root.is_dir() and not root.is_symlink(), "Invalid payload root")
    hashes = {}
    for name, (source, mode) in FILES.items():
        p = root / name
        require(p.is_file() and not p.is_symlink(), f"Missing or unsafe RPM payload file: {name}")
        info = p.stat()
        require(stat.S_IMODE(info.st_mode) == mode, f"Unexpected RPM payload mode: {name}")
        if installed:
            require(info.st_uid == 0 and info.st_gid == 0, f"Non-root RPM payload: {name}")
        if source is not None:
            require(p.read_bytes() == source.read_bytes(), f"Packaged asset mismatch: {name}")
        elif name in WORKERS:
            with p.open("rb") as stream:
                deb.validate_elf(stream.read(64), "amd64")
            if name in deb.READY_WORKERS:
                hashes[name] = digest(p)
    require((root / deb.READY_MANIFEST).read_bytes() == deb.readiness_manifest(generation(), hashes), "RPM readiness manifest mismatch")
    if installed:
        ready = root / "var/lib/rquickshare-native/ready-v1.sha256"
        require(ready.is_file() and not ready.is_symlink() and stat.S_IMODE(ready.stat().st_mode) == 0o644 and ready.stat().st_uid == 0 and ready.stat().st_gid == 0, "Missing or unsafe RPM readiness receipt")
        require(ready.read_bytes() == (root / deb.READY_MANIFEST).read_bytes(), "RPM readiness receipt mismatch")
    else:
        expected = set(FILES)
        allowed_dirs = {str(parent) for name in expected for parent in Path(name).parents} - {"."}
        actual = set()
        for p in root.rglob("*"):
            name = p.relative_to(root).as_posix()
            require(not p.is_symlink(), "Unexpected RPM payload symlink")
            if p.is_dir():
                require(name in allowed_dirs, "Unexpected RPM directory")
            else:
                require(p.is_file(), "Unexpected RPM payload type")
                actual.add(name)
        require(actual == expected, "Unexpected RPM file inventory")


def read_exact(stream, size):
    data = stream.read(size)
    require(len(data) == size, "Truncated SRPM payload")
    return data


def verify_source_payload(stream, expected):
    """Verify the complete newc source payload, without name-pattern extraction."""
    require(len(expected) == 2, "Expected the exact spec and source archive")
    for name, path in expected.items():
        require(name == path.name and path.is_file() and not path.is_symlink()
                and 0 < path.stat().st_size <= 1024**3, "Invalid expected SRPM source")
    seen = set()
    consumed = 0
    for _ in range(3):  # exact two files and one trailer
        header = read_exact(stream, 110)
        require(header[:6] == b"070701" and all(c in b"0123456789abcdefABCDEF" for c in header[6:]), "Unexpected SRPM payload encoding")
        fields = [int(header[i:i+8], 16) for i in range(6, 110, 8)]
        mode, size, namesize = fields[1], fields[6], fields[11]
        require(1 <= namesize <= 512, "Invalid SRPM member path length")
        raw = read_exact(stream, namesize)
        require(raw[-1:] == b"\0" and b"\0" not in raw[:-1], "Invalid SRPM member path")
        name = raw[:-1].decode("utf-8").removeprefix("./")
        header_pad = -(110 + namesize) % 4
        require(not read_exact(stream, header_pad).strip(b"\0"), "Nonzero SRPM header padding")
        consumed += 110 + namesize + header_pad
        if name == "TRAILER!!!":
            require(size == 0 and seen == set(expected), "Incomplete SRPM contents")
            # rpm2cpio may emit no padding or the exact zero-filled record boundary.
            tail = stream.read(10240)
            require(len(tail) in {0, -consumed % 512, -consumed % 10240}
                    and not tail.strip(b"\0") and not stream.read(1), "Unexpected trailing SRPM contents")
            return
        source = expected.get(name)
        require(source is not None and name not in seen and stat.S_ISREG(mode)
                and stat.S_IMODE(mode) == 0o644 and size == source.stat().st_size,
                "Unexpected SRPM member, mode or size")
        seen.add(name)
        with source.open("rb") as reference:
            remaining = size
            while remaining:
                count = min(remaining, 1024 * 1024)
                require(read_exact(stream, count) == read_exact(reference, count), "SRPM member differs from verified input")
                remaining -= count
            require(not reference.read(1), "SRPM source changed during validation")
        pad = -size % 4
        require(not read_exact(stream, pad).strip(b"\0"), "Nonzero SRPM data padding")
        consumed += size + pad
    raise ValueError("Too many SRPM members or missing trailer")


def verify_srpm(package, spec, source):
    require(package.is_file() and not package.is_symlink(), "Invalid source RPM")
    expected = {p.name: p for p in (spec, source)}
    listing = subprocess.check_output(["rpm", "-qpl", str(package)], text=True).splitlines()
    require(sorted(listing) == sorted(expected), "Wrong SRPM listing")
    with subprocess.Popen(["rpm2cpio", str(package)], stdout=subprocess.PIPE) as process:
        try:
            assert process.stdout is not None
            verify_source_payload(process.stdout, expected)
        except BaseException:
            process.kill()
            raise
        require(process.wait() == 0, "SRPM payload readback failed")
    print("PASS verified exact SRPM spec and source archive bytes")


def verify_installed(root):
    verify_tree(root, installed=True)
    version, revision = generation().split("-")
    q = subprocess.check_output(["rpm", "-q", "--qf", "%{NAME}|%{VERSION}|%{RELEASE}|%{ARCH}", PACKAGE], text=True)
    require(q == f"{PACKAGE}|{version}|{revision}.fc45|x86_64", "RPM identity mismatch")
    listing = subprocess.check_output(["rpm", "-ql", PACKAGE], text=True).splitlines()
    expected = {"/"+name for name in FILES}
    # RPM owns only these exact files; directory ownership is allowed only for parents.
    parents = {"/"+str(parent) for name in FILES for parent in Path(name).parents if str(parent) != "."}
    require(expected <= set(listing) <= expected | parents, "Installed RPM inventory mismatch")
    subprocess.run(["rpm", "-V", PACKAGE], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    prepare = commands.add_parser("stage")
    prepare.add_argument("root", type=Path)
    verify = commands.add_parser("verify-installed")
    verify.add_argument("root", type=Path, default=Path("/"), nargs="?")
    srpm = commands.add_parser("verify-srpm")
    srpm.add_argument("package", type=Path)
    srpm.add_argument("spec", type=Path)
    srpm.add_argument("source", type=Path)
    commands.add_parser("generation")
    commands.add_parser("render-spec")
    args = parser.parse_args()
    if args.command == "stage":
        stage(args.root, worker_sources())
    elif args.command == "verify-installed":
        require(args.root.resolve() == Path("/"), "Installed check must run inside the native fixture")
        verify_installed(args.root)
    elif args.command == "verify-srpm":
        verify_srpm(args.package, args.spec, args.source)
    elif args.command == "render-spec":
        print(render_spec(), end="")
    else:
        print(generation())


if __name__ == "__main__":
    main()
