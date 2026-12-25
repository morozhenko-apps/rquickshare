#!/usr/bin/env python3
"""Publish verified flat APT files to app-dist/dist/rQuickShare. Never signs."""
import argparse
import base64
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import urllib.request

import native_apt as apt
from public_release_manifest import parse as parse_public_manifest, unique_pairs, version_parts

BUCKET = "app-dist"
PREFIX = "dist/rQuickShare/"
BASE = "https://download.morozhenko.com/" + PREFIX
ACTIVE = "linux/InRelease"
IMMUTABLE = "public, max-age=31536000, immutable"


class Conflict(Exception):
    pass


class Uncertain(Exception):
    pass


class Denied(Exception):
    pass


class Unavailable(Exception):
    pass


@dataclass(frozen=True)
class Remote:
    etag: str
    sha256: str
    size: int
    data: bytes | None = None


@dataclass(frozen=True)
class Object:
    key: str
    source: Path
    sha256: str
    size: int
    cache: str
    content_type: str


def object_for(key, source, mutable=False):
    return Object(key, source, apt.digest(source), source.stat().st_size,
                  "no-store" if mutable else IMMUTABLE,
                  content_type(source))


def content_type(source):
    if source.name.endswith(".deb"):
        return "application/vnd.debian.binary-package"
    if source.name.endswith(".rpm"):
        return "application/x-rpm"
    if source.name.endswith(".gpg"):
        return "application/pgp-keys"
    if source.name.endswith(".gz"):
        return "application/gzip"
    if source.name.endswith(".json"):
        return "application/json"
    if source.name in {"Packages", "InRelease", "Release"} or source.name.endswith(".sha256"):
        return "text/plain; charset=utf-8"
    return "application/octet-stream"


def publication(snapshot, keyring, fingerprint, previous=None, now=None):
    apt.verify(snapshot, keyring, fingerprint, now, previous)
    active = object_for(ACTIVE, snapshot / ACTIVE, mutable=True)
    objects = []
    for path in sorted(apt.inventory(snapshot)):
        if path.is_file() and path.name not in {"Release", "InRelease"}:
            relative = path.relative_to(snapshot).as_posix()
            objects.append(object_for(relative, path, mutable=path.name in {"Packages", "Packages.gz"}))
    objects.append(object_for("linux/rquickshare-native-archive-keyring.gpg", keyring))
    return objects, active


PUBLIC_VERIFY_USER_AGENT = "rQuickShare-ReleaseVerifier/1.0"


def public_readback(item, opener=None):
    opener = urllib.request.urlopen if opener is None else opener
    request = urllib.request.Request(
        BASE + item.key, headers={"User-Agent": PUBLIC_VERIFY_USER_AGENT}
    )
    with opener(request, timeout=45) as response:
        apt.require(response.status == 200, "Public download returned non-200")
        digest = hashlib.sha256()
        length = 0
        while chunk := response.read(min(1024 * 1024, item.size - length + 1)):
            length += len(chunk)
            apt.require(length <= item.size, "Public download exceeds expected size")
            digest.update(chunk)
        apt.require(length == item.size and digest.hexdigest() == item.sha256, "Public download checksum/size mismatch")
    return {"url": BASE + item.key, "sha256": item.sha256, "size": item.size,
            "readback_sha256": digest.hexdigest(), "readback_size": length, "readback_status": 200}


def matches(remote, expected):
    return remote is not None and remote.sha256 == expected.sha256 and remote.size == expected.size


def inspect_after_write(store, expected):
    try:
        remote = store.inspect(expected.key, expected.size, retain=expected.key == ACTIVE)
    except (Unavailable, Denied, ValueError) as error:
        raise Uncertain("Cannot confirm admitted object write") from error
    if not matches(remote, expected):
        raise Uncertain("Admitted object write remains unconfirmed")
    return remote


