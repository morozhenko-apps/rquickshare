"""Offline contract coverage for the independent native COPR workflow."""
import hashlib
from email.message import Message
import io
import json
from pathlib import Path
import sys
import subprocess
import tempfile
import unittest
import urllib.parse

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import native_copr as copr
import copr_repository_download as repository_download


SHA = "a" * 40
VERSION = "1.2.3"
REVISION = 2
TAG = "native/v" + VERSION
RUN = "17"
BINARY = b"binary bytes"
SOURCE = b"\xed\xab\xee\xdbsource bytes"
MANIFEST = {"schema": 2, "product": "rQuickShare", "version": VERSION, "revision": REVISION,
            "tag": TAG, "commit": SHA, "files": []}
BINARY_NAME, SOURCE_NAME = copr.names(MANIFEST)
URL = copr.BASE + copr.PRODUCT + "/linux/"
ITEM = {"platform": "linux", "arch": "x64", "flavor": "desktop", "format": "rpm",
        "url": URL + BINARY_NAME, "sha256": hashlib.sha256(BINARY).hexdigest(), "size": len(BINARY)}
MANIFEST["files"] = [ITEM]
RAW = json.dumps(MANIFEST).encode()
SSHA = hashlib.sha256(SOURCE).hexdigest()
SIDECAR = f"{SSHA}  {SOURCE_NAME}\n".encode()
JOBS = {"admission", "package", "fedora-package", "build-gate", "sign-apt", "publish", "github-release", "cleanup"}


def query(path, fmt):
    if path.name == BINARY_NAME:
        return f"rquickshare-native|0|{VERSION}|{REVISION}.fc45|x86_64|{SOURCE_NAME}"
    if path.name == SOURCE_NAME:
        return f"1|rquickshare-native|0|{VERSION}|{REVISION}.fc45"
    raise AssertionError(path.name)


def admitted(run_id):
    assert run_id == RUN
    return RAW, MANIFEST, ITEM


class AdmissionTests(unittest.TestCase):
    def fixtures(self):
        endpoint = f"repos/{copr.REPO}/actions/runs/{RUN}"
        rows = {endpoint: {"id": int(RUN), "status": "completed", "conclusion": "success",
                           "event": "push", "path": copr.WORKFLOW, "head_repository": {"full_name": copr.REPO},
                           "head_branch": TAG, "head_sha": SHA, "run_attempt": 1},
                f"repos/{copr.REPO}/git/ref/tags/{TAG}": {"ref": "refs/tags/"+TAG, "object": {"type": "tag", "sha": "b"*40}},
                f"repos/{copr.REPO}/git/tags/{'b'*40}": {"tag": TAG, "sha": "b"*40, "object": {"type": "commit", "sha": SHA}},
                f"{endpoint}/attempts/1/jobs?per_page=100": {"total_count": len(JOBS), "jobs": [
                    {"name": name, "id": index+1, "run_id": int(RUN), "run_attempt": 1, "head_sha": SHA,
                     "status": "completed", "conclusion": "success"} for index, name in enumerate(sorted(JOBS))]}}
        return endpoint, rows

    def admit(self, rows, manifest=MANIFEST):
        # The registry is owned by the independent official release change.
        # Inject the already validated manifest at the admission boundary.
        return copr.admit(RUN, api=rows.__getitem__, read_pointer=lambda: RAW,
                          parser=lambda raw, product: manifest)

    def test_given_exact_official_run_and_annotated_tag_when_admitted_then_rpm_descriptor(self):
        _, rows = self.fixtures()
        self.assertEqual(self.admit(rows), (RAW, MANIFEST, ITEM))

    def test_given_wrong_run_when_admitted_then_refuse(self):
        for field, value in (("id", 18), ("status", "in_progress"), ("conclusion", "failure"),
                             ("event", "workflow_dispatch"), ("path", ".github/workflows/native-package-smoke.yml"),
                             ("head_repository", {"full_name": "other/repo"}), ("head_branch", "dev"),
                             ("head_sha", "c"*40), ("run_attempt", 0)):
            with self.subTest(field=field):
                endpoint, rows = self.fixtures()
                rows[endpoint][field] = value
                with self.assertRaises(ValueError):
                    self.admit(rows)

    def test_given_wrong_jobs_or_tag_when_admitted_then_refuse(self):
        for field, value in (("conclusion", "skipped"), ("run_id", 18), ("head_sha", "c"*40),
                             ("run_attempt", 2), ("name", "candidate"), ("id", 0)):
            with self.subTest(field=field):
                endpoint, rows = self.fixtures()
                rows[f"{endpoint}/attempts/1/jobs?per_page=100"]["jobs"][0][field] = value
                with self.assertRaises(ValueError):
                    self.admit(rows)
        _, rows = self.fixtures()
        rows[f"repos/{copr.REPO}/git/ref/tags/{TAG}"]["object"]["type"] = "commit"
        with self.assertRaises(ValueError):
            self.admit(rows)

    def test_given_missing_or_wrong_rpm_when_admitted_then_refuse(self):
        _, rows = self.fixtures()
        for files in ([], [ITEM, ITEM], [dict(ITEM, arch="arm64")], [dict(ITEM, url=URL+"wrong.rpm")]):
            with self.subTest(files=files), self.assertRaises(ValueError):
                self.admit(rows, dict(MANIFEST, files=files))


class SourceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.content = {ITEM["url"]: BINARY, URL+SOURCE_NAME: SOURCE, URL+SOURCE_NAME+".sha256": SIDECAR,
                        copr.BASE+copr.PRODUCT+"/latest.json": RAW}

    def open(self, url):
        return io.BytesIO(self.content[url])

    def prepare(self):
        return copr.prepare(RUN, self.directory, admit_release=admitted, opener=self.open, query=query)

    def test_given_exact_published_source_when_prepared_then_only_three_bound_files(self):
        record = self.prepare()
        self.assertEqual(set(p.name for p in self.directory.iterdir()),
                         {SOURCE_NAME, SOURCE_NAME+".sha256", "copr-prepared.json"})
        self.assertEqual(record["source"], {"url": URL+SOURCE_NAME, "sha256": SSHA, "size": len(SOURCE)})
        self.assertEqual(copr.prepared(RUN, self.directory, SSHA, admit_release=admitted,
                                       opener=self.open, query=query), (MANIFEST, SOURCE_NAME, SOURCE))

    def test_given_bad_binary_source_or_sidecar_when_prepared_then_no_transfer(self):
        for url, bad in ((ITEM["url"], BINARY+b"x"), (URL+SOURCE_NAME, SOURCE[:-1]),
                         (URL+SOURCE_NAME+".sha256", SIDECAR+b"x"),
                         (URL+SOURCE_NAME+".sha256", SIDECAR.replace(b"  ", b" ")),
                         (URL+SOURCE_NAME+".sha256", SIDECAR.replace(SOURCE_NAME.encode(), b"wrong.rpm")),
                         (copr.BASE+copr.PRODUCT+"/latest.json", RAW+b" ")):
            with self.subTest(url=url, bad=bad):
                previous = self.content[url]
                self.content[url] = bad
                with self.assertRaises(ValueError):
                    self.prepare()
                self.assertEqual(list(self.directory.iterdir()), [])
                self.content[url] = previous

    def test_given_wrong_nevra_when_prepared_then_refuse(self):
        for target in (BINARY_NAME, SOURCE_NAME):
            for field in range(5):
                def mutated(path, fmt):
                    values = query(path, fmt).split("|")
                    if path.name == target:
                        values[field] = "wrong"
                    return "|".join(values)
                with self.subTest(target=target, field=field), self.assertRaises(ValueError):
                    copr.prepare(RUN, self.directory, admit_release=admitted, opener=self.open, query=mutated)
                self.assertEqual(list(self.directory.iterdir()), [])
        with self.assertRaises(ValueError):
            copr.prepare(RUN, self.directory, admit_release=admitted, opener=self.open,
                         query=lambda p, f: query(p,f).replace(SOURCE_NAME, "wrong.src.rpm"))

    def test_given_prepared_artifact_tampering_when_admitted_then_refuse(self):
        self.prepare()
        for name, bad in ((SOURCE_NAME, SOURCE+b"x"), (SOURCE_NAME+".sha256", SIDECAR+b"x"),
                          ("copr-prepared.json", b"{}")):
            path = self.directory / name
            previous = path.read_bytes()
            path.write_bytes(bad)
            with self.subTest(name=name), self.assertRaises(ValueError):
                copr.prepared(RUN, self.directory, SSHA, admit_release=admitted, opener=self.open, query=query)
            path.write_bytes(previous)
        (self.directory/"extra").touch()
        with self.assertRaises(ValueError):
            copr.prepared(RUN, self.directory, SSHA, admit_release=admitted, opener=self.open, query=query)


