"""One-way admission and one upload for a populated rQuickShare COPR project.

No credential reaches preparation or read-only verification. An attempt is
recorded before the sole mutation and never replayed, even after ambiguity.
"""
from __future__ import annotations

import argparse
import base64
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

from native_copr import (
    CHROOT, FAILED, OWNER, PENDING, PACKAGE, PROJECT, REPO,
    build_identity, list_builds, multipart, project_read, request_json,
    verify_source_upload, prepared, pointer, admit, read_api, require,
    MAX_SOURCE, NoRedirect, provider_source_url,
)
from copr_repository_download import (
    REPO_BASE, PULP_BASE, STORAGE_PATH, request_exact, request_public, location,
)
from public_release_manifest import version_parts, parse

PRODUCT = "rQuickShare"
REPOSITORY = REPO
UPDATE_WORKFLOW = ".github/workflows/copr-release.yml"
RESULTS = f"https://download.copr.fedorainfracloud.org/results/{OWNER}/{PROJECT}"
CANONICAL = REPO_BASE
MIRROR = PULP_BASE
REPOMD = "repodata/repomd.xml"
NS_META = "{http://linux.duke.edu/metadata/repo}"
NS_PRIMARY = "{http://linux.duke.edu/metadata/common}"
MAX_META = 8 * 1024 * 1024
MAX_BUILDS = 1000


def generation_parts(generation):
    require(isinstance(generation, str) and
            re.fullmatch(r"(?:0|[1-9][0-9]{0,9})\.(?:0|[1-9][0-9]{0,9})\.(?:0|[1-9][0-9]{0,9})-[1-9][0-9]{0,9}", generation),
            "update-generation")
    version, revision = generation.split("-")
    require(int(revision) <= 2147483647, "update-generation")
    return (*version_parts(version), int(revision))


def generation_of(manifest):
    generation = f"{manifest['version']}-{manifest['revision']}"
    generation_parts(generation)
    return generation


def generation_identity(generation):
    generation_parts(generation)
    version, revision = generation.split("-")
    return {"version": version, "revision": int(revision)}


def provider_generation(value):
    require(isinstance(value, str), "update-provider-source")
    generation = value.removesuffix(".fc45")
    generation_parts(generation)
    return generation


def source_url(generation, build_id):
    return provider_source_url(generation_identity(generation), build_id)


def exact_release(run_id, main_sha, *, recovery=False, api=read_api, release=admit):
    require(re.fullmatch(r"[1-9][0-9]{0,15}", run_id) and
            re.fullmatch(r"[a-f0-9]{40}", main_sha), "update-identity")
    raw, manifest, item = release(run_id)
    generation_of(manifest)
    require(parse(raw, PRODUCT, enabled_optional={
        ("linux", "x64", "desktop", "rpm")
    }) == manifest, "update-complete-release-pointer")
    master = api(f"repos/{REPOSITORY}/git/ref/heads/master")
    require(master.get("ref") == "refs/heads/master" and
            master.get("object", {}).get("type") == "commit" and
            master.get("object", {}).get("sha") == main_sha, "update-master")
    branch = api(f"repos/{REPOSITORY}/branches/master")
    require(branch.get("name") == "master" and branch.get("protected") is True and
            branch.get("commit", {}).get("sha") == main_sha, "update-master-protection")
    metadata = api(f"repos/{REPOSITORY}/releases/tags/{manifest['tag']}")
    require(metadata.get("tag_name") == manifest["tag"] and
            metadata.get("name") == "rQuickShare Native " + manifest["version"] and
            metadata.get("draft") is False and metadata.get("prerelease") is False and
            isinstance(metadata.get("published_at"), str) and metadata["published_at"] and
            metadata.get("assets") == [], "update-release-metadata")
    if recovery:
        ancestor(manifest["commit"], main_sha, api)
    else:
        require(manifest["commit"] == main_sha, "update-master-release-source")
    return raw, manifest, item