def ensure_immutable(store, item):
    observed = store.inspect(item.key, item.size)
    if observed is not None:
        if not matches(observed, item):
            raise Conflict("Immutable object differs")
        return
    try:
        store.put(item, none_match=True)
    except Conflict:
        # A competing create is acceptable only if actual bytes match this immutable key.
        if not matches(store.inspect(item.key, item.size), item):
            raise Conflict("Competing immutable object differs") from None
    except Uncertain:
        inspect_after_write(store, item)
    else:
        inspect_after_write(store, item)


def ensure_mutable(store, item):
    current = store.inspect(item.key, apt.MAX_INDEX)
    if matches(current, item):
        return
    try:
        store.put(item, none_match=current is None, match_etag=None if current is None else current.etag)
    except Uncertain:
        inspect_after_write(store, item)
    else:
        inspect_after_write(store, item)


UNFROZEN = object()


def identity_matches(remote, expected):
    return (remote is None if expected is None else
            remote is not None and remote.sha256 == expected["sha256"] and remote.size == expected["size"])


def put_observed(store, item, observed):
    if matches(observed, item):
        return
    try:
        store.put(item, none_match=observed is None, match_etag=None if observed is None else observed.etag)
    except Uncertain:
        inspect_after_write(store, item)
    else:
        inspect_after_write(store, item)


def publish(snapshot, keyring, fingerprint, store, previous=None, now=None, public_verify=public_readback,
            *, frozen=False, extra_immutable=()):
    # Validate all signatures, package bytes and previous authority before storage IO.
    objects, active = publication(snapshot, keyring, fingerprint, previous, now)
    apt.require(all(item.cache == IMMUTABLE for item in extra_immutable) and
                len({item.key for item in objects + list(extra_immutable)}) == len(objects) + len(extra_immutable),
                "Unexpected immutable release inventory")
    objects.extend(extra_immutable)
    current = store.inspect(ACTIVE, 32768, retain=True)
    already_current = matches(current, active)
    if not already_current:
        if previous is None:
            if current is not None:
                raise Conflict("First release found an existing channel")
        else:
            expected = object_for(ACTIVE, previous / ACTIVE, mutable=True)
            if not matches(current, expected):
                raise Conflict("Published channel changed from the authenticated baseline")
    # A frozen release permits only the original prior or exact candidate index bytes.
    # Inspect before the first write; on committed retry no mutation is allowed.
    observed_indexes = {}
    if frozen:
        for item in objects:
            if item.cache == IMMUTABLE:
                if already_current and not matches(store.inspect(item.key, item.size), item):
                    raise Conflict("Committed immutable object differs")
                continue
            observed = store.inspect(item.key, apt.MAX_INDEX)
            baseline = None if previous is None else object_for(item.key, previous / item.key, mutable=True)
            if not matches(observed, item) and (already_current or
                    not (observed is None if baseline is None else matches(observed, baseline))):
                raise Conflict("Mutable index conflicts with frozen baseline")
            observed_indexes[item.key] = observed
    # Immutable binaries/public key first; mutable indexes next; InRelease last.
    for item in sorted(objects, key=lambda item: item.cache != IMMUTABLE):
        if item.cache == IMMUTABLE:
            if not (frozen and already_current):
                ensure_immutable(store, item)
        elif frozen:
            if not already_current:
                check = store.inspect(ACTIVE, 32768, retain=True)
                if (check is None) != (current is None) or (check is not None and check != current):
                    raise Conflict("Active authority changed during index delivery")
                put_observed(store, item, observed_indexes[item.key])
        else:
            ensure_mutable(store, item)
        public_verify(item)
    if not already_current:
        try:
            store.put(active, none_match=current is None, match_etag=None if current is None else current.etag)
        except Uncertain:
            inspect_after_write(store, active)
        else:
            inspect_after_write(store, active)
    if not matches(store.inspect(ACTIVE, 32768, retain=True), active):
        raise Conflict("Channel changed before acknowledgement")
    public_verify(active)
    return active.sha256


