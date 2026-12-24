#!/usr/bin/env python3
"""Acquire the exact prior signed native package into a new local directory.

The CLI uses only the project's public APT endpoint and checked-in public key.
No host package installation, trust-store writes or provider credentials.
"""
import argparse
import os
from pathlib import Path
import pwd
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request

import native_apt as apt
import native_deb

KEYRING = Path(__file__).resolve().parent / "keyrings/rquickshare-native-archive.gpg"
VERSION = re.compile(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)-[1-9][0-9]{0,9}\Z")
USER_AGENT = "rQuickShare-ReleaseVerifier/1.0"


def primary_fingerprint(keyring):
    apt.regular(keyring, apt.MAX_INDEX)
    with tempfile.TemporaryDirectory(prefix="rqs-candidate-key-") as temporary:
        text = apt.run("gpg", "--no-options", "--homedir", temporary, "--no-autostart", "--batch",
                       "--with-colons", "--show-keys", str(keyring.absolute()))
    primaries = []
    primary = False
    for line in text.splitlines():
        fields = line.split(":")
        if fields[0] == "pub":
            primary = True
        elif fields[0] == "sub":
            primary = False
        elif fields[0] == "fpr" and primary:
            primaries.append(fields[9])
            primary = False
    apt.require(len(primaries) == 1, "Expected one archive primary key")
    apt.public_key(keyring, primaries[0])
    return primaries[0]


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError("Unexpected checksum redirect")


def published_checksum(repository, filename):
    address = repository.rstrip("/") + "/" + filename + ".sha256"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    request = urllib.request.Request(address, headers={"User-Agent": USER_AGENT})
    with opener.open(request, timeout=45) as response:
        apt.require(response.geturl() == address and response.status in {None, 200},
                    "Unexpected checksum response")
        data = response.read(257)
    apt.require(0 < len(data) <= 256, "Invalid published checksum size")
    return data


def acquire(repository, version, output, keyring, expected):
    """Use isolated real APT; Path repositories are local signed test fixtures."""
    apt.require(isinstance(version, str) and VERSION.fullmatch(version), "Expected exact stable Debian version")
    if isinstance(repository, Path):
        apt.require(repository.is_dir() and repository.resolve() == repository.absolute(),
                    "Expected canonical local fixture repository")
        address = repository.absolute().as_uri() + "/"
    else:
        address = apt.uri(repository) + "/"
    apt.public_key(keyring, expected)
    output = output.absolute()
    apt.require(not output.exists() and not output.is_symlink() and output.parent.is_dir()
                and output.parent.resolve() == output.parent, "Expected new output in a canonical directory")
    filename = f"rquickshare-native_{version}_amd64.deb"
    with tempfile.TemporaryDirectory(prefix="rqs-candidate-apt-") as temporary:
        root = Path(temporary)
        apt.require(not any(c in str(root) for c in '\\"\n\r') and root.resolve() == root,
                    "Unsafe APT scratch directory")
        user = pwd.getpwuid(os.geteuid()).pw_name
        apt.require(re.fullmatch(r"[A-Za-z0-9_.-]+", user), "Invalid isolated APT user")
        for relative in ["etc/apt", "state/lists/partial", "cache/archives/partial", "log", "downloads"]:
            (root / relative).mkdir(parents=True)
        (root / "state/status").write_text("")
        trust = root / "keyring.gpg"
        shutil.copyfile(keyring, trust)
        (root / "etc/apt/sources.sources").write_text(
            f"Types: deb\nURIs: {address}\nSuites: {apt.SUITE}\nArchitectures: amd64\nSigned-By: {trust} {expected}\n")
        config = root / "apt.conf"
        config.write_text(f'''Dir "{root}";
Dir::Etc "etc/apt";
Dir::Etc::main "-";
Dir::Etc::parts "-";
Dir::Etc::sourcelist "sources.sources";
Dir::Etc::sourceparts "-";
Dir::Etc::trusted "trusted.gpg";
Dir::Etc::trustedparts "-";
Dir::State "state";
Dir::State::status "{root}/state/status";
Dir::State::lists "lists";
Dir::Cache "cache";
Dir::Cache::archives "archives";
Dir::Log "log";
APT::Architecture "amd64";
APT::Architectures {{ "amd64"; }};
APT::Sandbox::User "{user}";
Acquire::Languages "none";
Acquire::Retries "0";
Acquire::https::Timeout "45";
Acquire::http::User-Agent "{USER_AGENT}";
Acquire::https::User-Agent "{USER_AGENT}";
Acquire::AllowInsecureRepositories "false";
APT::Get::AllowUnauthenticated "false";
''')
        env = {"PATH": os.environ["PATH"], "HOME": str(root), "LC_ALL": "C", "APT_CONFIG": str(config)}
        def client(*args):
            result = subprocess.run(args, cwd=root / "downloads", env=env, capture_output=True, timeout=120)
            if result.returncode:
                raise ValueError(f"Isolated APT {args[1]} failed")
            return result.stdout
        client("apt-get", "update", "--error-on=any")
        policy = client("apt-cache", "policy", "rquickshare-native").decode("utf-8")
        apt.require(re.findall(r"^\s*Candidate: (.*)$", policy, re.M) == [version], "Unexpected signed candidate version")
        entries = apt.paragraphs(client("apt-cache", "show", f"rquickshare-native={version}"))
        apt.require(len(entries) == 1, "Unexpected signed package inventory")
        entry = entries[0]
        native_deb.validate_metadata(entry)
        apt.require(entry.get("Version") == version and entry.get("Architecture") == "amd64"
                    and entry.get("Filename") == "./" + filename and re.fullmatch(r"[a-f0-9]{64}", entry.get("SHA256", ""))
                    and re.fullmatch(r"[1-9][0-9]{0,9}", entry.get("Size", ""))
                    and int(entry["Size"]) <= apt.MAX_PACKAGE, "Unexpected signed package metadata")
        client("apt-get", "download", f"rquickshare-native={version}")
        package = root / "downloads" / filename
        apt.require(list((root / "downloads").iterdir()) == [package], "Unexpected acquired files")
        apt.regular(package, apt.MAX_PACKAGE)
        apt.require(package.stat().st_size == int(entry["Size"]) and apt.digest(package) == entry["SHA256"],
                    "Acquired package hash or size mismatch")
        sidecar = package.with_suffix(".deb.sha256")
        sidecar.write_bytes(published_checksum(address, filename))
        fields = native_deb.verify(package, smoke=False, historical=True)
        apt.require(fields["Version"] == version and fields["Architecture"] == "amd64"
                    and (root / "state/status").read_bytes() == b"", "Unexpected package identity or APT mutation")
        with apt.stage(output) as target:
            shutil.copyfile(package, target / filename)
            shutil.copyfile(sidecar, target / sidecar.name)
        return {"version": version, "architecture": "amd64", "size": int(entry["Size"]), "sha256": entry["SHA256"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        apt.require(os.geteuid() != 0, "Run the read-only acquisition as an ordinary user")
        state = acquire(apt.PRODUCTION_URI, args.version, args.output, KEYRING, primary_fingerprint(KEYRING))
        print(f"Verified prior native package {state['version']} {state['architecture']} ({state['size']} bytes)")
        return 0
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print("Prior package acquisition failed:", type(error).__name__, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