ID = r"[1-9][0-9]{0,19}"
SHA = r"[a-f0-9]{64}"
LEGACY_WRITER = "Submit strictly newer COPR release once (not publication)"
FIRST_WRITER = "Submit first verified SRPM (not publication)"
UPDATE_PREPARE = "Admit verified populated COPR release update (read-only)"
UPDATE_NATIVE = "Verify published COPR source and signed Fedora update"
LEGACY_NATIVE = "Verify published COPR source and signed Fedora transaction"
RECOVER_SOURCE = "Reconcile exact failed COPR update (read-only)"
WRITER = re.compile(rf"COPR upload ({ID}) ({SHA})")
UPDATE_TITLE = re.compile(rf"COPR update ({ID})")
RECOVERY_TITLE = re.compile(rf"COPR reconcile ({ID}) ({ID}) ({ID})")
RECOVERY_NATIVE = re.compile(rf"COPR reconciled native ({ID}) ({ID}) ({ID}) ({SHA}) ({SHA})")


def delivery_identity(row, run_id, *, completed=True):
    require(isinstance(row, dict) and row.get("id") == int(run_id) and row.get("run_attempt") == 1 and
            row.get("event") in {"workflow_run", "workflow_dispatch"} and
            row.get("head_branch") == "master" and re.fullmatch(r"[a-f0-9]{40}", row.get("head_sha", "")) and
            row.get("path", "").split("@", 1)[0] == UPDATE_WORKFLOW and
            (row.get("head_repository") or {}).get("full_name", "").lower() == REPOSITORY and
            row.get("status") == ("completed" if completed else "in_progress"), "update-delivery-identity")
    return row


def checked_jobs(run, api):
    reply = api(f"repos/{REPOSITORY}/actions/runs/{run['id']}/jobs?filter=all&per_page=100")
    rows = reply.get("jobs")
    require(isinstance(rows, list) and 0 < len(rows) <= 100 and reply.get("total_count") == len(rows) and
            all(isinstance(row, dict) and type(row.get("id")) is int and row["id"] > 0 and
                row.get("run_id") == run["id"] and row.get("run_attempt") == 1 and
                row.get("head_sha") == run["head_sha"] and row.get("status") == "completed" and
                isinstance(row.get("name"), str) and isinstance(row.get("conclusion"), str)
                for row in rows) and len({row["id"] for row in rows}) == len(rows) and
            len({row["name"] for row in rows}) == len(rows), "update-previous-delivery-jobs")
    return rows


def update_writer(job):
    return (job["name"] in {LEGACY_WRITER, "submit-update", "COPR upload"} or
            job["name"].startswith("COPR upload "))


def single_writer(jobs):
    writers = [job for job in jobs if update_writer(job)]
    require(len(writers) == 1, "update-previous-delivery-jobs")
    return writers[0]


def skipped_job(job):
    steps = job.get("steps")
    return (job["conclusion"] == "skipped" and isinstance(steps, list) and
            all(isinstance(step, dict) and step.get("conclusion") == "skipped" for step in steps))


def no_first_writer(jobs):
    first = [job for job in jobs if job["name"] == FIRST_WRITER]
    require(len(first) == 1 and skipped_job(first[0]), "update-previous-delivery-writer")


def step_succeeded(job, name):
    steps = job.get("steps")
    require(isinstance(steps, list), "update-native-evidence")
    found = [step for step in steps if isinstance(step, dict) and step.get("name") == name]
    require(len(found) == 1 and found[0].get("conclusion") == "success", "update-native-evidence")


def native_succeeded(job, name):
    require(job.get("name") == name and job.get("conclusion") == "success", "update-native-evidence")
    step_succeeded(job, "Verify native signed package installation through COPR")


def run_read(run_id, api):
    return delivery_identity(api(f"repos/{REPOSITORY}/actions/runs/{run_id}"), run_id)


def ancestor(older, newer, api):
    if older == newer:
        return
    compare = api(f"repos/{REPOSITORY}/compare/{older}...{newer}")
    require(compare.get("status") == "ahead" and compare.get("behind_by") == 0 and
            (compare.get("merge_base_commit") or {}).get("sha") == older, "update-receipt-ancestry")


def writer_parameters(run, writer):
    title = UPDATE_TITLE.fullmatch(run.get("display_title", ""))
    match = WRITER.fullmatch(writer["name"])
    require(title is not None and match is not None and title.group(1) == match.group(1),
            "update-writer-provenance")
    return match.group(1), match.group(2)