def manifest_from_state(snapshot, state, commit, *, schema=2, fedora_rpm=None):
    apt.require(isinstance(commit, str) and re.fullmatch(r"[a-f0-9]{40}", commit), "Expected exact source commit")
    version, revision = state["version"].rsplit("-", 1)
    import native_release_tag
    tag = native_release_tag.tag_from_version(version)
    files = []
    legacy = {}
    for arch in sorted(state["packages"]):
        item = object_for(f"linux/rquickshare-native_{state['version']}_{arch}.deb",
                          snapshot / f"linux/rquickshare-native_{state['version']}_{arch}.deb")
        identity = {"url": BASE + item.key, "sha256": item.sha256, "size": item.size}
        files.append({"platform": "linux", "arch": "x64" if arch == "amd64" else "arm64",
                      "flavor": "desktop", "format": "deb", **identity})
        legacy["deb" if arch == "amd64" else "deb_arm64"] = identity
    value = {"schema": schema, "product": "rQuickShare", "version": version,
             "revision": int(revision), "tag": tag, "commit": commit}
    if schema == 1:
        apt.require(fedora_rpm is None, "Legacy pointer cannot advertise RPM")
        return value | {"files": {"linux": legacy}}
    apt.require(schema == 2, "Unsupported latest manifest schema")
    if fedora_rpm is not None:
        files.append({"platform": "linux", "arch": "x64", "flavor": "desktop", "format": "rpm",
                      "url": BASE + fedora_rpm.key, "sha256": fedora_rpm.sha256, "size": fedora_rpm.size})
    value |= {"published_at": None, "release_notes": None, "files": files}
    enabled = None if fedora_rpm is None else {("linux", "x64", "desktop", "rpm")}
    parse_public_manifest((json.dumps(value, indent=2, sort_keys=True) + "\n").encode(), "rQuickShare",
                          enabled_optional=enabled)
    return value


def latest_manifest(snapshot, keyring, fingerprint, commit, now=None):
    return manifest_from_state(snapshot, apt.verify(snapshot, keyring, fingerprint, now), commit)


def admit_latest_manifest(snapshot, keyring, fingerprint, commit, previous=None, now=None):
    state = apt.verify(snapshot, keyring, fingerprint, now)
    refresh = previous is not None and apt.verify_previous(previous, keyring, fingerprint)["version"] == state["version"]
    # A same-version refresh may have an authenticated historical ARM-only
    # channel. Do not require admission as a new v2 release to renew its index.
    # The existing pointer's actual schema and exact identity are checked below.
    return state, manifest_from_state(snapshot, state, commit, schema=1 if refresh else 2), refresh


def parse_latest(data):
    apt.require(isinstance(data, bytes) and 0 < len(data) <= 32768, "Invalid latest manifest size")
    row = json.loads(data, object_pairs_hook=unique_pairs)
    apt.require(isinstance(row, dict), "Invalid latest manifest")
    if row.get("schema") == 2:
        return parse_public_manifest(data, "rQuickShare")
    apt.require(set(row) == {"schema", "product", "version", "revision", "tag", "commit", "files"}
                and type(row["schema"]) is int and row["schema"] == 1 and row["product"] == "rQuickShare"
                and isinstance(row["commit"], str) and re.fullmatch(r"[a-f0-9]{40}", row["commit"]),
                "Invalid previous latest manifest identity")
    version_parts(row["version"])
    apt.require(row["tag"] == "native/v" + row["version"] and type(row["revision"]) is int
                and 0 < row["revision"] <= 2147483647, "Invalid previous latest manifest version")
    files = row["files"]
    apt.require(isinstance(files, dict) and set(files) == {"linux"} and isinstance(files["linux"], dict)
                and set(files["linux"]) in ({"deb"}, {"deb_arm64"}, {"deb", "deb_arm64"}),
                "Invalid previous latest manifest packages")
    for kind, descriptor in files["linux"].items():
        arch = "amd64" if kind == "deb" else "arm64"
        expected = BASE + f"linux/rquickshare-native_{row['version']}-{row['revision']}_{arch}.deb"
        apt.require(isinstance(descriptor, dict) and set(descriptor) == {"url", "sha256", "size"}
                    and descriptor["url"] == expected and isinstance(descriptor["sha256"], str)
                    and re.fullmatch(r"[a-f0-9]{64}", descriptor["sha256"]) and type(descriptor["size"]) is int
                    and 0 < descriptor["size"] <= apt.MAX_PACKAGE, "Invalid previous package descriptor")
    return row


