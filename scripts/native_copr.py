"""Prepare the exact published native SRPM and admit a separately authorized first COPR build."""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
import urllib.parse
import urllib.request
import uuid

from public_release_manifest import BASE, MAX_BYTES, parse, unique_pairs

REPO = "morozhenko-apps/rquickshare"
PRODUCT = "rQuickShare"
PACKAGE = "rquickshare-native"
WORKFLOW = ".github/workflows/native-tag-publish.yml"
COPR_WORKFLOW = ".github/workflows/copr-release.yml"
API = "https://copr.fedorainfracloud.org/api_3"
OWNER = "morozhenko"
PROJECT = "rquickshare"
CHROOT = "fedora-45-x86_64"
MAX_SOURCE = 400 * 1024**2
MAX_JSON = 1024**2
SHA = re.compile(r"[a-f0-9]{64}\Z")
ID = re.compile(r"[1-9][0-9]{0,15}\Z")
COMMIT = re.compile(r"[a-f0-9]{40}\Z")
PENDING = {"pending", "starting", "running", "importing", "waiting", "forked"}
FAILED = {"failed", "canceled", "cancelled", "skipped"}


def require(condition, category):
    if not condition:
        raise ValueError(category)


def read_api(endpoint):
    result = subprocess.run(["gh", "api", "--method", "GET", endpoint],
                            capture_output=True, timeout=60, check=False)
    require(result.returncode == 0 and 0 < len(result.stdout) <= MAX_JSON, "github-read")
    return json.loads(result.stdout, object_pairs_hook=unique_pairs)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def open_exact(url):
    request = urllib.request.Request(url, headers={"Accept-Encoding": "identity",
                                                  "User-Agent": "COPR-ReleaseVerifier/1.0"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    response = opener.open(request, timeout=60)
    if (response.status != 200 or response.geturl() != url or
            response.headers.get("Content-Encoding", "identity").lower() != "identity"):
        response.close()
        raise ValueError("public-response")
    return response


def read_public(url, limit, opener=open_exact):
    require(url.startswith(BASE + PRODUCT + "/"), "public-origin")
    with opener(url) as response:
        raw = response.read(limit + 1)
    require(0 < len(raw) <= limit, "public-size")
    return raw


def pointer(opener=open_exact):
    return read_public(BASE + PRODUCT + "/latest.json", MAX_BYTES, opener)


def names(manifest):
    release = f"{manifest['version']}-{manifest['revision']}.fc45"
    return f"{PACKAGE}-{release}.x86_64.rpm", f"{PACKAGE}-{release}.src.rpm"


def tag_identity(tag, commit, *, api=read_api):
    ref = api(f"repos/{REPO}/git/ref/tags/{tag}")
    require(ref.get("ref") == "refs/tags/" + tag, "release-tag")
    obj = ref.get("object", {})
    require(obj.get("type") == "tag" and COMMIT.fullmatch(obj.get("sha", "")), "annotated-tag")
    annotated = api(f"repos/{REPO}/git/tags/{obj['sha']}")
    require(annotated.get("sha") == obj["sha"] and annotated.get("tag") == tag and
            annotated.get("object", {}).get("type") == "commit" and
            annotated.get("object", {}).get("sha") == commit, "release-tag-source")


def admit(run_id, *, api=read_api, read_pointer=pointer, parser=parse):
    require(ID.fullmatch(run_id) and int(run_id) <= 9007199254740991, "run-id")
    endpoint = f"repos/{REPO}/actions/runs/{run_id}"
    row = api(endpoint)
    attempt = row.get("run_attempt")
    require(row.get("id") == int(run_id) and row.get("status") == "completed" and
            row.get("conclusion") == "success" and row.get("event") == "push" and
            row.get("path", "").split("@", 1)[0] == WORKFLOW and
            (row.get("head_repository") or {}).get("full_name", "").lower() == REPO and
            type(attempt) is int and attempt > 0, "release-run")
    raw = read_pointer()
    manifest = parser(raw, PRODUCT)
    tag, commit = manifest["tag"], manifest["commit"]
    require(row.get("head_branch") == tag and row.get("head_sha") == commit, "release-source")
    tag_identity(tag, commit, api=api)
    jobs = api(f"{endpoint}/attempts/{attempt}/jobs?per_page=100")
    items = jobs.get("jobs")
    required = {"admission", "package", "fedora-package", "build-gate", "sign-apt",
                "publish", "github-release", "cleanup"}
    require(isinstance(items, list) and jobs.get("total_count") == len(items) == len(required)
            and {j.get("name") for j in items} == required and
            len({j.get("id") for j in items}) == len(required) and
            all(type(j.get("id")) is int and j["id"] > 0 and j.get("run_id") == int(run_id)
                and j.get("run_attempt") == attempt and j.get("head_sha") == commit
                and j.get("status") == "completed" and j.get("conclusion") == "success"
                for j in items), "release-jobs")
    rows = [item for item in manifest["files"]
            if tuple(item[k] for k in ("platform", "arch", "flavor", "format"))
            == ("linux", "x64", "desktop", "rpm")]
    binary, source = names(manifest)
    require(len(rows) == 1 and rows[0]["url"] == BASE + PRODUCT + "/linux/" + binary,
            "release-rpm")
    return raw, manifest, rows[0]


def digest_file(path, maximum):
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and 0 < info.st_size <= maximum, "source-file")
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest(), info.st_size


def download(url, path, sha, maximum, *, size=None, opener=open_exact):
    require(url == BASE + PRODUCT + "/linux/" + path.name and SHA.fullmatch(sha), "source-url")
    total = 0
    digest = hashlib.sha256()
    with opener(url) as response, path.open("xb") as file:
        while chunk := response.read(1024 * 1024):
            total += len(chunk)
            require(total <= maximum and (size is None or total <= size), "source-size")
            digest.update(chunk)
            file.write(chunk)
    require(total > 0 and (size is None or total == size) and digest.hexdigest() == sha, "source-digest")
    return total


def source_checksum(manifest, *, opener=open_exact):
    _, source = names(manifest)
    raw = read_public(BASE + PRODUCT + "/linux/" + source + ".sha256", 256, opener)
    sha = raw[:64].decode("ascii")
    require(SHA.fullmatch(sha) and raw == f"{sha}  {source}\n".encode("ascii"), "source-sidecar")
    return sha


def rpm_header(path, fmt):
    result = subprocess.run(["rpm", "-qp", "--qf", fmt, str(path)], capture_output=True,
                            timeout=30, check=False)
    require(result.returncode == 0 and 0 < len(result.stdout) < 1024, "source-rpm-header")
    return result.stdout.decode("ascii")


def check_binary(path, manifest, *, query=rpm_header):
    _, source = names(manifest)
    version, revision = manifest["version"], manifest["revision"]
    require(query(path, "%{NAME}|%{EPOCHNUM}|%{VERSION}|%{RELEASE}|%{ARCH}|%{SOURCERPM}")
            == f"{PACKAGE}|0|{version}|{revision}.fc45|x86_64|{source}", "binary-nevra")


def check_source(path, manifest, *, query=rpm_header):
    version, revision = manifest["version"], manifest["revision"]
    require(query(path, "%{SOURCEPACKAGE}|%{NAME}|%{EPOCHNUM}|%{VERSION}|%{RELEASE}")
            == f"1|{PACKAGE}|0|{version}|{revision}.fc45", "source-nevra")


def receipt(run_id, raw, manifest, item, sha, size):
    _, source = names(manifest)
    return {"schema": 1, "state": "prepared_not_submitted", "product": PRODUCT,
            "release_run_id": int(run_id), "commit": manifest["commit"],
            "version": manifest["version"], "revision": manifest["revision"],
            "pointer_sha256": hashlib.sha256(raw).hexdigest(),
            "binary": item, "source": {"url": BASE + PRODUCT + "/linux/" + source,
                                      "sha256": sha, "size": size}}


def prepare(run_id, directory, *, admit_release=admit, opener=open_exact, query=rpm_header):
    require(directory.is_dir() and not directory.is_symlink() and not any(directory.iterdir()), "prepared-directory")
    raw, manifest, item = admit_release(run_id)
    binary, source = names(manifest)
    with tempfile.TemporaryDirectory(prefix="copr-source-") as temp:
        work = Path(temp)
        download(item["url"], work / binary, item["sha256"], 1024**3, size=item["size"], opener=opener)
        check_binary(work / binary, manifest, query=query)
        sha = source_checksum(manifest, opener=opener)
        url = BASE + PRODUCT + "/linux/" + source
        size = download(url, work / source, sha, MAX_SOURCE, opener=opener)
        check_source(work / source, manifest, query=query)
        require(pointer(opener) == raw and source_checksum(manifest, opener=opener) == sha, "release-changed")
        result = receipt(run_id, raw, manifest, item, sha, size)
        created = []
        try:
            for name, data in ((source, None), (source+".sha256", f"{sha}  {source}\n".encode("ascii")),
                               ("copr-prepared.json", (json.dumps(result, sort_keys=True)+"\n").encode())):
                target = directory / name
                with target.open("xb") as out:
                    created.append(target)
                    if data is None:
                        with (work / source).open("rb") as inp:
                            while chunk := inp.read(1024 * 1024):
                                out.write(chunk)
                    else:
                        out.write(data)
        except BaseException:
            for path in created:
                path.unlink()
            raise
    return result


def prepared(run_id, directory, expected_sha, *, admit_release=admit, opener=open_exact, query=rpm_header):
    raw, manifest, item = admit_release(run_id)
    _, source = names(manifest)
    require(directory.is_dir() and not directory.is_symlink() and
            {p.name for p in directory.iterdir()} == {source, source+".sha256", "copr-prepared.json"},
            "prepared-inventory")
    sha, size = digest_file(directory / source, MAX_SOURCE)
    require(sha == expected_sha == source_checksum(manifest, opener=opener), "prepared-sha")
    sidecar = directory / (source+".sha256")
    digest_file(sidecar, 256)
    require(sidecar.read_bytes() == f"{sha}  {source}\n".encode("ascii"), "prepared-sidecar")
    record = directory / "copr-prepared.json"
    digest_file(record, 8192)
    require(json.loads(record.read_bytes(), object_pairs_hook=unique_pairs) ==
            receipt(run_id, raw, manifest, item, sha, size), "prepared-receipt")
    check_source(directory / source, manifest, query=query)
    data = (directory / source).read_bytes()
    require(len(data) == size and hashlib.sha256(data).hexdigest() == sha and
            pointer(opener) == raw, "prepared-changed")
    return manifest, source, data


def request_json(path, *, data=None, headers=None):
    url = API + path
    request = urllib.request.Request(url, data=data, headers={"Accept": "application/json",
        "Accept-Encoding": "identity", "User-Agent": "COPR-ReleaseVerifier/1.0", **(headers or {})})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    with opener.open(request, timeout=120 if data is not None else 30) as response:
        require(response.status == 200 and response.geturl() == url and
                response.headers.get("Content-Encoding", "identity").lower() == "identity", "provider-response")
        raw = response.read(MAX_JSON + 1)
    require(0 < len(raw) <= MAX_JSON, "provider-response-size")
    return json.loads(raw, object_pairs_hook=unique_pairs)


def project_query():
    return {"ownername": OWNER, "projectname": PROJECT}


def project_read(request=request_json):
    row = request("/project?" + urllib.parse.urlencode(project_query()))
    require(row.get("ownername") == OWNER and row.get("name") == PROJECT and
            row.get("full_name") == OWNER + "/" + PROJECT and
            row.get("follow_fedora_branching") is False and row.get("enable_net") is False and
            isinstance(row.get("chroot_repos"), dict) and set(row["chroot_repos"]) == {CHROOT},
            "provider-project")
    return row


def build_identity(row):
    require(isinstance(row, dict) and type(row.get("id")) is int and row["id"] > 0 and
            row.get("ownername") == OWNER and row.get("projectname") == PROJECT and
            row.get("project_dirname") == PROJECT and row.get("chroots") == [CHROOT] and
            isinstance(row.get("state"), str), "provider-build-identity")
    return row


def list_builds(request=request_json):
    rows = []
    for page in range(10):
        query = project_query() | {"limit": 100, "offset": page*100, "order": "id", "order_type": "DESC"}
        reply = request("/build/list?" + urllib.parse.urlencode(query))
        meta, items = reply.get("meta"), reply.get("items")
        require(isinstance(meta, dict) and isinstance(items, list) and len(items) <= 100 and
                meta.get("limit") == 100 and meta.get("offset") == page*100 and
                meta.get("order") == "id" and meta.get("order_type") == "DESC", "provider-pagination")
        for row in items:
            build_identity(row)
            require(not rows or row["id"] < rows[-1]["id"], "provider-list-changed")
            rows.append(row)
        if len(items) < 100:
            return rows
    raise ValueError("provider-inventory-limit")


def provider_versions(manifest):
    # COPR can omit the distribution suffix in its source metadata. This
    # does not change the exact RPM filename or the package header contract.
    version = f"{manifest['version']}-{manifest['revision']}"
    return (version, version + ".fc45")


def provider_source_url(manifest, build_id):
    return ("https://download.copr.fedorainfracloud.org/results/"
            f"{OWNER}/{PROJECT}/srpm-builds/{build_id}/{names(manifest)[1]}")


def release_status(manifest, rows):
    exact, unresolved = [], []
    expected = provider_versions(manifest)
    for row in rows:
        build_identity(row)
        source = row.get("source_package")
        if not isinstance(source, dict) or not source.get("name") or not source.get("version"):
            unresolved.append(row)
            continue
        require(source["name"] == PACKAGE and isinstance(source["version"], str), "provider-package")
        if source["version"] in expected:
            if source.get("url") == provider_source_url(manifest, row["id"]):
                exact.append(row)
            else:
                unresolved.append(row)
        elif source["version"].startswith(manifest["version"] + "-"):
            unresolved.append(row)
    result = {"version": manifest["version"], "revision": manifest["revision"]}
    if unresolved or len(exact) > 1:
        return result | {"state": "unknown"}
    if not exact:
        return result | {"state": "missing"}
    row = exact[0]
    state = row["state"]
    return result | {"build_id": row["id"], "state": "built_unverified" if state == "succeeded"
                     else "pending" if state in PENDING else "failed" if state in FAILED else "unknown"}


def no_prior_writer(run_id, *, api=read_api):
    require(ID.fullmatch(run_id), "writer-run")
    endpoint = f"repos/{REPO}/actions/workflows/copr-release.yml/runs?event=workflow_dispatch&per_page=100"
    seen = set()
    for page in range(1, 11):
        reply = api(f"{endpoint}&page={page}")
        rows = reply.get("workflow_runs")
        require(isinstance(rows, list) and len(rows) <= 100 and type(reply.get("total_count")) is int
                and 0 <= reply["total_count"] <= 1000, "writer-inventory")
        for row in rows:
            rid = row.get("id")
            require(type(rid) is int and rid > 0 and rid not in seen, "writer-inventory")
            seen.add(rid)
            if rid == int(run_id):
                continue
            jobs = api(f"repos/{REPO}/actions/runs/{rid}/jobs?filter=all&per_page=100")
            items = jobs.get("jobs")
            require(isinstance(items, list) and jobs.get("total_count") == len(items) <= 100, "writer-jobs")
            # Refuse prior possible dispatch, including still-running and rerun attempts.
            require(not any(j.get("name") == "Submit first verified SRPM (not publication)"
                            and j.get("conclusion") != "skipped" for j in items), "writer-already-started")
        if len(rows) < 100:
            require(int(run_id) in seen and len(seen) == reply["total_count"], "writer-inventory")
            return
    raise ValueError("writer-inventory")


def multipart(filename, data):
    boundary = "copr-" + uuid.uuid4().hex
    payload = project_query() | {"project_dirname": PROJECT, "chroot_names": [CHROOT], "enable_net": False}
    prefix = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"json\"; filename=\"json\"\r\n"
              f"Content-Type: application/json\r\n\r\n{json.dumps(payload)}\r\n"
              f"--{boundary}\r\nContent-Disposition: form-data; name=\"pkgs\"; filename=\"{filename}\"\r\n"
              "Content-Type: application/x-rpm\r\n\r\n").encode("ascii")
    return f"multipart/form-data; boundary={boundary}", prefix + data + f"\r\n--{boundary}--\r\n".encode("ascii")