def recovery_receipt(previous, writer, rows, current_main, api):
    release_id, digest = writer_parameters(previous, writer)
    candidates = []
    for row in rows:
        title = RECOVERY_TITLE.fullmatch(row["display_title"])
        if title and title.group(1) == str(previous["id"]) and row.get("conclusion") == "success":
            candidates.append((row, title))
    require(len(candidates) == 1, "update-previous-delivery-unresolved")
    row, title = candidates[0]
    require(title.group(3) == release_id, "update-receipt-provenance")
    proof = run_read(row["id"], api)
    require(proof["event"] == "workflow_dispatch" and proof["display_title"] == row["display_title"] and
            proof["conclusion"] == "success" and proof["id"] > previous["id"], "update-receipt-provenance")
    ancestor(previous["head_sha"], proof["head_sha"], api)
    ancestor(proof["head_sha"], current_main, api)
    jobs = checked_jobs(proof, api)
    native = [job for job in jobs if RECOVERY_NATIVE.fullmatch(job["name"])]
    source = [job for job in jobs if job["name"] == RECOVER_SOURCE]
    require(len(native) == 1 and len(source) == 1 and source[0]["conclusion"] == "success" and
            all(job["conclusion"] == "skipped" or
                job["name"] == "Clean reconciled COPR update artifact" and job["conclusion"] == "success"
                for job in jobs if job not in (native[0], source[0])),
            "update-receipt-jobs")
    match = RECOVERY_NATIVE.fullmatch(native[0]["name"])
    require(match.groups()[:4] == (str(previous["id"]), title.group(2), release_id, digest),
            "update-receipt-provenance")
    native_succeeded(native[0], native[0]["name"])
    step_succeeded(source[0], "Verify exact failed writer and provider source")
    return True


def previous_resolved(row, rows, current_main, api):
    previous = run_read(row["id"], api)
    require(previous["display_title"] == row["display_title"], "update-previous-delivery-jobs")
    ancestor(previous["head_sha"], current_main, api)
    jobs = checked_jobs(previous, api)
    no_first_writer(jobs)
    writer = single_writer(jobs)
    if writer["conclusion"] == "skipped":
        # A skipped job can yield aggregate workflow success. Use the complete
        # authenticated job inventory, not the aggregate conclusion, as proof.
        require(all(skipped_job(job) or job["name"] == UPDATE_PREPARE for job in jobs),
                "update-previous-delivery-unresolved")
        return
    natives = [job for job in jobs if job["name"] == UPDATE_NATIVE]
    if writer["conclusion"] == "success" and len(natives) == 1 and natives[0]["conclusion"] == "success":
        writer_parameters(previous, writer)
        native_succeeded(natives[0], UPDATE_NATIVE)
        step_succeeded(natives[0], "Record verified COPR delivery")
        # A cleanup-only failure cannot invalidate independently verified native bytes.
        require(all(job["conclusion"] in {"success", "skipped"} or
                    job["name"] == "Clean verified COPR update artifact" for job in jobs),
                "update-previous-delivery-unresolved")
        return
    require(previous["conclusion"] != "success", "update-native-evidence")
    require(writer["conclusion"] in {"failure", "cancelled", "success", "timed_out", "action_required"},
            "update-previous-delivery-unresolved")
    require(recovery_receipt(previous, writer, rows, current_main, api), "update-previous-delivery-unresolved")


def workflow_inventory(*, api=read_api):
    rows = []
    ids = set()
    total = None
    for page in range(1, 11):
        reply = api(f"repos/{REPOSITORY}/actions/workflows/copr-release.yml/runs?per_page=100&page={page}")
        page_rows = reply.get("workflow_runs")
        count = reply.get("total_count")
        require(type(count) is int and 0 < count <= 1000 and
                (total is None or total == count) and isinstance(page_rows, list) and len(page_rows) <= 100,
                "update-attempt-inventory")
        total = count
        for row in page_rows:
            require(isinstance(row, dict) and type(row.get("id")) is int and row["id"] > 0 and
                    row["id"] not in ids and isinstance(row.get("display_title"), str),
                    "update-attempt-inventory")
            ids.add(row["id"])
            rows.append(row)
        if len(ids) == total:
            return rows
        require(len(page_rows) == 100 and len(ids) < total, "update-attempt-inventory")
    raise ValueError("update-attempt-inventory")