def fedora_release_objects(root, version, revision):
    from native_release_transport import fedora_inventory, fedora_names
    inventory = fedora_inventory(root, version, str(revision))
    objects = [object_for("linux/" + name, root / name) for name in sorted(inventory)]
    apt.require(all(inventory[item.source.name] == {"sha256": item.sha256, "size": item.size}
                    for item in objects), "Fedora package inventory changed")
    rpm_name, _ = fedora_names(version, str(revision))
    rpm = next(item for item in objects if item.source.name == rpm_name)
    return objects, rpm


def verify_accepted_pointer(row, snapshot, state, commit, store, public_verify=public_readback):
    """APT authority binds only DEB; independently authenticate retained RPM identities."""
    expected = manifest_from_state(snapshot, state, commit, schema=row["schema"])
    if row["schema"] == 1:
        apt.require(row == expected, "Previous latest differs from signed package identity")
        return
    debs = [entry for entry in row["files"] if entry["format"] == "deb"]
    apt.require(row | {"files": debs} == expected, "Previous latest differs from signed package identity")
    for entry in row["files"]:
        if entry["format"] != "rpm":
            continue
        key = entry["url"].removeprefix(BASE)
        item = Object(key, Path(key), entry["sha256"], entry["size"], IMMUTABLE, "application/x-rpm")
        checksum = (item.sha256 + "  " + item.key.rsplit("/", 1)[-1] + "\n").encode("ascii")
        sidecar = Object(key + ".sha256", Path(key + ".sha256"), hashlib.sha256(checksum).hexdigest(),
                         len(checksum), IMMUTABLE, "text/plain; charset=utf-8")
        for obj in (item, sidecar):
            apt.require(store is not None and matches(store.inspect(obj.key, obj.size), obj),
                        "Retained RPM conflicts with accepted public identity")
            public_verify(obj)