def first_submit(manifest, filename, data, login, token, *, request=request_json):
    require(filename == names(manifest)[1] and isinstance(data, bytes) and 0 < len(data) <= MAX_SOURCE
            and data.startswith(b"\xed\xab\xee\xdb"), "source-package")
    require(isinstance(login, str) and isinstance(token, str) and 0 < len(login) <= 256
            and 0 < len(token) <= 512 and all(c.isascii() and 33 <= ord(c) <= 126 for c in login+token)
            and ":" not in login, "provider-credentials")
    project_read(request)
    require(not list_builds(request), "first-build-project-not-empty")
    mime, body = multipart(filename, data)
    authorization = "Basic " + base64.b64encode((login+":"+token).encode("ascii")).decode("ascii")
    try:
        created = build_identity(request("/build/create/upload", data=body,
                                        headers={"Authorization": authorization, "Content-Type": mime}))
        row = build_identity(request(f"/build/{created['id']}"))
        require(row["id"] == created["id"], "provider-build-readback")
        source = row.get("source_package") or {}
        require(isinstance(source, dict) and source.get("name") in (None, "", PACKAGE) and
                source.get("version") in (None, "", *provider_versions(manifest)) and
                source.get("url") in (None, "", provider_source_url(manifest, row["id"])),
                "provider-source-readback")
    except (OSError, ValueError, TypeError, KeyError) as error:
        # Never retry a mutation after the request may have been accepted.
        try:
            list_builds(request)
        except (OSError, ValueError, TypeError, KeyError):
            pass
        raise ValueError("provider-submission-uncertain") from None
    state = row["state"] if row["state"] in PENDING | FAILED | {"succeeded"} else "unknown"
    return {"state": "submitted_not_verified", "version": manifest["version"],
            "revision": manifest["revision"], "build_id": row["id"], "provider_state": state}