def build(state="succeeded", version=f"{VERSION}-{REVISION}.fc45"):
    return {"id": 8, "ownername": copr.OWNER, "projectname": copr.PROJECT,
            "project_dirname": copr.PROJECT, "chroots": [copr.CHROOT], "state": state,
            "source_package": {"name": copr.PACKAGE, "version": version,
                               "url": copr.provider_source_url(MANIFEST, 8)}}


class ProviderTests(unittest.TestCase):
    def api(self, *, inventory=None, project_overrides=None, ambiguous=False, incompatible=False,
            normalized=False):
        posts = []
        calls = []
        def request(path, **kwargs):
            calls.append(path)
            if path.startswith("/project?"):
                return {"ownername": copr.OWNER, "name": copr.PROJECT, "full_name": copr.OWNER+"/"+copr.PROJECT,
                        "follow_fedora_branching": False, "enable_net": False,
                        "chroot_repos": {copr.CHROOT: {}}, **(project_overrides or {})}
            if path.startswith("/build/list?"):
                return {"meta": {"limit": 100, "offset": 0, "order": "id", "order_type": "DESC"},
                        "items": inventory or []}
            if path == "/build/create/upload":
                posts.append(kwargs)
                if ambiguous:
                    raise OSError("timeout")
                return build("importing")
            self.assertEqual(path, "/build/8")
            return build("importing", "wrong" if incompatible else f"{VERSION}-{REVISION}" if normalized else f"{VERSION}-{REVISION}.fc45")
        return request, posts, calls

    def test_given_empty_approved_project_when_submit_then_exact_one_post(self):
        request, posts, calls = self.api()
        result = copr.first_submit(MANIFEST, SOURCE_NAME, SOURCE, "login", "test-token", request=request)
        self.assertEqual(result["state"], "submitted_not_verified")
        self.assertEqual(len(posts), 1)
        self.assertEqual(calls[-1], "/build/8")
        self.assertIn(SOURCE, posts[0]["data"])

    def test_given_normalized_provider_metadata_when_submit_then_exact_one_post(self):
        request, posts, _ = self.api(normalized=True)
        result = copr.first_submit(MANIFEST, SOURCE_NAME, SOURCE, "login", "test-token", request=request)
        self.assertEqual(result["state"], "submitted_not_verified")
        self.assertEqual(result["build_id"], 8)
        self.assertEqual(len(posts), 1)

    def test_given_wrong_project_or_nonempty_inventory_when_submit_then_no_post(self):
        for config in ({"inventory": [build()]}, {"project_overrides": {"enable_net": True}},
                       {"project_overrides": {"follow_fedora_branching": True}},
                       {"project_overrides": {"chroot_repos": {"wrong": {}}}}):
            request, posts, _ = self.api(**config)
            with self.subTest(config=config), self.assertRaises(ValueError):
                copr.first_submit(MANIFEST, SOURCE_NAME, SOURCE, "login", "test-token", request=request)
            self.assertFalse(posts)

    def test_given_ambiguous_or_incompatible_reply_when_submit_then_never_repeat_post(self):
        for config in ({"ambiguous": True}, {"incompatible": True}):
            request, posts, calls = self.api(**config)
            with self.subTest(config=config), self.assertRaisesRegex(ValueError, "provider-submission-uncertain"):
                copr.first_submit(MANIFEST, SOURCE_NAME, SOURCE, "login", "test-token", request=request)
            self.assertEqual(len(posts), 1)
            self.assertEqual(sum(p.startswith("/build/list?") for p in calls), 2)

    def test_given_provider_inventory_when_status_then_never_infer_publication(self):
        for rows, state in (([], "missing"), ([build()], "built_unverified"),
                            ([build("running")], "pending"), ([build("failed")], "failed"),
                            ([build(version=f"{VERSION}-{REVISION}")], "built_unverified"),
                            ([build("running", version=f"{VERSION}-{REVISION}")], "pending"),
                            ([build(version=f"{VERSION}-{REVISION}.fc44")], "unknown"),
                            ([build(version=f"{VERSION}-{REVISION}.fc45.extra")], "unknown"),
                            ([dict(build(), source_package={"name": copr.PACKAGE, "version": f"{VERSION}-{REVISION}"})], "unknown"),
                            ([build(), build(version=f"{VERSION}-{REVISION}")], "unknown"),
                            ([build(version=f"{VERSION}-9.fc45")], "unknown"),
                            ([dict(build(), source_package={})], "unknown")):
            with self.subTest(state=state):
                self.assertEqual(copr.release_status(MANIFEST, rows)["state"], state)

    def test_given_prior_writer_when_new_run_started_then_refuse_second_post(self):
        def api(path):
            if "/runs?" in path:
                return {"total_count": 2, "workflow_runs": [{"id": 20}, {"id": 19}]}
            return {"total_count": 1, "jobs": [{"name": "Submit first verified SRPM (not publication)",
                                               "conclusion": "failure"}]}
        with self.assertRaisesRegex(ValueError, "writer-already-started"):
            copr.no_prior_writer("20", api=api)

    def test_given_skipped_prior_writer_when_new_run_started_then_admit(self):
        def api(path):
            if "/runs?" in path:
                return {"total_count": 2, "workflow_runs": [{"id": 20}, {"id": 19}]}
            return {"total_count": 1, "jobs": [{"name": "Submit first verified SRPM (not publication)",
                                               "conclusion": "skipped"}]}
        copr.no_prior_writer("20", api=api)