def publish_release(snapshot, keyring, fingerprint, store, commit, run_id, receipt,
                    previous=None, now=None, public_verify=public_readback, *, frozen_latest=UNFROZEN,
                    fedora=None):
    apt.require(type(run_id) is int and run_id > 0, "Expected positive release run")
    apt.require(not receipt.exists(), "Publication receipt already exists")
    state, manifest, refresh = admit_latest_manifest(snapshot, keyring, fingerprint, commit, previous, now)
    extra = []
    if fedora is not None:
        apt.require(not refresh, "Index refresh may not introduce Fedora packages")
        extra, rpm = fedora_release_objects(fedora, manifest["version"], manifest["revision"])
        manifest = manifest_from_state(snapshot, state, commit, fedora_rpm=rpm)
    proofs = {}
    def verify_public(item):
        proofs[item.key] = public_verify(item)
        return proofs[item.key]
    with tempfile.TemporaryDirectory(prefix="rqs-latest-") as temporary:
        path = Path(temporary) / "latest.json"
        path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
        item = object_for("latest.json", path, mutable=True)
        frozen = frozen_latest is not UNFROZEN
        observed = store.inspect(item.key, 32768, retain=True)
        if refresh:
            # Index renewal is not a new native release. Preserve the exact existing
            # pointer bytes, even if it is still the accepted schema 1 document.
            if frozen or observed is None or observed.data is None:
                raise Conflict("Refresh requires an existing accepted latest manifest")
            try:
                prior = parse_latest(observed.data)
                verify_accepted_pointer(prior, snapshot, state, commit, store, public_verify)
            except (ValueError, TypeError) as error:
                raise Conflict("Refresh latest manifest differs from signed package identity") from error
            path.write_bytes(observed.data)
            item = object_for("latest.json", path, mutable=True)
            if not matches(observed, item):
                raise Conflict("Refresh latest manifest observation differs")
        elif observed is not None and not matches(observed, item):
            try:
                prior = parse_latest(observed.data)
            except (ValueError, TypeError) as error:
                raise Conflict("Invalid previous latest manifest") from error
            old = (version_parts(prior["version"]), prior["revision"])
            new = (version_parts(manifest["version"]), manifest["revision"])
            if old >= new:
                raise Conflict("Refusing nonadvancing latest manifest replacement")
        if frozen:
            active = store.inspect(ACTIVE, 32768, retain=True)
            candidate = object_for(ACTIVE, snapshot / ACTIVE, mutable=True)
            if not identity_matches(observed, frozen_latest) and not (matches(observed, item) and matches(active, candidate)):
                raise Conflict("Latest manifest conflicts with frozen baseline")
        publish(snapshot, keyring, fingerprint, store, previous, now, verify_public, frozen=frozen,
                extra_immutable=extra)
        files = [proofs[key] for key in sorted(proofs) if key.endswith((".deb", ".deb.sha256"))]
        if frozen:
            if not matches(store.inspect(ACTIVE, 32768, retain=True), candidate):
                raise Conflict("Active authority changed before latest delivery")
            put_observed(store, item, observed)
        elif refresh:
            if not matches(store.inspect(item.key, 32768), item):
                raise Conflict("Refresh latest manifest changed during index delivery")
        else:
            put_observed(store, item, observed)
        latest = public_verify(item)
        if refresh and not matches(store.inspect(item.key, 32768), item):
            raise Conflict("Refresh latest manifest changed before acknowledgement")
        if frozen and (not matches(store.inspect(ACTIVE, 32768, retain=True), candidate) or
                       not matches(store.inspect(item.key, 32768), item)):
            raise Conflict("Published authority changed before acknowledgement")
    result = {"schema": 1, "product": "rQuickShare", "base_url": BASE,
              "version": manifest["version"], "revision": manifest["revision"], "commit": commit,
              "latest": latest, "artifacts": [{"name": "native-package", "run_id": run_id, "files": files}]}
    if extra:
        result["artifacts"].append({"name": "native-fedora-package", "run_id": run_id,
                                    "files": [proofs[obj.key] for obj in extra]})
    receipt.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    return result


class S3Store:
    """External SDK adapter; injected client keeps publication rules independently testable."""
    def __init__(self, client):
        self.client = client

    @staticmethod
    def failure(error, writing):
        response = getattr(error, "response", {})
        code = response.get("Error", {}).get("Code", "")
        status = response.get("ResponseMetadata", {}).get("HTTPStatusCode")
        if code in {"AccessDenied", "InvalidAccessKeyId", "SignatureDoesNotMatch"} or status in {401, 403}:
            return Denied("Storage access denied")
        if code in {"PreconditionFailed", "ConditionalRequestConflict"} or status in {409, 412}:
            return Conflict("Storage precondition failed")
        return Uncertain("Storage write unconfirmed") if writing else Unavailable("Storage read unavailable")

    def inspect(self, key, maximum, retain=False):
        try:
            response = self.client.get_object(Bucket=BUCKET, Key=PREFIX + key)
        except Exception as error:
            code = getattr(error, "response", {}).get("Error", {}).get("Code", "")
            if code == "NoSuchKey":
                return None
            raise self.failure(error, writing=False) from None
        body = response["Body"]
        try:
            length = response["ContentLength"]
            apt.require(type(length) is int and 0 <= length <= maximum, "Remote object exceeds expected bound")
            etag = response["ETag"]
            apt.require(isinstance(etag, str) and 2 < len(etag) <= 256 and etag.startswith('"') and etag.endswith('"')
                        and all(32 <= ord(c) < 127 for c in etag), "Invalid storage ETag")
            sha = hashlib.sha256()
            count = 0
            parts = []
            for chunk in body.iter_chunks(chunk_size=65536):
                count += len(chunk)
                apt.require(count <= length, "Remote body exceeds declared length")
                sha.update(chunk)
                if retain:
                    apt.require(maximum <= 32768, "Retained body exceeds metadata bound")
                    parts.append(chunk)
            apt.require(count == length, "Truncated remote object")
            return Remote(etag, sha.hexdigest(), count, b"".join(parts) if retain else None)
        except (KeyError, ValueError) as error:
            raise Unavailable("Invalid bounded storage response") from error
        except Exception:
            raise Unavailable("Storage body read failed") from None
        finally:
            body.close()

    def put(self, item, none_match=False, match_etag=None):
        apt.require(none_match != (match_etag is not None), "Exactly one conditional write is required")
        condition = {"IfNoneMatch": "*"} if none_match else {"IfMatch": match_etag}
        try:
            with item.source.open("rb") as source:
                # R2 documents Content-MD5 for single PUT; SHA256 trust comes from signed readback.
                transport = hashlib.file_digest(source, lambda: hashlib.md5(usedforsecurity=False)).digest()
                source.seek(0)
                self.client.put_object(Bucket=BUCKET, Key=PREFIX + item.key, Body=source,
                                       ContentLength=item.size, ContentType=item.content_type,
                                       CacheControl=item.cache, ContentMD5=base64.b64encode(transport).decode(),
                                       **condition)
        except Exception as error:
            raise self.failure(error, writing=True) from None

    def close(self):
        self.client.close()


