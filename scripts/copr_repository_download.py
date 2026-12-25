"""Read the exact public COPR binary through its bounded repository redirect chain."""
import argparse
import hashlib
import http.client
from pathlib import Path
import re
import urllib.error
import urllib.parse
import urllib.request

REPO_BASE = "https://download.copr.fedorainfracloud.org/results/morozhenko/rquickshare/fedora-45-x86_64/"
PULP_BASE = "https://packages.redhat.com/api/pulp-content/public-copr/morozhenko/rquickshare/fedora-45-x86_64/"
STORAGE_HOST = "copr-pulp-prod.s3.amazonaws.com"
STORAGE_PATH = re.compile(r"/artifact/[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}/([0-9a-f]{2})/([0-9a-f]{62})\Z")
SHA256 = re.compile(r"[0-9a-f]{64}\Z")
QUERY_KEYS = {"AWSAccessKeyId", "Expires", "Signature", "response-cache-control",
              "response-content-disposition"}
MAX_BYTES = 1024**3


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def require(condition):
    if not condition:
        raise ValueError("unverified COPR repository response")


def package_suffix(version, revision):
    require(isinstance(version, str) and len(version) <= 32 and
            re.fullmatch(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)", version) and
            isinstance(revision, str) and re.fullmatch(r"[1-9][0-9]{0,9}", revision))
    return f"Packages/r/rquickshare-native-{version}-{revision}.fc45.x86_64.rpm"


def request_public(request):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    try:
        return opener.open(request, timeout=120)
    except urllib.error.HTTPError as error:
        return error


def request_exact(url, requester):
    # Each hop constructs a new public GET. Never reuse credentials, cookies,
    # referrer headers or the preceding request's signed query.
    request = urllib.request.Request(url, headers={"Accept-Encoding": "identity",
                                                  "User-Agent": "COPR-ReleaseVerifier/1.0"})
    response = requester(request)
    if response.geturl() != url:
        response.close()
        raise ValueError("unexpected COPR repository response URL")
    return response


def location(response):
    values = response.headers.get_all("Location", [])
    require(len(values) == 1 and isinstance(values[0], str) and 0 < len(values[0]) <= 8192 and
            all(33 <= ord(c) <= 126 for c in values[0]))
    return values[0]


def validate_storage_location(url, expected_sha):
    parsed = urllib.parse.urlsplit(url)
    require(parsed.scheme == "https" and parsed.netloc == STORAGE_HOST and
            not parsed.fragment and url.startswith("https://" + STORAGE_HOST + "/") and "#" not in url)
    match = STORAGE_PATH.fullmatch(parsed.path)
    require(match is not None and match[1] + match[2] == expected_sha)
    require(bool(parsed.query) and not re.search(r"%(?![0-9A-Fa-f]{2})", parsed.query) and
            {part.partition("=")[0] for part in parsed.query.split("&")} == QUERY_KEYS)
    pairs = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True, strict_parsing=True,
                                   encoding="utf-8", errors="strict", max_num_fields=len(QUERY_KEYS))
    require(len(pairs) == len(QUERY_KEYS) and {key for key, _ in pairs} == QUERY_KEYS and
            all(value and all(32 <= ord(c) < 127 for c in value) for _, value in pairs))
    require(re.fullmatch(r"[0-9]+", dict(pairs)["Expires"]) is not None)


def open_repository_rpm(version, revision, expected_sha, *, requester=request_public):
    require(isinstance(expected_sha, str) and SHA256.fullmatch(expected_sha))
    suffix = package_suffix(version, revision)
    response = request_exact(REPO_BASE + suffix, requester)
    if response.status == 200:
        return response
    with response:
        require(response.status == 301 and location(response) == PULP_BASE + suffix)
    with request_exact(PULP_BASE + suffix, requester) as pulp:
        require(pulp.status == 302)
        storage = location(pulp)
        validate_storage_location(storage, expected_sha)
    final = request_exact(storage, requester)
    if final.status != 200:
        final.close()
        raise ValueError("unverified COPR object response")
    return final


def download_repository_rpm(version, revision, expected_sha, output, *, requester=request_public):
    # Exclusive creation in the disposable acceptance workspace. The caller
    # retains its independent SHA/NEVRA/signature and DNF cache checks.
    total = 0
    digest = hashlib.sha256()
    with open_repository_rpm(version, revision, expected_sha, requester=requester) as response:
        require(response.status == 200 and
                response.headers.get("Content-Encoding", "identity").lower() == "identity")
        with output.open("xb") as file:
            try:
                while chunk := response.read(1024 * 1024):
                    total += len(chunk)
                    require(total <= MAX_BYTES)
                    digest.update(chunk)
                    file.write(chunk)
                require(total > 0 and digest.hexdigest() == expected_sha)
            except BaseException:
                file.close()
                output.unlink()
                raise
    return total


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("version")
    parser.add_argument("revision")
    parser.add_argument("sha256")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        download_repository_rpm(args.version, args.revision, args.sha256, args.output)
    except (ValueError, OSError, TypeError, UnicodeError, http.client.HTTPException):
        # Provider errors can contain the signed object URL. Never print them.
        parser.exit(1, "COPR repository RPM download refused\n")


if __name__ == "__main__":
    main()