def verify_source_upload(run_id, build_id, *, admit_release=admit, request=request_json,
                         opener=open_exact):
    """Read the exact succeeded provider source; never authorize another POST."""
    require(type(build_id) is int and 0 < build_id <= 9007199254740991, "provider-build-id")
    raw, manifest, _ = admit_release(run_id)
    sha = source_checksum(manifest, opener=opener)
    project_read(request)
    result = release_status(manifest, list_builds(request))
    require(result == {"version": manifest["version"], "revision": manifest["revision"],
                       "build_id": build_id, "state": "built_unverified"}, "provider-build-not-succeeded")
    row = build_identity(request(f"/build/{build_id}"))
    source = row.get("source_package")
    expected_url = provider_source_url(manifest, build_id)
    require(row["id"] == build_id and row["state"] == "succeeded" and
            isinstance(source, dict) and source.get("name") == PACKAGE and
            source.get("version") in provider_versions(manifest) and source.get("url") == expected_url,
            "provider-source-identity")
    digest = hashlib.sha256()
    size = 0
    with opener(expected_url) as response:
        while chunk := response.read(1024 * 1024):
            size += len(chunk)
            require(size <= MAX_SOURCE, "provider-source-size")
            digest.update(chunk)
    require(size > 0 and digest.hexdigest() == sha, "provider-source-sha")
    require(pointer(opener) == raw and source_checksum(manifest, opener=opener) == sha,
            "release-changed")
    return result | {"state": "source_verified", "tag": manifest["tag"],
                     "commit": manifest["commit"], "srpm_sha256": sha}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("prepare", "status", "first-submit", "verify-source"))
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--directory", type=Path)
    parser.add_argument("--expected-sha")
    parser.add_argument("--build-id", type=int)
    args = parser.parse_args()
    try:
        if args.command == "prepare":
            result = prepare(args.run_id, args.directory)
        elif args.command == "status":
            _, manifest, _ = admit(args.run_id)
            project_read()
            result = release_status(manifest, list_builds())
        elif args.command == "verify-source":
            result = verify_source_upload(args.run_id, args.build_id)
        else:
            require(os.environ.get("GITHUB_REF") == "refs/heads/master" and
                    os.environ.get("GITHUB_RUN_ATTEMPT") == "1" and
                    os.environ.get("GITHUB_WORKFLOW_REF") == REPO + "/" + COPR_WORKFLOW + "@refs/heads/master"
                    and os.environ.get("SUBMIT_FIRST") == "true"
                    and os.environ.get("SUBMISSION_ENABLED") == "true", "writer-context")
            no_prior_writer(os.environ.get("GITHUB_RUN_ID", ""))
            manifest, name, data = prepared(args.run_id, args.directory, args.expected_sha)
            result = first_submit(manifest, name, data, os.environ.get("COPR_LOGIN", ""), os.environ.get("COPR_TOKEN", ""))
        print(json.dumps(result, sort_keys=True))
    except (ValueError, KeyError, TypeError, AttributeError, OSError, subprocess.SubprocessError) as error:
        category = str(error) if isinstance(error, ValueError) and re.fullmatch(r"[a-z]+(?:-[a-z]+){1,6}", str(error)) else "unverified"
        parser.exit(1, f"COPR state unverified ({category}); reconcile before retry\n")


if __name__ == "__main__":
    main()