def no_prior_attempt(run_id, delivery_id, attempt, main_sha, *, api=read_api):
    require(attempt == "1" and re.fullmatch(ID, delivery_id), "update-attempt")
    title = f"COPR update {run_id}"
    event = "workflow_run"
    own = delivery_identity(api(f"repos/{REPOSITORY}/actions/runs/{delivery_id}"), delivery_id, completed=False)
    require(own["event"] == event and own["head_sha"] == main_sha and own["display_title"] == title,
            "update-delivery-identity")
    rows = workflow_inventory(api=api)
    require(len([row for row in rows if row["id"] == int(delivery_id) and row["display_title"] == title]) == 1,
            "update-attempt-inventory")
    for row in rows:
        if row["id"] == int(delivery_id):
            continue
        require(row["display_title"] != title, "update-previous-attempt")
        if UPDATE_TITLE.fullmatch(row["display_title"]):
            require(row.get("status") == "completed", "update-concurrent-delivery")
            previous_resolved(row, rows, main_sha, api)


def recover_writer(delivery_id, release_id, build_id, current_main, *, api=read_api):
    require(re.fullmatch(ID, delivery_id) and re.fullmatch(ID, release_id) and
            re.fullmatch(ID, build_id) and re.fullmatch(r"[a-f0-9]{40}", current_main), "update-recovery-input")
    previous = run_read(delivery_id, api)
    require(previous["conclusion"] in {"failure", "cancelled", "timed_out", "action_required"} and
            previous["display_title"] == f"COPR update {release_id}", "update-recovery-writer")
    ancestor(previous["head_sha"], current_main, api)
    jobs = checked_jobs(previous, api)
    no_first_writer(jobs)
    writer = single_writer(jobs)
    require(writer["conclusion"] in {"failure", "cancelled", "success", "timed_out", "action_required"},
            "update-recovery-writer")
    recorded_release, digest = writer_parameters(previous, writer)
    require(recorded_release == release_id, "update-writer-provenance")
    return digest


def mirror_artifact(url, expected_sha=None):
    """Validate metadata-only storage delegation; never expose a signed URL."""
    if not isinstance(url, str) or not 1 <= len(url) <= 8192 or any(
            not char.isascii() or not 33 <= ord(char) <= 126 for char in url):
        return False
    try:
        parts = urllib.parse.urlsplit(url)
        if (parts.scheme != "https" or parts.netloc != "copr-pulp-prod.s3.amazonaws.com" or
                parts.fragment or not STORAGE_PATH.fullmatch(parts.path) or not parts.query or
                re.search(r"%(?![0-9A-Fa-f]{2})", parts.query)):
            return False
        digest = "".join(parts.path.rsplit("/", 2)[-2:])
        if expected_sha is not None and digest != expected_sha:
            return False
        pairs = urllib.parse.parse_qsl(parts.query, keep_blank_values=True, strict_parsing=True,
                                       errors="strict", max_num_fields=6)
        keys = {"AWSAccessKeyId", "Expires", "Signature", "response-cache-control",
                "response-content-disposition", "response-content-type"}
        actual_keys = {key for key, _ in pairs}
        return (len(pairs) == len(actual_keys) and
                actual_keys in (keys, keys - {"response-content-type"}) and
                all(value and not any(ord(char) < 32 or ord(char) == 127 for char in key + value)
                    for key, value in pairs) and
                re.fullmatch(r"[1-9][0-9]{0,15}", dict(pairs)["Expires"]) is not None)
    except (ValueError, UnicodeError):
        return False