def connect(account):
    apt.require(re.fullmatch(r"[a-f0-9]{32}", account), "Invalid Cloudflare account identity")
    access = os.environ.get("RQS_R2_ACCESS_KEY_ID")
    secret = os.environ.get("RQS_R2_SECRET_ACCESS_KEY")
    apt.require(bool(access) and bool(secret), "Explicit bucket-scoped R2 credentials are required")
    import boto3
    from botocore.config import Config
    client = boto3.client("s3", endpoint_url=f"https://{account}.r2.cloudflarestorage.com", region_name="auto",
                          aws_access_key_id=access, aws_secret_access_key=secret,
                          config=Config(signature_version="s3v4", retries={"total_max_attempts": 1},
                                        connect_timeout=10, read_timeout=30, s3={"addressing_style": "path"},
                                        request_checksum_calculation="when_required", response_checksum_validation="when_required"))
    return S3Store(client)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["plan", "publish"])
    parser.add_argument("--repository", type=Path, required=True)
    parser.add_argument("--keyring", type=Path, required=True)
    parser.add_argument("--fingerprint", required=True)
    baseline = parser.add_mutually_exclusive_group(required=True)
    baseline.add_argument("--first-release", action="store_true")
    baseline.add_argument("--previous", type=Path)
    parser.add_argument("--account-id")
    parser.add_argument("--commit")
    parser.add_argument("--run-id", type=int)
    parser.add_argument("--receipt", type=Path)
    args = parser.parse_args()
    store = None
    try:
        if args.command == "plan":
            objects, active = publication(args.repository, args.keyring, args.fingerprint, args.previous)
            print(json.dumps({"bucket": BUCKET, "immutable_objects": len(objects), "commit_key": active.key,
                              "commit_sha256": active.sha256, "signing": "external", "public_binding": BASE}, indent=2))
        else:
            # Local admission precedes credential discovery or any external client setup.
            publication(args.repository, args.keyring, args.fingerprint, args.previous)
            apt.require(args.account_id is not None, "Explicit account identity is required")
            apt.require(args.commit is not None and args.run_id is not None and args.receipt is not None,
                        "Publication requires source provenance and a receipt destination")
            admit_latest_manifest(args.repository, args.keyring, args.fingerprint, args.commit, args.previous)
            store = connect(args.account_id)
            publish_release(args.repository, args.keyring, args.fingerprint, store, args.commit,
                            args.run_id, args.receipt, args.previous)
            print("Published flat signed APT and verified latest manifest")
    except Exception as error:
        # SDK errors can contain credentials, URLs and service text; expose only a finite class.
        print("Native R2 operation failed:", type(error).__name__, file=sys.stderr)
        return 1
    finally:
        if store is not None:
            store.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
