#!/usr/bin/env python3
"""Freeze public APT metadata and restore exact package bytes for safe delivery retries."""
import argparse
import base64
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys

import native_apt as apt
import native_ci_archive as archive
import native_r2 as r2
import native_release_tag as tags
import native_release_transport as transport

LIMITS = {"Release": 16384, "InRelease": 32768, "Packages": apt.MAX_INDEX,
          "Packages.gz": apt.MAX_INDEX}
MAX_SNAPSHOT = 8 * 1024 * 1024


def metadata(root):
    return {name: base64.b64encode(apt.read(root / "linux" / name, limit)).decode("ascii")
            for name, limit in LIMITS.items()}


def unpack(rows, root):
    apt.require(isinstance(rows, dict) and set(rows) == set(LIMITS), "Unexpected signed metadata inventory")
    directory = root / "linux"
    directory.mkdir()
    for name, limit in LIMITS.items():
        encoded = rows[name]
        apt.require(isinstance(encoded, str) and len(encoded) <= 4 * ((limit + 2) // 3),
                    "Oversized signed metadata")
        payload = base64.b64decode(encoded, validate=True)
        apt.require(0 < len(payload) <= limit, "Invalid signed metadata size")
        (directory / name).write_bytes(payload)


def observed_identity(remote):
    if remote is None:
        return None
    apt.require(remote.data is not None and len(remote.data) == remote.size and
                hashlib.sha256(remote.data).hexdigest() == remote.sha256,
                "Unverified public metadata observation")
    return {"size": remote.size, "sha256": remote.sha256}


def check_previous_latest(remote, previous, keyring, fingerprint):
    if previous is None:
        apt.require(remote is None, "First release conflicts with existing latest manifest")
        return None
    identity = observed_identity(remote)
    apt.require(identity is not None, "Previous latest manifest missing")
    row = json.loads(remote.data, object_pairs_hook=transport.unique_object)
    state = apt.verify_previous(previous, keyring, fingerprint)
    version, revision = state["version"].rsplit("-", 1)
    apt.require(isinstance(row, dict) and transport.COMMIT.fullmatch(row.get("commit", "")),
                "Invalid previous source identity")
    files = {}
    for arch in sorted(state["packages"]):
        name = f"rquickshare-native_{state['version']}_{arch}.deb"
        item = r2.object_for("linux/" + name, previous / "linux" / name)
        files["deb" if arch == "amd64" else "deb_arm64"] = {
            "url": r2.BASE + item.key, "sha256": item.sha256, "size": item.size}
    expected = {"schema": 1, "product": "rQuickShare", "version": version,
                "revision": int(revision), "tag": tags.tag_from_version(version),
                "commit": row["commit"], "files": {"linux": files}}
    apt.require(row == expected and type(row["revision"]) is int,
                "Previous latest manifest conflicts with authenticated archive")
    return identity


def freeze(candidate, previous, keyring, fingerprint, commit, version, revision, store, output):
    name = transport.package_name(version, revision)
    apt.require(transport.COMMIT.fullmatch(commit), "Invalid release source")
    current = apt.verify(candidate, keyring, fingerprint, previous=previous)
    apt.require(current["version"] == version + "-" + revision and set(current["packages"]) == {"amd64"},
                "Unexpected candidate identity")
    if previous is not None:
        prior = apt.verify_previous(previous, keyring, fingerprint)
        # Re-signing an already admitted package identity is not a delivery retry.
        subprocess.run(["dpkg", "--compare-versions", current["version"], "gt", prior["version"]], check=True)
    active = store.inspect(r2.ACTIVE, 32768, retain=True)
    expected = None if previous is None else r2.object_for(r2.ACTIVE, previous / r2.ACTIVE, mutable=True)
    apt.require((active is None if expected is None else r2.matches(active, expected)),
                "Active archive changed before snapshot freeze")
    latest = check_previous_latest(store.inspect("latest.json", 32768, retain=True),
                                   previous, keyring, fingerprint)
    final = store.inspect(r2.ACTIVE, 32768, retain=True)
    apt.require(observed_identity(final) == observed_identity(active),
                "Active archive changed during snapshot freeze")
    value = {"schema": 1, "commit": commit, "version": version, "revision": revision,
             "package_sha256": apt.digest(candidate / "linux" / name),
             "keyring_sha256": apt.digest(keyring), "candidate": metadata(candidate),
             "previous": None if previous is None else metadata(previous),
             "latest_baseline": latest}
    with output.open("x", encoding="utf-8") as file:
        json.dump(value, file, sort_keys=True, separators=(",", ":"))
    apt.require(transport.safe_size(output) <= MAX_SNAPSHOT, "Oversized signed snapshot")
    return transport.digest(output)


def restore_previous(rows, root, keyring, fingerprint, store):
    with apt.stage(root) as stage:
        unpack(rows, stage)
        # Authenticate the metadata before reading even one historical package path.
        apt.signatures(stage, keyring, fingerprint)
        directory = stage / "linux"
        fields = apt.paragraphs(apt.read(directory / "Release", LIMITS["Release"]))
        apt.require(len(fields) == 1, "Unexpected previous Release")
        from email.utils import parsedate_to_datetime
        row = fields[0]
        architectures = row.get("Architectures", "").split(" ")
        apt.require(architectures in [["amd64"], ["arm64"], ["amd64", "arm64"]],
                    "Unexpected previous architectures")
        date = parsedate_to_datetime(row["Date"])
        apt.require(apt.read(directory / "Release") ==
                    apt.release(stage, architectures, date, legacy_valid_until="Valid-Until" in row),
                    "Previous indexes differ from signed Release")
        entries = apt.paragraphs(apt.read(directory / "Packages"))
        apt.require(len(entries) == len(architectures), "Unexpected previous package count")
        for arch, entry in zip(architectures, entries):
            apt.native_deb.validate_metadata(entry)
            name = f"rquickshare-native_{entry['Version']}_{arch}.deb"
            apt.require(entry["Architecture"] == arch and entry.get("Filename") == "./" + name and
                        archive.admitted("linux/" + name), "Unexpected previous package path")
            size = int(entry["Size"])
            apt.require(0 < size <= apt.MAX_PACKAGE, "Invalid previous package size")
            archive.copy_object(store.client, "linux/" + name, directory / name, size)
            archive.copy_object(store.client, "linux/" + name + ".sha256", directory / (name + ".sha256"), 256)
        apt.verify_previous(stage, keyring, fingerprint)


def restore(snapshot, expected_sha, package_dir, candidate, previous, keyring, fingerprint,
            commit, version, revision, store):
    apt.require(transport.SHA.fullmatch(expected_sha) and transport.safe_size(snapshot) <= MAX_SNAPSHOT
                and transport.digest(snapshot) == expected_sha, "Signed snapshot digest mismatch")
    value = transport.read_json(snapshot, MAX_SNAPSHOT)
    expected_keys = {"schema", "commit", "version", "revision", "package_sha256", "keyring_sha256",
                     "candidate", "previous", "latest_baseline"}
    apt.require(isinstance(value, dict) and set(value) == expected_keys and value["schema"] == 1 and
                (value["commit"], value["version"], value["revision"]) == (commit, version, revision)
                and transport.COMMIT.fullmatch(commit), "Signed snapshot identity mismatch")
    baseline = value["latest_baseline"]
    apt.require((value["previous"] is None and baseline is None) or
                (value["previous"] is not None and isinstance(baseline, dict) and
                 set(baseline) == {"size", "sha256"} and type(baseline["size"]) is int and
                 0 < baseline["size"] <= 32768 and transport.SHA.fullmatch(baseline["sha256"])),
                "Invalid frozen previous authority")
    name = transport.package_name(version, revision)
    apt.public_key(keyring, fingerprint)
    apt.require(apt.digest(keyring) == value["keyring_sha256"] and
                transport.digest(package_dir / name) == value["package_sha256"],
                "Frozen package or verification key changed")
    with apt.stage(candidate) as stage:
        unpack(value["candidate"], stage)
        for item in (name, name + ".sha256"):
            transport.safe_size(package_dir / item)
            shutil.copyfile(package_dir / item, stage / "linux" / item)
        current = apt.verify(stage, keyring, fingerprint)
        apt.require(current["version"] == version + "-" + revision and set(current["packages"]) == {"amd64"},
                    "Restored candidate identity mismatch")
    if value["previous"] is not None:
        restore_previous(value["previous"], previous, keyring, fingerprint, store)
        prior = apt.verify_previous(previous, keyring, fingerprint)
        apt.compare_previous(current, prior)
        subprocess.run(["dpkg", "--compare-versions", current["version"], "gt", prior["version"]], check=True)
    return baseline


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("freeze", "deliver"))
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--previous", type=Path)
    parser.add_argument("--keyring", type=Path, required=True)
    parser.add_argument("--fingerprint", required=True)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--account-id", required=True)
    parser.add_argument("--sha")
    parser.add_argument("--package", type=Path)
    parser.add_argument("--run-id", type=int)
    parser.add_argument("--receipt", type=Path)
    args = parser.parse_args()
    store = None
    try:
        apt.public_key(args.keyring, args.fingerprint)
        store = r2.connect(args.account_id)
        if args.command == "freeze":
            print("sha256=" + freeze(args.candidate, args.previous, args.keyring, args.fingerprint,
                                     args.commit, args.version, args.revision, store, args.snapshot))
        else:
            baseline = restore(args.snapshot, args.sha, args.package, args.candidate, args.previous,
                               args.keyring, args.fingerprint, args.commit, args.version, args.revision, store)
            previous = args.previous if baseline is not None else None
            r2.publish_release(args.candidate, args.keyring, args.fingerprint, store, args.commit,
                               args.run_id, args.receipt, previous, frozen_latest=baseline)
            print("Frozen signed APT publication verified")
        return 0
    except Exception as error:
        print("Signed APT transport failed:", type(error).__name__, file=sys.stderr)
        return 1
    finally:
        if store is not None:
            store.close()


if __name__ == "__main__":
    sys.exit(main())