def repo_read(path, limit, *, opener=lambda url: request_exact(url, request_public)):
    require(path == REPOMD or re.fullmatch(r"repodata/[a-f0-9]{64}-primary\.xml\.gz", path),
            "update-metadata-path")
    expected = None if path == REPOMD else path.split("/")[-1][:64]
    canonical, mirror = CANONICAL + path, MIRROR + path
    url = canonical
    storage_sha = None
    for hop in range(3):
        with opener(url) as response:
            require(response.geturl() == url and
                    response.headers.get("Content-Encoding", "identity").lower() == "identity",
                    "update-metadata-response")
            status = response.getcode()
            if status == 200:
                raw = response.read(limit + 1)
                require(0 < len(raw) <= limit, "update-metadata-size")
                digest = hashlib.sha256(raw).hexdigest()
                require((expected is None or digest == expected) and
                        (storage_sha is None or digest == storage_sha), "update-metadata-storage-digest")
                return raw
            require(status == (301 if hop == 0 else 302), "update-metadata-response")
            target = location(response)
            if hop == 0:
                require(target == mirror, "update-metadata-redirect")
            elif hop == 1:
                require(mirror_artifact(target, expected), "update-metadata-redirect")
                storage_sha = "".join(urllib.parse.urlsplit(target).path.rsplit("/", 2)[-2:])
            else:
                raise ValueError("update-metadata-redirect")
            url = target
    raise ValueError("update-metadata-redirect")


def xml(raw, namespace, tag):
    require(b"<!DOCTYPE" not in raw.upper() and b"<!ENTITY" not in raw.upper(), "update-metadata-xml")
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        raise ValueError("update-metadata-xml") from None
    require(root.tag == namespace + tag, "update-metadata-xml")
    return root


def checksum(row, tag, namespace):
    nodes = row.findall(namespace + tag)
    require(len(nodes) == 1 and nodes[0].get("type") == "sha256" and
            re.fullmatch(r"[a-f0-9]{64}", nodes[0].text or ""), "update-metadata-checksum")
    return nodes[0].text


def metadata_inventory(*, read=repo_read):
    descriptor = read(REPOMD, 65536)
    root = xml(descriptor, NS_META, "repomd")
    primaries = [row for row in root.findall(NS_META + "data") if row.get("type") == "primary"]
    require(len(primaries) == 1, "update-metadata-primary")
    primary = primaries[0]
    digest = checksum(primary, "checksum", NS_META)
    open_digest = checksum(primary, "open-checksum", NS_META)
    location = primary.findall(NS_META + "location")
    path = f"repodata/{digest}-primary.xml.gz"
    require(len(location) == 1 and location[0].get("href") == path, "update-metadata-location")
    compressed = read(path, MAX_META)
    require(hashlib.sha256(compressed).hexdigest() == digest, "update-metadata-digest")
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(compressed)) as stream:
            raw = stream.read(MAX_META + 1)
    except (OSError, EOFError):
        raise ValueError("update-metadata-compression") from None
    require(0 < len(raw) <= MAX_META and hashlib.sha256(raw).hexdigest() == open_digest,
            "update-metadata-open-digest")
    root = xml(raw, NS_PRIMARY, "metadata")
    packages = root.findall(NS_PRIMARY + "package")
    require(root.get("packages") == str(len(packages)) and 0 < len(packages) <= MAX_BUILDS * 2,
            "update-metadata-inventory")
    result, sources = {}, set()
    for package in packages:
        name = package.findtext(NS_PRIMARY + "name")
        arch = package.findtext(NS_PRIMARY + "arch")
        versions = package.findall(NS_PRIMARY + "version")
        require(package.get("type") == "rpm" and name == PACKAGE and arch in {"src", "x86_64"} and
                len(versions) == 1, "update-metadata-package")
        version = versions[0].get("ver")
        revision = versions[0].get("rel")
        require(isinstance(version, str) and isinstance(revision, str) and revision.endswith(".fc45"),
                "update-metadata-version")
        generation = f"{version}-{revision.removesuffix('.fc45')}"
        generation_parts(generation)
        require(versions[0].get("epoch") == "0" and generation not in (sources if arch == "src" else result),
                "update-metadata-version")
        loc = package.findall(NS_PRIMARY + "location")
        filename = f"Packages/r/{PACKAGE}-{generation}.fc45.{arch}.rpm"
        require(len(loc) == 1 and loc[0].get("href") == filename, "update-metadata-rpm")
        package_digest = checksum(package, "checksum", NS_PRIMARY)
        if arch == "src":
            sources.add(generation)
        else:
            result[generation] = package_digest
    require(result and set(result) == sources, "update-metadata-pair")
    return hashlib.sha256(descriptor).hexdigest(), result