class ProviderSourceAcceptanceTests(unittest.TestCase):
    def fixtures(self, *, rows=None, result=None, source=SOURCE):
        expected_url = ("https://download.copr.fedorainfracloud.org/results/"
                        f"{copr.OWNER}/{copr.PROJECT}/srpm-builds/8/{SOURCE_NAME}")
        detail = build() if result is None else result
        if result is None:
            detail["source_package"]["url"] = expected_url
        calls = []
        def api(path, **kwargs):
            self.assertEqual(kwargs, {}, "provider verification must never write")
            calls.append(path)
            if path.startswith("/project?"):
                return {"ownername": copr.OWNER, "name": copr.PROJECT, "full_name": copr.OWNER+"/"+copr.PROJECT,
                        "follow_fedora_branching": False, "enable_net": False,
                        "chroot_repos": {copr.CHROOT: {}}}
            if path.startswith("/build/list?"):
                return {"meta": {"limit": 100, "offset": 0, "order": "id", "order_type": "DESC"},
                        "items": [build()] if rows is None else rows}
            self.assertEqual(path, "/build/8")
            return detail
        content = {URL+SOURCE_NAME+".sha256": SIDECAR, expected_url: source,
                   copr.BASE+copr.PRODUCT+"/latest.json": RAW}
        return api, content, calls, expected_url

    def verify(self, api, content, build_id=8):
        return copr.verify_source_upload(RUN, build_id, admit_release=admitted, request=api,
                                         opener=lambda url: io.BytesIO(content[url]))

    def test_given_exact_succeeded_build_when_verified_then_binds_official_source_without_post(self):
        api, content, calls, _ = self.fixtures()
        self.assertEqual(self.verify(api, content), {"state": "source_verified", "build_id": 8,
                         "version": VERSION, "revision": REVISION, "tag": TAG,
                         "commit": SHA, "srpm_sha256": SSHA})
        self.assertEqual(calls[-1], "/build/8")
        self.assertFalse(any(path.startswith("/build/create") for path in calls))

    def test_given_normalized_succeeded_build_when_verified_then_binds_exact_source(self):
        for inventory_version in (f"{VERSION}-{REVISION}", f"{VERSION}-{REVISION}.fc45"):
            for detail_version in (f"{VERSION}-{REVISION}", f"{VERSION}-{REVISION}.fc45"):
                with self.subTest(inventory=inventory_version, detail=detail_version):
                    api, content, calls, _ = self.fixtures(rows=[build(version=inventory_version)],
                                                          result=build(version=detail_version))
                    self.assertEqual(self.verify(api, content)["srpm_sha256"], SSHA)
                    self.assertFalse(any(path.startswith("/build/create") for path in calls))

    def test_given_normalized_metadata_with_wrong_source_url_or_bytes_when_verified_then_refuse(self):
        row = build(version=f"{VERSION}-{REVISION}")
        row["source_package"]["url"] += "?download=1"
        for rows, result, source in (([row], build(), SOURCE),
                                     ([build()], row, SOURCE),
                                     ([build()], build(version=f"{VERSION}-{REVISION}"), SOURCE+b"x")):
            api, content, calls, _ = self.fixtures(rows=rows, result=result, source=source)
            with self.assertRaises(ValueError):
                self.verify(api, content)
            self.assertFalse(any(path.startswith("/build/create") for path in calls))

    def test_given_wrong_or_unfinished_inventory_when_verified_then_refuse(self):
        for rows, build_id in (([], 8), ([build("running")], 8), ([build("failed")], 8),
                               ([build()], 9), ([dict(build(), source_package={})], 8),
                               ([build(version=f"{VERSION}-9.fc45")], 8)):
            with self.subTest(rows=rows, build_id=build_id):
                api, content, calls, _ = self.fixtures(rows=rows)
                with self.assertRaises(ValueError):
                    self.verify(api, content, build_id)
                self.assertNotIn("/build/8", calls)

    def test_given_wrong_provider_source_identity_when_verified_then_refuse(self):
        _, _, _, url = self.fixtures()
        for field, value in (("name", "wrong"), ("version", VERSION+"-1.copr"),
                             ("version", VERSION+"-9.fc45"), ("url", url+"?download=1"),
                             ("url", "https://example.invalid/package.src.rpm"), ("url", None)):
            detail = build()
            detail["source_package"]["url"] = url
            detail["source_package"][field] = value
            api, content, _, _ = self.fixtures(result=detail)
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                self.verify(api, content)
        for field, value in (("id", 9), ("state", "running"), ("ownername", "wrong"),
                             ("projectname", "wrong"), ("chroots", ["wrong"])):
            detail = build()
            detail["source_package"]["url"] = url
            detail[field] = value
            api, content, _, _ = self.fixtures(result=detail)
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                self.verify(api, content)

    def test_given_wrong_provider_bytes_or_changed_authority_when_verified_then_refuse(self):
        for source in (b"", SOURCE[:-1], SOURCE+b"x", BINARY):
            api, content, _, _ = self.fixtures(source=source)
            with self.subTest(source=source), self.assertRaises(ValueError):
                self.verify(api, content)
        api, content, _, _ = self.fixtures()
        content[copr.BASE+copr.PRODUCT+"/latest.json"] = RAW+b" "
        with self.assertRaisesRegex(ValueError, "release-changed"):
            self.verify(api, content)
        api, content, _, _ = self.fixtures()
        content[URL+SOURCE_NAME+".sha256"] = SIDECAR+b"x"
        with self.assertRaises(ValueError):
            self.verify(api, content)

    def test_given_changed_sidecar_during_source_check_when_verified_then_refuse(self):
        api, content, _, _ = self.fixtures()
        reads = 0
        def opener(url):
            nonlocal reads
            if url == URL+SOURCE_NAME+".sha256":
                reads += 1
                if reads == 2:
                    return io.BytesIO(f"{'f'*64}  {SOURCE_NAME}\n".encode())
            return io.BytesIO(content[url])
        with self.assertRaisesRegex(ValueError, "release-changed"):
            copr.verify_source_upload(RUN, 8, admit_release=admitted, request=api, opener=opener)


class RepositoryDownloadTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.version = VERSION
        self.revision = str(REVISION)
        self.digest = hashlib.sha256(BINARY).hexdigest()
        self.suffix = f"Packages/r/{BINARY_NAME}"
        self.repository = repository_download.REPO_BASE + self.suffix
        self.pulp = repository_download.PULP_BASE + self.suffix
        self.object_path = (f"/artifact/01234567-89ab-cdef-0123-456789abcdef/"
                            f"{self.digest[:2]}/{self.digest[2:]}")
        self.query = urllib.parse.urlencode({
            "AWSAccessKeyId": "synthetic-public-key", "Expires": "1234567890",
            "Signature": "synthetic+/=", "response-cache-control": "max-age=60",
            "response-content-disposition": f'attachment; filename="{BINARY_NAME}"',
        })
        self.storage = f"https://{repository_download.STORAGE_HOST}{self.object_path}?{self.query}"

    def transfer(self, responses, output=None):
        calls = []
        class Response(io.BytesIO):
            def __init__(self, url, status, headers, body):
                super().__init__(body)
                self.url = url
                self.status = status
                self.headers = Message()
                for key, value in headers:
                    self.headers.add_header(key, value)

            def geturl(self):
                return self.url

        def requester(request):
            self.assertEqual(request.get_method(), "GET")
            self.assertEqual({key.lower() for key in request.headers}, {"accept-encoding", "user-agent"})
            self.assertEqual(request.get_header("Accept-encoding"), "identity")
            url = request.full_url
            calls.append(url)
            self.assertIn(url, responses, "no unapproved request")
            status, headers, body = responses[url]
            return Response(url, status, headers, body)

        target = self.directory/"rpm" if output is None else output
        return lambda: repository_download.download_repository_rpm(
            self.version, self.revision, self.digest, target, requester=requester), calls, target

    def chain(self, *, first=None, second=None, final=None):
        return {
            self.repository: (301, [("Location", self.pulp if first is None else first)], b""),
            self.pulp: (302, [("Location", self.storage if second is None else second)], b""),
            self.storage: (200, [], BINARY) if final is None else final,
        }

    def test_given_exact_redirect_chain_when_downloaded_then_hash_and_no_other_request(self):
        transfer, calls, target = self.transfer(self.chain())
        self.assertEqual(transfer(), len(BINARY))
        self.assertEqual(target.read_bytes(), BINARY)
        self.assertEqual(calls, [self.repository, self.pulp, self.storage])

    def test_given_direct_canonical_200_when_downloaded_then_hash_is_checked(self):
        transfer, calls, target = self.transfer({self.repository: (200, [], BINARY)})
        self.assertEqual(transfer(), len(BINARY))
        self.assertEqual(target.read_bytes(), BINARY)
        self.assertEqual(calls, [self.repository])

    def test_given_first_location_not_exact_when_downloaded_then_no_second_request(self):
        for first in (self.pulp+"?x=1", self.pulp+"#fragment", self.pulp.replace("https:", "http:"),
                      self.pulp.replace("packages.redhat.com", "packages.redhat.com.evil.example"),
                      self.pulp.replace("rquickshare/", "other/"),
                      self.pulp.replace(BINARY_NAME, "wrong.rpm"), self.storage):
            with self.subTest(first=first):
                transfer, calls, target = self.transfer(self.chain(first=first))
                with self.assertRaises(ValueError):
                    transfer()
                self.assertEqual(calls, [self.repository])
                self.assertFalse(target.exists())

    def test_given_wrong_storage_origin_path_digest_or_query_then_no_storage_request(self):
        wrong_digest = "0"*64 if self.digest != "0"*64 else "1"*64
        wrong_path = self.object_path.rsplit("/", 2)[0] + "/" + wrong_digest[:2] + "/" + wrong_digest[2:]
        mutations = (
            self.storage.replace("https:", "http:"),
            self.storage.replace(repository_download.STORAGE_HOST, "evil.example"),
            self.storage.replace(repository_download.STORAGE_HOST, repository_download.STORAGE_HOST+":443"),
            self.storage.replace(repository_download.STORAGE_HOST, "user@"+repository_download.STORAGE_HOST),
            self.storage.replace(repository_download.STORAGE_HOST, repository_download.STORAGE_HOST+".evil.example"),
            self.storage.replace(self.object_path, wrong_path),
            self.storage.replace("01234567-", "not-uuid-"),
            self.storage.replace("/artifact/", "/other/"),
            self.storage.replace("/artifact/", "/%61rtifact/"),
            self.storage + "#fragment",
            self.storage.split("?")[0],
            self.storage + "&unexpected=1",
            self.storage + "&Expires=1234567890",
            self.storage.replace("Expires=1234567890", "Expires=NaN"),
            self.storage.replace("Expires=1234567890", "Expires="),
            self.storage.replace("AWSAccessKeyId=", "X-Amz-Credential="),
            self.storage.replace("Signature=synthetic%2B%2F%3D", "Signature=%ZZ"),
            self.storage.replace("Signature=synthetic%2B%2F%3D", "Signature=%00"),
            self.storage.replace("Signature=synthetic%2B%2F%3D", "Signature"),
            self.storage.replace("Signature=", "%53ignature="),
        )
        for index, second in enumerate(mutations):
            with self.subTest(case=index):
                transfer, calls, target = self.transfer(self.chain(second=second))
                with self.assertRaises(ValueError):
                    transfer()
                self.assertEqual(calls, [self.repository, self.pulp])
                self.assertFalse(target.exists())

    def test_given_unexpected_status_or_duplicate_location_then_no_unapproved_fetch(self):
        for url, status, locations in (
            (self.repository, 302, [self.pulp]),
            (self.repository, 301, []),
            (self.repository, 301, [self.pulp, self.pulp]),
            (self.repository, 404, []),
            (self.pulp, 301, [self.storage]),
            (self.pulp, 302, []),
            (self.pulp, 302, [self.storage, self.storage]),
            (self.storage, 302, ["https://evil.example/extra"]),
            (self.storage, 403, []),
        ):
            with self.subTest(endpoint=url.split("?")[0], status=status):
                responses = self.chain()
                responses[url] = (status, [("Location", loc) for loc in locations], b"")
                transfer, calls, target = self.transfer(responses)
                with self.assertRaises(ValueError):
                    transfer()
                self.assertEqual(calls[-1], url)
                self.assertFalse(target.exists())

    def test_given_wrong_final_bytes_or_encoding_then_no_output(self):
        for final in ((200, [], b""), (200, [], BINARY+b"x"),
                      (200, [("Content-Encoding", "gzip")], BINARY)):
            transfer, calls, target = self.transfer(self.chain(final=final))
            with self.assertRaises(ValueError):
                transfer()
            self.assertEqual(calls, [self.repository, self.pulp, self.storage])
            self.assertFalse(target.exists())

    def test_given_wrong_version_revision_or_digest_then_no_network(self):
        for version, revision, digest in (("01.2.3", self.revision, self.digest),
                                          (self.version+"/", self.revision, self.digest),
                                          (self.version, "0", self.digest),
                                          (self.version, self.revision+".fc45", self.digest),
                                          (self.version, self.revision, "f"*63)):
            with self.subTest(version=version, revision=revision):
                with self.assertRaises(ValueError):
                    repository_download.open_repository_rpm(version, revision, digest,
                        requester=lambda _: self.fail("no network for invalid identity"))

    def test_given_existing_output_then_leave_existing_bytes_unmodified(self):
        output = self.directory/"rpm"
        output.write_bytes(b"existing")
        transfer, _, _ = self.transfer(self.chain(), output)
        with self.assertRaises(FileExistsError):
            transfer()
        self.assertEqual(output.read_bytes(), b"existing")


