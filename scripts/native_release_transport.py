#!/usr/bin/env python3
"""Bind a native release to its exact package, source, notes and temporary artifact."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import stat
import unicodedata

from native_release_tag import SEMVER, tag_from_version

ID = re.compile(r"[1-9][0-9]{0,15}\Z")
COMMIT = re.compile(r"[0-9a-f]{40}\Z")
SHA = re.compile(r"[0-9a-f]{64}\Z")


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


def safe_size(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_size < 1:
        raise ValueError("Unexpected release file")
    return info.st_size


def digest(path):
    safe_size(path)
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def read_json(path, limit):
    if safe_size(path) > limit:
        raise ValueError("Oversized metadata")
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_object)


def notes_for(path, version):
    data = read_json(path, 8192)
    if not SEMVER.fullmatch(version) or not isinstance(data, dict) or set(data) != {"version", "notes"} or data["version"] != version:
        raise ValueError("Release notes version mismatch")
    note = data["notes"]
    if not isinstance(note, str) or not 1 <= len(note) <= 500 or note.strip() != note:
        raise ValueError("Expected 1–500 Unicode characters without outer whitespace")
    if any(unicodedata.category(char) in {"Cc", "Cs"} and char != "\n" for char in note):
        raise ValueError("Invalid release note characters")
    return {"en": note}


def package_name(version, revision):
    if not SEMVER.fullmatch(version) or not re.fullmatch(r"[1-9][0-9]{0,9}", revision) or int(revision) > 2147483647:
        raise ValueError("Invalid native release version")
    return f"rquickshare-native_{version}-{revision}_amd64.deb"


def fedora_names(version, revision):
    package_name(version, revision)  # common semver/revision contract
    prefix = f"rquickshare-native-{version}-{revision}.fc45"
    return prefix + ".x86_64.rpm", prefix + ".src.rpm"


def fedora_inventory(root, version, revision):
    packages = fedora_names(version, revision)
    names = {name + suffix for name in packages for suffix in ("", ".sha256")}
    if root.is_symlink() or not root.is_dir() or {entry.name for entry in root.iterdir()} != names:
        raise ValueError("Unexpected Fedora release package inventory")
    files = {}
    for name in packages:
        package, sidecar = root / name, root / (name + ".sha256")
        size = safe_size(package)
        if size > 1024**3 or safe_size(sidecar) > 512:
            raise ValueError("Oversized Fedora package or sidecar")
        with package.open("rb") as source:
            if source.read(4) != bytes.fromhex("edabeedb"):
                raise ValueError("Invalid Fedora package magic")
        sha = digest(package)
        if sidecar.read_bytes() != (sha + "  " + name + "\n").encode("ascii"):
            raise ValueError("Fedora package checksum mismatch")
        files[name] = {"size": size, "sha256": sha}
        files[sidecar.name] = {"size": safe_size(sidecar), "sha256": digest(sidecar)}
    return files


def state(root, notes, version, revision, commit, run_id, package_id, *, fedora=None, fedora_id=None):
    name = package_name(version, revision)
    if not COMMIT.fullmatch(commit) or not all(ID.fullmatch(value) and int(value) <= 9007199254740991 for value in (run_id, package_id)):
        raise ValueError("Invalid release source or artifact identity")
    names = {name, name + ".sha256"}
    if root.is_symlink() or not root.is_dir() or {entry.name for entry in root.iterdir()} != names:
        raise ValueError("Unexpected release package inventory")
    files = {item: {"size": safe_size(root / item), "sha256": digest(root / item)} for item in sorted(names)}
    sidecar = root / (name + ".sha256")
    if safe_size(sidecar) > 512 or sidecar.read_bytes() != (files[name]["sha256"] + "  " + name + "\n").encode("ascii"):
        raise ValueError("Package checksum mismatch")
    targets = ["linux-amd64"]
    platforms = {"linux-amd64": {"artifact_id": package_id, "verified": True, "files": files}}
    if fedora is not None or fedora_id is not None:
        if (fedora is None or fedora_id is None or not ID.fullmatch(fedora_id)
                or int(fedora_id) > 9007199254740991 or fedora_id == package_id):
            raise ValueError("Invalid Fedora artifact identity")
        targets.append("fedora45-amd64")
        platforms["fedora45-amd64"] = {"artifact_id": fedora_id, "verified": True,
                                       "files": fedora_inventory(fedora, version, revision)}
    return {
        "schema": 1, "product": "rQuickShare", "tag": tag_from_version(version),
        "version": version, "revision": int(revision), "source_revision": commit,
        "run_id": run_id, "selected_targets": targets,
        "disabled_targets": ["windows", "macos", "linux-arm64"],
        "platforms": platforms,
        "notes": notes_for(notes, version),
        "destinations": {
            name: {"artifact_delivery": "pending", "metadata_delivery": "pending",
                   "baseline": None, "visibility": "unknown"}
            for name in ("r2-apt", "github-release")
        },
    }


def write_manifest(path, expected):
    with path.open("x", encoding="utf-8") as file:
        json.dump(expected, file, ensure_ascii=False, sort_keys=True)


def verify_manifest(path, sha, expected):
    if not SHA.fullmatch(sha) or read_json(path, 65536) != expected or digest(path) != sha:
        raise ValueError("Frozen release manifest mismatch")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("notes", "create", "verify"))
    parser.add_argument("--version", required=True)
    parser.add_argument("--revision")
    parser.add_argument("--notes", type=Path, default=Path("release/notes.json"))
    parser.add_argument("--package", type=Path)
    parser.add_argument("--commit")
    parser.add_argument("--run-id")
    parser.add_argument("--package-id")
    parser.add_argument("--fedora", type=Path)
    parser.add_argument("--fedora-id")
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--sha")
    args = parser.parse_args()
    try:
        if args.command == "notes":
            notes_for(args.notes, args.version)
            return
        if args.fedora is None or args.fedora_id is None:
            raise ValueError("Official release requires both native package artifacts")
        expected = state(args.package, args.notes, args.version, args.revision,
                         args.commit, args.run_id, args.package_id, fedora=args.fedora,
                         fedora_id=args.fedora_id)
        if args.command == "create":
            write_manifest(args.manifest, expected)
        else:
            verify_manifest(args.manifest, args.sha, expected)
    except (OSError, ValueError, TypeError, AttributeError, KeyError):
        parser.exit(2, "Native release transport verification failed.\n")
    print("Native release transport verified.")


if __name__ == "__main__":
    main()