def admit_inventory(version, builds, current):
    parts = generation_parts(version)
    require(isinstance(builds, list) and 0 < len(builds) <= MAX_BUILDS and
            isinstance(current, dict) and current, "update-populated-project")
    seen, succeeded, ids = set(), set(), set()
    for row in builds:
        build_identity(row)
        require(row["id"] not in ids, "update-provider-build-duplicate")
        ids.add(row["id"])
        source = row.get("source_package")
        require(isinstance(source, dict) and source.get("name") == PACKAGE and
                isinstance(source.get("version"), str),
                "update-provider-source")
        old = provider_generation(source["version"])
        require(source.get("url") == source_url(old, row["id"]) and
                generation_parts(old) < parts and old not in seen and row["state"] in FAILED | {"succeeded"},
                "update-provider-version-or-state")
        seen.add(old)
        if row["state"] == "succeeded":
            succeeded.add(old)
    require(all(isinstance(digest, str) and re.fullmatch(SHA, digest) for digest in current.values()),
            "update-metadata-inventory")
    require(succeeded and set(current) <= succeeded and
            max(map(generation_parts, current)) == max(map(generation_parts, succeeded)),
            "update-provider-baseline")


def key_check(fingerprint):
    require(re.fullmatch(r"[0-9A-F]{40}", fingerprint), "update-key-pin")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}),
                                         NoRedirect())
    url = RESULTS + "/pubkey.gpg"
    with opener.open(urllib.request.Request(url, headers={"Accept-Encoding": "identity"}), timeout=30) as response:
        require(response.status == 200 and response.geturl() == url and
                response.headers.get("Content-Encoding", "identity").lower() == "identity", "update-key-response")
        raw = response.read(65537)
    require(0 < len(raw) <= 65536, "update-key-size")
    with tempfile.TemporaryDirectory(prefix="copr-key-") as directory:
        result = subprocess.run(["gpg", "--homedir", directory, "--batch", "--with-colons", "--show-keys"],
                                input=raw, capture_output=True, timeout=15, check=False)
        require(result.returncode == 0 and len(result.stdout) <= 65536, "update-key-parse")
        fingerprints = [line.split(b":")[9].decode("ascii") for line in result.stdout.splitlines()
                        if line.startswith(b"fpr:")]
        require(fingerprints == [fingerprint], "update-key-mismatch")


def compatible_response(row, version, build_id=None):
    """Treat present contradictory fields as unsafe, not as absent fields."""
    require(isinstance(row, dict), "update-response-shape")
    actual_id = row.get("id")
    require(actual_id is None or type(actual_id) is int and actual_id > 0, "update-response-identity")
    require(build_id is None or actual_id in (None, build_id), "update-response-identity")
    for field, expected in (("ownername", OWNER), ("projectname", PROJECT),
                            ("project_dirname", PROJECT)):
        require(row.get(field) in (None, "", expected), "update-response-identity")
    require(row.get("chroots") in (None, [], [CHROOT]), "update-response-identity")
    require(row.get("state") in (None, "") or row["state"] in PENDING | FAILED | {"succeeded"},
            "update-response-state")
    source = row.get("source_package")
    if source is not None:
        require(isinstance(source, dict) and source.get("name") in (None, "", PACKAGE) and
                source.get("version") in (None, "", version, version + ".fc45"), "update-response-source")
        if actual_id is not None:
            url = source_url(version, actual_id)
            require(source.get("url") in (None, "", url), "update-response-source")
    return actual_id


def reconcile_submission(version, baseline, hinted_id, *, request=request_json,
                         clock=time.monotonic, delay=time.sleep, max_wait=240):
    """Read-only identification after the sole upload; absence is never no-write proof."""
    old = {row["id"]: row for row in baseline}
    require(len(old) == len(baseline) and (hinted_id is None or hinted_id not in old),
            "update-response-identity")
    deadline = clock() + max_wait
    while True:
        try:
            rows = list_builds(request)
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            rows = None
        if rows is not None:
            current = {row["id"]: row for row in rows}
            require(len(current) == len(rows) and all(current.get(key) == value for key, value in old.items()),
                    "update-post-inventory-changed")
            new = set(current) - set(old)
            require(len(new) <= 1, "update-post-duplicate")
            if new:
                ident = next(iter(new))
                require(hinted_id is None or hinted_id == ident, "update-response-identity")
                candidate = current[ident]
                compatible_response(candidate, version, ident)
                try:
                    row = request(f"/build/{ident}")
                except (OSError, ValueError, TypeError, KeyError, AttributeError):
                    row = None
                if isinstance(row, dict):
                    compatible_response(row, version, ident)
                    # Incomplete immediate response/readback is not proof.
                    try:
                        build_identity(row)
                    except (ValueError, TypeError, KeyError, AttributeError):
                        row = None
                    if row is not None:
                        require(row["id"] == ident and row["state"] in PENDING | {"succeeded"},
                                "update-build-state")
                        return {"state": "submitted_not_verified", **generation_identity(version),
                                "build_id": ident, "provider_state": row["state"]}
        remaining = deadline - clock()
        if remaining <= 0:
            raise ValueError("update-submission-uncertain")
        delay(min(30, remaining))