class WorkflowContract(unittest.TestCase):
    def test_given_manual_workflow_when_reviewed_then_only_protected_first_write(self):
        workflow = (Path(__file__).resolve().parents[2] / ".github/workflows/copr-release.yml").read_text()
        self.assertIn("workflow_dispatch:", workflow)
        self.assertNotIn("\n  push:", workflow)
        self.assertIn("github.ref == 'refs/heads/master'", workflow)
        self.assertIn("github.run_attempt == 1", workflow)
        self.assertIn("vars.COPR_SUBMISSION_ENABLED == 'true'", workflow)
        self.assertIn("environment: copr-release", workflow)
        manual = workflow.split("\n  prepare-update:", 1)[0]
        self.assertEqual(manual.count("secrets.COPR_LOGIN"), 1)
        self.assertEqual(manual.count("secrets.COPR_TOKEN"), 1)
        self.assertEqual(workflow.count("secrets.COPR_LOGIN"), 2)
        self.assertEqual(workflow.count("secrets.COPR_TOKEN"), 2)
        self.assertEqual(workflow.count("first-submit --run-id"), 1)


    def test_given_native_acceptance_when_reviewed_then_read_only_signed_exact_package_gate(self):
        root = Path(__file__).resolve().parents[2]
        workflow = (root / ".github/workflows/copr-release.yml").read_text()
        acceptance = workflow.split("\n  verify-published:", 1)[1].split("\n  prepare-update:", 1)[0]
        self.assertNotIn("secrets.", acceptance)
        self.assertNotIn("first-submit", acceptance)
        self.assertIn("verify-source --run-id", acceptance)
        self.assertIn('"$SUBMIT_FIRST" == false', acceptance)
        self.assertIn('"$STATUS_ONLY" == false', acceptance)
        self.assertIn('git rev-parse refs/acceptance/native-tag^{commit}', acceptance)
        self.assertIn('git archive --format=tar "$COMMIT"', acceptance)
        self.assertIn("verify_rpm_sha256", acceptance)
        self.assertNotIn("COPR_SUBMISSION_ENABLED", acceptance)
        path = root / "scripts/copr_native_acceptance.sh"
        script = path.read_text()
        result = subprocess.run(["bash", "-n", str(path)], capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        self.assertIn('python3 /copr_repository_download.py "$version" "$revision" "$sha"', script)
        self.assertIn('target=/copr_repository_download.py,readonly', script)
        self.assertIn("gpgcheck=1", script)
        self.assertNotIn("gpgcheck=0", script)
        self.assertNotIn("--nogpgcheck", script)
        self.assertIn("--checksig --verbose", script)
        self.assertIn("--from-repo=", script)
        self.assertIn('--setopt="system_cachedir=', script)
        self.assertEqual(script.count('check_cached_rpm "$work/cache" "$name" "$sha"'), 2)
        self.assertEqual(script.count("native_rpm.py verify-installed"), 2)
        self.assertIn("rpm -qp --qf", script)
        self.assertIn("ldd -r", script)
        self.assertIn("ready-v1.sha256", script)
        self.assertIn('dnf -y --setopt=clean_requirements_on_remove=False remove rquickshare-native', script)
        self.assertIn("no GUI or peer acceptance", script)
        self.assertNotIn("localpkg_gpgcheck", script)


if __name__ == "__main__":
    unittest.main()