def submit_update(version, filename, data, login, token, fingerprint, *, request=request_json,
                  inventory=metadata_inventory, verify_key=key_check, final_admission, receipt,
                  clock=time.monotonic, delay=time.sleep, max_wait=240):
    generation_parts(version)
    require(filename == f"{PACKAGE}-{version}.fc45.src.rpm" and isinstance(data, bytes) and
            0 < len(data) <= MAX_SOURCE and data.startswith(b"\xed\xab\xee\xdb"),
            "update-source-package")
    require(isinstance(login, str) and isinstance(token, str) and 0 < len(login) <= 256 and
            0 < len(token) <= 512 and all(c.isascii() and 33 <= ord(c) <= 126 for c in login + token) and
            ":" not in login, "update-credentials")
    verify_key(fingerprint)
    project_read(request)
    first = list_builds(request)
    descriptor, current = inventory()
    admit_inventory(version, first, current)
    final_admission()
    project_read(request)
    second = list_builds(request)
    descriptor2, current2 = inventory()
    require(first == second and descriptor == descriptor2 and current == current2, "update-inventory-changed")
    admit_inventory(version, second, current2)
    mime, body = multipart(filename, data)
    authorization = "Basic " + base64.b64encode((login + ":" + token).encode("ascii")).decode("ascii")
    receipt({"state": "submission_intent", **generation_identity(version), "srpm_sha256": hashlib.sha256(data).hexdigest()})
    # This is the only mutation. Network/HTTP/decoding failures are ambiguous.
    try:
        created = request("/build/create/upload", data=body,
                          headers={"Authorization": authorization, "Content-Type": mime})
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        created = None
    try:
        hint = compatible_response(created, version) if isinstance(created, dict) else None
        result = reconcile_submission(version, second, hint, request=request,
                                      clock=clock, delay=delay, max_wait=max_wait)
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        receipt({"state": "submission_uncertain", **generation_identity(version)})
        raise
    receipt(result)
    return result


def await_publication(version, build_id, expected_sha, fingerprint, *, request=request_json,
                      inventory=metadata_inventory, verify_key=key_check, verify_source,
                      clock=time.monotonic, delay=time.sleep, max_wait=1200):
    generation_parts(version)
    require(type(build_id) is int and build_id > 0 and re.fullmatch(SHA, expected_sha),
            "update-verify-input")
    verify_key(fingerprint)
    deadline = clock() + max_wait
    source_verified = False
    while True:
        try:
            row = request(f"/build/{build_id}")
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            row = None
        if isinstance(row, dict):
            compatible_response(row, version, build_id)
            try:
                build_identity(row)
            except (ValueError, TypeError, KeyError, AttributeError):
                row = None
            if row is not None:
                require(row["id"] == build_id and row["state"] in PENDING | {"succeeded"}, "update-build-state")
                source = row.get("source_package") or {}
                expected_url = source_url(version, build_id)
                if (row["state"] == "succeeded" and source.get("name") == PACKAGE and
                        source.get("version") in (version, version + ".fc45") and source.get("url") == expected_url):
                    try:
                        if not source_verified:
                            verified = verify_source(build_id, request=request)
                            require(verified.get("srpm_sha256") == expected_sha and
                                    generation_of(verified) == version, "update-source-sha")
                            source_verified = True
                        _, current = inventory()
                    except OSError:
                        current = {}
                    if version in current:
                        require(generation_parts(version) == max(map(generation_parts, current)), "update-public-version")
                        return {"state": "published_unverified_native", **generation_identity(version),
                                "build_id": build_id, "rpm_sha256": current[version]}
        remaining = deadline - clock()
        if remaining <= 0:
            raise ValueError("update-publication-pending")
        delay(min(60, remaining))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for command in ("admit", "submit", "verify", "reconcile"):
        part = sub.add_parser(command)
        part.add_argument("--release-run-id", required=True)
        part.add_argument("--main-sha", required=True)
        part.add_argument("--fingerprint", required=True)
        if command in {"admit", "submit"}:
            part.add_argument("--delivery-id", required=True)
            part.add_argument("--attempt", required=True)
        if command == "submit":
            part.add_argument("--directory", type=Path, required=True)
            part.add_argument("--expected-sha", required=True)
        if command == "verify":
            part.add_argument("--build-id", type=int, required=True)
            part.add_argument("--expected-sha", required=True)
        if command == "reconcile":
            part.add_argument("--failed-delivery-id", required=True)
            part.add_argument("--build-id", required=True)
    args = parser.parse_args()
    def exact():
        return exact_release(args.release_run_id, args.main_sha, recovery=args.command == "reconcile")
    try:
        if args.command == "submit":
            require(os.environ.get("GITHUB_REF") == "refs/heads/master" and
                    os.environ.get("GITHUB_WORKFLOW_REF") == REPOSITORY + "/" + UPDATE_WORKFLOW + "@refs/heads/master" and
                    os.environ.get("GITHUB_RUN_ID") == args.delivery_id and
                    os.environ.get("GITHUB_RUN_ATTEMPT") == args.attempt == "1" and
                    os.environ.get("UPDATE_ENABLED") == "true", "update-writer-context")
        raw, manifest, _ = exact()
        if args.command in {"admit", "submit"}:
            def attempt():
                no_prior_attempt(args.release_run_id, args.delivery_id, args.attempt, args.main_sha)
            attempt()
        if args.command == "admit":
            key_check(args.fingerprint)
            project_read()
            _, current = metadata_inventory()
            admit_inventory(generation_of(manifest), list_builds(), current)
            result = {"state": "admitted_read_only", **generation_identity(generation_of(manifest))}
        elif args.command == "submit":
            candidate, filename, data = prepared(args.release_run_id, args.directory, args.expected_sha)
            require(candidate == manifest, "update-prepared-version")
            version = generation_of(manifest)
            def final_admission():
                require(exact()[0] == raw and pointer() == raw, "update-pointer-changed")
                attempt()
            def receipt(row):
                with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as summary:
                    summary.write("COPR update receipt: " + json.dumps(row, sort_keys=True) + "\n\n")
            result = submit_update(version, filename, data, os.environ.get("COPR_LOGIN", ""),
                                   os.environ.get("COPR_TOKEN", ""), args.fingerprint,
                                   final_admission=final_admission, receipt=receipt)
        elif args.command == "verify":
            result = await_publication(generation_of(manifest), args.build_id, args.expected_sha, args.fingerprint,
                                       verify_source=lambda build_id, **kwargs: verify_source_upload(args.release_run_id, build_id, **kwargs))
            require(pointer() == raw, "update-pointer-changed")
        else:
            expected_sha = recover_writer(args.failed_delivery_id, args.release_run_id, args.build_id, args.main_sha)
            result = await_publication(generation_of(manifest), int(args.build_id), expected_sha, args.fingerprint,
                                       verify_source=lambda build_id, **kwargs: verify_source_upload(args.release_run_id, build_id, **kwargs))
            require(pointer() == raw, "update-pointer-changed")
            result["srpm_sha256"] = expected_sha
        if args.command in {"verify", "reconcile"}:
            result.update(tag=manifest["tag"], commit=manifest["commit"])
        print(json.dumps(result, sort_keys=True))
    except (ValueError, KeyError, TypeError, AttributeError, OSError, subprocess.SubprocessError) as error:
        # Never output provider payload, secret, exception body or request.
        code = str(error) if isinstance(error, ValueError) and re.fullmatch(r"update-[a-z-]+", str(error)) else "unverified"
        parser.exit(1, f"COPR update {code}; reconcile read-only before another release\n")


if __name__ == "__main__":
    main()
